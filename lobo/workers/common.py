"""Protocolo dos processos auxiliares: uma linha JSON por evento na saída padrão."""
from __future__ import annotations

import json
import sys
import threading
from typing import Any

_lock = threading.Lock()


def emit(event: str, **data: Any) -> None:
    with _lock:
        sys.stdout.write(json.dumps({"event": event, **data}, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def qt_app() -> Any:
    """O desenho de textos precisa de uma QGuiApplication, mesmo sem janela."""
    from PySide6.QtGui import QGuiApplication
    return QGuiApplication.instance() or QGuiApplication(["lobo-worker"])
