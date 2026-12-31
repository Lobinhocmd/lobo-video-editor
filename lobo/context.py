"""Junta todos os serviços do editor. A interface e o servidor MCP usam a mesma instância."""
from __future__ import annotations

import shutil
import threading
from typing import Any

from . import paths
from .config import Settings
from .core.editor import Editor
from .core.events import ActivityHub, Signal
from .core.projects import ProjectManager
from .exporting import ExportService
from .jobs import JobManager
from .media.service import MediaService
from .player import Player
from .render.compositor import Compositor
from .system.resources import ResourceMonitor
from .transcription import TranscriptionService
from .cutout import CutoutService
from .ffmpeg_cli import FfmpegService
from .youtube import YouTubeService


class AppContext:
    def __init__(self) -> None:
        self.settings = Settings()
        self.hub = ActivityHub()
        self.editor = Editor()
        self.jobs = JobManager(self.hub)
        self.projects = ProjectManager(self.settings, self.editor, self.hub)
        self.media = MediaService(self.editor, self.projects, self.jobs)
        self.player = Player(self)
        self.exports = ExportService(self)
        self.transcripts = TranscriptionService(self)
        self.youtube = YouTubeService(self)
        self.cutout = CutoutService(self)
        self.ffmpeg = FfmpegService(self)
        self.resources = ResourceMonitor()
        self.selection: list[str] = []
        self.selection_changed = Signal()       # (lista de ids)
        self.server: Any = None
        self._cap: Compositor | None = None
        self._cap_folder: Any = None
        self._cap_lock = threading.Lock()
        self.editor.changed.connect(self._prune_selection)
        self.editor.performed.connect(self._log_edit)
        shutil.rmtree(paths.cache_dir() / "temp", ignore_errors=True)
        paths.temp_dir()

    def _log_edit(self, label: str, source: str, merged: bool) -> None:
        """Edições feitas à mão também aparecem no painel (as da IA já geram o registro da ferramenta)."""
        if source == "usuario" and not merged:
            self.hub.log("edicao", "edicao_manual", label, status="done", source="usuario", client="Você")

    def select(self, ids: list[str]) -> None:
        if ids != self.selection:
            self.selection = list(ids)
            self.selection_changed.emit(self.selection)

    def _prune_selection(self, _kind: str) -> None:
        if not self.selection:
            return
        have = {c["id"] for t in (self.editor.doc or {"tracks": []})["tracks"] for c in t["clips"]}
        keep = [i for i in self.selection if i in have]
        if keep != self.selection:
            self.select(keep)

    def capture(self, fn: Any) -> Any:
        """Executa fn(compositor) com um compositor separado do visualizador."""
        with self._cap_lock:
            if self._cap is None or self._cap_folder != self.projects.folder:
                if self._cap:
                    self._cap.close()
                self._cap, self._cap_folder = Compositor(self.projects.folder, readers=2, threads=4), self.projects.folder
            self._cap.store = self.media.store
            try:
                return fn(self._cap)
            finally:
                self._cap.pool.close()              # capturas são esporádicas: devolve a memória

    def shutdown(self) -> None:
        self.player.shutdown()
        if self.server:
            self.server.stop()
        self.jobs.shutdown()
        self.youtube.close()
        self.projects.shutdown()
        self.hub.close()
