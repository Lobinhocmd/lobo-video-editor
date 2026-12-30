"""Tirar o fundo de imagens da biblioteca ou de um quadro de vídeo."""
from __future__ import annotations

from typing import Any

import psutil

from . import paths
from .core.editor import EditorError
from .core.model import fmt_time
from .workers.cutout import RAM_MB, model_ready


class CutoutService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    def pick(self, quality: str) -> str:
        if quality in ("melhor", "leve"):
            return quality
        return "melhor" if psutil.virtual_memory().available / 1048576 > RAM_MB["melhor"] * 0.6 else "leve"

    def _grab(self, a: dict[str, Any], t: float, dest: Any) -> None:
        """Grava a imagem original (ou o quadro do vídeo) em tamanho cheio, com a transparência que já tiver."""
        import cv2

        from .render import effects

        def get(c: Any) -> Any:
            path = self.ctx.media.path(a)
            if a["kind"] == "image":
                return c._image(path, a["width"], a["height"])
            return c.pool.get("captura", path).get(min(t, a["duration"] - 0.02), a["width"], a["height"])
        img = self.ctx.capture(lambda c: None if (x := get(c)) is None else x.copy())
        if img is None:
            raise RuntimeError("Não consegui ler essa imagem.")
        ok, buf = cv2.imencode(".png", effects._unpremul(img), [cv2.IMWRITE_PNG_COMPRESSION, 1])
        if not ok:
            raise RuntimeError("Falha ao preparar a imagem.")
        buf.tofile(str(dest))

    def start(self, asset_id: str | None = None, clip_id: str | None = None, time: float | None = None, crop: bool = False,
              quality: str = "auto", *, client: str = "Editor", source: str = "sistema") -> Any:
        ed = self.ctx.editor
        clip = ed.clip(clip_id)[1] if clip_id else None
        if clip:
            if clip["kind"] != "image":
                raise EditorError("Só dá para tirar o fundo de imagens. De um vídeo, informe asset_id e time para recortar um quadro.")
            asset_id, crop = clip["asset_id"], False           # mesmo tamanho: a imagem troca sem sair do lugar
        if not asset_id:
            raise EditorError("Informe a imagem (asset_id ou clip_id).")
        a = ed.asset(asset_id)
        if a["kind"] == "audio":
            raise EditorError("Áudio não tem imagem.")
        if a["kind"] == "video" and time is None:
            raise EditorError("Para um vídeo, informe time: o fundo é tirado daquele quadro, que vira uma imagem.")
        model, folder = self.pick(quality), self.ctx.projects.folder
        t = float(time or 0) if a["kind"] == "video" else 0.0

        def run(job: Any) -> dict[str, Any]:
            src = folder / "cache" / f"recorte_{job.id}.png"
            name = a["name"].rsplit(".", 1)[0] + (f" {fmt_time(t)[3:-4]}" if a["kind"] == "video" else "") + " (sem fundo)"
            dest = self.ctx.projects.new_generated_path(name, ".png")
            try:
                self._grab(a, t, src)
                r = self.ctx.jobs.run_worker(job, "cutout", {"input": str(src), "output": str(dest), "model": model, "crop": crop,
                                                             "models_dir": str(paths.models_dir())},
                                             lambda e: self.ctx.jobs.progress(job, e.get("p"), e.get("stage")) if e["event"] == "progress" else None)
            finally:
                src.unlink(missing_ok=True)
            if self.ctx.projects.folder != folder:
                raise RuntimeError(f"O projeto foi trocado durante o recorte. A imagem ficou em {dest}.")
            if not r["box"]:
                dest.unlink(missing_ok=True)
                raise RuntimeError("Não encontrei um assunto que se destaque do fundo nesta imagem.")
            with ed.transaction(f"Tirar o fundo de {a['name']}"):
                n = self.ctx.media.register_generated(dest, name, extra={"source": a["source"]} if a.get("source") else None)
                if clip:
                    ed.replace_media(clip["id"], n["id"])
            out = {"asset_id": n["id"], "name": name, "width": r["width"], "height": r["height"], "kept_percent": r["kept_percent"],
                   "quality": model}
            if clip:
                out["clip_id"] = clip["id"]
            if r["kept_percent"] > 92:
                out["warning"] = "Quase nada foi removido: talvez a imagem não tenha um fundo separado do assunto."
            return out
        return self.ctx.jobs.submit("remove_background", f"Tirando o fundo de \"{a['name']}\"", run, heavy=True, category="render",
                                    client=client, source=source, target=a["name"])

    def needs_download(self, quality: str = "auto") -> bool:
        return not model_ready(paths.models_dir(), self.pick(quality))
