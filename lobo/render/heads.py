"""Começo de cada trecho de vídeo já decodificado, para os cortes não travarem na pré-visualização.

Vídeos da internet só têm pontos de entrada a cada vários segundos: começar no meio exige decodificar centenas de
quadros. Aqui isso é feito antes, em segundo plano, e guardado em cache/previa. Só vale durante a reprodução; parado,
capturando ou exportando, o quadro vem sempre do arquivo original.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from ..core.anim import source_time
from ..media.decoder import ReaderPool

HEAD = 1.2                    # segundos guardados de cada trecho
TAIL = 0.8                    # se sobrar menos que isto, guarda o trecho inteiro
MAX_H = 720
DISK = 400 * 1048576
MIN_FREE = 1500 * 1048576


def visible_span(doc: dict[str, Any], c: dict[str, Any]) -> tuple[float, float]:
    """Quando o elemento aparece na timeline, contando as transições que passam das bordas."""
    a, b = c["start"], c["start"] + c["duration"]
    for tr in doc["transitions"]:
        if tr["to_clip"] == c["id"]:
            a = min(a, c["start"] - tr["duration"] / 2)
        if tr["from_clip"] == c["id"]:
            b = max(b, c["start"] + c["duration"] + tr["duration"] / 2)
    return a, b


def video_clips(doc: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for tr in doc["tracks"] if tr["type"] == "video" and not tr["hidden"] for c in tr["clips"] if c["kind"] == "video"]


def clamp_source(c: dict[str, Any], a: dict[str, Any], t: float) -> float:
    return min(max(0.0, source_time(c, t)), max(0.0, (a.get("duration") or 0) - 0.5 / max(1, a.get("fps") or 30)))


class Plan:
    """O que guardar de um trecho: do quadro g0 da timeline em diante, n quadros."""

    def __init__(self, doc: dict[str, Any], c: dict[str, Any]) -> None:
        fps = doc["settings"]["fps"]
        a, b = visible_span(doc, c)
        self.fps, self.g0 = fps, math.ceil(max(0.0, a) * fps - 1e-6)
        total = max(0, math.ceil(b * fps - 1e-6) - self.g0)
        self.whole = total <= (HEAD + TAIL) * fps
        self.n = total if self.whole else round(HEAD * fps)
        self.off = self.g0 / fps - c["start"]
        k = [c["asset_id"], round(c["source_in"], 5), c["speed"], c["reverse"], c["keyframes"].get("speed"), round(self.off, 4), self.n, fps,
             round(c["duration"], 4) if c["reverse"] else 0, MAX_H]
        self.key = hashlib.sha1(json.dumps(k, sort_keys=True).encode()).hexdigest()[:20]

    def local(self, i: int) -> float:
        return self.off + i / self.fps + 1e-6


class HeadCache:
    def __init__(self, folder: Path, media_path: Any) -> None:
        self.dir = Path(folder) / "cache" / "previa"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = media_path
        self._mem: OrderedDict[str, tuple[np.ndarray, np.ndarray, bytes]] = OrderedDict()
        self._last: tuple[Any, np.ndarray] | None = None
        self._lock = threading.Lock()
        self._cv = threading.Condition()
        self._plans: dict[str, Plan] = {}
        self._doc: Any = None
        self._pos = lambda: 0.0
        self._quit = self._busy = False
        self._bad: set[str] = set()
        threading.Thread(target=self._loop, daemon=True, name="previa-cortes").start()

    # ------------------------------------------------------------ uso durante a reprodução
    def plan(self, clip_id: str) -> Plan | None:
        return self._plans.get(clip_id)

    def ready(self, clip_id: str) -> Plan | None:
        """Plano do trecho, se os quadros dele já estiverem guardados."""
        p = self._plans.get(clip_id)
        return p if p and (p.key in self._mem or (self.dir / p.key).exists()) else None

    def load(self, key: str) -> tuple[np.ndarray, np.ndarray, bytes] | None:
        with self._lock:
            m = self._mem.get(key)
            if m:
                self._mem.move_to_end(key)
                return m
        try:
            raw = (self.dir / key).read_bytes()
            n = int.from_bytes(raw[:4], "little")
            idx = np.frombuffer(raw, np.int32, n, 4)
            m0 = int(idx.max()) + 2
            pos = np.frombuffer(raw, np.int64, m0, 4 + 4 * n)
            m = (idx, pos, raw)
        except (OSError, ValueError):
            return None
        with self._lock:
            self._mem[key] = m
            while sum(len(x[2]) for x in self._mem.values()) > 48 * 1048576 and len(self._mem) > 2:
                self._mem.popitem(last=False)
        return m

    def get(self, c: dict[str, Any], t: float, w: int, h: int) -> np.ndarray | None:
        """Quadro do trecho no instante t (relativo ao clipe), ou None se não estiver guardado."""
        p = self._plans.get(c["id"])
        if not p:
            return None
        i = round((t - p.off) * p.fps)
        if not 0 <= i < p.n:
            return None
        m = self.load(p.key)
        if not m:
            return None
        idx, pos, raw = m
        j = int(idx[i])
        k = (p.key, j, w, h)
        if self._last and self._last[0] == k:
            return self._last[1]
        im = cv2.imdecode(np.frombuffer(raw, np.uint8, int(pos[j + 1] - pos[j]), int(pos[j])), cv2.IMREAD_COLOR)
        if im is None:
            return None
        if im.shape[1] != w or im.shape[0] != h:
            im = cv2.resize(im, (w, h), interpolation=cv2.INTER_AREA if w < im.shape[1] else cv2.INTER_LINEAR)
        out = cv2.cvtColor(im, cv2.COLOR_BGR2BGRA)
        self._last = (k, out)
        return out

    # ------------------------------------------------------------ preparo
    def update(self, doc: Any, pos: Any) -> None:
        with self._cv:
            self._doc, self._pos = doc, pos
            self._plans = {c["id"]: Plan(doc, c) for c in video_clips(doc) if c.get("asset_id") in doc["assets"]} if doc else {}
            self._busy = True
            self._cv.notify_all()

    def idle(self) -> bool:
        return not self._busy

    def close(self) -> None:
        with self._cv:
            self._quit = True
            self._cv.notify_all()

    def _todo(self, doc: Any) -> list[tuple[dict[str, Any], Plan]]:
        now = self._pos()
        out = [(c, p) for c in video_clips(doc) if (p := self._plans.get(c["id"])) and p.key not in self._bad and not (self.dir / p.key).exists()]
        ahead = [x for x in out if x[0]["start"] >= now + 0.3]             # primeiro o que ainda vai tocar
        return sorted(ahead, key=lambda x: x[0]["start"]) + sorted((x for x in out if x[0]["start"] < now + 0.3), key=lambda x: x[0]["start"])

    def _loop(self) -> None:
        seen: Any = None
        pool: ReaderPool | None = None
        while not self._quit:
            with self._cv:
                while self._doc is seen and not self._quit:
                    self._cv.wait(1.0)
                doc = self._doc
            if self._quit:
                break
            time.sleep(0.4)                                                # espera a edição assentar
            if doc is not self._doc:
                continue
            try:
                while not self._quit and doc is self._doc and (todo := self._todo(doc) if doc else []):
                    if not self._room({p.key for p in self._plans.values()}):
                        break
                    pool = pool or ReaderPool(2, 3)
                    c, p = todo[0]
                    try:
                        self._build(pool, doc, c, p)
                    except Exception as e:
                        self._bad.add(p.key)
                        print("prévia do corte:", e)
            finally:
                if pool:
                    pool.close()
                    pool = None
            if doc is self._doc:
                seen, self._busy = doc, False

    def _build(self, pool: ReaderPool, doc: dict[str, Any], c: dict[str, Any], p: Plan) -> None:
        a = doc["assets"][c["asset_id"]]
        path = self.path(a)
        r = pool.get("previa", path)
        w, h = a["width"], a["height"]
        k = min(1.0, MAX_H / min(w, h))
        w, h = max(2, round(w * k)), max(2, round(h * k))
        if r.has_alpha:                                                    # JPEG não guarda transparência
            self._bad.add(p.key)
            return
        order = sorted(range(p.n), key=lambda i: clamp_source(c, a, p.local(i)))      # reverso: decodifica para a frente
        idx, blobs, last = np.zeros(p.n, np.int32), [], None
        for i in order:
            if self._quit or doc is not self._doc:
                return
            im = r.get(clamp_source(c, a, p.local(i)), w, h)
            if im is None:
                raise RuntimeError("quadro não lido")
            if im is not last:
                blobs.append(cv2.imencode(".jpg", cv2.cvtColor(im, cv2.COLOR_BGRA2BGR), [cv2.IMWRITE_JPEG_QUALITY, 82])[1].tobytes())
                last = im
            idx[i] = len(blobs) - 1
        pos = np.cumsum([4 + 4 * p.n + 8 * (len(blobs) + 1)] + [len(b) for b in blobs]).astype(np.int64)
        tmp = self.dir / (p.key + ".tmp")
        tmp.write_bytes(p.n.to_bytes(4, "little") + idx.tobytes() + pos.tobytes() + b"".join(blobs))
        os.replace(tmp, self.dir / p.key)

    def _room(self, wanted: set[str]) -> bool:
        """Mantém a pasta pequena: apaga primeiro o que não é mais usado."""
        fs = []
        for f in self.dir.iterdir():
            try:
                s = f.stat()
                fs.append((f.name in wanted, s.st_mtime, s.st_size, f))
            except OSError:
                pass
        total = sum(x[2] for x in fs)
        for used, _, size, f in sorted(fs, key=lambda x: x[:2]):
            if total <= DISK * 0.9 or used:
                break
            f.unlink(missing_ok=True)
            total -= size
        return total < DISK and shutil.disk_usage(self.dir).free > MIN_FREE
