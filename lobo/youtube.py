"""Busca e download do YouTube para dentro do projeto, respeitando a regra de direitos autorais escolhida pelo usuário."""
from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any

from . import paths
from .core.editor import EditorError
from .core.model import iter_clips, now_iso, slug
from .youtube_rules import COOLDOWN, LABELS, LIMITED, POLICIES, allowed, credit, video_url

KINDS = ("music", "sfx", "video")


class YouTubeService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self._limited_until = 0.0
        self._heard: dict[str, tuple[Path, dict[str, Any]]] = {}      # sons já ouvidos: o download reaproveita
        shutil.rmtree(self._ears(), ignore_errors=True)

    @staticmethod
    def _ears() -> Path:
        return paths.cache_dir() / "previas"

    def close(self) -> None:
        self._heard.clear()
        shutil.rmtree(self._ears(), ignore_errors=True)

    @property
    def policy(self) -> str:
        p = self.ctx.settings.get("youtube_policy", "perguntar")
        return p if p in POLICIES else "perguntar"

    def _worker(self, job: Any, payload: dict[str, Any]) -> dict[str, Any]:
        payload["tools_dir"] = str(paths.sub("tools"))
        for _ in range(2):
            again = []

            def ev(e: dict[str, Any]) -> None:
                if e["event"] == "restart":
                    again.append(e["version"])
                    self.ctx.hub.log("sistema", "yt-dlp", f"O yt-dlp foi atualizado para a versão {e['version']}.")
                elif e["event"] == "info":
                    job.partial = e["meta"]
                elif e["event"] == "progress":
                    job.eta = e.get("eta")
                    self.ctx.jobs.progress(job, e.get("p"), e.get("stage"))
            try:
                return self.ctx.jobs.run_worker(job, "youtube", dict(payload), ev)
            except RuntimeError as e:
                if str(e) == LIMITED:
                    self._limited_until = time.time() + COOLDOWN
                    raise RuntimeError(self._limit_text()) from e
                if not again:
                    raise
        raise RuntimeError("O YouTube recusou o pedido mesmo com o yt-dlp atualizado. Tente mais tarde.")

    def _limit_text(self) -> str:
        m = max(1, round((self._limited_until - time.time()) / 60))
        return (f"{LIMITED} Nada foi baixado. Não insista agora: o editor libera uma nova tentativa em {m} min. "
                "Enquanto isso, dá para importar um arquivo do computador (import_media).")

    def search(self, query: str, kind: str = "music", limit: int = 8, include_protected: bool = False, max_duration: float | None = None,
               *, client: str = "Editor", source: str = "sistema") -> Any:
        if not query.strip():
            raise EditorError("Diga o que procurar.")
        if kind not in KINDS:
            raise EditorError(f"kind deve ser um de: {', '.join(KINDS)}.")
        inc = include_protected and self.policy != "livre"
        return self.ctx.jobs.submit("search_youtube", f"Procurando \"{query}\" no YouTube", lambda job: self._worker(job, {
            "action": "search", "query": query.strip()[:200], "kind": kind, "limit": max(1, min(20, limit)), "include_protected": inc,
            "max_duration": max_duration}), category="sistema", client=client, source=source, target=query)

    def heard(self, url: str) -> tuple[Path, dict[str, Any]] | None:
        h = self._heard.get(url)
        return h if h and h[0].exists() else None

    def preview(self, url: str, *, client: str = "Editor", source: str = "usuario") -> Any:
        """Busca só o som para o usuário ouvir antes de decidir. Fica fora do projeto e é apagado ao fechar o editor."""
        url = video_url(url)
        if time.time() < self._limited_until:
            raise EditorError(self._limit_text())

        def run(job: Any) -> dict[str, Any]:
            h = self.heard(url)
            if not h:
                tmp = self._ears() / job.id
                try:
                    r = self._worker(job, {"action": "download", "url": url, "type": "audio", "temp_dir": str(tmp), "allow_protected": True,
                                           "max_seconds": 1800})
                    f = Path(r["file"])
                    dest = self._ears() / f"{job.id}{f.suffix}"
                    shutil.move(str(f), dest)
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
                h = self._heard[url] = (dest, r["source"])
                for old in list(self._heard)[:-15]:                  # guarda só os últimos
                    try:
                        self._heard.pop(old)[0].unlink(missing_ok=True)
                    except OSError:
                        pass
            return {"file": str(h[0]), "source": h[1], "url": url}
        return self.ctx.jobs.submit("preview_youtube", "Preparando o som para ouvir", run, category="audio", client=client, source=source, target=url)

    def download(self, url: str, type_: str = "audio", authorized: bool = False, max_height: int = 1080, name: str = "",
                 *, client: str = "Editor", source: str = "sistema") -> Any:
        self.ctx.editor.require()
        url = video_url(url)
        if type_ not in ("audio", "video"):
            raise EditorError("type deve ser 'audio' ou 'video'.")
        for a in self.ctx.editor.require()["assets"].values():
            s = a.get("source") or {}
            if s.get("url") == url and a["kind"] == type_ and not a.get("missing"):
                raise EditorError(f"Isso já está na biblioteca: {a['name']} (asset_id {a['id']}).")
        ready = self.heard(url) if type_ == "audio" else None
        if time.time() < self._limited_until and not ready:
            raise EditorError(self._limit_text())
        folder, policy = self.ctx.projects.folder, self.policy

        def run(job: Any) -> dict[str, Any]:
            tmp = folder / "cache" / f"yt_{job.id}"
            try:
                if ready:                                    # já foi ouvido: usa o mesmo arquivo, com a mesma regra de licença
                    ok = allowed(ready[1]["license"], policy, authorized)
                    r = {"source": ready[1], "blocked": not ok}
                    if ok:
                        tmp.mkdir(parents=True, exist_ok=True)
                        r["file"] = shutil.copy2(ready[0], tmp / ready[0].name)
                else:
                    r = self._worker(job, {"action": "download", "url": url, "type": type_, "max_height": max_height, "temp_dir": str(tmp),
                                           "allow_protected": allowed("protegido", policy, authorized)})
                src = r["source"]
                if r.get("blocked"):
                    why = "Nas configurações do editor, o usuário só permite conteúdo livre." if policy == "livre" else \
                        "Só é baixado com a autorização do usuário: pergunte a ele e, se ele deixar, chame de novo com user_allowed_copyright=true."
                    job.partial = {**src, "blocked": True}
                    raise RuntimeError(f"\"{src['title']}\" ({src['channel']}) tem direitos autorais ({src['license_text']}). {why} "
                                       "Ou procure uma opção livre com search_youtube.")
                f = Path(r["file"])
                dest_dir = folder / "assets" / ("audio" if type_ == "audio" else "videos")
                base = slug(name or src["title"])[:70]
                dest, n = dest_dir / f"{base}{f.suffix}", 2
                while dest.exists():
                    dest, n = dest_dir / f"{base} ({n}){f.suffix}", n + 1
                shutil.move(str(f), dest)
                if self.ctx.projects.folder != folder:
                    raise RuntimeError(f"O projeto foi trocado durante o download. O arquivo ficou em {dest}.")
                a = self.ctx.media.import_file(str(dest), name or src["title"], extra={
                    "source": {**src, "downloaded": now_iso(), "authorized_by_user": bool(authorized and src["license"] == "protegido")}},
                    as_audio=type_ == "audio")
                out = {"asset_id": a["id"], "name": a["name"], "kind": a["kind"], "duration": a["duration"], "license": src["license"],
                       "license_label": LABELS[src["license"]], "channel": src["channel"], "url": url, "credit": credit(src)}
                if r.get("captions") and a.get("has_audio"):
                    c = r["captions"]
                    self.ctx.transcripts.store_captions(a, c["segments"], c["language"], c["automatic"])
                    out["speech"] = (f"Falas prontas ({len(c['segments'])} trechos, {'automáticas do YouTube' if c['automatic'] else 'escritas pelo autor'}, "
                                     f"idioma {c['language']}). Leia com watch_media.")
                return out
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        return self.ctx.jobs.submit("download_youtube", f"Baixando {'o som' if type_ == 'audio' else 'o vídeo'} do YouTube", run, category="audio" if type_ == "audio" else "sistema",
                                    client=client, source=source, target=url, params={"url": url, "type": type_, "autorizado": authorized})

    def credits(self, only_used: bool = True) -> list[dict[str, Any]]:
        d = self.ctx.editor.require()
        used = {c.get("asset_id") for _, c in iter_clips(d)}
        return [{"name": a["name"], "license": a["source"]["license"], "license_label": LABELS[a["source"]["license"]], "url": a["source"]["url"],
                 "credit": credit(a["source"])} for a in d["assets"].values() if a.get("source") and (a["id"] in used or not only_used)]
