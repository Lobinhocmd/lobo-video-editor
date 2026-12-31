"""Compositor: transforma o documento + um instante em uma imagem.

A pré-visualização, as capturas e a exportação usam exatamente este código, então o que aparece no visualizador
é o que sai no arquivo final.
"""
from __future__ import annotations

import math
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen

from ..core.anim import EASINGS, source_time, value_at
from ..core.model import VISUAL_KINDS, backdrop_active, base_size
from ..core.projects import resolve
from ..media.decoder import ReaderPool
from ..media.probe import read_image
from . import beatfx, effects
from .backdrop import Backdrop
from .heads import clamp_source
from .textdraw import FMT, TextRenderer, array_qimage, qimage_array

_CM = QPainter.CompositionMode
BLEND = {
    "normal": _CM.CompositionMode_SourceOver, "multiply": _CM.CompositionMode_Multiply,
    "screen": _CM.CompositionMode_Screen, "overlay": _CM.CompositionMode_Overlay,
    "darken": _CM.CompositionMode_Darken, "lighten": _CM.CompositionMode_Lighten,
    "add": _CM.CompositionMode_Plus, "difference": _CM.CompositionMode_Difference,
    "soft_light": _CM.CompositionMode_SoftLight, "hard_light": _CM.CompositionMode_HardLight,
}


def _max_of(clip: dict[str, Any], prop: str) -> float:
    kfs = clip["keyframes"].get(prop)
    vals = [abs(k["value"]) for k in kfs] if kfs else [abs(clip["props"].get(prop, 1.0))]
    m = max(vals)
    if kfs and any(k.get("ease") in ("back", "elastic") for k in kfs):
        m *= 1.15
    return m


class Mods:
    """Modificadores temporários vindos das animações de entrada/saída."""
    __slots__ = ("dx", "dy", "scale", "opacity", "rotation", "reveal")

    def __init__(self) -> None:
        self.dx = self.dy = self.rotation = 0.0
        self.scale = self.opacity = self.reveal = 1.0


def animation_mods(clip: dict[str, Any], t: float, pw: int, ph: int) -> Mods:
    m = Mods()
    d = clip["duration"]
    for key, x in (("anim_in", t), ("anim_out", d - t)):
        a = clip.get(key) or {}
        typ = a.get("type", "none")
        dur = min(a.get("duration", 0.5), d)
        if typ == "none" or x >= dur or dur <= 0:
            continue
        q = max(0.0, min(1.0, x / dur))
        e = EASINGS["ease_out"](q)
        if typ == "fade":
            m.opacity *= q
        elif typ.startswith("slide_"):
            r = 1 - e
            if typ == "slide_left":
                m.dx -= r * pw
            elif typ == "slide_right":
                m.dx += r * pw
            elif typ == "slide_up":
                m.dy -= r * ph
            else:
                m.dy += r * ph
        elif typ == "zoom":
            m.scale *= max(0.001, e)
            m.opacity *= min(1.0, q * 2)
        elif typ == "pop":
            m.scale *= max(0.001, EASINGS["back"](q))
            m.opacity *= min(1.0, q * 3)
        elif typ == "rotate":
            m.rotation += (1 - e) * (-180 if key == "anim_in" else 180)
            m.scale *= max(0.001, e)
            m.opacity *= min(1.0, q * 2)
        elif typ == "typewriter":
            if clip["kind"] == "text":
                m.reveal = min(m.reveal, q)
            else:
                m.opacity *= q
    return m


def active_word(clip: dict[str, Any], t: float) -> int:
    """Índice da palavra sendo falada no tempo t (relativo ao clipe); -1 antes da primeira."""
    n = len(clip["text"]["content"].split())
    ws = clip.get("words")
    if not ws or len(ws) != n:                      # texto comum: distribui pela duração
        from ..subtitles import spread
        ws = spread(clip["text"]["content"], 0.0, clip["duration"] * 0.92)
    k = -1
    for i, w in enumerate(ws):
        if w[0] > t + 1e-3:
            break
        k = i
    return k


class Compositor:
    def __init__(self, folder: Path | str, readers: int = 5, threads: int = 4) -> None:
        self.folder = Path(folder)
        self.pool = ReaderPool(readers, threads)
        self.texts = TextRenderer()
        self._imgs: OrderedDict[tuple[str, int, int], np.ndarray] = OrderedDict()
        self._bad: set[str] = set()
        self.lock = threading.Lock()
        self.store: Any = None                 # sons decodificados, para as barras do fundo animado
        self.backdrop = Backdrop()
        self.heads: Any = None                 # só durante a reprodução: começos de trecho já decodificados (heads.py)

    def close(self) -> None:
        self.pool.close()
        self._imgs.clear()

    # ------------------------------------------------------------ fontes
    def _image(self, path: str, w: int, h: int) -> np.ndarray | None:
        key = (path, w, h)
        if key in self._imgs:
            self._imgs.move_to_end(key)
            return self._imgs[key]
        full = self._imgs.get((path, 0, 0))
        if full is None:
            full = read_image(path)
            if full is None:
                return None
            m = max(full.shape[:2])
            if m > 4096:
                full = cv2.resize(full, None, fx=4096 / m, fy=4096 / m, interpolation=cv2.INTER_AREA)
            self._imgs[(path, 0, 0)] = full
        img = full
        if w < full.shape[1] and h < full.shape[0]:
            img = cv2.resize(full, (w, h), interpolation=cv2.INTER_AREA)
        self._imgs[key] = img
        while sum(a.nbytes for a in self._imgs.values()) > 160_000_000 and len(self._imgs) > 2:
            self._imgs.popitem(last=False)
        return img

    def _layer(self, doc: dict, c: dict, t: float, s: float, mods: Mods, pw: int, ph: int,
               beats: dict | None = None) -> tuple[QImage, float, float] | None:
        """(imagem, largura, altura) do conteúdo antes de escala/rotação/posição."""
        zoom = max(0.01, _max_of(c, "scale") * max(_max_of(c, "scale_x"), _max_of(c, "scale_y")))
        zoom *= 1.1 if mods.scale > 1 else 1.0
        kind = c["kind"]
        if kind == "text":
            img, w, h = self.texts.text(c["text"], min(4.0, max(0.05, s * zoom)), mods.reveal,
                                       active_word(c, t) if c["text"].get("highlight_mode", "none") != "none" else -1)
        elif kind == "shape":
            img, w, h = self.texts.shape(c["shape"], min(4.0, max(0.05, s * zoom)))
        else:
            a = doc["assets"].get(c["asset_id"] or "")
            w, h = base_size(c, a, pw, ph)
            if not a:
                return self._missing(w, h, s, "Mídia removida")
            path = str(resolve(self.folder, a["path"]))
            nw, nh = a.get("width") or int(w), a.get("height") or int(h)
            k = min(1.0, s * zoom * max(w / nw, h / nh))
            iw, ih = max(2, int(round(nw * k))), max(2, int(round(nh * k)))
            if abs(iw - nw) <= 2 and abs(ih - nh) <= 2:
                iw, ih = nw, nh
            try:
                if kind == "image":
                    arr = self._image(path, iw, ih)
                else:
                    arr = self.heads.get(c, t, iw, ih) if self.heads else None
                    if arr is None:
                        arr = self.pool.get(c["id"], path).get(clamp_source(c, a, t), iw, ih)
            except Exception as e:
                if path not in self._bad:
                    self._bad.add(path)
                    print(f"Falha ao ler {path}: {e}")
                arr = None
            if arr is None:
                return self._missing(w, h, s, f"Não encontrei: {a['name']}")
            arr = effects.apply(arr, c, t, arr.shape[1] / w, int(t * 1000) & 0xFFFF, beats)
            return array_qimage(arr), w, h
        if c["effects"]:
            arr = effects.apply(qimage_array(img).copy(), c, t, img.width() / w, int(t * 1000) & 0xFFFF, beats)
            img = array_qimage(arr)
        return img, w, h

    @staticmethod
    def _missing(w: float, h: float, s: float, msg: str) -> tuple[QImage, float, float]:
        iw, ih = max(8, int(w * s)), max(8, int(h * s))
        img = QImage(iw, ih, FMT)
        img.fill(QColor("#3a1f24"))
        p = QPainter(img)
        p.setPen(QPen(QColor("#e06a6a")))
        f = p.font()
        f.setPixelSize(max(8, ih // 18))
        p.setFont(f)
        p.drawText(QRectF(0, 0, iw, ih), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), msg)
        p.end()
        return img, w, h

    # ------------------------------------------------------------ desenho
    def _draw(self, p: QPainter, doc: dict, c: dict, t: float, s: float, pw: int, ph: int, opacity: float = 1.0,
              blend: bool = True) -> None:
        """t é relativo ao clipe (pode passar das bordas durante transições)."""
        d = c["duration"]
        op = value_at(c, "opacity", t, 1.0) * opacity
        if c["fade_in"] > 0:
            op *= max(0.0, min(1.0, t / c["fade_in"]))
        if c["fade_out"] > 0:
            op *= max(0.0, min(1.0, (d - t) / c["fade_out"]))
        m = animation_mods(c, max(0.0, min(d, t)), pw, ph)
        op *= m.opacity
        sc = value_at(c, "scale", t, 1.0) * m.scale
        sx, sy = sc * value_at(c, "scale_x", t, 1.0), sc * value_at(c, "scale_y", t, 1.0)
        if op <= 0.001 or abs(sx) < 1e-4 or abs(sy) < 1e-4 or m.reveal <= 0:
            return
        beats = beatfx.states(doc, c, t) if c["effects"] else {}
        got = self._layer(doc, c, t, s, m, pw, ph, beats)
        if not got:
            return
        img, w, h = got
        cl, cr, ct, cb = (value_at(c, k, t) for k in ("crop_left", "crop_right", "crop_top", "crop_bottom"))
        if cl + cr >= 1 or ct + cb >= 1:
            return
        iw, ih = img.width(), img.height()
        src = QRectF(cl * iw, ct * ih, (1 - cl - cr) * iw, (1 - ct - cb) * ih)
        dst = QRectF((-w / 2 + cl * w) * s, (-h / 2 + ct * h) * s, w * (1 - cl - cr) * s, h * (1 - ct - cb) * s)
        p.save()
        p.setOpacity(op)
        if blend:
            p.setCompositionMode(BLEND.get(c.get("blend", "normal"), _CM.CompositionMode_SourceOver))
        rot = value_at(c, "rotation", t) + m.rotation
        x, y = value_at(c, "x", t) + m.dx, value_at(c, "y", t) + m.dy
        mv = beatfx.move(c, beats, pw, ph) if beats else None
        if mv:
            if rot == 0 and cl + cr + ct + cb == 0:
                k = beatfx.cover(mv, x, y, abs(w * sx) / 2, abs(h * sy) / 2, pw, ph)
                mv.sx *= k
                mv.sy *= k
            x, y, rot, sx, sy = x + mv.dx, y + mv.dy, rot + mv.rot, sx * mv.sx, sy * mv.sy
        cx, cy = x * s, y * s
        if rot == 0 and sx > 0 and sy > 0:
            r = QRectF(cx + dst.x() * sx, cy + dst.y() * sy, dst.width() * sx, dst.height() * sy)
            if abs(r.width() - src.width()) < 1.01 and abs(r.height() - src.height()) < 1.01 and \
                    abs(r.x() - round(r.x())) < 0.01 and abs(r.y() - round(r.y())) < 0.01 and src.x() == 0 == src.y():
                p.drawImage(int(round(r.x())), int(round(r.y())), img)     # 1:1, sem reamostrar
            else:
                p.drawImage(r, img, src)
        else:
            p.translate(cx, cy)
            p.rotate(rot)
            p.scale(sx, sy)
            p.drawImage(dst, img, src)
        p.restore()

    @staticmethod
    def _painter(img: QImage) -> QPainter:
        p = QPainter(img)
        p.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        return p

    def render(self, doc: dict[str, Any], t: float, out_w: int, out_h: int, transparent: bool = False) -> QImage:
        with self.lock:
            return self._render(doc, t, out_w, out_h, transparent)

    def _render(self, doc: dict[str, Any], t: float, out_w: int, out_h: int, transparent: bool) -> QImage:
        st = doc["settings"]
        pw, ph = st["width"], st["height"]
        s = min(out_w / pw, out_h / ph)
        img = QImage(out_w, out_h, FMT)
        img.fill(QColor(0, 0, 0, 0) if transparent else QColor(st["background"]))
        ox, oy = (out_w - pw * s) / 2, (out_h - ph * s) / 2
        bd = None
        if not transparent and backdrop_active(doc):
            w, h = min(out_w, max(2, round(pw * s))), min(out_h, max(2, round(ph * s)))
            full = (w, h) == (out_w, out_h)                    # sem bordas: desenha direto na imagem final
            dst = img if full else QImage(w, h, FMT)
            self.backdrop.draw(qimage_array(dst), doc, self.store, t, st["backdrop"], w, h)
            bd = None if full else dst
        p = self._painter(img)
        if ox > 0.5 or oy > 0.5:
            if not transparent:
                p.fillRect(img.rect(), QColor("#000000"))
                p.fillRect(QRectF(ox, oy, pw * s, ph * s), QColor(st["background"]))
            p.setClipRect(QRectF(ox, oy, pw * s, ph * s))
            p.translate(ox, oy)
        if bd is not None:
            p.drawImage(QPointF(0, 0), bd)
        trans = {}
        for tr in doc["transitions"]:
            trans.setdefault(tr["track_id"], []).append(tr)
        for track in reversed(doc["tracks"]):                  # do fundo para a frente
            if track["type"] != "video" or track["hidden"]:
                continue
            by_id = {c["id"]: c for c in track["clips"]}
            busy: set[str] = set()
            for tr in trans.get(track["id"], ()):
                a, b = by_id.get(tr["from_clip"]), by_id.get(tr["to_clip"])
                if not a or not b:
                    continue
                w0 = b["start"] - tr["duration"] / 2
                if w0 <= t < w0 + tr["duration"]:
                    busy |= {a["id"], b["id"]}
                    self._transition(p, doc, tr, a, b, t, (t - w0) / tr["duration"], s, pw, ph)
            act = [c for c in track["clips"] if c["id"] not in busy and c["kind"] in VISUAL_KINDS
                   and c["start"] - 1e-6 <= t < c["start"] + c["duration"] - 1e-6]
            for c in sorted(act, key=lambda x: x.get("layer", 0)):
                self._draw(p, doc, c, t - c["start"], s, pw, ph)
        p.end()
        return img

    def _single(self, doc: dict, c: dict, t: float, s: float, pw: int, ph: int) -> QImage:
        l = QImage(max(1, round(pw * s)), max(1, round(ph * s)), FMT)
        l.fill(Qt.GlobalColor.transparent)
        q = self._painter(l)
        self._draw(q, doc, c, t - c["start"], s, pw, ph, blend=False)
        q.end()
        return l

    def _transition(self, p: QPainter, doc: dict, tr: dict, a: dict, b: dict, t: float, q: float, s: float,
                    pw: int, ph: int) -> None:
        typ = tr["type"]
        W, H = pw * s, ph * s
        e = EASINGS["smooth"](q)
        if typ in ("fade_black", "fade_white"):
            c = QColor("#000000" if typ == "fade_black" else "#ffffff")
            self._draw(p, doc, a if q < 0.5 else b, t - (a if q < 0.5 else b)["start"], s, pw, ph)
            c.setAlphaF(1 - abs(2 * q - 1))
            p.fillRect(QRectF(0, 0, W, H), c)
            return
        la, lb = self._single(doc, a, t, s, pw, ph), self._single(doc, b, t, s, pw, ph)
        z = QPointF(0, 0)
        if typ == "crossfade" or typ == "blur":
            if typ == "blur":
                r = (1 - abs(2 * q - 1)) * 30 * s
                if r > 0.5:
                    la = array_qimage(effects.gaussian(qimage_array(la).copy(), r))
                    lb = array_qimage(effects.gaussian(qimage_array(lb).copy(), r))
            m = QImage(la.size(), FMT)
            m.fill(Qt.GlobalColor.transparent)
            k = QPainter(m)
            k.setCompositionMode(_CM.CompositionMode_Plus)
            k.setOpacity(1 - q)
            k.drawImage(z, la)
            k.setOpacity(q)
            k.drawImage(z, lb)
            k.end()
            p.drawImage(z, m)
        elif typ.startswith("wipe_"):
            p.drawImage(z, la)
            r = {"wipe_right": QRectF(0, 0, W * e, H), "wipe_left": QRectF(W * (1 - e), 0, W * e, H),
                 "wipe_down": QRectF(0, 0, W, H * e), "wipe_up": QRectF(0, H * (1 - e), W, H * e)}[typ]
            p.save()
            p.setClipRect(r, Qt.ClipOperation.IntersectClip)
            p.drawImage(z, lb)
            p.restore()
        elif typ.startswith("slide_"):
            dx, dy = {"slide_left": (-W, 0), "slide_right": (W, 0), "slide_up": (0, -H), "slide_down": (0, H)}[typ]
            p.drawImage(QPointF(dx * e, dy * e), la)
            p.drawImage(QPointF(dx * (e - 1), dy * (e - 1)), lb)
        elif typ == "zoom":
            for im, k, op in ((la, 1 + e * 0.6, 1 - q), (lb, 0.6 + 0.4 * e, q)):
                p.save()
                p.setOpacity(op if im is lb else 1.0)
                p.translate(W / 2, H / 2)
                p.scale(k, k)
                p.drawImage(QPointF(-W / 2, -H / 2), im)
                p.restore()
        elif typ == "circle":
            p.drawImage(z, la)
            path = QPainterPath()
            r = math.hypot(W, H) / 2 * e
            path.addEllipse(QPointF(W / 2, H / 2), r, r)
            p.save()
            p.setClipPath(path, Qt.ClipOperation.IntersectClip)
            p.drawImage(z, lb)
            p.restore()


def encode_jpeg(img: QImage, quality: int = 82) -> bytes:
    a = qimage_array(img)
    ok, buf = cv2.imencode(".jpg", a[:, :, :3], [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("Falha ao codificar a imagem.")
    return buf.tobytes()


def save_image(img: QImage, path: Path) -> None:
    """Grava PNG/JPG aceitando qualquer caminho do Windows."""
    a = qimage_array(img)
    ext = path.suffix.lower()
    ok, buf = cv2.imencode(ext, a[:, :, :3] if ext in (".jpg", ".jpeg") else
                           cv2.cvtColor(effects._unpremul(a), cv2.COLOR_BGRA2BGR))
    if not ok:
        raise RuntimeError("Falha ao gravar a imagem.")
    buf.tofile(str(path))
