"""Exportação em segundo plano, estimativa de tempo e detecção de codificadores."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import paths
from .core.editor import EditorError
from .core.model import doc_duration, now_iso, slug
from .render.encode import AUDIO_FORMATS, FORMATS, QUALITY

PRESETS = ("rapido", "equilibrado", "melhor")


class ExportService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self.encoders: dict[str, list[str]] | None = ctx.settings.get("encoders")
        self._det = threading.Lock()

    def detect(self, force: bool = False) -> dict[str, list[str]] | None:
        """Testa os codificadores em outro processo (um driver ruim não derruba o editor)."""
        with self._det:
            if self.encoders and not force:
                return self.encoders
            flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            try:
                r = subprocess.run([*paths.cli_command(), "encoders", "-"], capture_output=True, timeout=90,
                                   creationflags=flags, stdin=subprocess.DEVNULL)
                for ln in r.stdout.decode("utf-8", "replace").splitlines():
                    if ln.startswith("{"):
                        d = json.loads(ln)
                        if d.get("event") == "result":
                            self.encoders = d["data"]
                            self.ctx.settings.set("encoders", self.encoders)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
            return self.encoders

    def settings(self, **kw: Any) -> dict[str, Any]:
        doc = self.ctx.editor.require()
        s = doc["settings"]
        st = {"format": "mp4", "codec": "h264", "hardware": "auto", "quality": "alta", "preset": "equilibrado",
              "width": s["width"], "height": s["height"], "fps": s["fps"], "audio": True, "audio_bitrate_kbps": 192,
              "video_bitrate_kbps": None, "crf": None, "start": None, "end": None}
        st.update({k: v for k, v in kw.items() if v is not None})

        def one(k: str, opts: Any) -> None:
            if st[k] not in opts:
                raise EditorError(f"'{k}' deve ser um de: {', '.join(map(str, opts))} (recebido {st[k]!r}).")
        one("format", (*FORMATS, *AUDIO_FORMATS))
        one("codec", ("h264", "h265"))
        one("hardware", ("auto", "on", "off"))
        one("quality", tuple(QUALITY))
        one("preset", PRESETS)
        if kw.get("width") and not kw.get("height"):
            st["height"] = round(s["height"] * st["width"] / s["width"])
        elif kw.get("height") and not kw.get("width"):
            st["width"] = round(s["width"] * st["height"] / s["height"])
        for k in ("width", "height"):
            st[k] = int(st[k]) // 2 * 2
            if not 64 <= st[k] <= 7680:
                raise EditorError(f"{k} deve ficar entre 64 e 7680.")
        if not 1 <= float(st["fps"]) <= 120:
            raise EditorError("fps deve ficar entre 1 e 120.")
        if st["crf"] is not None and not 0 <= int(st["crf"]) <= 51:
            raise EditorError("crf deve ficar entre 0 (sem perdas) e 51 (pior).")
        if st["video_bitrate_kbps"] is not None and not 100 <= float(st["video_bitrate_kbps"]) <= 200000:
            raise EditorError("video_bitrate_kbps deve ficar entre 100 e 200000.")
        if not 32 <= float(st["audio_bitrate_kbps"]) <= 512:
            raise EditorError("audio_bitrate_kbps deve ficar entre 32 e 512.")
        end = doc_duration(doc)
        if end <= 0:
            raise EditorError("A timeline está vazia: adicione algo antes de exportar.")
        a, b = float(st["start"] or 0), float(st["end"] or end)
        if a >= min(b, end):
            raise EditorError(f"Intervalo inválido: a timeline vai de 0 a {end:.3f}s.")
        return st

    def output_path(self, output: str | None, fmt: str, overwrite: bool) -> Path:
        name = slug(self.ctx.editor.require()["name"])
        if output:
            p = Path(str(output).strip('" ')).expanduser()
            if not p.is_absolute():
                p = self.ctx.settings.export_dir / p
            if p.is_dir():
                p = p / name
            if p.suffix.lower() != "." + fmt:
                p = p.with_name(p.name + "." + fmt) if p.suffix.lower().lstrip(".") not in (*FORMATS, *AUDIO_FORMATS) \
                    else p.with_suffix("." + fmt)
        else:
            p = self.ctx.settings.export_dir / f"{name}.{fmt}"
        for a in self.ctx.editor.require()["assets"].values():
            if Path(a.get("original_path", "")) == p:
                raise EditorError("O destino é um dos arquivos originais do projeto. Escolha outro nome.")
        if not overwrite:
            base, n = p, 2
            while p.exists():
                p, n = base.with_name(f"{base.stem} ({n}){base.suffix}"), n + 1
        return p

    def _check(self, doc: dict[str, Any]) -> None:
        miss = {doc["assets"][c["asset_id"]]["name"] for t in doc["tracks"] for c in t["clips"]
                if c.get("asset_id") and doc["assets"].get(c["asset_id"])
                and not Path(self.ctx.media.path(doc["assets"][c["asset_id"]])).exists()}
        if miss:
            raise EditorError(f"Não encontrei estes arquivos usados na timeline: {', '.join(sorted(miss))}.")

    def _run(self, job: Any, payload: dict[str, Any]) -> dict[str, Any]:
        payload["settings"]["encoders"] = self.detect()

        def ev(e: dict[str, Any]) -> None:
            job.eta = e.get("eta", job.eta)
            msg = e.get("stage", "")
            if e.get("frame"):
                msg = f"{msg} — quadro {e['frame']} de {e['total']} ({e['fps']} fps)"
            job.partial = e
            self.ctx.jobs.progress(job, max(job.progress, e.get("p") or 0), msg)
        return self.ctx.jobs.run_worker(job, "export", payload, ev)

    def start(self, output: str | None = None, overwrite: bool = False, *, client: str = "Editor",
              source: str = "sistema", **kw: Any) -> tuple[Any, Path]:
        doc = self.ctx.editor.require()
        st = self.settings(**kw)
        self._check(doc)
        out = self.output_path(output, st["format"], overwrite)
        folder = str(self.ctx.projects.folder)

        def run(job: Any) -> dict[str, Any]:
            part = out.with_name(f".{out.stem}.parte{out.suffix}")
            try:
                r = self._run(job, {"doc": doc, "folder": folder, "settings": dict(st), "output": str(out)})
            finally:
                for _ in range(20):             # cancelar encerra o processo à força: o parcial fica para apagar aqui
                    try:
                        part.unlink(missing_ok=True)
                        break
                    except OSError:
                        time.sleep(0.1)
            entry = {"file": str(out), "time": now_iso(), "size_mb": r["size_mb"], "elapsed_s": r["elapsed_s"],
                     "format": st["format"], "resolution": f"{st['width']}x{st['height']}"}
            if str(self.ctx.projects.folder) == folder:
                self.ctx.projects.set_meta_saved(lambda d: (d["exports"].append(dict(entry)),
                                                             d.__setitem__("export", {k: v for k, v in st.items() if v is not None})))
            return {k: v for k, v in r.items() if k not in ("compose_s", "encode_s", "video_bytes", "steady_fps")}
        job = self.ctx.jobs.submit("export_video", f"Exportando para {out.name}", run, heavy=True, category="render",
                                   client=client, source=source, target=str(out),
                                   params={k: v for k, v in st.items() if v is not None})
        return job, out

    def estimate(self, *, client: str = "Editor", source: str = "sistema", **kw: Any) -> Any:
        doc = self.ctx.editor.require()
        st = self.settings(**kw)
        self._check(doc)
        folder = str(self.ctx.projects.folder)
        if st["format"] in AUDIO_FORMATS:
            raise EditorError("Exportar só áudio leva poucos segundos; não é preciso estimar.")
        return self.ctx.jobs.submit(
            "estimate_export", "Medindo quanto tempo a exportação vai levar",
            lambda job: self._run(job, {"doc": doc, "folder": folder, "settings": dict(st), "mode": "estimate"}),
            heavy=True, category="render", client=client, source=source)
