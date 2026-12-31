"""Motor de edição não destrutivo.

O documento publicado em ``self.doc`` nunca é alterado: cada operação trabalha em uma cópia e, se der certo,
publica a nova versão. Assim a renderização lê sem travas, uma operação com erro não deixa nada pela metade
e o histórico (desfazer/refazer) é só uma pilha de documentos.
"""
from __future__ import annotations

import contextlib
import contextvars
import copy
import functools
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from . import catalog
from .anim import normalize_ease, source_time, value_at
from .events import Signal
from .model import (ANIMATABLE, ANIMATIONS, BLEND_MODES, FIT_MODES, HIGHLIGHTS, SHAPE_DEFAULTS, SHAPES, TEXT_DEFAULTS, TRANSITIONS,
                    TEXT_PRESETS, VISUAL_KINDS, doc_duration, find_clip, fmt_time, new_clip, new_id, new_track, now_iso, preset_style)

EPS = 1e-4
# quem está editando neste contexto: "usuario" (interface) ou "ia" (MCP)
EDIT_SOURCE: contextvars.ContextVar[str] = contextvars.ContextVar("edit_source", default="usuario")
MIN_DUR = 0.02
OVERLAP_MODES = ("error", "new_track", "overwrite", "ripple")


class EditorError(ValueError):
    """Erro de uso, com mensagem que explica o que fazer."""


@dataclass
class HistoryEntry:
    label: str
    doc: dict[str, Any]             # documento ANTES da operação
    time: float = field(default_factory=time.time)
    source: str = "usuario"
    merge: str | None = None


def operation(label: str) -> Callable:
    """Transforma um método em operação atômica com histórico."""
    def deco(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def wrapper(self: "Editor", *a: Any, _merge: str | None = None, **kw: Any) -> Any:
            with self.lock:
                if self._work is not None:          # operação aninhada: faz parte da externa
                    keep = copy.deepcopy(self._work)
                    try:
                        return fn(self, *a, **kw)
                    except Exception:
                        self._work = keep
                        raise
                if self.doc is None:
                    raise EditorError("Nenhum projeto aberto. Crie um com create_project ou abra com open_project.")
                before = self.doc
                self._work, self._owner = copy.deepcopy(before), threading.get_ident()
                self._label = label
                try:
                    res = fn(self, *a, **kw)
                    self._cleanup()
                    work, lab = self._work, self._label
                except (ValueError, KeyError, TypeError) as e:
                    if isinstance(e, EditorError) or not isinstance(e, ValueError):
                        raise
                    raise EditorError(str(e)) from e
                finally:
                    self._work = None
                if work != before:
                    self._publish(before, work, lab, _merge)
            self.changed.emit("edit")
            return res
        return wrapper
    return deco


class Editor:
    HISTORY_LIMIT = 200

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.doc: dict[str, Any] | None = None
        self._work: dict[str, Any] | None = None
        self._owner = 0
        self._label = ""
        self.undo_stack: list[HistoryEntry] = []
        self.redo_stack: list[HistoryEntry] = []
        self.revision = 0
        self.saved_revision = 0
        self.performed = Signal()           # (descrição, origem, agrupada)
        self.changed = Signal()             # ("edit" | "load" | "undo" | "redo" | "meta")

    # ------------------------------------------------------------ documento
    def load(self, doc: dict[str, Any] | None) -> None:
        with self.lock:
            self.doc = doc
            self.undo_stack.clear()
            self.redo_stack.clear()
            self.revision += 1
            self.saved_revision = self.revision
        self.changed.emit("load")

    @property
    def dirty(self) -> bool:
        return self.revision != self.saved_revision

    def require(self) -> dict[str, Any]:
        # só a thread que está editando enxerga o rascunho; as demais veem a última versão completa
        d = self._work if self._work is not None and self._owner == threading.get_ident() else self.doc
        if d is None:
            raise EditorError("Nenhum projeto aberto. Crie um com create_project ou abra com open_project.")
        return d

    @contextlib.contextmanager
    def transaction(self, label: str):
        """Agrupa várias operações em um único passo do histórico; se uma falhar, nenhuma vale."""
        with self.lock:
            if self._work is not None:
                yield
                return
            before = self.require()
            self._work, self._owner = copy.deepcopy(before), threading.get_ident()
            try:
                yield
                self._cleanup()
                work = self._work
            finally:
                self._work = None
            if work != before:
                self._publish(before, work, label, None)
        self.changed.emit("edit")

    @staticmethod
    def _share(before: dict, work: dict) -> None:
        """Reaproveita os objetos que não mudaram: o histórico guarda só as diferenças, não cópias do projeto."""
        old = {c["id"]: c for t in before["tracks"] for c in t["clips"]}
        for t in work["tracks"]:
            t["clips"] = [o if (o := old.get(c["id"])) is not None and o == c else c for c in t["clips"]]
        ot = {t["id"]: t for t in before["tracks"]}
        work["tracks"] = [o if (o := ot.get(t["id"])) is not None and o == t else t for t in work["tracks"]]
        for k in ("assets", "transcriptions", "exports", "export", "markers", "reviews", "transitions", "settings"):
            if k in before and work.get(k) == before[k]:
                work[k] = before[k]

    def _publish(self, before: dict, work: dict, label: str, merge: str | None) -> None:
        self._share(before, work)
        work["modified"] = now_iso()
        src = EDIT_SOURCE.get()
        merged = False
        last = self.undo_stack[-1] if self.undo_stack else None
        if merge and last and last.merge == merge and time.time() - last.time < 1.2 and not self.redo_stack:
            last.time = time.time()
            merged = True
        else:
            self.undo_stack.append(HistoryEntry(label, before, source=src, merge=merge))
            del self.undo_stack[:-self.HISTORY_LIMIT]
        self.redo_stack.clear()
        self.doc = work
        self.revision += 1
        self.performed.emit(label, src, merged)

    def set_meta(self, fn: Callable[[dict], None], notify: bool = True) -> None:
        """Alteração que não entra no histórico (metadados de mídia, lista de exportações)."""
        with self.lock:
            if self.doc is None:
                return
            work = copy.deepcopy(self.doc)
            fn(work)
            self._share(self.doc, work)
            self.doc = work
            for h in (*self.undo_stack, *self.redo_stack):   # vale também para as versões do histórico
                h.doc = copy.copy(h.doc)
                for k in ("assets", "transcriptions", "exports", "export"):
                    h.doc[k] = copy.deepcopy(h.doc[k])
                fn(h.doc)
            self.revision += 1
        if notify:
            self.changed.emit("meta")

    def undo(self, steps: int = 1) -> list[str]:
        done = []
        with self.lock:
            for _ in range(max(1, steps)):
                if not self.undo_stack:
                    break
                h = self.undo_stack.pop()
                self.redo_stack.append(HistoryEntry(h.label, self.doc, source=h.source))
                self.doc = h.doc
                done.append(h.label)
            self.revision += 1
        if done:
            self.changed.emit("undo")
        return done

    def redo(self, steps: int = 1) -> list[str]:
        done = []
        with self.lock:
            for _ in range(max(1, steps)):
                if not self.redo_stack:
                    break
                h = self.redo_stack.pop()
                self.undo_stack.append(HistoryEntry(h.label, self.doc, source=h.source))
                self.doc = h.doc
                done.append(h.label)
            self.revision += 1
        if done:
            self.changed.emit("redo")
        return done

    # ------------------------------------------------------------ consultas
    def track(self, track_id: str) -> dict[str, Any]:
        doc = self.require()
        for tr in doc["tracks"]:
            if tr["id"] == track_id or tr["name"].lower() == str(track_id).lower():
                return tr
        raise EditorError(f"Faixa '{track_id}' não existe. Faixas: {', '.join(t['id'] for t in doc['tracks'])}.")

    def clip(self, clip_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        r = find_clip(self.require(), clip_id)
        if not r:
            raise EditorError(f"Elemento '{clip_id}' não encontrado. Use get_timeline para ver os IDs atuais.")
        return r

    def _editable(self, clip_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        tr, c = self.clip(clip_id)
        if tr["locked"]:
            raise EditorError(f"A faixa {tr['id']} está bloqueada. Desbloqueie com update_track(locked=false).")
        return tr, c

    def asset(self, asset_id: str) -> dict[str, Any]:
        doc = self.require()
        a = doc["assets"].get(asset_id)
        if a:
            return a
        for a in doc["assets"].values():
            if a["name"] == asset_id:
                return a
        raise EditorError(f"Mídia '{asset_id}' não encontrada. Use list_project_assets ou importe com import_media.")

    # ------------------------------------------------------------ apoio interno
    def _cleanup(self) -> None:
        doc = self._work
        assert doc is not None
        for tr in doc["tracks"]:
            tr["clips"].sort(key=lambda c: (c["start"], c["id"]))
        keep = []
        for t in doc["transitions"]:
            a, b = find_clip(doc, t["from_clip"]), find_clip(doc, t["to_clip"])
            if a and b and a[0]["id"] == b[0]["id"] and \
                    abs(a[1]["start"] + a[1]["duration"] - b[1]["start"]) < 0.05:
                t["track_id"] = a[0]["id"]
                t["duration"] = min(t["duration"], 2 * a[1]["duration"], 2 * b[1]["duration"])
                keep.append(t)
        doc["transitions"] = keep

    def _overlaps(self, tr: dict, start: float, dur: float, ignore: str | None = None) -> list[dict]:
        return [c for c in tr["clips"] if c["id"] != ignore
                and c["start"] < start + dur - EPS and c["start"] + c["duration"] > start + EPS]

    def _next_track_id(self, ttype: str) -> str:
        p = "V" if ttype == "video" else "A"
        used = {t["id"] for t in self.require()["tracks"]}
        n = 1
        while f"{p}{n}" in used:
            n += 1
        return f"{p}{n}"

    def _insert_track(self, ttype: str, position: int | None = None, name: str = "") -> dict:
        doc = self.require()
        tr = new_track(self._next_track_id(ttype), ttype, name)
        same = [i for i, t in enumerate(doc["tracks"]) if t["type"] == ttype]
        nvid = sum(t["type"] == "video" for t in doc["tracks"])
        if ttype == "video":
            idx = 0 if position is None else max(0, min(nvid, position))
        else:
            idx = len(doc["tracks"]) if position is None else max(nvid, min(len(doc["tracks"]), nvid + position))
        del same
        doc["tracks"].insert(idx, tr)
        return tr

    def _free_track(self, ttype: str, start: float, dur: float, above: str | None = None, ignore: str | None = None,
                    ) -> dict:
        """Primeira faixa livre: para vídeo, acima de 'above' quando informado; senão cria uma."""
        doc = self.require()
        cands = [t for t in doc["tracks"] if t["type"] == ttype and not t["locked"]]
        if ttype == "video":
            cands = cands[::-1]                       # de trás (V1) para frente
            if above:
                ids = [t["id"] for t in cands]
                if above in ids:
                    cands = cands[ids.index(above) + 1:]
        for t in cands:
            if not self._overlaps(t, start, dur, ignore):
                return t
        return self._insert_track(ttype)

    def _carve(self, tr: dict, start: float, dur: float, ignore: str | None = None) -> None:
        """Abre espaço apagando o que estiver em [start, start+dur)."""
        end = start + dur
        for c in self._overlaps(tr, start, dur, ignore):
            cs, ce = c["start"], c["start"] + c["duration"]
            if cs < start - EPS and ce > end + EPS:
                right = self._split(tr, c, end)
                del right
                self._trim_end(c, start)
            elif cs < start - EPS:
                self._trim_end(c, start)
            elif ce > end + EPS:
                self._trim_start(c, end)
            else:
                tr["clips"].remove(c)

    def _ripple_insert(self, tr: dict, start: float, dur: float, ignore: str | None = None) -> None:
        for c in list(tr["clips"]):
            if c["id"] != ignore and c["start"] < start - EPS and c["start"] + c["duration"] > start + EPS:
                self._split(tr, c, start)
        for c in tr["clips"]:
            if c["id"] != ignore and c["start"] >= start - EPS:
                c["start"] = round(c["start"] + dur, 6)

    def _place(self, ttype: str, clip: dict, track_id: str | None, on_overlap: str | None,
               prefer_above: str | None = None) -> dict:
        if on_overlap is not None and on_overlap not in OVERLAP_MODES:
            raise EditorError(f"on_overlap deve ser um de: {', '.join(OVERLAP_MODES)}.")
        s, d = clip["start"], clip["duration"]
        if track_id is None:
            tr = self._free_track(ttype, s, d, prefer_above)
        else:
            tr = self.track(track_id)
            if tr["type"] != ttype:
                raise EditorError(f"{clip['kind']} precisa de uma faixa de {'vídeo' if ttype == 'video' else 'áudio'}; "
                                  f"{tr['id']} é de {'vídeo' if tr['type'] == 'video' else 'áudio'}.")
            if tr["locked"]:
                raise EditorError(f"A faixa {tr['id']} está bloqueada.")
            hit = self._overlaps(tr, s, d)
            if hit:
                mode = on_overlap or "error"
                if mode == "error":
                    h = hit[0]
                    raise EditorError(
                        f"A faixa {tr['id']} já está ocupada por '{h['name']}' ({h['id']}) de {fmt_time(h['start'])} a "
                        f"{fmt_time(h['start'] + h['duration'])}. Escolha outro início/faixa ou use on_overlap="
                        "'new_track' (outra faixa), 'ripple' (empurra os próximos) ou 'overwrite' (substitui o trecho).")
                if mode == "new_track":
                    tr = self._free_track(ttype, s, d, tr["id"] if ttype == "video" else None)
                elif mode == "overwrite":
                    self._carve(tr, s, d)
                else:
                    self._ripple_insert(tr, s, d)
        tr["clips"].append(clip)
        tr["clips"].sort(key=lambda c: c["start"])
        return tr

    @staticmethod
    def _shift_keys(c: dict, delta: float) -> None:
        for kfs in c["keyframes"].values():
            for k in kfs:
                k["t"] = round(k["t"] + delta, 6)

    def _trim_start(self, c: dict, new_start: float) -> None:
        delta = new_start - c["start"]
        if c["kind"] in ("video", "audio"):
            if c["reverse"]:
                pass                                   # no reverso, cortar o início consome o fim da mídia
            else:
                c["source_in"] = round(source_time(c, delta), 6)
        c["start"] = round(new_start, 6)
        c["duration"] = round(c["duration"] - delta, 6)
        self._shift_keys(c, -delta)
        if c.get("words"):
            c["words"] = [[round(w[0] - delta, 3), round(w[1] - delta, 3), *w[2:]] for w in c["words"]]

    def _trim_end(self, c: dict, new_end: float) -> None:
        nd = new_end - c["start"]
        if c["reverse"] and c["kind"] in ("video", "audio"):
            c["source_in"] = round(source_time(c, nd), 6)
        c["duration"] = round(nd, 6)

    def _split(self, tr: dict, c: dict, at: float) -> dict:
        right = copy.deepcopy(c)
        right["id"] = new_id(c["kind"])
        for fx in right["effects"]:                    # keyframes de efeitos apontam para o ID do efeito
            old, fx["id"] = fx["id"], new_id("fx")
            for k in [k for k in right["keyframes"] if k.startswith(old + ".")]:
                right["keyframes"][fx["id"] + k[len(old):]] = right["keyframes"].pop(k)
        for kfs in right["keyframes"].values():
            for k in kfs:
                k["id"] = new_id("kf")
        self._trim_start(right, at)
        self._trim_end(c, at)
        right["fade_in"] = right["audio_fade_in"] = 0.0
        c["fade_out"] = c["audio_fade_out"] = 0.0
        if c["kind"] in VISUAL_KINDS:
            right["anim_in"] = {"type": "none", "duration": 0.5}
            c["anim_out"] = {"type": "none", "duration": 0.5}
        for t in self.require()["transitions"]:
            if t["from_clip"] == c["id"]:
                t["from_clip"] = right["id"]
        tr["clips"].append(right)
        return right

    def _source_limit(self, c: dict) -> float | None:
        if c["kind"] not in ("video", "audio") or not c.get("asset_id"):
            return None
        return self.require()["assets"].get(c["asset_id"], {}).get("duration") or None

    def summary(self, c: dict, tr: dict) -> dict[str, Any]:
        return {"clip_id": c["id"], "track_id": tr["id"], "kind": c["kind"], "name": c["name"],
                "start": round(c["start"], 4), "duration": round(c["duration"], 4),
                "end": round(c["start"] + c["duration"], 4)}

    # ------------------------------------------------------------ projeto
    @operation("Alterar configurações do projeto")
    def set_project_settings(self, **kw: Any) -> dict[str, Any]:
        s = self.require()["settings"]
        for k, v in kw.items():
            if v is None:
                continue
            if k in ("width", "height"):
                v = int(v)
                if not 16 <= v <= 7680:
                    raise EditorError(f"{k} deve ficar entre 16 e 7680 pixels.")
                v -= v % 2
            elif k == "fps":
                v = float(v)
                if not 1 <= v <= 120:
                    raise EditorError("fps deve ficar entre 1 e 120.")
            elif k == "background":
                v = _color(v)
                s["backdrop"] = {**s["backdrop"], "mode": "off"}      # escolheu uma cor: é ela que deve aparecer
            else:
                raise EditorError(f"Configuração desconhecida: {k}.")
            s[k] = v
        return dict(s)

    @operation("Mudar o fundo animado")
    def set_backdrop(self, mode: str | None = None, style: str | None = None, visualizer: str | None = None) -> dict[str, Any]:
        from .model import BACKDROP_MODES, BACKDROP_STYLES, BACKDROP_VIS
        s = self.require()["settings"]
        b = dict(s["backdrop"])
        for k, v, ok in (("mode", mode, BACKDROP_MODES), ("style", style, BACKDROP_STYLES), ("visualizer", visualizer, BACKDROP_VIS)):
            if v is not None:
                if v not in ok:
                    raise EditorError(f"{k} deve ser um de: {', '.join(ok)}.")
                b[k] = v
        s["backdrop"] = b
        return dict(b)

    # ------------------------------------------------------------ mídias
    @operation("Importar mídia")
    def add_asset(self, asset: dict[str, Any]) -> dict[str, Any]:
        self._label = f"Importar {asset['name']}"
        self.require()["assets"][asset["id"]] = asset
        return asset

    @operation("Detectar batidas")
    def set_beats(self, asset_id: str, beats: dict[str, Any] | None) -> dict[str, Any]:
        a = self.asset(asset_id)
        if beats:
            a["beats"] = beats
        else:
            a.pop("beats", None)
        return {"asset_id": a["id"]}

    @operation("Mover o corte")
    def roll_cut(self, left_id: str | None, right_id: str, time: float) -> dict[str, Any]:
        """Muda o instante do corte entre dois trechos colados, sem mexer no resto da timeline."""
        tr, r = self._editable(right_id)
        t = _time("time", time)
        if abs(t - r["start"]) < 1e-4:
            return self.summary(r, tr)
        if left_id and t < r["start"]:
            self.trim_clip(left_id, new_end=t)
        self.trim_clip(right_id, new_start=t)
        if left_id and t > self.clip(left_id)[1]["start"] + self.clip(left_id)[1]["duration"]:
            self.trim_clip(left_id, new_end=t)
        return self.summary(self.clip(right_id)[1], tr)

    @operation("Encaixar cortes nas batidas")
    def snap_cuts(self, track_id: str | None = None, reach: float = 0.25) -> dict[str, Any]:
        """Leva cada corte fora do ritmo à batida mais próxima, se estiver a até reach segundos."""
        from . import sync
        doc = self.require()
        fps = doc["settings"]["fps"]
        if not sync.timeline_beats(doc):
            raise EditorError("Nenhuma música com batidas detectadas na timeline. Use detect_beats antes.")
        moved, skipped = [], []
        for c in sync.check(doc, track_id):
            if c["ok"]:
                continue
            t = round(round(c["beat"] * fps) / fps, 6)
            if abs(c["offset"]) > reach:
                skipped.append({"time": round(c["time"], 3), "clip_id": c["clip_id"], "reason": f"a batida mais próxima está a {abs(c['offset']) * 1000:.0f} ms"})
                continue
            try:
                self.roll_cut(c["previous"], c["clip_id"], t)
                moved.append({"clip_id": c["clip_id"], "from": round(c["time"], 3), "to": round(t, 3)})
            except EditorError as e:
                skipped.append({"time": round(c["time"], 3), "clip_id": c["clip_id"], "reason": str(e)})
        self._label = f"Encaixar {len(moved)} cortes nas batidas"
        return {"moved": moved, "skipped": skipped}

    @operation("Remover mídia da biblioteca")
    def remove_asset(self, asset_id: str, force: bool = False) -> dict[str, Any]:
        doc = self.require()
        a = self.asset(asset_id)
        used = [c["id"] for tr in doc["tracks"] for c in tr["clips"] if c.get("asset_id") == a["id"]]
        if used and not force:
            raise EditorError(f"'{a['name']}' está em uso por {len(used)} elemento(s): {', '.join(used[:6])}. "
                              "Remova-os antes ou use force=true.")
        for tr in doc["tracks"]:
            tr["clips"] = [c for c in tr["clips"] if c.get("asset_id") != a["id"]]
        del doc["assets"][a["id"]]
        self._label = f"Remover mídia {a['name']}"
        return {"removed_asset": a["id"], "removed_clips": used}

    # ------------------------------------------------------------ faixas
    @operation("Adicionar faixa")
    def add_track(self, ttype: str = "video", name: str = "", position: int | None = None) -> dict[str, Any]:
        if ttype not in ("video", "audio"):
            raise EditorError("O tipo da faixa deve ser 'video' ou 'audio'.")
        return dict(self._insert_track(ttype, position, name))

    @operation("Remover faixa")
    def remove_track(self, track_id: str, force: bool = False) -> dict[str, Any]:
        doc, tr = self.require(), self.track(track_id)
        if tr["clips"] and not force:
            raise EditorError(f"A faixa {tr['id']} tem {len(tr['clips'])} elemento(s). Use force=true para remover tudo.")
        if sum(t["type"] == tr["type"] for t in doc["tracks"]) == 1:
            raise EditorError("O projeto precisa de pelo menos uma faixa de cada tipo.")
        doc["tracks"].remove(tr)
        return {"removed_track": tr["id"]}

    @operation("Alterar faixa")
    def update_track(self, track_id: str, **kw: Any) -> dict[str, Any]:
        tr = self.track(track_id)
        for k, v in kw.items():
            if v is None:
                continue
            if k in ("muted", "solo", "hidden", "locked"):
                tr[k] = bool(v)
            elif k == "name":
                tr["name"] = str(v)[:60] or tr["id"]
            elif k == "volume":
                tr["volume"] = _range("volume da faixa", v, 0, 10)
            else:
                raise EditorError(f"Propriedade de faixa desconhecida: {k}.")
        return {k: v for k, v in tr.items() if k != "clips"}

    @operation("Reordenar faixas")
    def set_track_order(self, order: list[str]) -> list[str]:
        doc = self.require()
        vids = [t["id"] for t in doc["tracks"] if t["type"] == "video"]
        auds = [t["id"] for t in doc["tracks"] if t["type"] == "audio"]
        for t in order:
            self.track(t)
        nv = [t for t in order if t in vids]
        na = [t for t in order if t in auds]
        if len(set(order)) != len(order):
            raise EditorError("A ordem tem faixas repetidas.")
        if (nv and set(nv) != set(vids)) or (na and set(na) != set(auds)):
            raise EditorError(f"Informe todas as faixas do tipo, de cima (frente) para baixo (fundo). "
                              f"Vídeo: {vids}. Áudio: {auds}.")
        by = {t["id"]: t for t in doc["tracks"]}
        doc["tracks"] = [by[i] for i in (nv or vids)] + [by[i] for i in (na or auds)]
        return [t["id"] for t in doc["tracks"]]

    # ------------------------------------------------------------ inserir
    @operation("Adicionar mídia à timeline")
    def add_media_clip(self, asset_id: str, start: float | None = None, track_id: str | None = None,
                       source_in: float = 0.0, source_out: float | None = None, duration: float | None = None,
                       on_overlap: str | None = None, props: dict[str, Any] | None = None, fit: str | None = None,
                       as_audio: bool = False) -> dict[str, Any]:
        a = self.asset(asset_id)
        kind = "audio" if as_audio else a["kind"]
        if kind == "audio" and not a.get("has_audio"):
            raise EditorError(f"'{a['name']}' não tem áudio.")
        ttype = "audio" if kind == "audio" else "video"
        if kind == "image":
            dur = float(duration or 5.0)
            si = 0.0
        else:
            total = a["duration"]
            si = max(0.0, float(source_in or 0))
            if si >= total - EPS:
                raise EditorError(f"source_in={si:.3f}s está além do fim da mídia ({total:.3f}s).")
            so = total if source_out is None else float(source_out)
            if so > total + 0.05:
                raise EditorError(f"source_out={so:.3f}s está além do fim da mídia ({total:.3f}s).")
            if so <= si:
                raise EditorError("source_out precisa ser maior que source_in.")
            dur = min(so, total) - si
            if duration:
                if duration > dur + 0.05:
                    raise EditorError(f"duration={duration}s é maior que o trecho disponível ({dur:.3f}s).")
                dur = min(dur, float(duration))
        if start is None:                               # sem início: depois do último elemento da faixa
            tid = track_id or next(t["id"] for t in reversed(self.require()["tracks"]) if t["type"] == ttype) \
                if ttype == "video" else (track_id or next(t["id"] for t in self.require()["tracks"]
                                                           if t["type"] == "audio"))
            track_id = tid
            start = max((c["start"] + c["duration"] for c in self.track(tid)["clips"]), default=0.0)
        start = _time("start", start)
        c = new_clip(kind, a["name"], start, dur, asset_id=a["id"], source_in=round(si, 6))
        if kind != "audio":
            st = self.require()["settings"]
            c["props"]["x"], c["props"]["y"] = st["width"] / 2, st["height"] / 2
            if kind == "image" and a.get("width", 0) <= st["width"] and a.get("height", 0) <= st["height"]:
                c["fit"] = "none"
            if fit:
                c["fit"] = _choice("fit", fit, FIT_MODES)
        self._apply_props(c, props or {})
        tr = self._place(ttype, c, track_id, on_overlap,
                         prefer_above=self._top_busy(start, dur) if kind == "image" and not track_id else None)
        self._label = f"Adicionar {a['name']} em {tr['id']}"
        return self.summary(c, tr)

    @operation("Trocar a mídia do elemento")
    def replace_media(self, clip_id: str, asset_id: str) -> dict[str, Any]:
        """Troca a imagem de um elemento mantendo posição, animações e efeitos."""
        tr, c = self._editable(clip_id)
        a = self.asset(asset_id)
        if c["kind"] != "image" or a["kind"] != "image":
            raise EditorError("Só dá para trocar uma imagem por outra imagem.")
        c["asset_id"], c["name"] = a["id"], a["name"]
        return self.summary(c, tr)

    @operation("Adicionar trechos")
    def add_media_parts(self, asset_id: str, parts: list[dict[str, Any]], start: float | None = None, track_id: str | None = None,
                        gap: float = 0.0, fit: str | None = None, muted: bool = False, on_overlap: str | None = None) -> list[dict[str, Any]]:
        """Coloca vários trechos da mesma mídia em sequência. Tudo ou nada."""
        a = self.asset(asset_id)
        if a["kind"] == "image":
            raise EditorError("Trechos valem para vídeos e áudios.")
        if not parts:
            raise EditorError("Informe ao menos um trecho.")
        out: list[dict[str, Any]] = []
        for n, p in enumerate(parts):
            try:
                r = self.add_media_clip(a["id"], start, track_id, p["start"], p["end"], on_overlap=on_overlap, fit=fit)
            except EditorError as e:
                raise EditorError(f"Trecho {n + 1}: {e}") from e
            track_id = r["track_id"]
            if p.get("speed") and p["speed"] != 1:
                self.set_speed(r["clip_id"], p["speed"])
            if muted or p.get("name"):
                self.set_properties(r["clip_id"], muted=True if muted else None, name=p.get("name") or None)
            tr, c = self.clip(r["clip_id"])
            out.append({**self.summary(c, tr), "source": [round(p["start"], 3), round(p["end"], 3)]})
            start = c["start"] + c["duration"] + gap
        self._label = f"Adicionar {len(out)} trechos de {a['name']}"
        return out

    def _top_busy(self, start: float, dur: float) -> str | None:
        """Faixa de vídeo mais à frente que já tem conteúdo no intervalo (para o novo elemento ficar por cima)."""
        for t in self.require()["tracks"]:
            if t["type"] == "video" and self._overlaps(t, start, dur):
                return t["id"]
        return None

    @operation("Adicionar texto")
    def add_text(self, content: str, start: float, duration: float = 4.0, track_id: str | None = None,
                 style: dict[str, Any] | None = None, props: dict[str, Any] | None = None,
                 anim_in: dict | None = None, anim_out: dict | None = None,
                 on_overlap: str | None = None, name: str = "") -> dict[str, Any]:
        if not str(content).strip():
            raise EditorError("O texto não pode ficar vazio.")
        start, duration = _time("start", start), _dur(duration)
        st = self.require()["settings"]
        c = new_clip("text", name or content.strip().splitlines()[0][:40], start, duration)
        c["text"] = {**TEXT_DEFAULTS, "size": round(st["height"] * 0.067), "content": str(content)}
        c["props"]["x"], c["props"]["y"] = st["width"] / 2, st["height"] / 2
        c["fit"] = "none"
        self._apply_text(c, style or {})
        self._apply_props(c, props or {})
        if anim_in:
            c["anim_in"] = _anim(anim_in)
        if anim_out:
            c["anim_out"] = _anim(anim_out)
        tr = self._place("video", c, track_id, on_overlap,
                         prefer_above=self._top_busy(start, duration) if not track_id else None)
        self._label = f"Adicionar texto \"{c['name']}\""
        return self.summary(c, tr)

    @operation("Adicionar legendas")
    def add_text_batch(self, items: list[dict[str, Any]], style: dict[str, Any], props: dict[str, Any],
                       track_name: str = "Legendas", anim_in: dict | None = None, anim_out: dict | None = None) -> dict[str, Any]:
        tr = self._insert_track("video", None, track_name)
        ids = []
        st = self.require()["settings"]
        for it in items:
            c = new_clip("text", it["content"].splitlines()[0][:40], _time("start", it["start"]), _dur(it["duration"]))
            c["text"] = {**TEXT_DEFAULTS, "size": round(st["height"] * 0.05), "content": it["content"]}
            c["fit"], c["subtitle"] = "none", True
            c["props"]["x"], c["props"]["y"] = st["width"] / 2, st["height"] * 0.88
            self._apply_text(c, style)
            self._apply_props(c, props)
            if it.get("words"):
                c["words"] = it["words"]                # [início, fim, palavra, confiança], relativo ao elemento
            if anim_in:
                c["anim_in"] = _anim(anim_in)
            if anim_out:
                c["anim_out"] = _anim(anim_out)
            if self._overlaps(tr, c["start"], c["duration"]):
                prev = max((k for k in tr["clips"] if k["start"] <= c["start"]), key=lambda k: k["start"], default=None)
                if prev is None or c["start"] - prev["start"] < MIN_DUR:
                    continue
                prev["duration"] = round(c["start"] - prev["start"], 6)
            tr["clips"].append(c)
            ids.append(c["id"])
        self._label = f"Adicionar {len(ids)} legendas"
        return {"track_id": tr["id"], "count": len(ids), "clip_ids": ids}

    @operation("Adicionar forma")
    def add_shape(self, start: float, duration: float = 5.0, track_id: str | None = None,
                  shape: dict[str, Any] | None = None, props: dict[str, Any] | None = None,
                  on_overlap: str | None = None, name: str = "") -> dict[str, Any]:
        st = self.require()["settings"]
        c = new_clip("shape", name or "Forma", _time("start", start), _dur(duration))
        c["shape"] = dict(SHAPE_DEFAULTS)
        c["fit"] = "none"
        c["props"]["x"], c["props"]["y"] = st["width"] / 2, st["height"] / 2
        self._apply_shape(c, shape or {})
        self._apply_props(c, props or {})
        tr = self._place("video", c, track_id, on_overlap,
                         prefer_above=self._top_busy(c["start"], c["duration"]) if not track_id else None)
        return self.summary(c, tr)

    # ------------------------------------------------------------ editar clipes
    @operation("Remover elemento")
    def remove_clips(self, clip_ids: list[str], ripple: bool = False) -> dict[str, Any]:
        names = []
        for cid in clip_ids:
            tr, c = self._editable(cid)
            tr["clips"].remove(c)
            names.append(c["name"])
            if ripple:
                for o in tr["clips"]:
                    if o["start"] >= c["start"] - EPS:
                        o["start"] = round(o["start"] - c["duration"], 6)
        self._label = f"Remover {names[0]}" if len(names) == 1 else f"Remover {len(names)} elementos"
        return {"removed": list(clip_ids), "names": names}

    @operation("Dividir")
    def split_clip(self, clip_id: str, at: float) -> dict[str, Any]:
        tr, c = self._editable(clip_id)
        at = _time("time", at)
        if not c["start"] + MIN_DUR <= at <= c["start"] + c["duration"] - MIN_DUR:
            raise EditorError(f"O ponto {fmt_time(at)} está fora de '{c['name']}', que vai de {fmt_time(c['start'])} "
                              f"a {fmt_time(c['start'] + c['duration'])} na timeline.")
        r = self._split(tr, c, at)
        self._label = f"Dividir {c['name']} em {fmt_time(at)}"
        return {"left": self.summary(c, tr), "right": self.summary(r, tr)}

    @operation("Cortar bordas")
    def trim_clip(self, clip_id: str, new_start: float | None = None, new_end: float | None = None,
                  ripple: bool = False) -> dict[str, Any]:
        """Move as bordas na timeline. Pode encurtar ou estender (até o limite da mídia)."""
        tr, c = self._editable(clip_id)
        s0, e0 = c["start"], c["start"] + c["duration"]
        s = s0 if new_start is None else _time("new_start", new_start)
        e = e0 if new_end is None else _time("new_end", new_end)
        if e - s < MIN_DUR:
            raise EditorError(f"O elemento ficaria com {e - s:.3f}s. O mínimo é {MIN_DUR}s.")
        lim = self._source_limit(c)
        if lim is not None:
            a, b = source_time(c, s - s0), source_time(c, e - s0)
            lo, hi = min(a, b), max(a, b)
            if lo < -0.05 or hi > lim + 0.05:
                sp = c["speed"] or 1
                room_l = (c["source_in"] if not c["reverse"] else lim - source_time(c, 0)) / sp
                room_r = ((lim - source_time(c, c["duration"])) if not c["reverse"] else c["source_in"]) / sp
                raise EditorError(f"A mídia não tem conteúdo suficiente. Dá para estender até {max(0, room_l):.3f}s antes "
                                  f"do início e {max(0, room_r):.3f}s depois do fim.")
        c2 = {"start": s, "duration": e - s}
        hit = [] if ripple else self._overlaps(tr, c2["start"], c2["duration"], c["id"])
        if hit:
            raise EditorError(f"A nova borda invade '{hit[0]['name']}' ({hit[0]['id']}), que começa em "
                              f"{fmt_time(hit[0]['start'])}.")
        if s != s0:
            self._trim_start(c, s)
        if e != e0:
            self._trim_end(c, e)
        if c["kind"] in ("video", "audio"):
            c["source_in"] = max(0.0, c["source_in"])
        if ripple:
            shift = (e - s) - (e0 - s0)
            c["start"] = s0
            for o in tr["clips"]:
                if o["id"] != c["id"] and o["start"] >= e0 - EPS:
                    o["start"] = round(o["start"] + shift, 6)
        self._clamp_fades(c)
        return self.summary(c, tr)

    @operation("Mover")
    def move_clip(self, clip_id: str, start: float | None = None, track_id: str | None = None,
                  on_overlap: str | None = None) -> dict[str, Any]:
        tr, c = self._editable(clip_id)
        s = c["start"] if start is None else _time("start", start)
        dest = self.track(track_id) if track_id else tr
        ttype = "audio" if c["kind"] == "audio" else "video"
        tr["clips"].remove(c)
        c["start"] = round(s, 6)
        dest = self._place(ttype, c, dest["id"], on_overlap)
        self._label = f"Mover {c['name']} para {fmt_time(s)} em {dest['id']}"
        return self.summary(c, dest)

    @operation("Mover elementos")
    def move_many(self, moves: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Move vários de uma vez (usado ao arrastar uma seleção)."""
        picked = []
        for m in moves:
            tr, c = self._editable(m["clip_id"])
            tr["clips"].remove(c)
            picked.append((c, m, tr["id"]))
        out = []
        for c, m, old in picked:
            c["start"] = round(_time("start", m["start"]), 6)
            d = self._place("audio" if c["kind"] == "audio" else "video", c, m.get("track_id") or old, None)
            out.append(self.summary(c, d))
        self._label = f"Mover {len(out)} elementos"
        return out

    @operation("Duplicar")
    def duplicate_clip(self, clip_id: str, start: float | None = None, track_id: str | None = None) -> dict[str, Any]:
        tr, c = self.clip(clip_id)
        n = copy.deepcopy(c)
        n["id"] = new_id(c["kind"])
        for fx in n["effects"]:
            old, fx["id"] = fx["id"], new_id("fx")
            for k in [k for k in n["keyframes"] if k.startswith(old + ".")]:
                n["keyframes"][fx["id"] + k[len(old):]] = n["keyframes"].pop(k)
        for kfs in n["keyframes"].values():
            for k in kfs:
                k["id"] = new_id("kf")
        n["start"] = round(c["start"] + c["duration"] if start is None else _time("start", start), 6)
        t = self._place("audio" if c["kind"] == "audio" else "video", n, track_id or tr["id"], "new_track")
        return self.summary(n, t)

    @operation("Alterar duração")
    def change_duration(self, clip_id: str, duration: float, mode: str = "trim", ripple: bool = False,
                        ) -> dict[str, Any]:
        tr, c = self._editable(clip_id)
        duration = _dur(duration)
        if mode == "speed":
            if c["kind"] not in ("video", "audio"):
                raise EditorError("mode='speed' só vale para vídeo e áudio.")
            a, b = source_time(c, 0), source_time(c, c["duration"])
            return self.set_speed(clip_id, abs(b - a) / duration, ripple=ripple)
        if mode != "trim":
            raise EditorError("mode deve ser 'trim' (corta/estende o fim) ou 'speed' (muda a velocidade).")
        return self.trim_clip(clip_id, new_end=c["start"] + duration, ripple=ripple)

    @operation("Alterar velocidade")
    def set_speed(self, clip_id: str, speed: float, preserve_pitch: bool | None = None, reverse: bool | None = None,
                  ripple: bool = False) -> dict[str, Any]:
        tr, c = self._editable(clip_id)
        if c["kind"] not in ("video", "audio"):
            raise EditorError("Só vídeos e áudios têm velocidade de reprodução.")
        speed = _range("speed", speed, ANIMATABLE["speed"][1], ANIMATABLE["speed"][2])
        lo, hi = sorted((source_time(c, 0), source_time(c, c["duration"])))
        old = c["duration"]
        c["keyframes"].pop("speed", None)
        c["speed"], c["source_in"] = speed, round(max(0.0, lo), 6)
        c["duration"] = round((hi - lo) / speed, 6)
        ratio = c["duration"] / old if old else 1
        for kfs in c["keyframes"].values():
            for k in kfs:
                k["t"] = round(k["t"] * ratio, 6)
        if preserve_pitch is not None:
            c["preserve_pitch"] = bool(preserve_pitch)
        if reverse is not None:
            c["reverse"] = bool(reverse)
        end0 = c["start"] + old
        if ripple:
            for o in tr["clips"]:
                if o["id"] != c["id"] and o["start"] >= end0 - EPS:
                    o["start"] = round(o["start"] + c["duration"] - old, 6)
        else:
            hit = self._overlaps(tr, c["start"], c["duration"], c["id"])
            if hit:
                raise EditorError(f"Mais lento, o clipe ficaria com {c['duration']:.2f}s e invadiria '{hit[0]['name']}'. "
                                  "Use ripple=true para empurrar os próximos.")
        self._clamp_fades(c)
        self._label = f"Velocidade {speed:g}x em {c['name']}"
        return {**self.summary(c, tr), "speed": speed, "reverse": c["reverse"]}

    @operation("Remover trecho")
    def delete_range(self, start: float, end: float, track_ids: list[str] | None = None, ripple: bool = True,
                     ) -> dict[str, Any]:
        start, end = _time("start", start), _time("end", end)
        if end - start < MIN_DUR:
            raise EditorError("O fim do trecho precisa ser depois do início.")
        doc = self.require()
        trs = [self.track(t) for t in track_ids] if track_ids else [t for t in doc["tracks"] if not t["locked"]]
        for tr in trs:
            if tr["locked"]:
                raise EditorError(f"A faixa {tr['id']} está bloqueada.")
            self._carve(tr, start, end - start)
            if ripple:
                for c in tr["clips"]:
                    if c["start"] >= end - EPS:
                        c["start"] = round(c["start"] - (end - start), 6)
        self._label = f"Remover trecho {fmt_time(start)}–{fmt_time(end)}"
        return {"removed_from": start, "removed_to": end, "tracks": [t["id"] for t in trs], "ripple": ripple,
                "new_duration": round(doc_duration(doc), 4)}

    @operation("Remover trechos")
    def delete_ranges(self, ranges: list[tuple[float, float]], track_ids: list[str] | None = None,
                      ripple: bool = True) -> dict[str, Any]:
        """Remove vários trechos de uma vez; os tempos são os da timeline ANTES da operação."""
        rs = sorted((_time("início", a), _time("fim", b)) for a, b in ranges)
        merged: list[list[float]] = []
        for a, b in rs:
            if b - a < MIN_DUR:
                raise EditorError(f"Trecho inválido: {a:.3f}–{b:.3f}s. O fim precisa vir depois do início.")
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        r: dict[str, Any] = {}
        for a, b in reversed(merged):
            r = self.delete_range(a, b, track_ids, ripple)
        self._label = f"Remover {len(merged)} trecho(s)" if len(merged) > 1 else self._label
        return {"removed_ranges": merged, "removed_seconds": round(sum(b - a for a, b in merged), 4),
                "tracks": r.get("tracks", []), "ripple": ripple, "new_duration": r.get("new_duration")}

    # ------------------------------------------------------------ propriedades
    def _apply_props(self, c: dict, props: dict[str, Any]) -> None:
        for k, v in props.items():
            if v is None:
                continue
            if k not in ANIMATABLE or k == "speed":
                raise EditorError(f"Propriedade desconhecida: '{k}'. Disponíveis: "
                                  f"{', '.join(p for p in ANIMATABLE if p != 'speed')}.")
            if k in ("volume", "pan"):
                if c["kind"] not in ("video", "audio"):
                    raise EditorError(f"'{k}' só vale para vídeo e áudio.")
            elif c["kind"] == "audio":
                raise EditorError(f"'{k}' não se aplica a áudio.")
            _, lo, hi, _ = ANIMATABLE[k]
            c["props"][k] = _range(k, v, lo, hi)
            if k in c["keyframes"]:
                raise EditorError(f"'{k}' está animada com keyframes. Edite os keyframes ou remova-os com "
                                  f"remove_keyframe(clip_id, property='{k}').")

    def _apply_text(self, c: dict, style: dict[str, Any]) -> None:
        t = c["text"]
        for k, v in style.items():
            if v is None:
                continue
            if k not in TEXT_DEFAULTS:
                raise EditorError(f"Estilo de texto desconhecido: '{k}'. Disponíveis: {', '.join(TEXT_DEFAULTS)}.")
            d = TEXT_DEFAULTS[k]
            if k.endswith("color"):
                v = _color(v)
            elif k == "align":
                v = _choice("align", v, ("left", "center", "right"))
            elif k == "highlight_mode":
                v = _choice("highlight_mode", v, HIGHLIGHTS)
            elif isinstance(d, bool):
                v = bool(v)
            elif isinstance(d, (int, float)):
                v = _range(k, v, -10000 if k in ("shadow_x", "shadow_y", "letter_spacing") else 0, 10000)
                if k == "size" and v < 1:
                    raise EditorError("O tamanho do texto deve ser pelo menos 1.")
            else:
                v = str(v)
            t[k] = v
        if "content" in style and style["content"] is not None:
            if c.get("words"):                          # corrigir o texto não perde a sincronia com a fala
                from ..subtitles import realign
                c["words"] = realign(c["words"], t["content"])
            c["name"] = (t["content"].strip().splitlines() or ["Texto"])[0][:40]

    def _apply_shape(self, c: dict, shape: dict[str, Any]) -> None:
        for k, v in shape.items():
            if v is None:
                continue
            if k not in SHAPE_DEFAULTS:
                raise EditorError(f"Propriedade de forma desconhecida: '{k}'. Use {', '.join(SHAPE_DEFAULTS)}.")
            if k.endswith("color"):
                v = _color(v)
            elif k == "shape":
                v = _choice("shape", v, SHAPES)
            else:
                v = _range(k, v, 0, 20000)
            c["shape"][k] = v

    @operation("Alterar propriedades")
    def set_properties(self, clip_id: str, props: dict[str, Any] | None = None, **meta: Any) -> dict[str, Any]:
        tr, c = self._editable(clip_id)
        self._apply_props(c, props or {})
        for k, v in meta.items():
            if v is None:
                continue
            if k == "name":
                c["name"] = str(v)[:120]
            elif k == "muted":
                c["muted"] = bool(v)
            elif k == "layer":
                c["layer"] = int(v)
            elif k == "preserve_pitch":
                c["preserve_pitch"] = bool(v)
            elif k == "blend":
                c["blend"] = _choice("blend", v, BLEND_MODES)
            elif k == "fit":
                if c["kind"] not in ("video", "image"):
                    raise EditorError("fit só vale para vídeo e imagem.")
                c["fit"] = _choice("fit", v, FIT_MODES)
            elif k in ("anim_in", "anim_out"):
                if c["kind"] not in VISUAL_KINDS:
                    raise EditorError("Animações de entrada/saída só valem para elementos visuais.")
                c[k] = _anim(v)
            elif k in ("fade_in", "fade_out", "audio_fade_in", "audio_fade_out"):
                c[k] = _range(k, v, 0, 600)
            else:
                raise EditorError(f"Propriedade desconhecida: {k}.")
        self._clamp_fades(c)
        what = ", ".join([*(props or {}), *[k for k, v in meta.items() if v is not None]])
        self._label = f"Alterar {what} de {c['name']}"
        return {**self.summary(c, tr), "props": dict(c["props"])}

    @operation("Alterar texto")
    def set_text(self, clip_id: str, style: dict[str, Any]) -> dict[str, Any]:
        tr, c = self._editable(clip_id)
        if c["kind"] != "text":
            raise EditorError(f"'{c['name']}' não é um texto.")
        self._apply_text(c, style)
        return {**self.summary(c, tr), "text": dict(c["text"])}

    def _texts(self, clip_ids: list[str]) -> list[tuple[dict, dict]]:
        out = []
        for i in clip_ids:
            tr, c = self._editable(i)
            if c["kind"] != "text":
                raise EditorError(f"'{c['name']}' ({i}) não é um texto.")
            out.append((tr, c))
        if not out:
            raise EditorError("Nenhum texto informado.")
        return out

    @operation("Alterar estilo dos textos")
    def style_texts(self, clip_ids: list[str], style: dict[str, Any] | None = None, preset: str | None = None,
                    props: dict[str, Any] | None = None, anim_in: Any = None, anim_out: Any = None) -> dict[str, Any]:
        """Aplica modelo, estilo, posição e animação a vários textos de uma vez."""
        st = dict(style or {})
        if "content" in st:
            raise EditorError("Para mudar o texto use a correção de legendas ou update_text.")
        cs = self._texts(clip_ids)
        for _, c in cs:
            if preset:
                self._apply_text(c, preset_style(preset, float(st.get("size") or c["text"]["size"])))
                c["anim_in"] = _anim(TEXT_PRESETS[preset].get("anim_in", {"type": "none"}))
                c["anim_out"] = _anim({"type": "none"})
            self._apply_text(c, st)
            self._apply_props(c, props or {})
            if anim_in:
                c["anim_in"] = _anim(anim_in)
            if anim_out:
                c["anim_out"] = _anim(anim_out)
        self._label = f"Estilo de {len(cs)} texto(s)" if len(cs) > 1 else f"Estilo de {cs[0][1]['name']}"
        return {"changed": len(cs), "text_style": {k: v for k, v in cs[0][1]["text"].items() if k != "content"},
                "anim_in": cs[0][1]["anim_in"], "anim_out": cs[0][1]["anim_out"]}

    @operation("Corrigir textos")
    def correct_texts(self, edits: list[dict[str, str]], pairs: list[tuple[str, str]] | None = None,
                      clip_ids: list[str] | None = None, whole_word: bool = True) -> dict[str, Any]:
        """edits: [{clip_id, text}] troca o texto inteiro; pairs: [(de, para)] em todos os clip_ids."""
        from ..subtitles import replace_terms
        changed = []
        for e in edits:
            _, c = self._texts([e["clip_id"]])[0]
            new = str(e["text"]).strip()
            if not new:
                raise EditorError(f"O texto de {c['id']} ficaria vazio. Para apagar a legenda use remove_clip.")
            if new != c["text"]["content"]:
                changed.append({"clip_id": c["id"], "before": c["text"]["content"], "after": new})
                self._apply_text(c, {"content": new})
        total = 0
        for i in (clip_ids or []) if pairs else []:
            _, c = self._texts([i])[0]
            new, n = replace_terms(c["text"]["content"], pairs or [], whole_word)
            total += n
            if n and new != c["text"]["content"]:
                changed.append({"clip_id": c["id"], "before": c["text"]["content"], "after": new})
                self._apply_text(c, {"content": new})
        self._label = f"Corrigir {len(changed)} legenda(s)"
        return {"changed": len(changed), "replacements": total, "changes": changed}

    @operation("Alterar forma")
    def set_shape(self, clip_id: str, shape: dict[str, Any]) -> dict[str, Any]:
        tr, c = self._editable(clip_id)
        if c["kind"] != "shape":
            raise EditorError(f"'{c['name']}' não é uma forma.")
        self._apply_shape(c, shape)
        return {**self.summary(c, tr), "shape": dict(c["shape"])}

    @operation("Mudar camada")
    def set_layer_order(self, clip_id: str, action: str, reference: str | None = None) -> dict[str, Any]:
        """front/back/forward/backward/above/below: move o elemento entre faixas de vídeo."""
        action = _choice("action", action, ("front", "back", "forward", "backward", "above", "below"))
        tr, c = self._editable(clip_id)
        if c["kind"] not in VISUAL_KINDS:
            raise EditorError("Só elementos visuais têm camada.")
        doc = self.require()
        vids = [t for t in doc["tracks"] if t["type"] == "video"]      # frente → fundo
        i = vids.index(tr)
        s, d = c["start"], c["duration"]

        def fits(t: dict) -> bool:
            return not t["locked"] and not self._overlaps(t, s, d, c["id"])

        if action in ("above", "below"):
            if not reference:
                raise EditorError("Informe reference_clip_id para usar 'above' ou 'below'.")
            rt, _ = self.clip(reference)
            if rt["type"] != "video":
                raise EditorError("A referência precisa ser um elemento visual.")
            j = vids.index(rt)
            if (action == "above" and i < j) or (action == "below" and i > j):
                return {**self.summary(c, tr), "changed": False}
            cand = vids[j - 1] if action == "above" and j > 0 else vids[j + 1] if action == "below" and j + 1 < len(
                vids) else None
            pos = j if action == "above" else j + 1
        elif action == "front":
            busy = [k for k, t in enumerate(vids) if self._overlaps(t, s, d, c["id"])]
            if not busy or i < min(busy):
                return {**self.summary(c, tr), "changed": False}
            pos = min(busy)
            cand = next((vids[k] for k in range(pos - 1, -1, -1) if fits(vids[k])), None)
            pos = 0 if cand is None else pos
        elif action == "back":
            busy = [k for k, t in enumerate(vids) if self._overlaps(t, s, d, c["id"])]
            if not busy or i > max(busy):
                return {**self.summary(c, tr), "changed": False}
            pos = max(busy) + 1
            cand = next((vids[k] for k in range(pos, len(vids)) if fits(vids[k])), None)
            pos = len(vids) if cand is None else pos
        else:
            step = -1 if action == "forward" else 1
            ks = range(i + step, -1 if step < 0 else len(vids), step)
            busy = next((k for k in ks if self._overlaps(vids[k], s, d, c["id"])), None)
            if busy is None:
                return {**self.summary(c, tr), "changed": False}
            pos = busy if step < 0 else busy + 1
            k = busy + step
            cand = vids[k] if 0 <= k < len(vids) else None
        if cand is None or not fits(cand):
            cand = self._insert_track("video", pos)
        tr["clips"].remove(c)
        cand["clips"].append(c)
        self._label = f"Mudar camada de {c['name']} para {cand['id']}"
        return {**self.summary(c, cand), "changed": True}

    # ------------------------------------------------------------ keyframes
    def _kf_prop(self, c: dict, prop: str) -> tuple[float, float, str]:
        if "." in prop:
            fid, _, pname = prop.partition(".")
            fx = next((f for f in c["effects"] if f["id"] == fid), None)
            sp = catalog.spec(fx["type"])["params"].get(pname) if fx else None
            if not sp or isinstance(sp[0], str):
                raise EditorError(f"'{prop}' não é um parâmetro animável de efeito deste elemento.")
            if catalog.effect_kind(fx["type"]) == "audio":
                raise EditorError("Parâmetros de efeitos de áudio não são animáveis (use volume).")
            return sp[1], sp[2], pname
        if prop not in ANIMATABLE:
            raise EditorError(f"Propriedade não animável: '{prop}'. Animáveis: {', '.join(ANIMATABLE)} ou "
                              "'ID_DO_EFEITO.parametro'.")
        if prop in ("volume", "pan", "speed"):
            if c["kind"] not in ("video", "audio"):
                raise EditorError(f"'{prop}' só vale para vídeo e áudio.")
        elif c["kind"] == "audio":
            raise EditorError(f"'{prop}' não se aplica a áudio.")
        _, lo, hi, _ = ANIMATABLE[prop]
        return lo, hi, prop

    def _add_kf(self, c: dict, prop: str, t: float, value: float, ease: str | None) -> dict[str, Any]:
        lo, hi, _ = self._kf_prop(c, prop)
        value = _range(prop, value, lo, hi)
        if not -EPS <= t <= c["duration"] + 0.05:
            raise EditorError(f"O tempo {t:.3f}s (relativo ao elemento) está fora da duração de {c['duration']:.3f}s.")
        kfs = c["keyframes"].setdefault(prop, [])
        for k in kfs:
            if abs(k["t"] - t) < 1e-3:
                k["value"] = value
                if ease is not None:
                    k["ease"] = normalize_ease(ease)
                return k
        k = {"id": new_id("kf"), "t": round(t, 6), "value": value, "ease": normalize_ease(ease)}
        kfs.append(k)
        kfs.sort(key=lambda x: x["t"])
        return k

    @operation("Adicionar keyframe")
    def add_keyframe(self, clip_id: str, prop: str, time: float, value: float, ease: str | None = None) -> dict[str, Any]:
        """time em segundos da timeline."""
        _, c = self._editable(clip_id)
        k = self._add_kf(c, prop, _time("time", time) - c["start"], value, ease)
        self._label = f"Keyframe de {prop} em {c['name']}"
        return {"clip_id": clip_id, "property": prop, "keyframe_id": k["id"], "time": round(c["start"] + k["t"], 4),
                "value": k["value"], "ease": k["ease"]}

    def subtitle_ids(self, track_id: str | None = None) -> list[str]:
        """Legendas da timeline (de uma faixa ou de todas), em ordem de tempo."""
        tid = self.track(track_id)["id"] if track_id else None
        cs = [c for tr in self.require()["tracks"] if tid is None or tr["id"] == tid for c in tr["clips"]
              if c["kind"] == "text" and c.get("subtitle")]
        return [c["id"] for c in sorted(cs, key=lambda c: c["start"])]

    def _find_kf(self, c: dict, kid: str) -> tuple[str, dict]:
        for p, kfs in c["keyframes"].items():
            for k in kfs:
                if k["id"] == kid:
                    return p, k
        raise EditorError(f"Keyframe '{kid}' não encontrado em {c['id']}. Use get_clip_info para listar.")

    @operation("Alterar keyframe")
    def update_keyframe(self, clip_id: str, keyframe_id: str, time: float | None = None, value: float | None = None,
                        ease: str | None = None) -> dict[str, Any]:
        _, c = self._editable(clip_id)
        p, k = self._find_kf(c, keyframe_id)
        lo, hi, _ = self._kf_prop(c, p)
        if value is not None:
            k["value"] = _range(p, value, lo, hi)
        if ease is not None:
            k["ease"] = normalize_ease(ease)
        if time is not None:
            t = time - c["start"]
            if not -EPS <= t <= c["duration"] + 0.05:
                raise EditorError("O novo tempo fica fora do elemento.")
            if any(o is not k and abs(o["t"] - t) < 1e-3 for o in c["keyframes"][p]):
                raise EditorError("Já existe um keyframe desta propriedade nesse tempo.")
            k["t"] = round(max(0.0, t), 6)
            c["keyframes"][p].sort(key=lambda x: x["t"])
        return {"clip_id": clip_id, "property": p, "keyframe_id": k["id"], "time": round(c["start"] + k["t"], 4),
                "value": k["value"], "ease": k["ease"]}

    @operation("Remover keyframe")
    def remove_keyframes(self, clip_id: str, keyframe_id: str | None = None, prop: str | None = None) -> dict[str, Any]:
        """Remove um keyframe, ou todos os de uma propriedade (o valor atual do primeiro vira fixo)."""
        _, c = self._editable(clip_id)
        if keyframe_id:
            p, k = self._find_kf(c, keyframe_id)
            c["keyframes"][p].remove(k)
            if not c["keyframes"][p]:
                self._freeze(c, p, k["value"])
            return {"removed": 1, "property": p}
        if not prop or prop not in c["keyframes"]:
            raise EditorError(f"Informe keyframe_id ou property. Propriedades animadas: "
                              f"{', '.join(c['keyframes']) or 'nenhuma'}.")
        n = len(c["keyframes"][prop])
        self._freeze(c, prop, value_at(c, prop, 0.0))
        return {"removed": n, "property": prop}

    @staticmethod
    def _freeze(c: dict, prop: str, value: float) -> None:
        c["keyframes"].pop(prop, None)
        if prop == "speed":
            c["speed"] = value
        elif "." in prop:
            fid, _, pn = prop.partition(".")
            for f in c["effects"]:
                if f["id"] == fid:
                    f["params"][pn] = value
        else:
            c["props"][prop] = value

    @operation("Animar")
    def animate(self, clip_id: str, channels: dict[str, tuple[float | None, float]], start: float, duration: float,
                ease: str = "ease_in_out") -> dict[str, Any]:
        """Anima propriedades de um valor inicial (None = valor atual) até o final. start na timeline."""
        _, c = self._editable(clip_id)
        t0 = _time("start", start) - c["start"]
        if t0 < -EPS:
            raise EditorError(f"A animação começa antes do elemento, que entra em {fmt_time(c['start'])}.")
        if duration <= 0:
            raise EditorError("A duração da animação deve ser maior que zero.")
        t0 = max(0.0, t0)
        t1 = t0 + duration
        if t1 > c["duration"] + 0.05:
            raise EditorError(f"A animação termina em {fmt_time(c['start'] + t1)}, depois do fim do elemento "
                              f"({fmt_time(c['start'] + c['duration'])}). Diminua a duração ou estenda o elemento.")
        ease = normalize_ease(ease)
        made = {}
        for p, (a, b) in channels.items():
            self._kf_prop(c, p)
            if a is None:
                a = value_at(c, p, t0, ANIMATABLE.get(p, (0,))[0])
            kfs = c["keyframes"].get(p)
            if kfs:
                c["keyframes"][p] = [k for k in kfs if k["t"] < t0 - 1e-3 or k["t"] > t1 + 1e-3]
            k0 = self._add_kf(c, p, t0, a, ease)
            k1 = self._add_kf(c, p, min(t1, c["duration"]), b, None)
            made[p] = {"from": a, "to": b, "keyframe_ids": [k0["id"], k1["id"]]}
        self._label = f"Animar {', '.join(channels)} de {c['name']}"
        return {"clip_id": clip_id, "start": round(c["start"] + t0, 4), "end": round(c["start"] + t1, 4), "ease": ease,
                "properties": made}

    # ------------------------------------------------------------ efeitos, fades e transições
    @operation("Aplicar efeito")
    def add_effect(self, clip_id: str, etype: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        _, c = self._editable(clip_id)
        kind = catalog.effect_kind(etype)
        if kind == "audio" and c["kind"] not in ("video", "audio"):
            raise EditorError("Efeitos de áudio só valem para vídeo e áudio.")
        if kind == "video" and c["kind"] == "audio":
            raise EditorError(f"'{etype}' é um efeito visual e não se aplica a áudio.")
        fx = {"id": new_id("fx"), "type": etype, "enabled": True, "params": catalog.validate_params(etype, params)}
        if "color" in fx["params"]:
            fx["params"]["color"] = _color(fx["params"]["color"])
        c["effects"].append(fx)
        self._label = f"Efeito {catalog.spec(etype)['label']} em {c['name']}"
        return {"clip_id": clip_id, "effect_id": fx["id"], "type": etype, "params": fx["params"]}

    @operation("Ajustar efeito")
    def update_effect(self, clip_id: str, effect_id: str, params: dict[str, Any] | None = None,
                      enabled: bool | None = None) -> dict[str, Any]:
        _, c = self._editable(clip_id)
        fx = self._fx(c, effect_id)
        fx["params"] = catalog.validate_params(fx["type"], params, fx["params"])
        if "color" in fx["params"]:
            fx["params"]["color"] = _color(fx["params"]["color"])
        if fx["type"] in catalog.BEAT_EFFECTS and "amount" in (params or {}):      # vale só em um trecho: muda a força ali, sem mexer no trecho
            for k in c["keyframes"].get(f"{effect_id}.amount", ()):
                if k["value"] > 0:
                    k["value"] = max(1e-4, fx["params"]["amount"])
        if enabled is not None:
            fx["enabled"] = bool(enabled)
        return {"clip_id": clip_id, **copy.deepcopy(fx)}

    @staticmethod
    def _fx(c: dict, effect_id: str) -> dict:
        for f in c["effects"]:
            if f["id"] == effect_id:
                return f
        have = ", ".join(f"{f['id']} ({f['type']})" for f in c["effects"]) or "nenhum"
        raise EditorError(f"Efeito '{effect_id}' não encontrado neste elemento. Efeitos: {have}.")

    @operation("Remover efeito")
    def remove_effect(self, clip_id: str, effect_id: str) -> dict[str, Any]:
        _, c = self._editable(clip_id)
        fx = self._fx(c, effect_id)
        c["effects"].remove(fx)
        for k in [k for k in c["keyframes"] if k.startswith(effect_id + ".")]:
            del c["keyframes"][k]
        return {"removed_effect": effect_id, "type": fx["type"]}

    @staticmethod
    def _fx_span(c: dict, fx: dict) -> tuple[float, float]:
        """Parte do elemento em que a força do efeito não é zero."""
        ks = c["keyframes"].get(f"{fx['id']}.amount")
        if not ks:
            return 0.0, c["duration"]
        on = [i for i, k in enumerate(ks) if k["value"] > 0]
        if not on:
            return 0.0, 0.0
        i, j = on[0], on[-1]
        return (0.0 if i == 0 else ks[i]["t"]), (ks[j + 1]["t"] if j + 1 < len(ks) else c["duration"])

    @operation("Efeito no ritmo")
    def add_beat_effects(self, effects: list[dict[str, Any]], clip_ids: list[str] | None = None, start: float | None = None,
                         end: float | None = None) -> dict[str, Any]:
        """Aplica efeitos de batida a vários elementos, ou só entre start e end. Um igual no mesmo pedaço é substituído."""
        from . import sync
        doc = self.require()
        a, b = _time("start", start) if start is not None else 0.0, _time("end", end) if end is not None else 1e9
        if b <= a:
            raise EditorError("O fim do trecho precisa vir depois do começo.")
        for e in effects:
            if e["type"] not in catalog.BEAT_EFFECTS:
                raise EditorError(f"'{e['type']}' não é um efeito de batida. Use: {', '.join(catalog.BEAT_EFFECTS)}.")
        cs = [self._editable(i)[1] for i in clip_ids] if clip_ids else [self._editable(c["id"])[1] for c in sync.main_visuals(doc, a, b)]
        cs = [c for c in cs if c["kind"] in VISUAL_KINDS and c["start"] < b - 1e-3 and c["start"] + c["duration"] > a + 1e-3]
        if not cs:
            raise EditorError("Nenhuma imagem, vídeo ou texto nesse trecho.")
        out, replaced = [], 0
        for c in cs:
            t0, t1 = max(0.0, a - c["start"]), min(c["duration"], b - c["start"])
            for e in effects:
                for old in [f for f in c["effects"] if f["type"] == e["type"]]:
                    x, y = self._fx_span(c, old)
                    if x < t1 - 1e-3 and y > t0 + 1e-3:
                        self.remove_effect(c["id"], old["id"])
                        replaced += 1
                fid = self.add_effect(c["id"], e["type"], e.get("params"))["effect_id"]
                amt, key = self._fx(c, fid)["params"]["amount"], f"{fid}.amount"
                if t0 > 1e-3:
                    self._add_kf(c, key, 0.0, 0.0, "hold")
                if t0 > 1e-3 or t1 < c["duration"] - 1e-3:
                    self._add_kf(c, key, t0, amt, "hold")
                if t1 < c["duration"] - 1e-3:
                    self._add_kf(c, key, t1, 0.0, "hold")
                out.append({"clip_id": c["id"], "effect_id": fid, "type": e["type"], "from": round(c["start"] + t0, 3), "to": round(c["start"] + t1, 3)})
        self._label = f"{', '.join(catalog.spec(e['type'])['label'] for e in effects)} no ritmo em {len(cs)} elemento(s)"
        return {"applied": out, "replaced": replaced}

    @operation("Tirar efeitos de batida")
    def remove_beat_effects(self, clip_ids: list[str] | None = None, types: list[str] | None = None) -> dict[str, Any]:
        ids = clip_ids or [c["id"] for tr in self.require()["tracks"] if not tr["locked"] for c in tr["clips"]]
        n = 0
        for i in ids:
            _, c = self._editable(i)
            for f in [f for f in c["effects"] if f["type"] in catalog.BEAT_EFFECTS and (not types or f["type"] in types)]:
                self.remove_effect(i, f["id"])
                n += 1
        if not n:
            raise EditorError("Não há efeitos de batida para tirar aqui.")
        self._label = f"Tirar {n} efeito(s) de batida"
        return {"removed": n}

    def _clamp_fades(self, c: dict) -> None:
        for a, b in (("fade_in", "fade_out"), ("audio_fade_in", "audio_fade_out")):
            c[a] = min(c[a], c["duration"])
            c[b] = min(c[b], c["duration"])

    @operation("Aplicar fade")
    def set_fade(self, clip_id: str, fade_in: float | None = None, fade_out: float | None = None,
                 target: str = "both") -> dict[str, Any]:
        tr, c = self._editable(clip_id)
        target = _choice("target", target, ("video", "audio", "both"))
        vis, aud = c["kind"] in VISUAL_KINDS, c["kind"] in ("video", "audio")
        for name, v in (("fade_in", fade_in), ("fade_out", fade_out)):
            if v is None:
                continue
            v = _range(name, v, 0, 600)
            if v > c["duration"] + EPS:
                raise EditorError(f"{name}={v}s é maior que o elemento ({c['duration']:.2f}s).")
            if target in ("video", "both") and vis:
                c[name] = v
            if target in ("audio", "both") and aud:
                c["audio_" + name] = v
        self._label = f"Fade em {c['name']}"
        return {**self.summary(c, tr), **{k: c[k] for k in ("fade_in", "fade_out", "audio_fade_in", "audio_fade_out")}}

    @operation("Aplicar transição")
    def add_transition(self, from_clip: str, to_clip: str | None = None, ttype: str = "crossfade",
                       duration: float = 1.0) -> dict[str, Any]:
        ttype = _choice("type", ttype, TRANSITIONS)
        duration = _range("duration", duration, 0.05, 10)
        tr, a = self._editable(from_clip)
        end = a["start"] + a["duration"]
        if to_clip is None:
            nxt = [c for c in tr["clips"] if c["start"] >= end - 0.05 and c["id"] != a["id"]]
            if not nxt:
                raise EditorError(f"Não há elemento depois de '{a['name']}' na faixa {tr['id']}. "
                                  "Para terminar suavemente use set_fade.")
            b = nxt[0]
        else:
            tb, b = self._editable(to_clip)
            if tb["id"] != tr["id"]:
                raise EditorError(f"Os dois elementos precisam estar na mesma faixa ({tr['id']} e {tb['id']}).")
            if b["start"] < a["start"]:
                a, b = b, a
                end = a["start"] + a["duration"]
        gap = b["start"] - end
        if abs(gap) >= 0.05:
            raise EditorError(f"Há {gap:.3f}s de espaço entre os dois elementos. Encoste-os com "
                              f"move_clip('{b['id']}', start={end:.4f}) e tente de novo.")
        lim = 2 * min(a["duration"], b["duration"])
        if duration > lim:
            raise EditorError(f"A transição pode ter no máximo {lim:.2f}s com estes elementos.")
        doc = self.require()
        doc["transitions"] = [t for t in doc["transitions"]
                              if not (t["from_clip"] == a["id"] and t["to_clip"] == b["id"])]
        t = {"id": new_id("tr"), "track_id": tr["id"], "from_clip": a["id"], "to_clip": b["id"], "type": ttype,
             "duration": duration}
        doc["transitions"].append(t)
        self._label = f"Transição {TRANSITIONS[ttype]}"
        cut = b["start"]
        return {"transition_id": t["id"], "type": ttype, "duration": duration, "from_clip": a["id"], "to_clip": b["id"],
                "start": round(cut - duration / 2, 4), "end": round(cut + duration / 2, 4)}

    @operation("Alterar transição")
    def update_transition(self, transition_id: str, ttype: str | None = None, duration: float | None = None,
                          ) -> dict[str, Any]:
        for t in self.require()["transitions"]:
            if t["id"] == transition_id:
                if ttype:
                    t["type"] = _choice("type", ttype, TRANSITIONS)
                if duration is not None:
                    t["duration"] = _range("duration", duration, 0.05, 10)
                return dict(t)
        raise EditorError(f"Transição '{transition_id}' não encontrada.")

    @operation("Remover transição")
    def remove_transition(self, transition_id: str) -> dict[str, Any]:
        doc = self.require()
        n = [t for t in doc["transitions"] if t["id"] != transition_id]
        if len(n) == len(doc["transitions"]):
            raise EditorError(f"Transição '{transition_id}' não encontrada.")
        doc["transitions"] = n
        return {"removed_transition": transition_id}

    @operation("Separar áudio do vídeo")
    def extract_audio(self, clip_id: str, mute_original: bool = True, track_id: str | None = None) -> dict[str, Any]:
        tr, c = self._editable(clip_id)
        if c["kind"] != "video":
            raise EditorError("extract_audio só vale para vídeos.")
        a = self.asset(c["asset_id"])
        if not a.get("has_audio"):
            raise EditorError(f"'{a['name']}' não tem áudio.")
        n = new_clip("audio", f"Áudio de {c['name']}"[:120], c["start"], c["duration"], asset_id=c["asset_id"],
                     source_in=c["source_in"], speed=c["speed"], reverse=c["reverse"],
                     preserve_pitch=c["preserve_pitch"], audio_fade_in=c["audio_fade_in"],
                     audio_fade_out=c["audio_fade_out"])
        for p in ("volume", "pan"):
            n["props"][p] = c["props"][p]
        for p in ("volume", "pan", "speed"):
            if p in c["keyframes"]:
                n["keyframes"][p] = [{**k, "id": new_id("kf")} for k in c["keyframes"][p]]
        n["effects"] = [{**copy.deepcopy(f), "id": new_id("fx")} for f in c["effects"]
                        if catalog.effect_kind(f["type"]) == "audio"]
        if mute_original:
            c["muted"] = True
        d = self._place("audio", n, track_id, "new_track")
        return {**self.summary(n, d), "original_muted": c["muted"], "source_clip": clip_id}

    # ------------------------------------------------------------ marcadores
    @operation("Adicionar marcador")
    def add_marker(self, time: float, label: str = "", color: str = "#f2a93b") -> dict[str, Any]:
        m = {"id": new_id("mk"), "time": _time("time", time), "label": str(label)[:120], "color": _color(color)}
        self.require()["markers"].append(m)
        self.require()["markers"].sort(key=lambda x: x["time"])
        return m

    @operation("Remover marcador")
    def remove_marker(self, marker_id: str) -> dict[str, Any]:
        doc = self.require()
        n = [m for m in doc["markers"] if m["id"] != marker_id]
        if len(n) == len(doc["markers"]):
            raise EditorError(f"Marcador '{marker_id}' não encontrado.")
        doc["markers"] = n
        return {"removed_marker": marker_id}

    # ------------------------------------------------------------ partes para o usuário verificar
    @operation("Pedir para verificar")
    def request_reviews(self, parts: list[dict[str, Any]], by: str = "IA") -> list[dict[str, Any]]:
        """Marca trechos que o usuário precisa olhar. Com id, refaz o pedido (depois de corrigir, por exemplo)."""
        doc = self.require()
        end = doc_duration(doc)
        rs, out = doc.setdefault("reviews", []), []
        for p in parts:
            a, b = _time("start", p["start"]), _time("end", p["end"])
            if b <= a:
                raise EditorError("O fim da parte precisa vir depois do começo.")
            if a >= end:
                raise EditorError(f"A parte começa em {fmt_time(a)}, depois do fim do vídeo ({fmt_time(end)}).")
            msg = str(p.get("message") or "").strip()[:400]
            r = {"id": new_id("rv"), "start": a, "end": min(b, end), "message": msg, "by": str(by)[:40], "status": "pendente", "answer": "", "created": now_iso()}
            if p.get("id"):
                old = self._review(p["id"])
                r["id"] = old["id"]
                rs[rs.index(old)] = r
            else:
                rs.append(r)
            out.append(copy.deepcopy(r))
        done = [r for r in rs if r["status"] == "aprovado"]
        for r in done[:-30]:
            rs.remove(r)
        rs.sort(key=lambda r: r["start"])
        self._label = f"{by} pediu para verificar {len(parts)} parte(s)"
        return out

    def _review(self, rid: str) -> dict[str, Any]:
        for r in self.require().get("reviews", []):
            if r["id"] == rid:
                return r
        raise EditorError(f"Pedido de verificação '{rid}' não encontrado. Use get_reviews.")

    @operation("Responder verificação")
    def answer_review(self, review_id: str, ok: bool, answer: str = "") -> dict[str, Any]:
        r = self._review(review_id)
        r["status"], r["answer"] = "aprovado" if ok else "mudar", str(answer).strip()[:2000]
        self._label = "Parte verificada: está bom" if ok else "Parte verificada: pedir mudança"
        return copy.deepcopy(r)

    @operation("Tirar pedidos de verificação")
    def remove_reviews(self, ids: list[str] | None = None) -> dict[str, Any]:
        doc = self.require()
        for i in ids or ():
            self._review(i)
        n = len(doc.get("reviews", []))
        doc["reviews"] = [r for r in doc.get("reviews", []) if ids and r["id"] not in ids]
        return {"removed": n - len(doc["reviews"])}


# ---------------------------------------------------------------- validações
def _range(name: str, v: Any, lo: float, hi: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise EditorError(f"'{name}' deve ser um número (recebido {v!r}).") from None
    if f != f or not lo <= f <= hi:
        raise EditorError(f"'{name}' deve ficar entre {lo:g} e {hi:g} (recebido {v}).")
    return f


def _time(name: str, v: Any) -> float:
    f = _range(name, v, -EPS, 360000)
    return max(0.0, f)


def _dur(v: Any) -> float:
    return _range("duration", v, MIN_DUR, 360000)


def _choice(name: str, v: Any, options: Any) -> str:
    if v not in options:
        raise EditorError(f"'{name}' deve ser um de: {', '.join(options)} (recebido {v!r}).")
    return v


_NAMED = {"white": "#ffffff", "black": "#000000", "red": "#ff0000", "green": "#00ff00", "blue": "#0000ff",
          "yellow": "#ffff00", "orange": "#ff8800", "purple": "#8000ff", "pink": "#ff66aa", "gray": "#808080",
          "cyan": "#00ffff", "branco": "#ffffff", "preto": "#000000", "vermelho": "#ff0000", "verde": "#00ff00",
          "azul": "#0000ff", "amarelo": "#ffff00", "laranja": "#ff8800", "roxo": "#8000ff", "rosa": "#ff66aa",
          "cinza": "#808080", "ciano": "#00ffff"}


def _color(v: Any) -> str:
    s = str(v).strip().lower()
    s = _NAMED.get(s, s)
    h = s.lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    if len(h) != 6 or any(ch not in "0123456789abcdef" for ch in h):
        raise EditorError(f"Cor inválida: {v!r}. Use o formato #RRGGBB, por exemplo #ffcc00.")
    return "#" + h


def _anim(a: Any) -> dict[str, Any]:
    if isinstance(a, str):
        a = {"type": a}
    return {"type": _choice("animação", a.get("type", "none"), ANIMATIONS),
            "duration": _range("duração da animação", a.get("duration", 0.5), 0.05, 30)}
