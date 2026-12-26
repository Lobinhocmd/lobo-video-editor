"""Ponte stdio ⇄ HTTP para o Claude Desktop.

O Claude Desktop só inicia servidores locais por stdio, e a porta do editor muda a cada abertura. Esta ponte lê a
porta atual em %APPDATA%/Lobo/VideoEditor/mcp/server.json e repassa as mensagens. Com o editor fechado, ela ainda
responde (lista de ferramentas em cache) e abre o editor na primeira ferramenta usada.
Usa só a biblioteca padrão para iniciar rápido e gastar pouca memória.
"""
from __future__ import annotations

import http.client
import json
import os
import subprocess
import sys
import threading
import time
from typing import Any

from .. import __version__, paths

_out_lock = threading.Lock()


def _log(msg: str) -> None:
    sys.stderr.write(f"[lobo-mcp] {msg}\n")
    sys.stderr.flush()


class Bridge:
    def __init__(self) -> None:
        self.session = ""
        self.port = 0
        self.client = {"name": "Claude Desktop", "version": ""}
        self.protocol = "2025-06-18"
        self.lock = threading.Lock()
        self.sent_tools = ""

    # ------------------------------------------------------------ stdio
    def send(self, msg: dict[str, Any]) -> None:
        data = (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
        with _out_lock:
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()

    def reply(self, rid: Any, result: Any) -> None:
        self.send({"jsonrpc": "2.0", "id": rid, "result": result})

    def fail(self, rid: Any, code: int, text: str) -> None:
        self.send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": text}})

    # ------------------------------------------------------------ editor
    @staticmethod
    def info() -> dict[str, Any] | None:
        try:
            return json.loads(paths.server_info_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def alive(self) -> dict[str, Any] | None:
        i = self.info()
        if not i:
            return None
        try:
            c = http.client.HTTPConnection("127.0.0.1", i["port"], timeout=3)
            c.request("GET", "/health")
            r = c.getresponse()
            ok = r.status == 200 and json.loads(r.read()).get("app") == "lobo-video-editor"
            c.close()
            return i if ok else None
        except (OSError, ValueError, http.client.HTTPException):
            return None

    def ensure(self) -> dict[str, Any]:
        i = self.alive()
        if i:
            return i
        with self.lock:
            i = self.alive()
            if i:
                return i
            _log("editor fechado; abrindo")
            launch_editor()
            end = time.time() + 75
            while time.time() < end:
                time.sleep(0.6)
                i = self.alive()
                if i:
                    return i
        raise RuntimeError("Não consegui abrir o Lobo Video Editor. Abra o programa manualmente e tente de novo.")

    def _post(self, i: dict[str, Any], msg: dict[str, Any], rid: Any = None) -> dict[str, Any] | None:
        c = http.client.HTTPConnection("127.0.0.1", i["port"], timeout=600)
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "Authorization": f"Bearer {i.get('token', '')}", "X-Lobo-Bridge": "1"}
        if self.session:
            h["Mcp-Session-Id"] = self.session
            h["Mcp-Protocol-Version"] = self.protocol
        try:
            c.request("POST", "/mcp", json.dumps(msg, ensure_ascii=False).encode("utf-8"), h)
            r = c.getresponse()
            if r.status == 404 and self.session:
                raise ConnectionResetError("sessão expirada")
            if msg.get("method") == "initialize":
                self.session = r.headers.get("mcp-session-id") or ""
            if r.status == 202:
                r.read()
                return None
            if r.status >= 400:
                raise RuntimeError(f"O editor recusou a chamada (HTTP {r.status}): {r.read()[:300].decode('utf-8', 'replace')}")
            if "text/event-stream" in (r.headers.get("content-type") or ""):
                final = None
                data: list[bytes] = []
                for raw in r:
                    line = raw.rstrip(b"\r\n")
                    if line.startswith(b"data:"):
                        data.append(line[5:].strip())
                    elif not line and data:
                        body = b"\n".join(data)
                        data = []
                        if not body:
                            continue
                        m = json.loads(body)
                        if m.get("id") == msg.get("id") and ("result" in m or "error" in m):
                            final = m
                        elif "method" in m and "id" not in m:
                            self.send(m)                       # notificações (progresso)
                return final
            return json.loads(r.read())
        finally:
            c.close()

    def connect(self, i: dict[str, Any]) -> None:
        with self.lock:
            if self.session and self.port == i["port"]:
                return
            self.session, self.port = "", i["port"]
            r = self._post(i, {"jsonrpc": "2.0", "id": "lobo-init", "method": "initialize", "params": {
                "protocolVersion": self.protocol, "capabilities": {}, "clientInfo": self.client}})
            if not r or "result" not in r:
                raise RuntimeError(f"Falha ao conectar ao editor: {r}")
            self.protocol = r["result"].get("protocolVersion", self.protocol)
            self._post(i, {"jsonrpc": "2.0", "method": "notifications/initialized"})

    @staticmethod
    def known_tools() -> dict[str, Any]:
        """Lista com o editor fechado: a que veio com esta versão; a do cache pode ser de uma versão anterior."""
        for f in (paths.bundled_tools_file(), paths.tools_cache_file()):
            try:
                return json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
        return {"tools": []}

    def forward(self, msg: dict[str, Any], start_editor: bool) -> dict[str, Any] | None:
        for attempt in range(2):
            i = self.ensure() if start_editor else self.alive()
            if not i:
                return None
            sent = False
            try:
                self.connect(i)
                sent = True
                return self._post(i, msg)
            except ConnectionResetError as e:
                self.session = ""
                if attempt or (sent and "expirada" not in str(e) and msg.get("method") == "tools/call"):
                    raise RuntimeError("A conexão com o editor caiu durante a operação. Verifique o estado com "
                                       "get_editor_status antes de repetir.") from e
            except (ConnectionRefusedError, http.client.CannotSendRequest):
                self.session = ""
        return None

    # ------------------------------------------------------------ mensagens
    def handle(self, m: dict[str, Any]) -> None:
        method, rid = m.get("method"), m.get("id")
        try:
            if method == "initialize":
                p = m.get("params", {})
                ci = p.get("clientInfo") or {}
                nm = str(ci.get("name") or "Claude Desktop")
                self.client = {"name": {"claude-ai": "Claude Desktop"}.get(nm, nm), "version": str(ci.get("version") or "")}
                asked = p.get("protocolVersion") or self.protocol
                self.protocol = asked if asked in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25") else "2025-06-18"
                from .guide import INSTRUCTIONS
                self.reply(rid, {"protocolVersion": self.protocol, "capabilities": {"tools": {"listChanged": True}},
                                 "serverInfo": {"name": "lobo-video-editor", "title": "Lobo Video Editor",
                                                "version": __version__}, "instructions": INSTRUCTIONS})
            elif method == "ping":
                self.reply(rid, {})
            elif method == "tools/list":
                r = None
                try:
                    r = self.forward(m, start_editor=False)
                except Exception as e:
                    _log(f"tools/list: {e}")
                if r and "result" in r:
                    self.send(r)
                else:
                    self.reply(rid, self.known_tools())
            elif method == "tools/call":
                r = self.forward(m, start_editor=True)
                if r is None:
                    raise RuntimeError("O editor não respondeu. Verifique se o Lobo Video Editor está aberto.")
                self.send(r)
            elif method in ("resources/list", "prompts/list", "resources/templates/list"):
                self.reply(rid, {{"resources/list": "resources", "prompts/list": "prompts"}.get(method, "resourceTemplates"): []})
            elif rid is not None:
                self.fail(rid, -32601, f"Método não suportado: {method}")
        except Exception as e:
            _log(f"{method}: {type(e).__name__}: {e}")
            if rid is None:
                return
            if method == "tools/call":
                self.reply(rid, {"content": [{"type": "text", "text": str(e)}], "isError": True})
            else:
                self.fail(rid, -32603, str(e))

    def _watch(self) -> None:
        """Mantém a conexão visível no editor e reconecta quando ele é aberto depois do Claude."""
        last = 0.0
        while True:
            time.sleep(3)
            try:
                i = self.info()
                if not i:
                    self.session = ""
                    continue
                if self.session and self.port == i["port"] and time.time() - last < 30:
                    continue
                c = http.client.HTTPConnection("127.0.0.1", i["port"], timeout=3)
                c.request("GET", "/health", headers={"Mcp-Session-Id": self.session} if self.session else {})
                d = json.loads(c.getresponse().read())
                c.close()
                last = time.time()
                if d.get("app") != "lobo-video-editor":
                    continue
                if not self.session or self.port != i["port"] or not d.get("session"):
                    self.session = ""
                    self.connect(i)
                    self.send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
            except Exception:
                self.session = ""

    def close(self) -> None:
        i = self.info()
        if self.session and i:
            try:
                c = http.client.HTTPConnection("127.0.0.1", i["port"], timeout=2)
                c.request("DELETE", "/mcp", headers={"Mcp-Session-Id": self.session, "Authorization": f"Bearer {i.get('token', '')}"})
                c.getresponse().read()
            except (OSError, http.client.HTTPException):
                pass

    def run(self) -> int:
        for raw in sys.stdin.buffer:
            raw = raw.strip()
            if not raw:
                continue
            try:
                m = json.loads(raw)
            except ValueError:
                continue
            for one in (m if isinstance(m, list) else [m]):
                if one.get("method") == "initialize":
                    self.handle(one)
                    threading.Thread(target=self._watch, daemon=True).start()
                else:
                    threading.Thread(target=self.handle, args=(one,), daemon=True).start()
        time.sleep(0.2)
        self.close()
        return 0


def launch_editor() -> None:
    cmd = paths.gui_command()
    if sys.platform == "win32":
        # O Claude Desktop da loja roda "empacotado" e redireciona o AppData dos processos filhos.
        # Abrir pelo Explorer faz o editor nascer fora desse pacote, com o AppData verdadeiro.
        if len(cmd) == 1:
            subprocess.Popen(["explorer.exe", cmd[0]], close_fds=True)
        else:
            bat = paths.temp_dir() / "abrir-editor.vbs"
            q = " ".join(f'""{c}""' for c in cmd)
            bat.write_text(f'CreateObject("WScript.Shell").Run "{q}", 1, False\n', encoding="utf-16")
            subprocess.Popen(["explorer.exe", str(bat)], close_fds=True)
    else:
        subprocess.Popen(cmd, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         env=dict(os.environ))


def main() -> int:
    return Bridge().run()
