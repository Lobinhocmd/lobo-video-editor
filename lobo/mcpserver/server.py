"""Servidor MCP local (Streamable HTTP) que roda dentro do editor."""
from __future__ import annotations

import asyncio
import contextvars
import hmac
import json
import os
import secrets
import socket
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from .. import __version__, paths
from ..config import atomic_write
from ..core.editor import EDIT_SOURCE
from ..core.events import Activity, Signal
from .guide import INSTRUCTIONS

FRIENDLY = {"claude-ai": "Claude Desktop", "claude-code": "Claude Code", "openai-mcp": "ChatGPT", "cursor-vscode": "Cursor"}


def friendly(raw: str) -> str:
    if raw.startswith("local-agent-mode"):          # sessões do Claude que usam os servidores deste computador
        return "Claude"
    return FRIENDLY.get(raw, raw)


@dataclass
class Client:
    session: str
    name: str
    version: str = ""
    since: float = field(default_factory=time.time)
    seen: float = field(default_factory=time.time)
    calls: int = 0


@dataclass
class Call:
    client: str
    activity: Activity | None = None


CURRENT: contextvars.ContextVar[Call | None] = contextvars.ContextVar("lobo_call", default=None)


def caller() -> dict[str, str]:
    """Quem está chamando, para as tarefas em segundo plano iniciadas por uma ferramenta."""
    c = CURRENT.get()
    return {"client": c.client, "source": "ia"} if c else {"client": "Você", "source": "usuario"}


class LoboServer(MCPServer):
    """Registra cada chamada (início, fim, erro), inclusive as recusadas por parâmetros inválidos."""

    def __init__(self, owner: "McpService", **kw: Any) -> None:
        super().__init__(**kw)
        self.owner = owner

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        ow = self.owner
        client = ow.client_name(context)
        spec = ow.registry.get(name)
        title, target = spec.describe(ow.ctx, arguments) if spec else (f"Ferramenta desconhecida: {name}", "")
        act = ow.ctx.hub.start(spec.category if spec else "mcp", name, title, source="ia", client=client,
                               params=arguments, target=target)
        t1, t2 = CURRENT.set(Call(client, act)), EDIT_SOURCE.set("ia")
        try:
            res = await super().call_tool(name, arguments, context)
        except asyncio.CancelledError:
            ow.ctx.hub.fail(act, "Chamada cancelada pelo cliente.")
            raise
        except Exception as e:
            ow.ctx.hub.fail(act, _clean(str(e), name))
            raise
        finally:
            CURRENT.reset(t1)
            EDIT_SOURCE.reset(t2)
        ow.ctx.hub.finish(act, result=_loggable(res))
        return res


def _clean(msg: str, name: str) -> str:
    msg = msg.replace(f"Error executing tool {name}: ", "")
    if "validation error" in msg:
        lines = [l.strip() for l in msg.splitlines()[1:] if l.strip() and "further information" not in l]
        return "Parâmetros inválidos — " + "; ".join(f"{a}: {b.split(' [type=')[0]}" for a, b in zip(lines[::2], lines[1::2]))
    return msg


def _loggable(res: Any) -> Any:
    """Resultado para o painel, sem os bytes das imagens."""
    out = []
    items = getattr(res, "content", None) or (res if isinstance(res, (list, tuple)) else [res])
    for c in items:
        txt = getattr(c, "text", None)
        if txt is not None:
            try:
                out.append(json.loads(txt))
            except ValueError:
                out.append(txt)
        elif getattr(c, "data", None):
            out.append(f"[imagem {getattr(c, 'mime_type', '')} de {len(c.data) * 3 // 4096} KB]")
    return out[0] if len(out) == 1 else out


class McpService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self.port = 0
        self.error = ""
        self.running = False
        self.clients: dict[str, Client] = {}
        self.changed = Signal()                     # estado do servidor ou das conexões
        self.token = self._token()
        self._srv: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        from .tools import REGISTRY, bind
        bind(ctx, self)
        self.registry = REGISTRY

    @staticmethod
    def _token() -> str:
        f = paths.token_file()
        try:
            t = f.read_text(encoding="utf-8").strip()
            if len(t) >= 24:
                return t
        except OSError:
            pass
        t = secrets.token_urlsafe(24)
        atomic_write(f, t)
        return t

    def new_token(self) -> None:
        self.token = secrets.token_urlsafe(24)
        atomic_write(paths.token_file(), self.token)
        self._write_info()
        self.clients.clear()
        self.changed.emit()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp" if self.port else ""

    @property
    def full_url(self) -> str:
        """Endereço pronto para colar em outro cliente (inclui a autorização)."""
        return f"{self.url}?token={self.token}" if self.port and self.ctx.settings.get("mcp_require_token", True) else self.url

    def active_clients(self) -> list[Client]:
        return [c for c in self.clients.values() if time.time() - c.seen < 90 or time.time() - c.since < 5]

    def client_name(self, context: Any) -> str:
        try:
            sid = (context.headers or {}).get("mcp-session-id", "")
            c = self.clients.get(sid)
            if c:
                c.calls += 1
                return c.name
            ci = context.session.client_params.client_info
            return friendly(ci.name)
        except Exception:
            return "Cliente MCP"

    # ------------------------------------------------------------ ciclo de vida
    def _socket(self) -> socket.socket:
        pref = [int(self.ctx.settings.get("mcp_preferred_port") or 0), int(self.ctx.settings.get("mcp_last_port") or 0), 0]
        for p in pref:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            if os.name == "nt":
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                s.bind(("127.0.0.1", p))
                return s
            except OSError:
                s.close()
        raise OSError("Nenhuma porta local disponível.")

    def start(self) -> None:
        if self.running:
            return
        self.error = ""
        try:
            sock = self._socket()
        except OSError as e:
            self.error = str(e)
            self.ctx.hub.log("mcp", "servidor_mcp", f"Não consegui iniciar o servidor MCP: {e}", status="error")
            self.changed.emit()
            return
        self.port = sock.getsockname()[1]
        self.ctx.settings.set("mcp_last_port", self.port)
        mcp = LoboServer(self, name="lobo-video-editor", title="Lobo Video Editor", version=__version__,
                         instructions=INSTRUCTIONS, log_level="WARNING")
        for spec in self.registry.values():
            spec.register(mcp)
        app = mcp.streamable_http_app(json_response=False, session_idle_timeout=8 * 3600, transport_security=
                                      TransportSecuritySettings(allowed_hosts=["127.0.0.1:*", "localhost:*"],
                                                                allowed_origins=["http://127.0.0.1:*", "http://localhost:*"]))
        cfg = uvicorn.Config(_Guard(app, self), log_level="warning", access_log=False, timeout_graceful_shutdown=2,
                             log_config=None)
        self._srv = uvicorn.Server(cfg)

        async def serve() -> None:
            tools = await mcp.list_tools()
            atomic_write(paths.tools_cache_file(), json.dumps(
                {"tools": [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools]}, ensure_ascii=False))
            await self._srv.serve(sockets=[sock])

        def run() -> None:
            try:
                asyncio.run(serve())
            except Exception as e:
                self.error = str(e)
                self.ctx.hub.log("mcp", "servidor_mcp", f"O servidor MCP parou: {e}", status="error")
            finally:
                self.running = False
                sock.close()
                self.changed.emit()
        self._thread = threading.Thread(target=run, daemon=True, name="mcp-server")
        self._thread.start()
        end = time.time() + 15
        while time.time() < end and not self._srv.started and self._thread.is_alive():
            time.sleep(0.02)
        self.running = self._srv.started
        if self.running:
            self._write_info()
            self.ctx.hub.log("mcp", "servidor_mcp", f"Servidor MCP ativo em {self.url} com {len(self.registry)} ferramentas")
        self.changed.emit()

    def _write_info(self) -> None:
        atomic_write(paths.server_info_file(), json.dumps(
            {"app": "lobo-video-editor", "version": __version__, "port": self.port, "url": self.url, "token": self.token,
             "pid": os.getpid()}, indent=2))

    def stop(self) -> None:
        if self._srv:
            self._srv.should_exit = True
            if self._thread:
                self._thread.join(timeout=5)
                if self._thread.is_alive():
                    self._srv.force_exit = True
                    self._thread.join(timeout=2)
        self._srv = None
        self.running = False
        self.clients.clear()
        try:
            i = json.loads(paths.server_info_file().read_text(encoding="utf-8"))
            if i.get("pid") == os.getpid():
                paths.server_info_file().unlink(missing_ok=True)
        except (OSError, ValueError):
            pass
        self.changed.emit()

    def restart(self) -> None:
        self.stop()
        self.start()

    # ------------------------------------------------------------ conexões
    def _joined(self, sid: str, info: dict[str, Any]) -> None:
        raw = str(info.get("name") or "Cliente MCP")[:60]
        name = friendly(raw)
        self.clients[sid] = Client(sid, name, str(info.get("version") or ""))
        self.ctx.hub.log("mcp", "conexao", f"Cliente conectado: {name}", client=name, source="ia")
        self.changed.emit()

    def _left(self, sid: str) -> None:
        c = self.clients.pop(sid, None)
        if c:
            self.ctx.hub.log("mcp", "conexao", f"Cliente desconectado: {c.name}", client=c.name, source="ia")
            self.changed.emit()


class _Guard:
    """Só aceita conexões deste computador com a chave de autorização correta."""

    def __init__(self, app: Any, svc: McpService) -> None:
        self.app, self.svc = app, svc
        self._warned = 0.0

    async def _plain(self, send: Any, code: int, body: dict[str, Any]) -> None:
        data = json.dumps(body, ensure_ascii=False).encode()
        await send({"type": "http.response.start", "status": code, "headers": [
            (b"content-type", b"application/json; charset=utf-8"), (b"content-length", str(len(data)).encode())]})
        await send({"type": "http.response.body", "body": data})

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        svc = self.svc
        h = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        peer = (scope.get("client") or ("",))[0]
        sid = h.get("mcp-session-id", "")
        if peer not in ("127.0.0.1", "::1"):
            await self._plain(send, 403, {"error": "Somente conexões deste computador são aceitas."})
            return
        host = h.get("host", "").rsplit(":", 1)[0]
        if host not in ("127.0.0.1", "localhost"):                # impede sites de alcançarem o editor (DNS rebinding)
            await self._plain(send, 421, {"error": "Host não autorizado."})
            return
        if sid in svc.clients:
            svc.clients[sid].seen = time.time()
        if scope["path"] == "/health":
            await self._plain(send, 200, {"app": "lobo-video-editor", "version": __version__, "session": sid in svc.clients})
            return
        if svc.ctx.settings.get("mcp_require_token", True):
            given = h.get("authorization", "").removeprefix("Bearer ").strip() or \
                parse_qs(scope.get("query_string", b"").decode("latin-1")).get("token", [""])[0]
            if not hmac.compare_digest(given.encode(), svc.token.encode()):
                if time.time() - self._warned > 10:
                    self._warned = time.time()
                    svc.ctx.hub.log("mcp", "conexao", "Conexão recusada: endereço sem a chave de autorização. Copie o "
                                    "endereço completo na janela \"Conectar IA\".", status="warning")
                await self._plain(send, 401, {"error": "Autorização ausente ou inválida. Copie o endereço completo na janela 'Conectar IA' do editor."})
                return
        if scope["method"] == "DELETE" and sid:
            svc._left(sid)
        if scope["method"] != "POST" or sid:
            await self.app(scope, receive, send)
            return
        # Sem sessão: pode ser o 'initialize', que identifica o cliente.
        chunks, more = [], True
        while more:
            m = await receive()
            if m["type"] == "http.disconnect":
                return
            chunks.append(m.get("body", b""))
            more = m.get("more_body", False)
            if sum(map(len, chunks)) > 4 * 1024 * 1024:
                await self._plain(send, 413, {"error": "Mensagem grande demais."})
                return
        body, given_body = b"".join(chunks), False
        info: dict[str, Any] | None = None
        try:
            d = json.loads(body)
            if isinstance(d, dict) and d.get("method") == "initialize":
                info = d.get("params", {}).get("clientInfo", {}) or {}
        except ValueError:
            pass

        async def replay() -> Any:
            nonlocal given_body
            if not given_body:
                given_body = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        async def watch(msg: Any) -> None:
            if info is not None and msg["type"] == "http.response.start":
                for k, v in msg.get("headers", []):
                    if k.lower() == b"mcp-session-id":
                        svc._joined(v.decode(), info)
            await send(msg)
        await self.app(scope, replay, watch)
