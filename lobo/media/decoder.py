"""Leitura de quadros de vídeo por tempo, com busca precisa e avanço sequencial rápido."""
from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

import av
import cv2
import numpy as np
from av.video.reformatter import VideoReformatter

from .probe import container_start, frame_rotation, premultiply


class VideoReader:
    """Um decodificador posicionado; get(t) devolve o quadro visível no tempo t (BGRA pré-multiplicado)."""

    def __init__(self, path: str | Path, threads: int = 0) -> None:
        self.c = av.open(str(path))
        self.s = next(s for s in self.c.streams.video if not (int(s.disposition) & 1024))
        self.s.cctx.thread_type = "AUTO"
        if threads:
            self.s.codec_context.thread_count = threads
        self.base = container_start(self.c)
        self.tb = float(self.s.time_base)
        self.fps = float(self.s.average_rate or 30)
        self.has_alpha = "a" in (self.s.codec_context.pix_fmt or "")[:4] and \
            (self.s.codec_context.pix_fmt or "").startswith(("yuva", "rgba", "bgra", "argb", "abgr", "gbra", "pal8"))
        self.reformat = VideoReformatter()
        self.cur: Any = None            # quadro com pts <= t
        self.nxt: Any = None            # próximo quadro
        self.it: Any = None
        self.eof = False
        self._conv_key: Any = None
        self._conv: np.ndarray | None = None
        self.lock = threading.Lock()

    def _t(self, f: Any) -> float:
        return (f.pts * float(f.time_base) if f.pts is not None else 0.0) - self.base

    def _next(self) -> Any:
        try:
            return next(self.it)
        except (StopIteration, av.error.EOFError):
            self.eof = True
        except av.error.FFmpegError:
            self.eof = True
        return None

    def _seek(self, t: float) -> None:
        back = 0.0
        for _ in range(4):
            target = max(0.0, t - back)
            try:
                self.c.seek(int((target + self.base) / self.tb), stream=self.s, backward=True, any_frame=False)
            except av.error.FFmpegError:
                self.c.seek(0)
            self.it = self.c.decode(self.s)
            self.eof = False
            self.cur, self.nxt = None, self._next()
            if self.nxt is None or self._t(self.nxt) <= t + 1e-4 or target <= 0:
                return
            back = back * 2 + 2.0           # o índice caiu depois do ponto pedido: volta mais

    def _hurry(self, t: float) -> None:
        """Do ponto de entrada até perto do alvo, pula os quadros de que nenhum outro depende."""
        stop = t - max(0.45, 12 / max(1.0, self.fps))
        if self.nxt is None or self._t(self.nxt) >= stop:
            return
        ctx = self.s.codec_context
        try:
            ctx.skip_frame = "NONREF"
            while self.nxt is not None and self._t(self.nxt) < stop:
                self.cur, self.nxt = self.nxt, self._next()
        finally:
            ctx.skip_frame = "DEFAULT"

    def prepare(self, t: float) -> None:
        """Deixa o decodificador pronto para começar em t."""
        with self.lock:
            self.frame_at(t)

    def frame_at(self, t: float) -> Any:
        t = max(0.0, t)
        half = 0.25 / max(1.0, self.fps)       # tolerância a arredondamento de timestamps
        ct = self._t(self.cur) if self.cur is not None else None
        if self.it is None or (ct is not None and t < ct - half) or \
                (self.nxt is not None and t > self._t(self.nxt) + 1.5) or (self.eof and self.cur is None):
            self._seek(t)
            self._hurry(t)
        while self.nxt is not None and self._t(self.nxt) <= t + half:
            self.cur, self.nxt = self.nxt, self._next()
        return self.cur if self.cur is not None else self.nxt

    def get(self, t: float, width: int, height: int) -> np.ndarray | None:
        with self.lock:
            f = self.frame_at(t)
            if f is None:
                return None
            key = (f.pts, width, height)
            if key == self._conv_key:
                return self._conv
            rot = frame_rotation(f)
            w, h = (height, width) if rot in (90, 270) else (width, height)
            src_cs = int(f.colorspace)
            if src_cs not in (1, 5, 6, 7, 9):       # não informado: HD = BT.709, SD = BT.601
                src_cs = 1 if f.height >= 720 else 5
            bigger = w * h > f.width * f.height
            out = self.reformat.reformat(f, width=max(2, w), height=max(2, h), format="bgra",
                                         src_colorspace=5 if src_cs == 6 else src_cs, dst_colorspace=None,
                                         interpolation="BICUBIC" if bigger else "BILINEAR" if w == f.width else "AREA")
            img = out.to_ndarray()
            if rot:
                img = cv2.rotate(img, {90: cv2.ROTATE_90_COUNTERCLOCKWISE, 180: cv2.ROTATE_180,
                                       270: cv2.ROTATE_90_CLOCKWISE}[rot])
            if self.has_alpha:
                img = premultiply(img)
            self._conv_key, self._conv = key, img
            return img

    def close(self) -> None:
        with self.lock:
            self.cur = self.nxt = self.it = None
            self.c.close()


class ReaderPool:
    """Mantém poucos decodificadores abertos, um por uso (clipe), para limitar a memória."""

    def __init__(self, limit: int = 5, threads: int = 4) -> None:
        self.limit, self.threads = limit, threads
        self.active: set[str] | None = None        # durante a reprodução: clipes em uso ou prestes a entrar
        self._d: OrderedDict[tuple[str, str], VideoReader] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str, path: str) -> VideoReader:
        k = (key, path)
        with self._lock:
            r = self._d.get(k)
            if r:
                self._d.move_to_end(k)
                return r
            if self.active is not None:            # reaproveita o decodificador de um trecho que já passou
                old_k = next((x for x in self._d if x[1] == path and x[0] not in self.active), None)
                if old_k:
                    r = self._d[k] = self._d.pop(old_k)
                    return r
        r = VideoReader(path, self.threads)
        with self._lock:
            self._d[k] = r
            old = []
            while len(self._d) > self.limit:
                x = next((x for x in self._d if self.active and x[0] not in self.active and x != k), next(iter(self._d)))
                old.append(self._d.pop(x))
        for o in old:
            o.close()
        return r

    def close(self) -> None:
        with self._lock:
            rs = list(self._d.values())
            self._d.clear()
        for r in rs:
            r.close()
