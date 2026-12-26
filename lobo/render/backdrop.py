"""Fundo automático: gradiente animado com barras de som, para projetos sem vídeo gravado.

Tudo depende só do instante t, então pré-visualização e exportação mostram exatamente a mesma coisa.
"""
from __future__ import annotations

import math
from typing import Any

import cv2
import numpy as np

from ..core.model import BACKDROP_STYLES
from . import mixer

SR = 48000
_N, _HOP, _BACK = 4096, 1200, 4
_WIN = np.hanning(_N).astype(np.float32)


def _rgb(c: str) -> np.ndarray:
    v = np.array([int(c[i:i + 2], 16) for i in (5, 3, 1)], np.float32) / 255
    return v ** 2.2


class Backdrop:
    def __init__(self) -> None:
        self._noise: np.ndarray | None = None

    # manchas de cor calculadas pequenas e ampliadas; o ruído evita faixas no degradê
    def gradient(self, style: str, t: float, w: int, h: int) -> np.ndarray:
        base, *cols = [_rgb(c) for c in BACKDROP_STYLES.get(style, BACKDROP_STYLES["aurora"])[1]]
        k = 48 / max(w, h)
        sw, sh = max(8, round(w * k)), max(8, round(h * k))
        m = max(w, h)
        y, x = np.mgrid[0:sh, 0:sw].astype(np.float32)
        x, y = (x + 0.5) / sw * w / m, (y + 0.5) / sh * h / m
        img = np.tile(base, (sh, sw, 1))
        for i, c in enumerate(cols):
            a = i * 2.4 + 0.7
            cx = w / m * (0.5 + 0.42 * math.sin(t * (0.11 + 0.023 * i) + a) * math.cos(t * 0.05 + a * 1.7))
            cy = h / m * (0.5 + 0.42 * math.cos(t * (0.09 + 0.031 * i) + a * 1.3))
            r = 0.34 + 0.06 * math.sin(t * 0.17 + a)
            q = np.exp(-((x - cx) ** 2 + (y - cy) ** 2) / (2 * r * r) * 2.2)[:, :, None]
            img += (c - img) * q * 0.85
        small = (np.clip(img, 0, 1) ** (1 / 2.2) * 65000).astype(np.uint16)
        big = cv2.resize(small, (w, h), interpolation=cv2.INTER_CUBIC)
        if self._noise is None or self._noise.shape[:2] != (h, w):
            n = np.random.default_rng(7).integers(0, 256, (h, w), np.uint16)
            self._noise = cv2.merge([n, n, n])
        return cv2.convertScaleAbs(cv2.add(big, self._noise), alpha=1 / 256, beta=-0.499)

    @staticmethod
    def levels(doc: dict[str, Any], store: Any, t: float, bars: int) -> np.ndarray:
        """Altura (0 a 1) de cada barra, com queda suave calculada a partir do som anterior."""
        end = int(t * SR) + _N // 2
        n = _N + _HOP * _BACK
        x = mixer.mix(doc, store, max(0, end - n), n).mean(axis=1) if end > 0 else np.zeros(n, np.float32)
        if end < n:                                 # começo da timeline: silêncio antes do zero
            x = np.concatenate([np.zeros(n - end, np.float32), x[:end]])
        edges = np.geomspace(55, 11000, bars + 1) / (SR / _N)
        out = np.zeros(bars, np.float32)
        for b in range(_BACK + 1):
            s = x[n - _N - b * _HOP: n - b * _HOP]
            mag = np.abs(np.fft.rfft(s * _WIN)) / (_N / 4)
            cum = np.concatenate([[0.0], np.cumsum(mag ** 2)])
            pos = np.interp(edges, np.arange(len(cum)), cum)
            p = np.sqrt(np.maximum(0, np.diff(pos)))
            db = 20 * np.log10(p + 1e-7) + np.linspace(0, 14, bars)
            out = np.maximum(out, np.clip((db + 52) / 46, 0, 1) - 0.13 * b)
        return out

    def draw(self, img: np.ndarray, doc: dict[str, Any], store: Any, t: float, conf: dict[str, Any], w: int, h: int) -> None:
        """Preenche img (BGRA) com o fundo do instante t."""
        img[:] = cv2.cvtColor(self.gradient(conf["style"], t, w, h), cv2.COLOR_BGR2BGRA)
        if conf["visualizer"] == "none" or store is None:
            return
        bars = 56 if w >= h else 32
        lv = self.levels(doc, store, t, bars)
        if lv.max() <= 0.01:
            return
        light = BACKDROP_STYLES.get(conf["style"], BACKDROP_STYLES["aurora"])[2]
        col = np.array([30, 24, 24] if light else [255, 255, 255], np.float32)
        step = w * 0.92 / bars
        bw, x0 = max(1, round(step * 0.56)), w * 0.04
        if conf["visualizer"] == "bars":
            top = h * 0.24 if w >= h else h * 0.15
            for i, v in enumerate(lv):
                bh = max(2, round(v * top))
                x = round(x0 + i * step + (step - bw) / 2)
                a = 0.30 + 0.35 * float(v)
                r = img[h - bh:h, x:x + bw, :3]
                r[:] = (r * (1 - a) + col * a).astype(np.uint8)
        else:                                       # onda espelhada no centro
            top = h * 0.16 if w >= h else h * 0.09
            m = np.concatenate([lv[::-2], lv[::2]]) if bars % 2 == 0 else lv
            for i, v in enumerate(m[:bars]):
                bh = max(1, round(v * top))
                x = round(x0 + i * step + (step - bw) / 2)
                a = 0.30 + 0.35 * float(v)
                r = img[max(0, h // 2 - bh):h // 2 + bh, x:x + bw, :3]
                r[:] = (r * (1 - a) + col * a).astype(np.uint8)
