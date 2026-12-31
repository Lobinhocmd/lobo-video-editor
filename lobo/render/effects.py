"""Efeitos de vídeo sobre quadros BGRA pré-multiplicados (uint8), com OpenCV."""
from __future__ import annotations

from functools import lru_cache
from typing import Any

import cv2
import numpy as np

from ..core.anim import effect_param
from ..core.catalog import BEAT_EFFECTS, VIDEO_EFFECTS
from . import beatfx


def hex_bgr(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[4:6], 16), int(h[2:4], 16), int(h[0:2], 16)


def _lut(img: np.ndarray, table: np.ndarray, opaque: bool) -> np.ndarray:
    """Aplica uma tabela 256 (ou 256x3) às cores, preservando alfa e pré-multiplicação."""
    if table.ndim == 1:
        table = np.stack([table] * 3, 1)
    lut = np.dstack([np.clip(table, 0, 255).astype(np.uint8)[:, None, :],
                     np.arange(256, dtype=np.uint8)[:, None, None]])
    if opaque:
        return cv2.LUT(img, lut)
    return _repremul(cv2.LUT(_unpremul(img), lut))


def _unpremul(img: np.ndarray) -> np.ndarray:
    a = img[:, :, 3]
    a3 = cv2.merge([a, a, a, np.full_like(a, 255)])
    return cv2.divide(img, a3, scale=255.0)


def _repremul(img: np.ndarray) -> np.ndarray:
    a = img[:, :, 3]
    a3 = cv2.merge([a, a, a, np.full_like(a, 255)])
    return cv2.multiply(img, a3, scale=1 / 255.0)


def _matrix(img: np.ndarray, m3: np.ndarray, offset: float = 0.0) -> np.ndarray:
    m = np.eye(4, 5, dtype=np.float32)
    m[:3, :3] = m3
    m[:3, 3] = offset                       # deslocamento proporcional ao alfa (pré-multiplicado)
    out = cv2.transform(img, m[:, :4])
    a = out[:, :, 3]
    return cv2.min(out, cv2.merge([a, a, a, a]))


_LUMA = np.array([0.0722, 0.7152, 0.2126], np.float32)          # BGR


@lru_cache(maxsize=6)
def _vignette(w: int, h: int, q: int) -> np.ndarray:
    y, x = np.ogrid[-1:1:h * 1j, -1:1:w * 1j]
    d = np.sqrt(x * x + y * y) / np.sqrt(2)
    m = 1 - q / 100 * np.clip((d - 0.35) / 0.65, 0, 1) ** 1.6
    m8 = (m * 255).astype(np.uint8)
    return cv2.merge([m8, m8, m8, np.full_like(m8, 255)])


@lru_cache(maxsize=6)
def _rounded(w: int, h: int, r: int) -> np.ndarray:
    k = 4
    r = min(r, w // 2, h // 2)
    m = np.full((h, w), 255, np.uint8)
    if r > 0:
        c = np.zeros((r * k, r * k), np.uint8)
        cv2.circle(c, (r * k, r * k), r * k, 255, -1)
        c = cv2.resize(c, (r, r), interpolation=cv2.INTER_AREA)
        m[:r, :r], m[:r, -r:], m[-r:, :r], m[-r:, -r:] = c, c[:, ::-1], c[::-1], c[::-1, ::-1]
    return cv2.merge([m, m, m, m])


_BEAT_PIXELS = ("beat_warp", "beat_bulge", "beat_glitch", "beat_flash")          # os outros movem o elemento inteiro (compositor)


def apply(img: np.ndarray, clip: dict[str, Any], t: float, scale: float, seed: int,
          beats: dict[str, dict[str, float]] | None = None) -> np.ndarray:
    """scale converte pixels do projeto em pixels deste quadro (raios e tamanhos); beats são os efeitos de batida acesos agora."""
    fxs = [f for f in clip.get("effects", []) if f.get("enabled", True) and f["type"] in VIDEO_EFFECTS
           and (f["type"] not in BEAT_EFFECTS or (beats and f["id"] in beats and f["type"] in _BEAT_PIXELS))]
    if not fxs:
        return img
    opaque = bool(img[0, 0, 3] == 255 and img[-1, -1, 3] == 255 and img[:, :, 3].min() == 255)
    x = np.arange(256, dtype=np.float32)
    for f in fxs:
        k = f["type"]
        def p(n: str, d: float = 0.0) -> Any:
            return effect_param(clip, f, n, t, d)
        h, w = img.shape[:2]
        if k == "brightness":
            img = _lut(img, x + p("amount") * 128, opaque)
        elif k == "contrast":
            img = _lut(img, (x - 128) * p("amount", 1) + 128, opaque)
        elif k == "temperature":
            a = p("amount")
            img = _lut(img, np.stack([x * (1 - 0.35 * a), x * (1 + 0.02 * a), x * (1 + 0.35 * a)], 1), opaque)
        elif k == "saturation":
            s = p("amount", 1)
            img = _matrix(img, np.eye(3, dtype=np.float32) * s + np.tile(_LUMA, (3, 1)) * (1 - s))
        elif k == "grayscale":
            a = p("amount", 1)
            img = _matrix(img, np.eye(3, dtype=np.float32) * (1 - a) + np.tile(_LUMA, (3, 1)) * a)
        elif k == "sepia":
            a = p("amount", 1)
            sep = np.array([[.131, .534, .272], [.168, .686, .349], [.189, .769, .393]], np.float32)
            img = _matrix(img, np.eye(3, dtype=np.float32) * (1 - a) + sep * a)
        elif k == "hue":
            r = np.deg2rad(p("degrees"))
            c, s = np.cos(r), np.sin(r)
            lr, lg, lb = 0.213, 0.715, 0.072
            rgb = np.array([[lr + c * (1 - lr) - s * lr, lg - c * lg - s * lg, lb - c * lb + s * (1 - lb)],
                            [lr - c * lr + s * .143, lg + c * (1 - lg) + s * .14, lb - c * lb - s * .283],
                            [lr - c * lr - s * (1 - lr), lg - c * lg + s * lg, lb + c * (1 - lb) + s * lb]], np.float32)
            img = _matrix(img, rgb[::-1, ::-1])
        elif k == "invert":
            a = p("amount", 1)
            img = _lut(img, x * (1 - a) + (255 - x) * a, opaque)
        elif k == "blur":
            r = p("radius") * scale
            if r >= 0.4:
                img = gaussian(img, r / 2)
        elif k == "sharpen":
            b = cv2.GaussianBlur(img, (0, 0), max(0.6, 1.4 * scale))
            a = p("amount")
            img = cv2.addWeighted(img, 1 + a, b, -a, 0)
            if not opaque:
                al = img[:, :, 3]
                img = cv2.min(img, cv2.merge([al, al, al, al]))
        elif k == "vignette":
            img = cv2.multiply(img, _vignette(w, h, int(round(p("amount") * 100))), scale=1 / 255.0)
        elif k == "pixelate":
            s = max(1.0, p("size", 16) * scale)
            if s > 1:
                sm = cv2.resize(img, (max(1, round(w / s)), max(1, round(h / s))), interpolation=cv2.INTER_AREA)
                img = cv2.resize(sm, (w, h), interpolation=cv2.INTER_NEAREST)
        elif k == "grain":
            a = p("amount")
            rng = np.random.default_rng(seed)
            hh, ww = max(1, h // 2), max(1, w // 2)
            nz = cv2.resize(rng.integers(0, 256, (hh, ww), np.uint8), (w, h), interpolation=cv2.INTER_LINEAR)
            z = np.zeros_like(nz)
            g = cv2.merge([nz, nz, nz, z])
            img = cv2.addWeighted(img, 1.0, g, a * 0.5, 0)
            lo = np.full_like(img, int(a * 64))
            lo[:, :, 3] = 0
            img = cv2.subtract(img, lo)
            if not opaque:
                al = img[:, :, 3]
                img = cv2.min(img, cv2.merge([al, al, al, al]))
        elif k == "beat_flash":
            img = _lut(img, beatfx.flash(beats[f["id"]]), opaque)
        elif k in _BEAT_PIXELS:
            img = beatfx.distort(img, k, beats[f["id"]], opaque)
        elif k == "mirror_h":
            img = cv2.flip(img, 1)
        elif k == "mirror_v":
            img = cv2.flip(img, 0)
        elif k == "chroma_key":
            img = _chroma(img, hex_bgr(p("color", "#00ff00")), p("tolerance", .25), p("softness", .1))
            opaque = False
        elif k == "round_corners":
            r = int(round(p("radius") * scale))
            if r > 0:
                img = cv2.multiply(img, _rounded(w, h, r), scale=1 / 255.0)
                opaque = False
    return img


def gaussian(img: np.ndarray, sigma: float) -> np.ndarray:
    """Desfoque gaussiano; sigmas grandes são feitos em resolução reduzida."""
    f = 1
    while sigma / f > 6 and min(img.shape[:2]) // (f * 2) > 8:
        f *= 2
    if f == 1:
        return cv2.GaussianBlur(img, (0, 0), sigma)
    h, w = img.shape[:2]
    sm = cv2.resize(img, (max(1, w // f), max(1, h // f)), interpolation=cv2.INTER_AREA)
    return cv2.resize(cv2.GaussianBlur(sm, (0, 0), sigma / f), (w, h), interpolation=cv2.INTER_LINEAR)


def _chroma(img: np.ndarray, key: tuple[int, int, int], tol: float, soft: float) -> np.ndarray:
    ycc = cv2.cvtColor(img[:, :, :3], cv2.COLOR_BGR2YCrCb)
    k = cv2.cvtColor(np.uint8([[key]]), cv2.COLOR_BGR2YCrCb)[0, 0]
    cr = ycc[:, :, 1].astype(np.float32) - float(k[1])
    cb = ycc[:, :, 2].astype(np.float32) - float(k[2])
    d = cv2.magnitude(cr, cb) / 180.0
    m = np.clip((d - tol) / max(0.001, soft), 0, 1)
    out = img.copy()
    # tira o reflexo da cor-chave nas bordas
    ch = int(np.argmax(key))
    others = [i for i in range(3) if i != ch]
    lim = cv2.max(out[:, :, others[0]], out[:, :, others[1]])
    edge = d < tol + soft + 0.15
    out[:, :, ch] = np.where(edge, cv2.min(out[:, :, ch], lim), out[:, :, ch])
    m8 = (m * 255).astype(np.uint8)
    return cv2.multiply(out, cv2.merge([m8, m8, m8, m8]), scale=1 / 255.0)
