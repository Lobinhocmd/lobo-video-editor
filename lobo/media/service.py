"""Importação de mídia e geração de miniaturas / formas de onda em segundo plano."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from ..core.editor import Editor, EditorError
from ..core.events import Signal
from ..core.model import new_id
from ..core.projects import ProjectManager, resolve
from ..jobs import Job, JobManager
from .audio_store import AudioStore
from .decoder import VideoReader
from .probe import MEDIA_EXT, MediaError, probe, read_image

THUMB_H = 64
MAX_THUMBS = 240


class Filmstrip:
    """Tira de miniaturas igualmente espaçadas de uma mídia."""

    def __init__(self, img: np.ndarray, step: float, width: int) -> None:
        self.img, self.step, self.width = img, step, width

    @property
    def count(self) -> int:
        return self.img.shape[1] // self.width

    def index(self, t: float) -> int:
        return max(0, min(self.count - 1, int(t / self.step)))


class MediaService:
    def __init__(self, editor: Editor, projects: ProjectManager, jobs: JobManager) -> None:
        self.editor, self.projects, self.jobs = editor, projects, jobs
        self.ready = Signal()                       # (asset_id, "thumbs" | "audio" | "clip_audio")
        self.store: AudioStore | None = None
        self.strips: dict[str, Filmstrip] = {}
        self.peaks: dict[str, np.ndarray] = {}
        self._pending: set[str] = set()
        self._lock = threading.Lock()
        projects.opened.connect(self._on_open)
        editor.changed.connect(lambda _k: self.sync_clip_audio())

    def _on_open(self, folder: Path | None) -> None:
        self.strips, self.peaks, self._pending = {}, {}, set()
        self.store = AudioStore(folder) if folder else None
        if folder and self.editor.doc:
            for a in list(self.editor.doc["assets"].values()):
                if not a.get("missing"):
                    self.analyze(a)

    def path(self, asset: dict[str, Any]) -> str:
        assert self.projects.folder is not None
        return str(resolve(self.projects.folder, asset["path"]))

    # ------------------------------------------------------------ importar
    def import_file(self, path: str, name: str = "", extra: dict[str, Any] | None = None, as_audio: bool = False) -> dict[str, Any]:
        self.editor.require()
        p = Path(str(path).strip().strip('"')).expanduser()
        if not p.is_absolute():
            raise EditorError(f"Informe o caminho completo do arquivo (recebido '{path}').")
        if p.is_dir():
            files = sorted(f.name for f in p.iterdir() if f.suffix.lower() in MEDIA_EXT)[:20]
            raise EditorError(f"'{p}' é uma pasta. Arquivos de mídia nela: {', '.join(files) or 'nenhum'}.")
        try:
            info = probe(p)
        except MediaError as e:
            raise EditorError(str(e)) from e
        if as_audio and info["kind"] == "video" and info["has_audio"]:
            info = {**info, "kind": "audio", "has_video": False}
        doc = self.editor.require()
        for a in doc["assets"].values():
            if a.get("original_path") == str(p) and a.get("size_bytes") == info["size_bytes"]:
                return {**a, "already_imported": True}
        rel, mode = self.projects.store_file(p, info["kind"])
        asset = {"id": new_id("asset"), "name": name or p.name, "path": rel, "original_path": str(p), "storage": mode, **info, **(extra or {})}
        self.editor.add_asset(asset)
        self.analyze(asset)
        return asset

    def detect_beats(self, asset_id: str, sensitivity: float = 0.5, *, client: str = "Editor", source: str = "sistema") -> Any:
        """Acha as batidas em segundo plano e guarda na mídia."""
        a = self.editor.asset(asset_id)
        if not a.get("has_audio"):
            raise EditorError(f"'{a['name']}' não tem som.")
        folder = self.projects.folder

        def run(job: Any) -> dict[str, Any]:
            from .beats import detect
            store = self.store
            pcm = store.ensure_raw(a["id"], self.path(a), lambda p: self.jobs.progress(job, p * 0.4, "Lendo o som"), lambda: job.cancelled)
            r = detect(pcm, sensitivity, lambda p: self.jobs.progress(job, 0.4 + p * 0.6, "Procurando as batidas"), lambda: job.cancelled)
            if self.projects.folder != folder:
                raise InterruptedError("O projeto foi trocado.")
            if not r["hits"]:
                raise RuntimeError("Não encontrei batidas neste som.")
            self.editor.set_beats(a["id"], r)
            return {"asset_id": a["id"], "bpm": r["bpm"], "hits": len(r["hits"]), "main": sum(h[3] for h in r["hits"])}
        return self.jobs.submit("detect_beats", f"Procurando as batidas de \"{a['name']}\"", run, category="audio", client=client, source=source,
                                target=a["name"])

    def register_generated(self, p: Path, name: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        info = probe(p)
        rel, _ = self.projects.store_file(p, "generated")
        asset = {"id": new_id("asset"), "name": name, "path": rel, "original_path": str(p), "storage": "projeto", **info, **(extra or {})}
        self.editor.add_asset(asset)
        self.analyze(asset)
        return asset

    # ------------------------------------------------------------ análise
    def analyze(self, asset: dict[str, Any]) -> None:
        aid = asset["id"]
        with self._lock:
            if aid in self._pending:
                return
            self._pending.add(aid)
        folder, store = self.projects.folder, self.store
        assert folder is not None and store is not None
        if self._load_cached(asset, folder, store):
            return
        cat = "audio" if asset["kind"] == "audio" else "sistema"
        self.jobs.submit("analisar_midia", f"Preparando miniaturas e som de \"{asset['name']}\"",
                         lambda job: self._analyze(job, asset, folder, store), category=cat, target=asset["name"])

    def _load_cached(self, a: dict[str, Any], folder: Path, store: AudioStore) -> bool:
        ok = True
        if a["kind"] in ("video", "image"):
            ok = self._load_strip(a["id"], folder)
        if a.get("has_audio"):
            if store.raw(a["id"]) is None or not (store.dir / f"peaks_{a['id']}.npy").exists():
                return False
            self.peaks[a["id"]] = store.ensure_peaks(a["id"])
        if ok:
            self.ready.emit(a["id"], "thumbs")
        return ok

    def _load_strip(self, aid: str, folder: Path) -> bool:
        f, m = folder / "thumbnails" / f"{aid}.jpg", folder / "thumbnails" / f"{aid}.json"
        try:
            meta = json.loads(m.read_text(encoding="utf-8"))
            img = cv2.imdecode(np.fromfile(str(f), np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                return False
            self.strips[aid] = Filmstrip(img, meta["step"], meta["width"])
            return True
        except (OSError, ValueError, KeyError):
            return False

    def _analyze(self, job: Job, a: dict[str, Any], folder: Path, store: AudioStore) -> dict[str, Any]:
        aid, src = a["id"], str(resolve(folder, a["path"]))

        def current() -> bool:
            return self.projects.folder == folder
        res: dict[str, Any] = {}
        if a["kind"] == "image" and aid not in self.strips:
            img = read_image(src)
            if img is not None:
                bg = 255 - img[:, :, 3:4].astype(np.uint16)
                w = max(8, round(img.shape[1] * THUMB_H / img.shape[0]))
                sm = cv2.resize(np.clip(img[:, :, :3] + bg * 40 // 255, 0, 255).astype(np.uint8), (min(w, 400), THUMB_H),
                                interpolation=cv2.INTER_AREA)
                self._save_strip(aid, folder, sm, 1.0, sm.shape[1], current)
        elif a["kind"] == "video" and aid not in self.strips:
            tw = max(8, min(400, round(a["width"] * THUMB_H / a["height"])))
            n = max(1, min(MAX_THUMBS, int(np.ceil(a["duration"]))))
            step = a["duration"] / n
            r = VideoReader(src, 2)
            try:
                tiles = []
                for i in range(n):
                    if not current():
                        raise InterruptedError
                    im = r.get(min(a["duration"] - 0.05, (i + 0.3) * step), tw, THUMB_H)
                    tiles.append(im[:, :, :3].copy() if im is not None else np.zeros((THUMB_H, tw, 3), np.uint8))
                    if i % 8 == 0:
                        self.jobs.progress(job, 0.5 * i / n, "Gerando miniaturas")
                self._save_strip(aid, folder, np.hstack(tiles), step, tw, current)
                res["miniaturas"] = n
            finally:
                r.close()
        if a.get("has_audio"):
            half = 0.5 if a["kind"] == "video" else 0.0
            store.ensure_raw(aid, src, lambda p: self.jobs.progress(job, half + (1 - half) * p, "Lendo o áudio"),
                             lambda: job.cancelled or not current())
            pk = store.ensure_peaks(aid)
            if current():
                self.peaks[aid] = pk
                self.ready.emit(aid, "audio")
            res["audio_s"] = round(len(pk) / 100, 1)
        return res

    def _save_strip(self, aid: str, folder: Path, img: np.ndarray, step: float, width: int, current: Any) -> None:
        d = folder / "thumbnails"
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
        if ok:
            buf.tofile(str(d / f"{aid}.jpg"))
            (d / f"{aid}.json").write_text(json.dumps({"step": step, "width": width}), encoding="utf-8")
        if current():
            self.strips[aid] = Filmstrip(img, step, width)
            self.ready.emit(aid, "thumbs")

    def sync_clip_audio(self) -> None:
        """Prepara versões processadas (efeitos de áudio, velocidade sem mudar o tom) exigidas pela timeline."""
        doc, store, folder = self.editor.doc, self.store, self.projects.folder
        if not doc or not store or not folder:
            return
        for tr in doc["tracks"]:
            for c in tr["clips"]:
                if c["kind"] not in ("video", "audio"):
                    continue
                a = doc["assets"].get(c["asset_id"] or "")
                if not a or not a.get("has_audio") or a.get("missing"):
                    continue
                r = store.processed_path(c)
                if not r or r[0].exists():
                    continue
                k = r[0].name
                with self._lock:
                    if k in self._pending:
                        continue
                    self._pending.add(k)

                def run(job: Job, c: dict = c, a: dict = a, k: str = k) -> dict[str, Any]:
                    try:
                        self.jobs.progress(job, 0.1, "Processando som")
                        store.ensure_clip(c, str(resolve(folder, a["path"])))
                    finally:
                        with self._lock:
                            self._pending.discard(k)
                    self.ready.emit(a["id"], "clip_audio")
                    return {"clip_id": c["id"]}
                self.jobs.submit("processar_audio", f"Aplicando efeitos/velocidade no som de \"{c['name']}\"", run,
                                 category="audio", target=c["name"])

    def wait_ready(self, timeout: float = 120) -> bool:
        """Espera as análises em andamento (usado em testes)."""
        import time
        end = time.time() + timeout
        while time.time() < end:
            if not any(j.kind in ("analisar_midia", "processar_audio") for j in self.jobs.active()):
                return True
            time.sleep(0.05)
        return False
