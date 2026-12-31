"""Efeitos que reagem à música: a cada batida a imagem pula, treme, estica ou distorce e volta ao normal.

Nada é gravado em keyframes: o instante das pancadas vem da timeline na hora de desenhar, então o efeito acompanha a música
quando ela é movida, cortada ou trocada, e a prévia e a exportação saem iguais.
"""
from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

import cv2
import numpy as np

from ..core.anim import effect_param
from ..core.catalog import BEAT_EFFECTS
from ..core.sync import STRONG, timeline_beats

FLASH_GAP = 0.34                                  # clarões: no máximo 3 por segundo, por causa de quem tem fotossensibilidade
_docs: list[tuple[Any, dict[str, tuple[np.ndarray, np.ndarray]]]] = []       # os documentos são imutáveis: guarda os últimos


def pulses(doc: dict[str, Any], band: str = "principais", every: int = 1, gap: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """(tempos, forças 0–1) das batidas que disparam o efeito, já no quadro mais próximo."""
    memo = next((m for d, m in _docs if d is doc), None)
    if memo is None:
        memo = {}
        _docs.append((doc, memo))
        del _docs[:-3]
    key = f"{band}/{every}/{gap}"
    if key not in memo:
        hs = [h for h in timeline_beats(doc, False)
              if (h[3] if band == "principais" else h[2] >= STRONG * 0.75 and (band == "todas" or h[1] == band))]
        fps = doc["settings"]["fps"]
        got: list[tuple[float, float]] = []
        for h in hs:
            t = round(h[0] * fps) / fps
            if not got or t - got[-1][0] >= max(gap, 1.5 / fps):
                got.append((t, h[2] / 100))
        got = got[::max(1, every)]
        memo[key] = (np.array([g[0] for g in got]), np.array([g[1] for g in got]))
    return memo[key]


def states(doc: dict[str, Any], c: dict[str, Any], t: float) -> dict[str, dict[str, float]]:
    """Efeitos de batida acesos neste instante: {id: {env, n, age, x, amount}}."""
    out: dict[str, dict[str, float]] = {}
    for f in c["effects"]:
        if f["type"] not in BEAT_EFFECTS or not f.get("enabled", True):
            continue
        a = effect_param(c, f, "amount", t)
        if a <= 0:
            continue
        pr = f["params"]
        ts, fs = pulses(doc, pr["band"], int(round(pr["every"])), FLASH_GAP if f["type"] == "beat_flash" else 0.0)
        at = c["start"] + t + 1e-3
        i = int(np.searchsorted(ts, at, "right")) - 1
        if i < 0:
            continue
        age = max(0.0, at - 1e-3 - float(ts[i]))
        x = age / max(0.02, effect_param(c, f, "duration", t, 0.3))
        if x < 1:
            out[f["id"]] = {"env": (1 - x) ** 2 * (0.55 + 0.45 * float(fs[i])), "n": i, "age": age, "x": x, "amount": a}
    return out


def _noise(a: float, b: float) -> float:
    return (math.sin(a * 12.9898 + b * 78.233) * 43758.5453 % 1.0) * 2 - 1


class Move:
    """Deslocamento, giro e escala somados pelos efeitos, e o quanto eles podem descobrir a borda da tela."""
    __slots__ = ("dx", "dy", "rot", "sx", "sy", "mx", "my", "mr")

    def __init__(self) -> None:
        self.dx = self.dy = self.rot = self.mx = self.my = self.mr = 0.0
        self.sx = self.sy = 1.0


def move(c: dict[str, Any], st: dict[str, dict[str, float]], pw: int, ph: int) -> Move | None:
    m: Move | None = None
    for f in c["effects"]:
        s = st.get(f["id"])
        k = f["type"]
        if not s or k not in ("beat_zoom", "beat_jump", "beat_shake", "beat_tilt", "beat_stretch"):
            continue
        m = m or Move()
        a, env, n = s["amount"], s["env"], s["n"]
        if k == "beat_zoom":
            m.sx *= 1 + a * env
            m.sy *= 1 + a * env
        elif k == "beat_jump":
            up = a * ph * math.sin(math.pi * math.sqrt(s["x"])) * (0.55 + 0.45 * env / max(1e-6, (1 - s["x"]) ** 2))
            m.dy -= up
            m.my += abs(up)
        elif k == "beat_shake":
            i, r = math.floor(s["age"] * 24 + 0.01), a * env * min(pw, ph)
            m.dx += r * _noise(n + 1, i)
            m.dy += r * _noise(n + 7, i + 0.5)
            m.rot += a * 45 * env * _noise(n + 13, i + 0.25)
            m.mx += r
            m.my += r
            m.mr += a * 45 * env
        elif k == "beat_tilt":
            m.rot += a * env * (1 if int(n) % 2 else -1)
            m.mr += a * env
        else:
            o = a * env * math.cos(2 * math.pi * 1.5 * s["x"])
            m.sx *= 1 + o
            m.sy *= 1 - o * 0.7
    return m


def cover(m: Move, cx: float, cy: float, hw: float, hh: float, pw: int, ph: int) -> float:
    """Zoom extra para uma imagem de tela cheia não mostrar a borda enquanto pula ou gira. 1 se ela já não cobria a tela."""
    if cx - hw > 1.5 or cy - hh > 1.5 or cx + hw < pw - 1.5 or cy + hh < ph - 1.5:
        return 1.0
    r = math.radians(min(89.0, m.mr))
    w = pw / 2 + abs(cx - pw / 2) + m.mx
    h = ph / 2 + abs(cy - ph / 2) + m.my
    return max(1.0, (w * math.cos(r) + h * math.sin(r)) / (hw * m.sx), (w * math.sin(r) + h * math.cos(r)) / (hh * m.sy))


@lru_cache(maxsize=4)
def _grid(w: int, h: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    d = ((x - w / 2) / (w / 2)) ** 2 + ((y - h / 2) / (h / 2)) ** 2
    return x, y, np.clip(1 - d, 0, 1)


def _shift(ch: np.ndarray, d: int) -> np.ndarray:
    if not d:
        return ch
    out = np.empty_like(ch)
    if d > 0:
        out[:, d:], out[:, :d] = ch[:, :-d], ch[:, :1]
    else:
        out[:, :d], out[:, d:] = ch[:, -d:], ch[:, -1:]
    return out


def distort(img: np.ndarray, kind: str, s: dict[str, float], opaque: bool) -> np.ndarray:
    """Efeitos que mexem nos pixels. A imagem recebida nunca é alterada."""
    h, w = img.shape[:2]
    a, env, age, n = s["amount"], s["env"], s["age"], s["n"]
    edge = cv2.BORDER_REFLECT_101 if opaque else cv2.BORDER_CONSTANT
    if kind == "beat_warp":
        d = 0.06 * a * env * min(w, h)
        if d < 0.3:
            return img
        x, y, _ = _grid(w, h)
        px = (d * np.sin(2 * np.pi * (np.arange(h) / h * 3 + age * 4))).astype(np.float32)[:, None]
        py = (d * 0.6 * np.sin(2 * np.pi * (np.arange(w) / w * 2 + age * 3))).astype(np.float32)[None]
        return cv2.remap(img, x + px, y + py, cv2.INTER_LINEAR, borderMode=edge)
    if kind == "beat_bulge":
        x, y, d = _grid(w, h)
        k = 1 - np.float32(0.6 * a * env) * d
        return cv2.remap(img, w / 2 + (x - np.float32(w / 2)) * k, h / 2 + (y - np.float32(h / 2)) * k, cv2.INTER_LINEAR, borderMode=edge)
    if kind == "beat_glitch":
        step = math.floor(age * 15 + 0.01)
        d = int(round(0.035 * a * env * w))
        b, g, r, al = cv2.split(img)
        r, b = _shift(r, d), _shift(b, -d)
        if not opaque:
            al = cv2.max(al, cv2.max(_shift(img[:, :, 3], d), _shift(img[:, :, 3], -d)))
        out = cv2.merge([b, g, r, al])
        for i in range(7):                                             # faixas da imagem deslocadas para os lados
            y0 = int((_noise(n + 3, step * 9 + i) + 1) / 2 * h)
            hh = max(1, int(h * (0.015 + 0.05 * (_noise(n + 5, step * 9 + i) + 1) / 2)))
            k = int(round(0.16 * a * env * w * _noise(n + 11, step * 9 + i)))
            if k:
                out[y0:y0 + hh] = np.roll(out[y0:y0 + hh], k, axis=1)
        return out
    return img


def flash(s: dict[str, float]) -> np.ndarray:
    x = np.arange(256, dtype=np.float32)
    return x + (255 - x) * min(0.85, s["amount"] * s["env"])
