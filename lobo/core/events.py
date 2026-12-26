"""Barramento de eventos e registro de atividades (o que alimenta o painel de logs)."""
from __future__ import annotations

import datetime as dt
import itertools
import json
import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

from .. import paths


class Signal:
    """Sinal simples, seguro para emissão a partir de qualquer thread."""

    def __init__(self) -> None:
        self._subs: list[Callable[..., None]] = []
        self._lock = threading.Lock()

    def connect(self, fn: Callable[..., None]) -> Callable[[], None]:
        with self._lock:
            self._subs.append(fn)
        return lambda: self.disconnect(fn)

    def disconnect(self, fn: Callable[..., None]) -> None:
        with self._lock:
            if fn in self._subs:
                self._subs.remove(fn)

    def emit(self, *args: Any) -> None:
        for fn in list(self._subs):
            try:
                fn(*args)
            except Exception:
                traceback.print_exc()


CATEGORIES = ("mcp", "edicao", "render", "audio", "transcricao", "sistema")


@dataclass
class Activity:
    id: int
    category: str
    source: str                 # "ia", "usuario" ou "sistema"
    client: str                 # nome do cliente MCP, "Você" ou "Editor"
    tool: str
    title: str
    params: dict[str, Any] = field(default_factory=dict)
    target: str = ""
    status: str = "running"     # running | done | error | warning | info
    progress: float | None = None
    message: str = ""
    result: Any = None
    error: str = ""
    started: float = field(default_factory=time.time)
    ended: float | None = None

    @property
    def elapsed(self) -> float:
        return (self.ended or time.time()) - self.started

    def to_dict(self, full: bool = True) -> dict[str, Any]:
        d = {
            "id": self.id, "category": self.category, "source": self.source, "client": self.client,
            "tool": self.tool, "description": self.title, "target": self.target, "status": self.status,
            "started": dt.datetime.fromtimestamp(self.started).isoformat(timespec="milliseconds"),
            "ended": dt.datetime.fromtimestamp(self.ended).isoformat(timespec="milliseconds") if self.ended else None,
            "elapsed_s": round(self.elapsed, 3), "progress": self.progress, "message": self.message,
            "error": self.error,
        }
        if full:
            d["params"] = self.params
            d["result"] = self.result
        return d

    def to_text(self, details: bool = True) -> str:
        t = dt.datetime.fromtimestamp(self.started).strftime("%H:%M:%S")
        state = {"running": "em andamento", "done": "concluído", "error": "FALHOU",
                 "warning": "aviso", "info": "info"}.get(self.status, self.status)
        head = f"[{t}] {self.client} — {self.tool} ({state}"
        if self.ended and self.status in ("done", "error"):
            head += f", {self.elapsed:.2f}s"
        if self.progress is not None and self.status == "running":
            head += f", {self.progress * 100:.0f}%"
        lines = [head + ")", f"    {self.title}"]
        if self.message:
            lines.append(f"    {self.message}")
        if self.error:
            lines.append(f"    Erro: {self.error}")
        if details and self.params:
            lines.append("    Parâmetros: " + _short(self.params, 2000))
        if details and self.result is not None:
            lines.append("    Resultado: " + _short(self.result, 2000))
        return "\n".join(lines)


def _short(obj: Any, limit: int) -> str:
    try:
        s = json.dumps(obj, ensure_ascii=False, default=str)
    except Exception:
        s = str(obj)
    return s if len(s) <= limit else s[:limit] + f"… (+{len(s) - limit} caracteres)"


class ActivityHub:
    """Recebe eventos do servidor MCP e do motor e os distribui (painel, arquivo e ferramenta get_logs)."""

    def __init__(self, limit: int = 4000, write_file: bool = True) -> None:
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self.items: deque[Activity] = deque(maxlen=limit)
        self.changed = Signal()     # (Activity, "add" | "update")
        self._file = None
        if write_file:
            try:
                f = paths.logs_dir() / f"atividade-{dt.date.today().isoformat()}.log"
                self._file = open(f, "a", encoding="utf-8")
            except OSError:
                self._file = None

    def start(self, category: str, tool: str, title: str, *, source: str = "sistema", client: str = "Editor",
              params: dict[str, Any] | None = None, target: str = "") -> Activity:
        a = Activity(next(self._ids), category, source, client, tool, title, params or {}, target)
        with self._lock:
            self.items.append(a)
        self.changed.emit(a, "add")
        return a

    def update(self, a: Activity, progress: float | None = None, message: str | None = None,
               title: str | None = None, target: str | None = None) -> None:
        if a.status != "running":
            return
        if progress is not None:
            a.progress = max(0.0, min(1.0, float(progress)))
        if message is not None:
            a.message = message
        if title is not None:
            a.title = title
        if target is not None:
            a.target = target
        self.changed.emit(a, "update")

    def finish(self, a: Activity, result: Any = None, message: str | None = None, status: str = "done") -> None:
        a.status, a.result, a.ended = status, result, time.time()
        if a.progress is not None and status == "done":
            a.progress = 1.0
        if message is not None:
            a.message = message
        self._write(a)
        self.changed.emit(a, "update")

    def fail(self, a: Activity, error: str) -> None:
        a.status, a.error, a.ended = "error", str(error), time.time()
        self._write(a)
        self.changed.emit(a, "update")

    def log(self, category: str, tool: str, title: str, *, status: str = "info", source: str = "sistema",
            client: str = "Editor", params: dict[str, Any] | None = None, target: str = "",
            result: Any = None) -> Activity:
        a = Activity(next(self._ids), category, source, client, tool, title, params or {}, target, status=status,
                     result=result)
        a.ended = a.started
        with self._lock:
            self.items.append(a)
        self._write(a)
        self.changed.emit(a, "add")
        return a

    def snapshot(self) -> list[Activity]:
        with self._lock:
            return list(self.items)

    def _write(self, a: Activity) -> None:
        if not self._file:
            return
        try:
            with self._lock:
                self._file.write(a.to_text() + "\n")
                self._file.flush()
        except (OSError, ValueError):
            pass

    def close(self) -> None:
        if self._file:
            self._file.close()
            self._file = None
