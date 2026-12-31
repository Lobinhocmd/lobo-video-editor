"""Configurações do aplicativo em JSON legível."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from . import paths

DEFAULTS: dict[str, Any] = {
    "projects_dir": "",            # vazio = %APPDATA%/Lobo/VideoEditor/Projects
    "export_dir": "",              # vazio = pasta Downloads do usuário
    "autosave_seconds": 20,
    "copy_media_up_to_mb": 300,    # acima disso o arquivo é apenas referenciado
    "preview_quality": "auto",     # auto | full | half | quarter
    "mcp_require_token": True,
    "mcp_preferred_port": 0,       # 0 = porta livre escolhida pelo sistema
    "whisper_model": "base",
    "youtube_policy": "perguntar", # perguntar | livre | liberado (ver youtube_rules.POLICIES)
    "ai_ffmpeg": False,            # a IA pode usar comandos do FFmpeg (só o usuário liga, nas Configurações)
    "recent_projects": [],
    "window": {},
    "first_run_done": False,
}


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp{os.getpid()}_{threading.get_ident()}")
    tmp.write_text(text, encoding="utf-8")
    last: Exception | None = None
    for _ in range(20):           # antivírus/indexador do Windows podem segurar o arquivo por instantes
        try:
            os.replace(tmp, path)
            return
        except PermissionError as e:
            last = e
            threading.Event().wait(0.05)
    tmp.unlink(missing_ok=True)
    raise last  # type: ignore[misc]


class Settings:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.path = paths.config_dir() / "settings.json"
        self.data = json.loads(json.dumps(DEFAULTS))
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self.data.update(loaded)
        except (OSError, ValueError):
            pass

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self.data[key] = value
            atomic_write(self.path, json.dumps(self.data, ensure_ascii=False, indent=2))

    @property
    def projects_dir(self) -> Path:
        p = Path(self.data.get("projects_dir") or paths.default_projects_dir())
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def export_dir(self) -> Path:
        p = Path(self.data.get("export_dir") or paths.downloads_dir())
        p.mkdir(parents=True, exist_ok=True)
        return p

    def add_recent(self, folder: str) -> None:
        r = [x for x in self.data.get("recent_projects", []) if x != folder]
        self.set("recent_projects", [folder, *r][:12])
