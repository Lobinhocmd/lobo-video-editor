"""Transcrição em segundo plano: inicia o processo, guarda o parcial e entrega trechos."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import numpy as np
import psutil

from . import paths, subtitles
from .config import atomic_write
from .core.anim import source_times
from .core.editor import EditorError
from .core.model import TEXT_PRESETS, fmt_time, iter_clips, new_id, now_iso, preset_style
from .workers.transcribe import MODEL_MB, MODEL_RAM_MB, model_ready

MODELS = tuple(MODEL_MB)


class TranscriptionService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self.live: dict[str, dict[str, Any]] = {}       # em andamento: id → dados parciais
        self.job_of: dict[str, str] = {}
        self._cache: dict[str, dict[str, Any]] = {}
        self._folder_of: dict[str, Path] = {}
        self._part_job: dict[tuple[str, str], Any] = {}  # (pasta, mídia) → transcrição de trecho em andamento
        self._lock = threading.Lock()
        ctx.projects.opened.connect(lambda _f: self._cache.clear())

    def models(self) -> list[dict[str, Any]]:
        root = paths.models_dir()
        return [{"name": m, "download_mb": MODEL_MB[m], "ram_mb": MODEL_RAM_MB[m], "installed": model_ready(root, m)}
                for m in MODELS]

    def start(self, asset_id: str | None = None, clip_id: str | None = None, model: str | None = None,
              language: str | None = None, start: float | None = None, end: float | None = None,
              translate_to_english: bool = False, word_timestamps: bool = True, vocabulary: str | None = None, *, client: str = "Editor",
              source: str = "sistema") -> dict[str, Any]:
        ed = self.ctx.editor
        doc = ed.require()
        model = model or self.ctx.settings.get("whisper_model", "base")
        if model not in MODELS:
            raise EditorError(f"Modelo desconhecido: '{model}'. Opções: {', '.join(MODELS)}.")
        asset = None
        if clip_id:
            _, c = ed.clip(clip_id)
            if c["kind"] not in ("video", "audio"):
                raise EditorError("Só vídeos e áudios podem ser transcritos.")
            asset = ed.asset(c["asset_id"])
            a, b = sorted(float(x) for x in source_times(c, np.array([0.0, c["duration"]])))
            start, end = (a if start is None else start), (b if end is None else end)
        elif asset_id:
            asset = ed.asset(asset_id)
        if asset and not asset.get("has_audio"):
            raise EditorError(f"'{asset['name']}' não tem áudio para transcrever.")
        if not asset and not any(c["kind"] in ("video", "audio") for _, c in iter_clips(doc)):
            raise EditorError("A timeline não tem áudio. Informe asset_id ou adicione um clipe.")
        free = psutil.virtual_memory().available / 1048576
        warn = ""
        if free < MODEL_RAM_MB[model]:
            warn = (f"RAM livre ({free:.0f} MB) menor que a recomendada para '{model}' (~{MODEL_RAM_MB[model]} MB). "
                    "Pode ficar muito lento ou falhar; feche programas ou use um modelo menor.")
        tid = new_id("transc")
        folder = self.ctx.projects.folder
        name = asset["name"] if asset else "timeline"
        data = {"id": tid, "name": name, "source": "asset" if asset else "timeline",
                "asset_id": asset["id"] if asset else None, "model": model, "language": language or "", "segments": [],
                "created": now_iso(), "status": "running"}
        if asset and (start or end) and (end or asset["duration"]) - (start or 0) < asset["duration"] - 1:
            data["ranges"] = [[float(start or 0), float(end or asset["duration"])]]
        self.live[tid], self._folder_of[tid] = data, folder
        payload = {"folder": str(folder), "source": data["source"], "asset_id": data["asset_id"],
                   "path": self.ctx.media.path(asset) if asset else None, "doc": doc if not asset else None,
                   "start": start or 0, "end": end, "model": model, "language": language,
                   "task": "translate" if translate_to_english else "transcribe", "words": word_timestamps, "vocabulary": (vocabulary or "").strip()[:600],
                   "models_dir": str(paths.models_dir())}

        def run(job: Any) -> dict[str, Any]:
            def ev(e: dict[str, Any]) -> None:
                if e["event"] == "segment":
                    data["segments"].append(e["segment"])
                    job.eta = e.get("eta")
                    self.ctx.jobs.progress(job, e["p"], f"Transcrevendo — {len(data['segments'])} trechos")
                elif e["event"] == "language":
                    data["language"] = e["language"]
                elif e["event"] == "progress":
                    self.ctx.jobs.progress(job, e.get("p"), e.get("stage"))
            try:
                r = self.ctx.jobs.run_worker(job, "transcribe", payload, ev)
            except BaseException as e:
                data["status"] = "cancelled" if job.cancelled else "error"
                data["error"] = str(e)
                raise
            data["status"], data["language"] = "done", r["language"]
            self._store(folder, data)
            return {"transcription_id": tid, **r}
        job = self.ctx.jobs.submit("start_transcription", f"Transcrevendo o áudio de \"{name}\" (modelo {model})", run,
                                   heavy=True, category="transcricao", client=client, source=source, target=name)
        self.job_of[tid] = job.id
        out = {"transcription_id": tid, "job_id": job.id, "source": name, "model": model, "status": job.status}
        if not model_ready(paths.models_dir(), model):
            out["note"] = f"O modelo '{model}' será baixado agora (~{MODEL_MB[model]} MB, só na primeira vez)."
        if warn:
            out["warning"] = warn
        return out

    def _store(self, folder: Path, data: dict[str, Any]) -> None:
        f = folder / "assets" / "subtitles" / f"{data['id']}.json"
        atomic_write(f, json.dumps(data, ensure_ascii=False, indent=1))
        if self.ctx.projects.folder == folder:
            entry = {k: data[k] for k in ("id", "name", "source", "asset_id", "model", "language", "created")}
            entry.update(file=f"assets/subtitles/{data['id']}.json", segments=len(data["segments"]))
            entry.update({k: data[k] for k in ("partial", "captions") if data.get(k)})

            def put(d: dict[str, Any]) -> None:
                d["transcriptions"][:] = [t for t in d["transcriptions"] if t["id"] != data["id"]] + [dict(entry)]
            self.ctx.projects.set_meta_saved(put)

    # ------------------------------------------------------------ falas de um trecho
    def store_captions(self, asset: dict[str, Any], segments: list[dict[str, Any]], language: str, automatic: bool) -> dict[str, Any]:
        data = {"id": new_id("transc"), "name": asset["name"], "source": "asset", "asset_id": asset["id"],
                "model": "legendas automáticas do YouTube" if automatic else "legendas do autor no YouTube", "language": language,
                "segments": segments, "created": now_iso(), "status": "done", "captions": True}
        self._store(self.ctx.projects.folder, data)
        self._cache[data["id"]] = data
        return data

    def of_asset(self, asset_id: str) -> list[dict[str, Any]]:
        """Transcrições prontas desta mídia: as feitas por inteiro antes, depois as por trecho e as legendas do YouTube."""
        out = []
        for t in reversed(self.ctx.editor.require()["transcriptions"]):
            if t.get("asset_id") == asset_id:
                try:
                    d = self.get(t["id"])
                except EditorError:
                    continue
                if d["status"] == "done":
                    out.append(d)
        return sorted(out, key=lambda d: (bool(d.get("captions")), bool(d.get("partial"))))

    @staticmethod
    def _missing(d: dict[str, Any], a: float, b: float) -> tuple[float, float] | None:
        """Parte de a–b que esta transcrição ainda não cobre."""
        if not d.get("ranges"):
            return None
        for x, y in sorted(d["ranges"]):
            if x <= a + 0.05 < y:
                a = y
            if x < b - 0.05 <= y:
                b = x
        return (a, b) if b - a > 0.3 else None

    def covering(self, asset_id: str, a: float, b: float, accurate: bool = False) -> dict[str, Any] | None:
        return next((d for d in self.of_asset(asset_id) if not (accurate and d.get("captions")) and not self._missing(d, a, b)), None)

    def transcribe_part(self, asset: dict[str, Any], a: float, b: float, language: str | None = None, *, client: str = "Editor",
                        source: str = "sistema") -> Any:
        """Transcreve só o trecho pedido e junta aos trechos já ouvidos desta mídia."""
        folder = self.ctx.projects.folder
        key = (str(folder), asset["id"])
        with self._lock:
            j = self._part_job.get(key)
            if j and not j.ended:
                return j
            hold = next((d for d in self.of_asset(asset["id"]) if d.get("partial")), None)
            miss = self._missing(hold, a, b) if hold else (a, b)
            a, b = miss or (a, b)
            a, b = max(0.0, a - 0.6), min(asset["duration"], b + 0.6)
            model = self.ctx.settings.get("whisper_model", "base")
            lang = language or (hold or {}).get("language") or next((d["language"] for d in self.of_asset(asset["id"]) if d["language"]), None)

            def run(job: Any) -> dict[str, Any]:
                new: list[dict[str, Any]] = []

                def ev(e: dict[str, Any]) -> None:
                    if e["event"] == "segment":
                        new.append(e["segment"])
                        self.ctx.jobs.progress(job, e["p"], "Ouvindo o trecho")
                    elif e["event"] == "progress":
                        self.ctx.jobs.progress(job, e.get("p"), e.get("stage"))
                r = self.ctx.jobs.run_worker(job, "transcribe", {
                    "folder": str(folder), "source": "asset", "asset_id": asset["id"], "path": self.ctx.media.path(asset), "start": a, "end": b,
                    "model": model, "language": lang, "words": True, "models_dir": str(paths.models_dir())}, ev)
                d = hold or {"id": new_id("transc"), "name": asset["name"], "source": "asset", "asset_id": asset["id"], "model": model,
                             "language": r["language"], "segments": [], "created": now_iso(), "status": "done", "partial": True, "ranges": []}
                old = [s for s in d["segments"] if not a < (s["start"] + s["end"]) / 2 < b]
                segs = sorted(old + new, key=lambda s: s["start"])
                rg: list[list[float]] = []
                for x, y in sorted([*d["ranges"], [a, b]]):
                    if rg and x <= rg[-1][1] + 0.05:
                        rg[-1][1] = max(rg[-1][1], y)
                    else:
                        rg.append([round(x, 3), round(y, 3)])
                d = {**d, "segments": [{**s, "i": i} for i, s in enumerate(segs)], "ranges": rg}
                self._store(folder, d)
                if self.ctx.projects.folder == folder:
                    self._cache[d["id"]] = d
                return {"transcription_id": d["id"], "segments": len(new), "from": round(a, 2), "to": round(b, 2)}
            j = self._part_job[key] = self.ctx.jobs.submit("listen_part", f"Ouvindo {fmt_time(a)[3:-4]}–{fmt_time(b)[3:-4]} de \"{asset['name']}\"", run,
                                                           heavy=True, category="transcricao", client=client, source=source, target=asset["name"])
            return j

    def import_file(self, path: str, asset_id: str | None = None) -> dict[str, Any]:
        p = Path(str(path).strip('" '))
        if not p.is_file():
            raise EditorError(f"Arquivo não encontrado: {p}")
        raw = p.read_bytes()
        try:
            txt = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            txt = raw.decode("cp1252", errors="replace")
        segs = subtitles.parse(txt)
        if not segs:
            raise EditorError("Não encontrei legendas válidas nesse arquivo (esperado SRT ou VTT).")
        a = self.ctx.editor.asset(asset_id) if asset_id else None
        data = {"id": new_id("transc"), "name": p.name, "source": "asset" if a else "timeline",
                "asset_id": a["id"] if a else None, "model": "importado", "language": "", "segments": segs,
                "created": now_iso(), "status": "done"}
        self._store(self.ctx.projects.folder, data)
        self._cache[data["id"]] = data
        return {"transcription_id": data["id"], "segments": len(segs)}

    def get(self, tid: str | None = None) -> dict[str, Any]:
        doc = self.ctx.editor.require()
        if not tid:
            mine = [k for k in self.live if self._folder_of.get(k) == self.ctx.projects.folder]
            if mine:                                     # só transcrições deste projeto
                tid = mine[-1]
            elif doc["transcriptions"]:                  # as completas valem mais que trechos soltos e legendas baixadas
                ts = doc["transcriptions"]
                tid = next((t for t in reversed(ts) if not t.get("partial") and not t.get("captions")), ts[-1])["id"]
            else:
                raise EditorError("Este projeto ainda não tem transcrição. Inicie com start_transcription.")
        if tid in self.live:
            return self.live[tid]
        if tid in self._cache:
            return self._cache[tid]
        for t in doc["transcriptions"]:
            if t["id"] == tid:
                try:
                    d = json.loads((self.ctx.projects.folder / t["file"]).read_text(encoding="utf-8"))
                except (OSError, ValueError) as e:
                    raise EditorError(f"Não consegui ler a transcrição salva: {e}") from e
                self._cache[tid] = d
                return d
        raise EditorError(f"Transcrição '{tid}' não encontrada. Existentes: "
                          f"{', '.join(t['id'] for t in doc['transcriptions']) or 'nenhuma'}.")

    def status(self, tid: str | None = None) -> dict[str, Any]:
        d = self.get(tid)
        out = {"transcription_id": d["id"], "source": d["name"], "model": d["model"], "language": d["language"],
               "status": d["status"], "segments": len(d["segments"])}
        jid = self.job_of.get(d["id"])
        if jid and jid in self.ctx.jobs.jobs:
            j = self.ctx.jobs.jobs[jid].to_dict()
            for k in ("progress_percent", "message", "elapsed_s", "eta_s", "resources", "error"):
                if k in j:
                    out[k] = j[k]
            if j["status"] in ("queued", "cancelled"):
                out["status"] = j["status"]
        out["last_segments"] = [{k: s[k] for k in ("start", "end", "text")} for s in d["segments"][-3:]]
        return out

    def timeline_items(self, d: dict[str, Any], clip_id: str | None = None, **cap: Any) -> list[dict[str, Any]]:
        """Converte falas para o tempo da timeline, seguindo cortes, velocidade e reposicionamento dos clipes."""
        caps = subtitles.to_captions(d["segments"], **cap)
        if d["source"] == "timeline":
            return caps
        doc = self.ctx.editor.require()
        clips = [c for _, c in iter_clips(doc) if c["kind"] in ("video", "audio") and c["asset_id"] == d["asset_id"]
                 and (clip_id is None or c["id"] == clip_id) and not c["reverse"]]
        if clip_id is None and any(not c["muted"] for c in clips):
            clips = [c for c in clips if not c["muted"]]          # evita legenda dobrada após separar o áudio
        if not clips:
            raise EditorError("A mídia transcrita não está na timeline. Adicione-a antes de inserir as legendas.")
        out = []
        for c in clips:
            grid = np.arange(0, c["duration"] + 0.01, 0.01)
            src = source_times(c, grid)
            for n, k in enumerate(caps):
                a, b = max(k["start"], src[0]), min(k["end"], src[-1])
                if b - a < min(0.15, (k["end"] - k["start"]) * 0.5):
                    continue
                t0, t1 = float(np.interp(a, src, grid)), float(np.interp(b, src, grid))
                if t1 - t0 >= 0.1:
                    ws = [[round(c["start"] + float(np.interp(w[0], src, grid)), 3), round(c["start"] + float(np.interp(w[1], src, grid)), 3), *w[2:]]
                          for w in k["words"]]
                    out.append({"start": round(c["start"] + t0, 3), "end": round(c["start"] + t1, 3), "text": k["text"], "words": ws, "_n": n})
        out.sort(key=lambda x: x["start"])
        joined: list[dict[str, Any]] = []
        for x in out:                                    # a mesma fala dos dois lados de um corte continua sendo uma legenda só
            p = joined[-1] if joined else None
            if p and p["_n"] == x["_n"] and abs(x["start"] - p["end"]) < 0.05:
                cut = p["end"]
                p["words"] = [a if a[1] < cut - 1e-3 else [min(a[0], b[0]) if a[0] < cut - 1e-3 else b[0], b[1], *b[2:]]
                              for a, b in zip(p["words"], x["words"])]
                p["end"] = x["end"]
            else:
                joined.append(x)
        for x in joined:
            del x["_n"]
        return joined

    def add_to_timeline(self, d: dict[str, Any], clip_id: str | None = None, max_chars: int | None = None, max_lines: int = 2,
                        style: dict[str, Any] | None = None, props: dict[str, Any] | None = None, preset: str | None = None,
                        anim_in: dict | None = None, anim_out: dict | None = None) -> dict[str, Any]:
        st = self.ctx.editor.require()["settings"]
        style = {k: v for k, v in (style or {}).items() if v is not None}
        preset = preset or "classica"
        size, chars = subtitles.layout(st, style.get("size"))
        base = {"size": size, **preset_style(preset, size), "max_width": round(st["width"] * 0.94)}
        base.update(style)
        if base["uppercase"]:                            # maiúsculas e letras pesadas ocupam mais espaço
            chars = max(8, int(chars * 0.8))
        items = self.timeline_items(d, clip_id, max_line=max_chars or chars, max_lines=max_lines)
        if not items:
            raise EditorError("Nenhuma fala transcrita cai nos trechos que estão na timeline.")
        return self.ctx.editor.add_text_batch(
            [{"start": i["start"], "duration": i["end"] - i["start"], "content": i["text"],
              "words": [[round(w[0] - i["start"], 3), round(w[1] - i["start"], 3), *w[2:]] for w in i["words"]]} for i in items],
            base, props or {}, anim_in=anim_in or TEXT_PRESETS[preset].get("anim_in"), anim_out=anim_out)

    def correct(self, tid: str | None, edits: list[dict[str, Any]], pairs: list[tuple[str, str]], whole_word: bool = True) -> dict[str, Any]:
        """Corrige a transcrição guardada, mantendo o tempo de cada palavra."""
        d = self.get(tid)
        if d["status"] == "running":
            raise EditorError("Espere a transcrição terminar para corrigir.")
        by = {s["i"]: s for s in d["segments"]}
        changed: dict[int, dict[str, Any]] = {}

        def put(s: dict[str, Any], new: str) -> None:
            new = " ".join(new.split())
            if not new:
                raise EditorError(f"O segmento {s['i']} ficaria vazio.")
            if new != s["text"]:
                changed.setdefault(s["i"], {"segment": s["i"], "before": s["text"]})["after"] = new
                if s.get("words"):
                    s["words"] = [[a, b, " " + w, c] for a, b, w, c in subtitles.realign(s["words"], new)]
                s["text"] = new
        for e in edits:
            if e["segment"] not in by:
                raise EditorError(f"Segmento {e['segment']} não existe (há {len(by)}).")
            if not str(e["text"]).strip():
                raise EditorError(f"O segmento {e['segment']} ficaria vazio.")
        for e in edits:
            put(by[e["segment"]], str(e["text"]))
        n = 0
        for s in d["segments"] if pairs else []:
            new, k = subtitles.replace_terms(s["text"], pairs, whole_word)
            n += k
            if k:
                put(s, new)
        f = self.ctx.projects.folder / "assets" / "subtitles" / f"{d['id']}.json"
        atomic_write(f, json.dumps(d, ensure_ascii=False, indent=1))
        return {"transcription_id": d["id"], "changed": len(changed), "replacements": n, "changes": list(changed.values())}

    def captions(self, track_id: str | None = None) -> list[dict[str, Any]]:
        """Legendas que estão na timeline agora, com as palavras em que o reconhecimento ficou em dúvida."""
        ed = self.ctx.editor
        out = []
        for i in ed.subtitle_ids(track_id):
            tr, c = ed.clip(i)
            r = {"clip_id": i, "track_id": tr["id"], "start": round(c["start"], 3), "end": round(c["start"] + c["duration"], 3),
                 "text": c["text"]["content"]}
            q = subtitles.doubtful(c.get("words"))
            if q:
                r["doubtful_words"] = q
            out.append(r)
        return out
