"""Desenho de textos e formas em imagens transparentes."""
from __future__ import annotations

import json
import re
import threading
from collections import OrderedDict
from typing import Any

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath,
                           QPen)

FMT = QImage.Format.Format_ARGB32_Premultiplied


class _Pixels:
    """Expõe a memória da QImage ao numpy e a mantém viva enquanto alguma visão existir."""

    def __init__(self, img: QImage) -> None:
        self.img = img
        ptr = np.frombuffer(img.bits(), np.uint8).ctypes.data
        self.__array_interface__ = {"version": 3, "typestr": "|u1", "data": (ptr, False),
                                    "shape": (img.height(), img.width(), 4), "strides": (img.bytesPerLine(), 4, 1)}


def qimage_array(img: QImage) -> np.ndarray:
    """Visão numpy (BGRA) de uma QImage de 32 bits."""
    return np.asarray(_Pixels(img))


def array_qimage(a: np.ndarray, opaque: bool = False) -> QImage:
    a = np.ascontiguousarray(a)
    img = QImage(a.data, a.shape[1], a.shape[0], a.shape[1] * 4, QImage.Format.Format_RGB32 if opaque else FMT)
    img._keep = a                                     # a QImage só referencia a memória do numpy
    return img


def _qcolor(h: str, alpha: float = 1.0) -> QColor:
    c = QColor(h)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def make_font(t: dict[str, Any]) -> QFont:
    f = QFont(t["font"])
    f.setPixelSize(max(1, int(round(t["size"]))))
    f.setBold(bool(t["bold"]))
    f.setItalic(bool(t["italic"]))
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    if t["letter_spacing"]:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, float(t["letter_spacing"]))
    return f


def wrap_lines(content: str, fm: QFontMetricsF, max_width: float) -> list[str]:
    lines: list[str] = []
    for para in content.replace("\r", "").split("\n"):
        if max_width <= 0:
            lines.append(para)
            continue
        cur = ""
        for word in para.split(" "):
            trial = f"{cur} {word}" if cur else word
            if cur and fm.horizontalAdvance(trial) > max_width:
                lines.append(cur)
                cur = word
            else:
                cur = trial
        lines.append(cur)
    return lines


class TextRenderer:
    """Renderiza e guarda em cache. O centro da imagem coincide com o centro do bloco de texto."""

    def __init__(self, limit: int = 48) -> None:
        self._c: OrderedDict[str, tuple[QImage, float, float]] = OrderedDict()
        self._lock = threading.Lock()
        self.limit = limit

    def _cached(self, key: str, make: Any) -> tuple[QImage, float, float]:
        with self._lock:
            if key in self._c:
                self._c.move_to_end(key)
                return self._c[key]
        r = make()
        with self._lock:
            self._c[key] = r
            while len(self._c) > self.limit:
                self._c.popitem(last=False)
        return r

    def text(self, t: dict[str, Any], scale: float, reveal: float = 1.0, active: int = -1) -> tuple[QImage, float, float]:
        """(imagem, largura, altura) — medidas em pixels do projeto; a imagem tem medidas*scale."""
        n = len(t["content"])
        shown = n if reveal >= 1 else int(n * max(0.0, reveal))
        if t.get("uppercase"):
            t = {**t, "content": t["content"].upper()}
        if t.get("highlight_mode", "none") == "none":
            active = -1
        key = "T" + json.dumps([t, round(scale, 3), shown, active], sort_keys=True, ensure_ascii=False)
        return self._cached(key, lambda: self._draw_text(t, scale, shown, active))

    def measure(self, t: dict[str, Any]) -> tuple[float, float]:
        fm = QFontMetricsF(make_font(t))
        if t.get("uppercase"):
            t = {**t, "content": t["content"].upper()}
        lines = wrap_lines(t["content"], fm, float(t["max_width"]))
        w = max((fm.horizontalAdvance(x) for x in lines), default=0.0)
        return max(1.0, w), max(1.0, fm.height() * (1 + (len(lines) - 1) * t["line_spacing"]))

    def _draw_text(self, t: dict[str, Any], s: float, shown: int, active: int = -1) -> tuple[QImage, float, float]:
        font = make_font(t)
        fm = QFontMetricsF(font)
        lines = wrap_lines(t["content"], fm, float(t["max_width"]))
        lh = fm.height() * t["line_spacing"]
        bw = max(1.0, max((fm.horizontalAdvance(x) for x in lines), default=1.0))
        bh = fm.height() + (len(lines) - 1) * lh
        sh = t["shadow_opacity"] > 0
        pad = max(4.0, t["outline_width"] + 2, fm.height() * 0.15,
                  t["bg_padding"] + 2 if t["bg_opacity"] > 0 else 0,
                  (max(abs(t["shadow_x"]), abs(t["shadow_y"])) + t["shadow_blur"] * 1.6 + t["outline_width"]) if sh else 0)
        w, h = bw + 2 * pad, bh + 2 * pad
        iw, ih = max(1, int(np.ceil(w * s))), max(1, int(np.ceil(h * s)))
        img = QImage(iw, ih, FMT)
        img.fill(Qt.GlobalColor.transparent)

        mode = t.get("highlight_mode", "none")
        items = []                                     # (texto visível, x, linha de base, cor)
        box = None
        wi, left = 0, shown
        for i, ln in enumerate(lines):
            vis = ln[:max(0, left)]
            left -= len(ln) + 1
            lw = fm.horizontalAdvance(ln)
            x = pad + (0 if t["align"] == "left" else bw - lw if t["align"] == "right" else (bw - lw) / 2)
            base = pad + i * lh + fm.ascent()
            if vis and mode == "none":
                items.append((vis, x, base, t["color"]))
            elif vis:                                   # cada palavra é desenhada na posição que tem na linha inteira
                for m in re.finditer(r"\S+", vis):
                    if mode == "reveal" and wi > active:
                        wi += 1
                        continue
                    wx = x + fm.horizontalAdvance(ln[:m.start()])
                    hot = (mode == "word" and wi == active) or (mode == "progress" and wi <= active)
                    if mode == "box" and wi == active:
                        g = fm.height()
                        box = QRectF(wx - g * 0.13, base - fm.ascent() + g * 0.04, fm.horizontalAdvance(m.group()) + g * 0.26, g * 0.94)
                    items.append((m.group(), wx, base, t["highlight_color"] if hot else t["color"]))
                    wi += 1

        def glyphs(p: QPainter) -> None:
            if t["outline_width"] > 0:
                path = QPainterPath()
                for txt, x, y, _ in items:
                    path.addText(QPointF(x, y), font, txt)
                pen = QPen(_qcolor(t["outline_color"]), t["outline_width"] * 2, Qt.PenStyle.SolidLine,
                           Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                p.strokePath(path, pen)
            p.setFont(font)
            for txt, x, y, col in items:
                p.setPen(_qcolor(col))
                p.drawText(QPointF(x, y), txt)

        def painter(dev: QImage) -> QPainter:
            p = QPainter(dev)
            p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
            p.scale(iw / w, ih / h)
            return p

        if t["bg_opacity"] > 0 and items:
            p = painter(img)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_qcolor(t["bg_color"], t["bg_opacity"]))
            bp = t["bg_padding"]
            p.drawRoundedRect(QRectF(pad - bp, pad - bp * 0.6, bw + 2 * bp, bh + bp * 1.2), t["bg_radius"], t["bg_radius"])
            p.end()
        if box is not None:
            p = painter(img)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_qcolor(t["highlight_color"]))
            p.drawRoundedRect(box, fm.height() * 0.16, fm.height() * 0.16)
            p.end()
        if sh and items:
            layer = QImage(iw, ih, FMT)
            layer.fill(Qt.GlobalColor.transparent)
            p = painter(layer)
            p.translate(t["shadow_x"], t["shadow_y"])
            glyphs(p)
            p.end()
            a = qimage_array(layer)[:, :, 3].copy()
            if t["shadow_blur"] * s > 0.5:
                a = cv2.GaussianBlur(a, (0, 0), t["shadow_blur"] * s / 2)
            c = QColor(t["shadow_color"])
            k = t["shadow_opacity"]
            m = np.dstack([cv2.convertScaleAbs(a, alpha=k * v / 255.0) for v in (c.blue(), c.green(), c.red())]
                          + [cv2.convertScaleAbs(a, alpha=k)])
            p = QPainter(img)
            p.drawImage(0, 0, array_qimage(m))
            p.end()
        p = painter(img)
        glyphs(p)
        p.end()
        return img, w, h

    def shape(self, sh: dict[str, Any], scale: float) -> tuple[QImage, float, float]:
        key = "S" + json.dumps([sh, round(scale, 3)], sort_keys=True)
        return self._cached(key, lambda: self._draw_shape(sh, scale))

    @staticmethod
    def _draw_shape(sh: dict[str, Any], s: float) -> tuple[QImage, float, float]:
        sw = sh["stroke_width"]
        w, h = max(1.0, sh["width"]) + sw, max(1.0, sh["height"]) + sw
        img = QImage(max(1, int(np.ceil(w * s))), max(1, int(np.ceil(h * s))), FMT)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(img.width() / w, img.height() / h)
        p.setBrush(QBrush(_qcolor(sh["color"])))
        p.setPen(QPen(_qcolor(sh["stroke_color"]), sw) if sw > 0 else QPen(Qt.PenStyle.NoPen))
        r = QRectF(sw / 2, sw / 2, w - sw, h - sw)
        if sh["shape"] == "ellipse":
            p.drawEllipse(r)
        elif sh["radius"] > 0:
            p.drawRoundedRect(r, sh["radius"], sh["radius"])
        else:
            p.drawRect(r)
        p.end()
        return img, w, h
