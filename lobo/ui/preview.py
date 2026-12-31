"""Visualizador: mostra a composição real e permite mover/redimensionar o elemento selecionado com o mouse."""
from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QTransform
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QVBoxLayout, QWidget

from ..core.anim import value_at
from ..core.model import doc_duration, find_clip, fmt_time
from ..render.compositor import base_size
from . import theme
from .common import Slider, flat, label


def natural_size(ctx: Any, doc: dict, c: dict) -> tuple[float, float]:
    if c["kind"] == "text":
        return ctx.player.comp.texts.measure(c["text"]) if ctx.player.comp else (1, 1)
    if c["kind"] == "shape":
        return c["shape"]["width"], c["shape"]["height"]
    return base_size(c, doc["assets"].get(c["asset_id"] or ""), doc["settings"]["width"], doc["settings"]["height"])


def set_value(ctx: Any, clip_id: str, values: dict[str, float], merge: str | None = None) -> None:
    """Altera propriedades; as que têm keyframes ganham (ou atualizam) um keyframe no cursor."""
    ed = ctx.editor
    _, c = ed.clip(clip_id)
    fixed = {k: v for k, v in values.items() if k not in c["keyframes"]}
    anim = {k: v for k, v in values.items() if k in c["keyframes"]}
    if fixed:
        ed.set_properties(clip_id, fixed, _merge=merge)
    t = max(c["start"], min(c["start"] + c["duration"], ctx.player.clock()))
    for k, v in anim.items():
        ed.add_keyframe(clip_id, k, t, v, _merge=merge and merge + k)


class Canvas(QWidget):
    message = Signal(str, str)

    def __init__(self, ctx: Any) -> None:
        super().__init__()
        self.ctx = ctx
        self.img: QImage | None = None
        self.drag: dict[str, Any] | None = None
        self.setMouseTracking(True)
        self.setMinimumSize(240, 150)
        self.setAcceptDrops(True)
        self.setAccessibleName("Visualizador")

    def set_frame(self, img: QImage | None) -> None:
        self.img = img
        self.update()

    def resizeEvent(self, e: Any) -> None:
        r = self.devicePixelRatioF()
        self.ctx.player.set_size(int((self.width() - 12) * r), int((self.height() - 12) * r))

    def area(self) -> QRectF:
        d = self.ctx.editor.doc
        if not d:
            return QRectF(self.rect())
        pw, ph = d["settings"]["width"], d["settings"]["height"]
        k = min((self.width() - 12) / pw, (self.height() - 12) / ph)
        w, h = pw * k, ph * k
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def selected(self) -> tuple[dict, dict] | None:
        d = self.ctx.editor.doc
        if not d or len(self.ctx.selection) != 1 or self.ctx.player.playing:
            return None
        r = find_clip(d, self.ctx.selection[0])
        if not r or r[1]["kind"] == "audio" or r[0]["hidden"]:
            return None
        t = self.ctx.player.clock()
        c = r[1]
        return r if c["start"] - 1e-3 <= t <= c["start"] + c["duration"] + 1e-3 else None

    def box(self, c: dict) -> tuple[QPointF, float, float, float]:
        """Centro (tela), largura, altura (tela) e rotação do elemento."""
        d = self.ctx.editor.doc
        a, k = self.area(), self.area().width() / d["settings"]["width"]
        t = max(0.0, min(c["duration"], self.ctx.player.clock() - c["start"]))
        g = self.drag["vals"] if self.drag and self.drag.get("vals") else {}

        def v(p: str, df: float) -> float:
            return g.get(p, value_at(c, p, t, df))
        w, h = natural_size(self.ctx, d, c)
        s = v("scale", 1)
        return (QPointF(a.x() + v("x", 0) * k, a.y() + v("y", 0) * k), w * s * abs(v("scale_x", 1)) * k,
                h * s * abs(v("scale_y", 1)) * k, v("rotation", 0))

    def paintEvent(self, e: Any) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#0c0e10"))
        a = self.area()
        if self.img is not None and self.ctx.editor.doc:
            p.drawImage(a, self.img)
        s = self.selected()
        if s and not s[0]["locked"]:
            c, w, h, rot = self.box(s[1])
            p.translate(c)
            p.rotate(rot)
            p.setPen(QPen(QColor(theme.ACCENT), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(-w / 2, -h / 2, w, h))
            p.setBrush(QColor(theme.BG0))
            for x in (-w / 2, w / 2):
                for y in (-h / 2, h / 2):
                    p.drawRect(QRectF(x - 4.5, y - 4.5, 9, 9))
        p.end()

    def _hit(self, pos: QPointF) -> str:
        s = self.selected()
        if not s or s[0]["locked"]:
            return ""
        c, w, h, rot = self.box(s[1])
        q = QTransform().rotate(-rot).map(pos - c)
        if min(abs(q.x() - w / 2), abs(q.x() + w / 2)) < 9 and min(abs(q.y() - h / 2), abs(q.y() + h / 2)) < 9:
            return "scale"
        return "move" if abs(q.x()) <= max(w / 2, 8) and abs(q.y()) <= max(h / 2, 8) else ""

    def _pick(self, pos: QPointF) -> str | None:
        """Elemento visual mais à frente sob o ponto."""
        d, t = self.ctx.editor.doc, self.ctx.player.clock()
        for tr in d["tracks"]:
            if tr["type"] != "video" or tr["hidden"]:
                continue
            for c in tr["clips"]:
                if c["start"] <= t < c["start"] + c["duration"]:
                    m, w, h, rot = self.box(c)
                    q = QTransform().rotate(-rot).map(pos - m)
                    if abs(q.x()) <= w / 2 and abs(q.y()) <= h / 2:
                        return c["id"]
        return None

    def mousePressEvent(self, e: Any) -> None:
        if not self.ctx.editor.doc or e.button() != Qt.MouseButton.LeftButton:
            return
        h = self._hit(e.position())
        if h != "scale":
            i = self._pick(e.position())
            if i and (not h or i != self.ctx.selection[0]):
                self.ctx.select([i])
                h = self._hit(e.position())
            elif not i and not h:
                self.ctx.select([])
        if h:
            _, c = self.selected()
            t = max(0.0, min(c["duration"], self.ctx.player.clock() - c["start"]))
            self.drag = {"mode": h, "id": c["id"], "from": e.position(), "x": value_at(c, "x", t), "y": value_at(c, "y", t),
                         "scale": value_at(c, "scale", t, 1.0), "vals": {}, "center": self.box(c)[0]}
        self.update()

    def mouseMoveEvent(self, e: Any) -> None:
        if not self.ctx.editor.doc:
            return
        g = self.drag
        if not g:
            self.setCursor({"scale": Qt.CursorShape.SizeFDiagCursor, "move": Qt.CursorShape.SizeAllCursor}.get(
                self._hit(e.position()), Qt.CursorShape.ArrowCursor))
            return
        s = self.ctx.editor.doc["settings"]
        k = self.area().width() / s["width"]
        dv = e.position() - g["from"]
        if g["mode"] == "move":
            if not g["vals"] and math.hypot(dv.x(), dv.y()) < 3:
                return
            x, y = g["x"] + dv.x() / k, g["y"] + dv.y() / k
            if not e.modifiers() & Qt.KeyboardModifier.AltModifier:     # encaixa no centro da tela
                x = s["width"] / 2 if abs(x - s["width"] / 2) * k < 7 else x
                y = s["height"] / 2 if abs(y - s["height"] / 2) * k < 7 else y
            g["vals"] = {"x": round(x, 1), "y": round(y, 1)}
        else:
            a, b = g["from"] - g["center"], e.position() - g["center"]
            r = math.hypot(b.x(), b.y()) / max(1.0, math.hypot(a.x(), a.y()))
            g["vals"] = {"scale": round(max(0.01, min(100, g["scale"] * r)), 4)}
        self._apply()

    def _apply(self) -> None:
        g = self.drag
        try:
            set_value(self.ctx, g["id"], g["vals"], merge=f"canvas{g['id']}{g['mode']}")
        except ValueError as ex:
            self.message.emit(str(ex), "error")
        self.update()

    def mouseReleaseEvent(self, e: Any) -> None:
        self.drag = None
        self.update()

    def dragEnterEvent(self, e: Any) -> None:
        from .timeline import Timeline
        if self.ctx.editor.doc and Timeline._payload(e.mimeData()):
            e.acceptProposedAction()

    def dropEvent(self, e: Any) -> None:
        from .timeline import Timeline
        pl = Timeline._payload(e.mimeData())
        if pl:
            e.acceptProposedAction()
            self.window().timeline.place(pl, self.ctx.player.clock(), None)


class Preview(QWidget):
    def __init__(self, ctx: Any) -> None:
        super().__init__()
        self.ctx = ctx
        self.setObjectName("panel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        v = QVBoxLayout(self)
        v.setContentsMargins(1, 1, 1, 6)
        v.setSpacing(4)
        self.canvas = Canvas(ctx)
        v.addWidget(self.canvas, 1)
        h = QHBoxLayout()
        h.setContentsMargins(10, 0, 10, 0)
        h.setSpacing(4)
        self.time = label("00:00:00:00", "timecode")
        self.time.setToolTip("Posição atual (horas:minutos:segundos:quadro)")
        self.total = label("/ 00:00:00:00", "dim")
        h.addWidget(self.time)
        h.addWidget(self.total)
        h.addStretch(1)
        h.addWidget(flat("start", "Ir para o início (Home)", lambda: ctx.player.seek(0)))
        h.addWidget(flat("prev", "Quadro anterior (←)", lambda: self.step(-1)))
        self.play = flat("play", "Reproduzir (Espaço)", ctx.player.toggle, size=24)
        h.addWidget(self.play)
        h.addWidget(flat("next", "Próximo quadro (→)", lambda: self.step(1)))
        h.addWidget(flat("end", "Ir para o fim (End)", lambda: ctx.player.seek(1e9)))
        self.rate = QComboBox()
        for r, n in ((1.0, "1x"), (0.75, "0,75x"), (0.5, "0,5x"), (0.25, "0,25x"), (0.1, "0,1x")):
            self.rate.addItem(n, r)
        self.rate.setToolTip("Velocidade para assistir. Mais lento ajuda a ver se os cortes caem nas batidas; o som fica mais grave,\n"
                             "mas continua exatamente junto da imagem. Não altera o projeto nem o vídeo exportado.")
        self.rate.activated.connect(lambda _i: ctx.player.set_rate(self.rate.currentData()))
        self.rate.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        h.addWidget(self.rate)
        h.addStretch(1)
        ic = label("")
        ic.setPixmap(theme.pixmap("volume", 16, theme.DIM))
        h.addWidget(ic)
        vol = Slider()
        vol.setRange(0, 100)
        vol.setValue(100)
        vol.setFixedWidth(74)
        vol.setToolTip("Volume de escuta (não altera o vídeo exportado)")
        vol.valueChanged.connect(lambda x: ctx.player.set_volume(x / 100))
        h.addWidget(vol)
        self.q = QComboBox()
        for k, n in (("auto", "Automática"), ("full", "Inteira"), ("half", "Metade"), ("quarter", "Um quarto")):
            self.q.addItem(n, k)
        self.q.setCurrentIndex(max(0, self.q.findData(ctx.player.quality)))
        self.q.setToolTip("Qualidade do visualizador. Não altera o vídeo exportado.")
        self.q.currentIndexChanged.connect(lambda _i: ctx.player.set_quality(self.q.currentData()))
        h.addWidget(self.q)
        self.cam = flat("camera", "Salvar este quadro como imagem no projeto")
        h.addWidget(self.cam)
        v.addLayout(h)

    def sizeHint(self) -> QSize:
        return QSize(760, 440)

    def show_rate(self, r: float) -> None:
        i = next((i for i in range(self.rate.count()) if abs(self.rate.itemData(i) - r) < 1e-3), -1)
        if i < 0:
            self.rate.addItem(f"{r:g}x".replace(".", ","), r)
            i = self.rate.count() - 1
        self.rate.setCurrentIndex(i)
        self.rate.setStyleSheet("" if r == 1 else f"color: {theme.ACCENT};")

    def step(self, n: int) -> None:
        d = self.ctx.editor.doc
        if d:
            self.ctx.player.pause()
            f = d["settings"]["fps"]
            self.ctx.player.seek((round(self.ctx.player.pos * f) + n) / f)

    def show_time(self, t: float) -> None:
        d = self.ctx.editor.doc
        f = d["settings"]["fps"] if d else 30
        self.time.setText(fmt_time(t, f))
        self.total.setText("/ " + fmt_time(doc_duration(d) if d else 0, f))

    def set_playing(self, on: bool) -> None:
        self.play.setIcon(theme.icon("pause" if on else "play", size=24))
        self.play.setToolTip("Pausar (Espaço)" if on else "Reproduzir (Espaço)")
        self.canvas.update()
