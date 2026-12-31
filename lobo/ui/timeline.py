"""Timeline: régua, faixas, miniaturas, formas de onda, keyframes, transições e edição com o mouse."""
from __future__ import annotations

import json
from typing import Any

import numpy as np
from PySide6.QtCore import QLineF, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QAbstractScrollArea, QInputDialog, QMenu, QToolTip

from ..core.anim import source_times
from ..core.model import TRANSITIONS, doc_duration, fmt_time
from ..core.catalog import BEAT_EFFECTS
from ..core.sync import beat_clips, check, clip_hits, music, timeline_beats
from . import theme

MIME = "application/x-lobo-item"
HEAD = 148          # largura do cabeçalho das faixas
RULER = 27
REVIEW, REVIEW_CHANGE = "#a78bfa", "#f0a06a"
H_VIDEO, H_AUDIO, GAP = 54, 46, 2
EDGE = 7

BEAT = {"grave": "#ffb03a", "medio": "#7fd4ff", "agudo": "#ff7ad9"}      # cor de cada faixa de som


class Timeline(QAbstractScrollArea):
    message = Signal(str, str)              # (texto, tipo)
    review_clicked = Signal(str)
    zoom_changed = Signal(float)

    def __init__(self, ctx: Any) -> None:
        super().__init__()
        self.ctx = ctx
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFrameShape(QAbstractScrollArea.Shape.NoFrame)
        self.setAccessibleName("Timeline")
        self.pps = 40.0                     # pixels por segundo
        self.playhead = 0.0
        self.snap = True
        self.pix: dict[str, QPixmap] = {}
        self.drag: dict[str, Any] | None = None
        self.hover: tuple | None = None
        self.sel_transition = ""
        self.clipboard: list[str] = []
        self.drop: dict[str, Any] | None = None
        self.snap_line: float | None = None
        self.show_beats = True
        self.review = ""                                              # parte aberta na barra de verificação
        self._asked: set[str] = set()                                 # músicas que já mandamos detectar
        self._beats: tuple[Any, list, list] = (None, [], [])          # (projeto, batidas principais, conferência dos cortes)
        self.horizontalScrollBar().valueChanged.connect(lambda _v: self.viewport().update())
        self.verticalScrollBar().valueChanged.connect(lambda _v: self.viewport().update())
        self._auto = QTimer(self)
        self._auto.setInterval(30)
        self._auto.timeout.connect(self._auto_scroll)

    # ------------------------------------------------------------ geometria
    @property
    def doc(self) -> dict[str, Any] | None:
        return self.ctx.editor.doc

    def x(self, t: float) -> float:
        return HEAD + t * self.pps - self.horizontalScrollBar().value()

    def t(self, x: float) -> float:
        return max(0.0, (x - HEAD + self.horizontalScrollBar().value()) / self.pps)

    def rows(self) -> list[tuple[dict[str, Any], float, float]]:
        out, y = [], RULER + 4 - self.verticalScrollBar().value()
        prev = ""
        for tr in (self.doc or {"tracks": []})["tracks"]:
            if prev and prev != tr["type"]:
                y += 7
            h = H_VIDEO if tr["type"] == "video" else H_AUDIO
            out.append((tr, y, h))
            y += h + GAP
            prev = tr["type"]
        return out

    def row_at(self, y: float) -> tuple[dict[str, Any], float, float] | None:
        for r in self.rows():
            if r[1] <= y < r[1] + r[2] + GAP:
                return r
        return None

    def rect(self, c: dict[str, Any], y: float, h: float) -> QRectF:
        return QRectF(self.x(c["start"]), y, max(2.0, c["duration"] * self.pps), h)

    def reload(self) -> None:
        self._ranges()
        self.viewport().update()

    def _ranges(self) -> None:
        d = doc_duration(self.doc) if self.doc else 0
        w = max(1, self.viewport().width() - HEAD)
        content = int((d + max(4.0, w / self.pps * 0.35)) * self.pps)
        self.horizontalScrollBar().setRange(0, max(0, content - w))
        self.horizontalScrollBar().setPageStep(w)
        self.horizontalScrollBar().setSingleStep(60)
        rs = self.rows()
        bottom = (rs[-1][1] + rs[-1][2] + self.verticalScrollBar().value() + 8) if rs else 0
        self.verticalScrollBar().setRange(0, max(0, int(bottom - self.viewport().height())))
        self.verticalScrollBar().setPageStep(self.viewport().height())
        self.verticalScrollBar().setSingleStep(24)

    def resizeEvent(self, e: Any) -> None:
        self._ranges()

    def set_zoom(self, pps: float, anchor: float | None = None) -> None:
        pps = max(0.5, min(800.0, pps))
        ax = anchor if anchor is not None else self.x(self.playhead)
        if not HEAD <= ax <= self.viewport().width():
            ax = HEAD + (self.viewport().width() - HEAD) / 2
        t = (ax - HEAD + self.horizontalScrollBar().value()) / self.pps
        self.pps = pps
        self._ranges()
        self.horizontalScrollBar().setValue(int(t * pps - (ax - HEAD)))
        self.zoom_changed.emit(pps)
        self.viewport().update()

    def zoom_fit(self) -> None:
        d = doc_duration(self.doc) if self.doc else 0
        if d > 0:
            self.set_zoom((self.viewport().width() - HEAD - 40) / d)
            self.horizontalScrollBar().setValue(0)

    def set_playhead(self, t: float, follow: bool = False) -> None:
        old = self.x(self.playhead)
        self.playhead = t
        x = self.x(t)
        if follow and (x > self.viewport().width() - 40 or x < HEAD):
            self.horizontalScrollBar().setValue(int(t * self.pps - 60))
        elif follow:
            h = self.viewport().height()
            self.viewport().update(int(old) - 8, 0, 17, h)
            self.viewport().update(int(x) - 8, 0, 17, h)
            return
        self.viewport().update()

    # ------------------------------------------------------------ batidas
    def beats(self) -> tuple[list, list]:
        doc = self.doc
        if not doc or not self.show_beats:
            return [], []
        if self._beats[0] is not doc:
            self._beats = (doc, timeline_beats(doc), check(doc))
        return self._beats[1], self._beats[2]

    def _beat_ticks(self, p: QPainter, c: dict, a: dict, r: QRectF) -> None:
        """Riscos das pancadas sobre o som: a altura mostra a força; as principais vão de ponta a ponta."""
        W, small = self.viewport().width(), self.pps < 45
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        for t, band, force, main in clip_hits(c, a):
            x = r.x() + (t - c["start"]) * self.pps
            if x < HEAD - 2 or x > W or (small and not main):
                continue
            col = QColor(BEAT[band])
            if main:
                p.setPen(QPen(col, 2 if self.pps > 60 else 1))
                p.drawLine(QPointF(x, r.y()), QPointF(x, r.bottom()))
            else:
                col.setAlpha(170)
                p.setPen(QPen(col, 1))
                p.drawLine(QPointF(x, r.bottom() - r.height() * (0.15 + 0.35 * force / 100)), QPointF(x, r.bottom()))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    def _beat_overlay(self, p: QPainter, rows: list, W: int, H: int) -> None:
        """Linhas das batidas principais por cima das faixas e, em cada corte, se ele caiu na batida."""
        main, cuts_ = self.beats()
        if not main:
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        xs = [self.x(h[0]) for h in main]
        if len(xs) < 2 or (xs[-1] - xs[0]) / max(1, len(xs) - 1) > 9:
            p.setPen(QPen(QColor(255, 255, 255, 46), 1))
            p.drawLines([QLineF(x, RULER, x, H) for x in xs if HEAD <= x <= W])
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        f = QFont(p.font())
        f.setPixelSize(10)
        f.setBold(True)
        p.setFont(f)
        ys = {tr["id"]: (y, h) for tr, y, h in rows}
        for c in cuts_:
            x = self.x(c["time"])
            if not HEAD - 30 <= x <= W + 30 or c["track_id"] not in ys:
                continue
            if c["ok"] is None:                              # a música não bate aqui: nada a cobrar deste corte
                continue
            y, h = ys[c["track_id"]]
            if c["ok"]:
                p.setPen(QPen(QColor("#10261c"), 1))
                p.setBrush(QColor("#58d68d"))
                p.drawEllipse(QPointF(x, y + h - 7), 4, 4)
                continue
            ms = round(c["offset"] * 1000)
            tx = f"{ms:+d} ms"
            w = p.fontMetrics().horizontalAdvance(tx) + 8
            wide = self.pps > 40
            box = QRectF(x - w / 2, y + h - 15, w, 13) if wide else QRectF(x - 4, y + h - 11, 8, 8)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#e4572e"))
            p.drawRoundedRect(box, 4, 4)
            if wide:
                p.setPen(QColor("#ffffff"))
                p.drawText(box, Qt.AlignmentFlag.AlignCenter, tx)

    def music(self) -> dict | None:
        """O som que dá o ritmo: o selecionado ou o áudio mais longo."""
        return music(self.doc, self.ctx.selection)

    def _beats_for_effects(self) -> None:
        """Um efeito no ritmo foi aplicado e ninguém detectou as batidas ainda: detecta sozinho, uma vez por música."""
        doc = self.doc
        if not doc or not any(f["type"] in BEAT_EFFECTS for tr in doc["tracks"] for c in tr["clips"] for f in c["effects"]) or beat_clips(doc):
            return
        c = music(doc)
        if c and c["asset_id"] not in self._asked:
            self._asked.add(c["asset_id"])
            self._do(lambda: self.ctx.media.detect_beats(c["asset_id"]))
        elif not c and "" not in self._asked:
            self._asked.add("")
            self.message.emit("Este efeito segue a música: coloque uma na timeline.", "warning")

    def find_beats(self) -> None:
        c = self.music()
        if c:
            self.show_beats = True
            self._do(lambda: self.ctx.media.detect_beats(c["asset_id"], client="Você", source="usuario"))

    # ------------------------------------------------------------ pintura
    def strip(self, aid: str) -> QPixmap | None:
        if aid not in self.pix:
            s = self.ctx.media.strips.get(aid)
            if not s:
                return None
            a = np.ascontiguousarray(s.img)
            self.pix[aid] = QPixmap.fromImage(QImage(a.data, a.shape[1], a.shape[0], a.shape[1] * 3, QImage.Format.Format_BGR888))
        return self.pix[aid]

    def paintEvent(self, e: Any) -> None:
        p = QPainter(self.viewport())
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        W, H = self.viewport().width(), self.viewport().height()
        p.fillRect(0, 0, W, H, QColor(theme.BG0))
        doc = self.doc
        if not doc:
            p.end()
            return
        rows = self.rows()
        sel = set(self.ctx.selection)
        p.save()
        p.setClipRect(HEAD, RULER, W - HEAD, H - RULER)
        for tr, y, h in rows:
            if y > H or y + h < RULER:
                continue
            p.fillRect(QRectF(HEAD, y, W, h), QColor("#181b20" if not tr["locked"] else "#1a1717"))
        moving = self.drag["ghost"] if self.drag and self.drag["mode"] == "move" and self.drag.get("ghost") else {}
        for tr, y, h in rows:
            if y > H or y + h < RULER:
                continue
            for c in tr["clips"]:
                if c["id"] in moving:
                    continue
                g = self.drag.get("trim") if self.drag and self.drag["mode"] == "trim" and self.drag["id"] == c["id"] else None
                r = self.rect(c, y, h)
                if r.right() < HEAD or r.left() > W:
                    continue
                if g:
                    r = QRectF(self.x(g[0]), y, max(2.0, (g[1] - g[0]) * self.pps), h)
                self._clip(p, doc, tr, c, r, c["id"] in sel, g)
        for t in doc["transitions"]:
            self._transition(p, rows, t, moving)
        for cid, (start, tid, ok) in moving.items():
            c = self.drag["clips"][cid]
            row = next((r for r in rows if r[0]["id"] == tid), None)
            if row:
                p.setOpacity(0.85)
                r = QRectF(self.x(start), row[1], max(2.0, c["duration"] * self.pps), row[2])
                self._clip(p, doc, row[0], c, r, True, None)
                p.setOpacity(1)
                if not ok:
                    p.setPen(QPen(QColor(theme.WARN), 2, Qt.PenStyle.DashLine))
                    p.setBrush(QColor(224, 176, 74, 50))
                    p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 5, 5)
        self._review_area(p, doc, W, H)
        self._beat_overlay(p, rows, W, H)
        if self.drop:
            r = QRectF(self.x(self.drop["t"]), self.drop["y"], max(6.0, self.drop["dur"] * self.pps), self.drop["h"])
            p.setPen(QPen(QColor(theme.ACCENT), 1.5, Qt.PenStyle.DashLine))
            p.setBrush(QColor(242, 169, 59, 45))
            p.drawRoundedRect(r, 5, 5)
        if self.snap_line is not None:
            p.setPen(QPen(QColor(theme.ACCENT_HI), 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(self.x(self.snap_line), RULER), QPointF(self.x(self.snap_line), H))
        if not any(tr["clips"] for tr in doc["tracks"]):
            p.setPen(QColor(theme.DIM))
            p.drawText(QRectF(HEAD, RULER, W - HEAD, H - RULER), Qt.AlignmentFlag.AlignCenter,
                       "Arraste vídeos, imagens ou músicas para cá")
        p.restore()
        self._ruler(p, doc, W)
        self._headers(p, rows, H)
        x = self.x(self.playhead)
        if x >= HEAD - 0.5:
            p.setPen(QPen(QColor(theme.ACCENT), 1.5))
            p.drawLine(QPointF(x, 12), QPointF(x, H))
            p.setBrush(QColor(theme.ACCENT))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon(QPolygonF([QPointF(x - 6, 8), QPointF(x + 6, 8), QPointF(x + 6, 15), QPointF(x, 22), QPointF(x - 6, 15)]))
        p.end()

    def _ruler(self, p: QPainter, doc: dict, W: int) -> None:
        p.fillRect(0, 0, W, RULER, QColor(theme.BG1))
        fps = doc["settings"]["fps"]
        steps = [1 / fps, 2 / fps, 5 / fps, 10 / fps, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600]
        major = next((s for s in steps if s * self.pps >= 84), 3600)
        minor = major / (5 if major not in (15, 30, 60, 1800) else 6 if major != 15 else 3)
        f = QFont(p.font())
        f.setPixelSize(11)
        p.setFont(f)
        p.save()
        p.setClipRect(HEAD, 0, W - HEAD, RULER)
        i = int(self.t(HEAD) / minor)
        end = self.t(W) + minor
        per = round(major / minor)
        while i * minor <= end:
            t, x = i * minor, self.x(i * minor)
            big = i % per == 0
            p.setPen(QColor("#4a515d" if big else "#333942"))
            p.drawLine(QPointF(x, RULER - (10 if big else 5)), QPointF(x, RULER))
            if big:
                p.setPen(QColor(theme.DIM))
                s = fmt_time(t, fps) if major < 1 else fmt_time(t)[:8]
                p.drawText(QPointF(x + 4, 13), s[3:] if s.startswith("00:") else s)
            i += 1
        self._review_tags(p, doc, W)
        for m in doc["markers"]:
            x = self.x(m["time"])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(m["color"]))
            p.drawPolygon(QPolygonF([QPointF(x - 5, 15), QPointF(x + 5, 15), QPointF(x + 5, 22), QPointF(x, 27), QPointF(x - 5, 22)]))
            if m["label"]:
                p.setPen(QColor(m["color"]))
                p.drawText(QPointF(x + 8, 25), m["label"][:24])
        p.restore()
        p.setPen(QColor(theme.LINE))
        p.drawLine(0, RULER, W, RULER)

    def _reviews(self) -> list[tuple[dict, float, float]]:
        """Partes marcadas que ainda precisam de atenção, com as posições na tela."""
        return [(r, self.x(r["start"]), max(self.x(r["start"]) + 6, self.x(r["end"]))) for r in self.doc.get("reviews", []) if r["status"] != "aprovado"]

    def _review_area(self, p: QPainter, doc: dict, W: int, H: int) -> None:
        for r, a, b in self._reviews():
            if b < HEAD or a > W:
                continue
            on = r["id"] == self.review
            c = QColor(REVIEW if r["status"] == "pendente" else REVIEW_CHANGE)
            c.setAlpha(64 if on else 34)
            p.fillRect(QRectF(a, RULER, b - a, H - RULER), c)
            c.setAlpha(255 if on else 150)
            p.setPen(QPen(c, 2 if on else 1))
            p.drawLine(QPointF(a, RULER), QPointF(a, H))
            p.drawLine(QPointF(b, RULER), QPointF(b, H))

    def _review_tags(self, p: QPainter, doc: dict, W: int) -> None:
        """Faixa na régua com o recado; clicar nela abre a parte na barra de verificação."""
        for r, a, b in self._reviews():
            if b < HEAD or a > W:
                continue
            q = QRectF(a, 0, b - a, RULER - 1)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(REVIEW if r["status"] == "pendente" else REVIEW_CHANGE))
            p.drawRoundedRect(q, 4, 4)
            t = "Verificar: " + r["message"] if r["status"] == "pendente" else "Mudança pedida: " + (r["answer"] or r["message"])
            v = q.intersected(QRectF(HEAD, 0, W - HEAD, RULER))
            if v.width() > 30:
                p.setPen(QColor("#15121f"))
                p.drawText(v.adjusted(6, 0, -4, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                           p.fontMetrics().elidedText(t.replace("\n", " "), Qt.TextElideMode.ElideRight, int(v.width() - 10)))

    def _buttons(self, tr: dict, y: float, h: float) -> list[tuple[str, QRectF, str, str]]:
        """(ação, área, ícone, dica) dos botões do cabeçalho."""
        by = y + h - 25
        out = []
        if tr["type"] == "video":
            out.append(("hidden", QRectF(8, by, 22, 20), "eyeoff" if tr["hidden"] else "eye", "Mostrar faixa" if tr["hidden"] else "Ocultar faixa"))
        out.append(("muted", QRectF(8 + 26 * len(out), by, 22, 20), "mute" if tr["muted"] else "volume", "Ativar som" if tr["muted"] else "Silenciar faixa"))
        out.append(("solo", QRectF(8 + 26 * len(out), by, 22, 20), "S", "Ouvir só esta faixa (solo)"))
        out.append(("locked", QRectF(8 + 26 * len(out), by, 22, 20), "lock" if tr["locked"] else "unlock", "Desbloquear faixa" if tr["locked"] else "Bloquear faixa"))
        return out

    def _headers(self, p: QPainter, rows: list, H: int) -> None:
        p.fillRect(0, 0, HEAD, H, QColor(theme.BG1))
        p.save()
        p.setClipRect(0, RULER, HEAD, H - RULER)
        for tr, y, h in rows:
            if y > H or y + h < RULER:
                continue
            p.fillRect(QRectF(0, y, HEAD - 1, h), QColor(theme.BG2))
            p.fillRect(QRectF(0, y, 3, h), QColor(theme.CLIP["video" if tr["type"] == "video" else "audio"]).lighter(130))
            f = QFont(p.font())
            f.setPixelSize(12)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor(theme.TEXT if not tr["hidden"] else theme.FAINT))
            nm = tr["name"] if tr["name"] == tr["id"] else f"{tr['id']} · {tr['name']}"
            p.drawText(QRectF(10, y + 5, HEAD - 16, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(nm, Qt.TextElideMode.ElideRight, HEAD - 18))
            for key, r, ic, _ in self._buttons(tr, y, h):
                on = tr[key]
                if on:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(theme.ACCENT_LO))
                    p.drawRoundedRect(r, 4, 4)
                col = theme.ACCENT_HI if on else theme.DIM
                if ic == "S":
                    p.setPen(QColor(col))
                    p.drawText(r, Qt.AlignmentFlag.AlignCenter, "S")
                else:
                    p.drawPixmap(QPointF(r.x() + 3, r.y() + 2), theme.pixmap(ic, 16, col))
        p.restore()
        p.fillRect(0, 0, HEAD, RULER, QColor(theme.BG1))
        p.setPen(QColor(theme.LINE))
        p.drawLine(HEAD - 1, 0, HEAD - 1, H)
        p.drawLine(0, RULER, HEAD, RULER)

    def _clip(self, p: QPainter, doc: dict, tr: dict, c: dict, r: QRectF, sel: bool, trim: Any) -> None:
        W = self.viewport().width()
        path = QPainterPath()
        path.addRoundedRect(r, 5, 5)
        base = QColor(theme.CLIP[c["kind"]])
        off = tr["hidden"] or (c["kind"] == "audio" and (tr["muted"] or c["muted"]))
        p.save()
        p.setClipPath(path, Qt.ClipOperation.IntersectClip)
        p.fillRect(r, base)
        cc = c
        if trim:                                    # pré-visualiza a borda nova sem alterar o projeto
            d = trim[0] - c["start"]
            if c["kind"] in ("video", "audio"):
                cc = {**c, "source_in": c["source_in"] + (0 if c["reverse"] else d * c["speed"]), "duration": trim[1] - trim[0]}
        audio_h = 0.0
        a = doc["assets"].get(c.get("asset_id") or "")
        if c["kind"] in ("video", "image"):
            audio_h = 17.0 if c["kind"] == "video" and a and a.get("has_audio") else 0.0
            pm = self.strip(c["asset_id"])
            if pm and a:
                s = self.ctx.media.strips[c["asset_id"]]
                th = r.height() - audio_h
                tw = max(12.0, s.width * th / s.img.shape[0])
                x = r.x() + max(0, int((HEAD - r.x()) / tw)) * tw
                while x < min(r.right(), W):
                    i = 0
                    if c["kind"] == "video":
                        st = float(source_times(cc, np.array([(x - r.x()) / self.pps]))[0])
                        i = s.index(st)
                    p.drawPixmap(QRectF(x, r.y(), tw, th), pm, QRectF(i * s.width, 0, s.width, s.img.shape[0]))
                    x += tw
                p.fillRect(QRectF(r.x(), r.y(), r.width(), 18), QColor(12, 14, 17, 165))
        if c["kind"] == "audio" or audio_h:
            wr = QRectF(r.x(), r.bottom() - audio_h, r.width(), audio_h) if audio_h else r.adjusted(0, 16, 0, -2)
            if audio_h:
                p.fillRect(wr, QColor("#1d3a35"))
            self._wave(p, cc, wr, bool(c["muted"] or tr["muted"]))
            if self.show_beats and a and a.get("beats"):
                self._beat_ticks(p, c if not trim else {**cc, "start": trim[0]}, a, wr)
        if c["kind"] == "text":
            p.setPen(QColor(255, 255, 255, 190))
            f = QFont(p.font())
            f.setPixelSize(12)
            p.setFont(f)
            p.drawText(r.adjusted(8, 19, -6, -4), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                       p.fontMetrics().elidedText(c["text"]["content"].replace("\n", " ⏎ "), Qt.TextElideMode.ElideRight, int(max(0, r.width() - 14))))
        if c["kind"] == "shape":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(c["shape"]["color"]))
            p.drawRoundedRect(QRectF(r.x() + 9, r.y() + 24, 26, 16), 3, 3)
        # fades
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 120))
        fi, fo = max(c["fade_in"], c["audio_fade_in"]) * self.pps, max(c["fade_out"], c["audio_fade_out"]) * self.pps
        if fi > 1:
            p.drawPolygon(QPolygonF([r.topLeft(), QPointF(r.x() + fi, r.y()), r.bottomLeft()]))
        if fo > 1:
            p.drawPolygon(QPolygonF([r.topRight(), QPointF(r.right() - fo, r.y()), r.bottomRight()]))
        # nome e avisos
        f = QFont(p.font())
        f.setPixelSize(11)
        f.setBold(True)
        p.setFont(f)
        tags = ""
        if c["kind"] in ("video", "audio"):
            if c["keyframes"].get("speed"):
                tags += "  ⏩ variável"
            elif c["speed"] != 1:
                tags += f"  {c['speed']:g}x"
            if c["reverse"]:
                tags += "  ◀ reverso"
        if c["effects"]:
            tags += "  fx"
        x0 = max(r.x(), HEAD) + 7
        p.setPen(QColor("#ffffff"))
        if r.right() - x0 > 18:
            nm = c["name"] if c["kind"] != "text" else "Texto"
            if a and a.get("missing"):
                nm = "⚠ arquivo ausente: " + nm
            p.drawText(QRectF(x0, r.y() + 1, r.right() - x0 - 5, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       p.fontMetrics().elidedText(nm + tags, Qt.TextElideMode.ElideRight, int(r.right() - x0 - 5)))
        # keyframes
        ks = sorted({round(k["t"], 4) for v in c["keyframes"].values() for k in v if -1e-3 <= k["t"] <= c["duration"] + 1e-3})
        if ks:
            y = self._kf_y(r)
            p.setPen(QPen(QColor("#1b1407"), 1))
            p.setBrush(QColor(theme.ACCENT_HI if sel else "#c9c2b4"))
            dk = self.drag if self.drag and self.drag["mode"] == "key" and self.drag["id"] == c["id"] else None
            for k in ks:
                t = dk["t"] if dk and abs(dk["t0"] - k) < 1e-3 else k
                self._diamond(p, r.x() + t * self.pps, y)
        if off:
            p.fillRect(r, QColor(14, 16, 19, 150))
        p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(theme.ACCENT) if sel else base.lighter(140), 2 if sel else 1))
        p.drawPath(path) if not sel else p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 4.5, 4.5)

    @staticmethod
    def _kf_y(r: QRectF) -> float:
        return r.bottom() - 9

    @staticmethod
    def _diamond(p: QPainter, x: float, y: float, s: float = 5) -> None:
        p.drawPolygon(QPolygonF([QPointF(x, y - s), QPointF(x + s, y), QPointF(x, y + s), QPointF(x - s, y)]))

    def _wave(self, p: QPainter, c: dict, r: QRectF, muted: bool) -> None:
        pk = self.ctx.media.peaks.get(c["asset_id"])
        mid, half = r.center().y(), r.height() / 2 - 1
        if pk is None or not len(pk):
            p.setPen(QPen(QColor(255, 255, 255, 60), 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(r.x(), mid), QPointF(r.right(), mid))
            return
        x0, x1 = max(HEAD, int(r.x())), min(self.viewport().width(), int(r.right()) + 1)
        n = x1 - x0
        if n < 2:
            return
        ts = (np.arange(n + 1) + x0 - r.x()) / self.pps
        ix = np.clip(source_times(c, ts) * 100, 0, len(pk) - 1).astype(int)
        lo_i, hi_i = np.minimum(ix[:-1], ix[1:]), np.maximum(ix[:-1], ix[1:])
        a, b = int(lo_i.min()), int(hi_i.max()) + 1
        seg = pk[a:b]
        if b - a > n * 1.2:                          # vários picos por pixel: usa o extremo de cada coluna
            order = 1 if lo_i[-1] >= lo_i[0] else -1
            st = (lo_i if order == 1 else lo_i[::-1]) - a
            st = np.maximum.accumulate(st)
            mn, mx = np.minimum.reduceat(seg[:, 0], st), np.maximum.reduceat(seg[:, 1], st)
            if order < 0:
                mn, mx = mn[::-1], mx[::-1]
        else:
            mn, mx = seg[lo_i - a, 0], seg[lo_i - a, 1]
        g = min(2.0, c["props"]["volume"]) if not c["keyframes"].get("volume") else 1.0
        mn, mx = np.clip(mn * g, -1, 1), np.clip(mx * g, -1, 1)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.setPen(QColor("#5f6b68" if muted else "#8fe0c0"))
        p.drawLines([QLineF(x0 + i, mid - mx[i] * half, x0 + i, mid - mn[i] * half + 0.5) for i in range(n)])
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    def _tr_rect(self, rows: list, t: dict) -> QRectF | None:
        for tr, y, h in rows:
            if tr["id"] == t["track_id"]:
                b = next((c for c in tr["clips"] if c["id"] == t["to_clip"]), None)
                if b:
                    w = max(14.0, t["duration"] * self.pps)
                    return QRectF(self.x(b["start"]) - w / 2, y + h * 0.3, w, h * 0.4)
        return None

    def _transition(self, p: QPainter, rows: list, t: dict, moving: dict) -> None:
        r = self._tr_rect(rows, t)
        if not r or t["from_clip"] in moving or t["to_clip"] in moving:
            return
        on = t["id"] == self.sel_transition
        p.setPen(QPen(QColor(theme.ACCENT if on else "#f0f2f5"), 1.5))
        p.setBrush(QColor(20, 23, 28, 215))
        p.drawRoundedRect(r, 4, 4)
        p.setPen(QPen(QColor(theme.ACCENT_HI), 1.3))
        m = r.adjusted(4, 4, -4, -4)
        p.drawLine(m.bottomLeft(), m.topRight())
        p.drawLine(m.topLeft(), m.bottomRight())

    # ------------------------------------------------------------ localizar sob o mouse
    def hit(self, pos: QPointF) -> tuple:
        x, y = pos.x(), pos.y()
        if y < RULER:
            return ("ruler",)
        row = self.row_at(y)
        if not row:
            return ("empty",)
        tr, ry, rh = row
        if x < HEAD:
            for key, r, _, tip in self._buttons(tr, ry, rh):
                if r.contains(pos):
                    return ("button", tr, key, tip)
            return ("header", tr)
        for t in (self.doc or {}).get("transitions", []):
            r = self._tr_rect([row], t)
            if r and r.contains(pos):
                return ("transition", t)
        for c in reversed(tr["clips"]):
            r = self.rect(c, ry, rh)
            if r.adjusted(-3, 0, 3, 0).contains(pos):
                if c["id"] in self.ctx.selection and abs(y - self._kf_y(r)) < 7:
                    for v in c["keyframes"].values():
                        for k in v:
                            if abs(r.x() + k["t"] * self.pps - x) < 6:
                                return ("key", tr, c, round(k["t"], 4))
                e = min(EDGE, max(2.0, r.width() / 4))
                if x - r.left() < e:
                    return ("left", tr, c)
                if r.right() - x < e:
                    return ("right", tr, c)
                return ("clip", tr, c)
        return ("empty", tr)

    def _snap_points(self, skip: set[str]) -> list[float]:
        pts = [0.0, self.playhead]
        for tr in self.doc["tracks"]:
            for c in tr["clips"]:
                if c["id"] not in skip:
                    pts += [c["start"], c["start"] + c["duration"]]
        return pts + [m["time"] for m in self.doc["markers"]] + [h[0] for h in self.beats()[0]]

    def _snapped(self, cands: list[float], skip: set[str], alt: bool) -> tuple[float, float | None]:
        """Deslocamento para encaixar algum dos tempos em um ponto próximo."""
        if not self.snap or alt:
            return 0.0, None
        best = (9 / self.pps, 0.0, None)
        for q in self._snap_points(skip):
            for v in cands:
                d = q - v
                if abs(d) < best[0]:
                    best = (abs(d), d, q)
        return best[1], best[2]

    def _frame(self, t: float) -> float:
        f = self.doc["settings"]["fps"]
        return max(0.0, round(t * f) / f)

    # ------------------------------------------------------------ mouse
    def mousePressEvent(self, e: Any) -> None:
        if not self.doc:
            return
        h = self.hit(e.position())
        if e.button() == Qt.MouseButton.RightButton:
            self._menu(h, e.globalPosition().toPoint(), e.position())
            return
        if e.button() == Qt.MouseButton.MiddleButton:
            self.drag = {"mode": "pan", "x": e.position().x(), "v": self.horizontalScrollBar().value()}
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        k = h[0]
        if k != "transition" and self.sel_transition:
            self.sel_transition = ""
        if k == "ruler" and e.position().x() >= HEAD:
            r = next((r for r, a, b in self._reviews() if a <= e.position().x() <= b), None)
            if r:
                self.review_clicked.emit(r["id"])
            self.drag = {"mode": "scrub"}
            self._scrub(e.position().x())
        elif k == "button":
            self._do(lambda: self.ctx.editor.update_track(h[1]["id"], **{h[2]: not h[1][h[2]]}))
        elif k == "transition":
            self.sel_transition = h[1]["id"]
            self.ctx.select([])
            self.ctx.selection_changed.emit([])
        elif k == "key":
            self.drag = {"mode": "key", "id": h[2]["id"], "t0": h[3], "t": h[3], "x": e.position().x()}
        elif k in ("left", "right"):
            self.ctx.select([h[2]["id"]])
            if not h[1]["locked"]:
                c = h[2]
                self.drag = {"mode": "trim", "id": c["id"], "side": k, "x": e.position().x(), "trim": None}
        elif k == "clip":
            c = h[2]
            multi = e.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
            s = list(self.ctx.selection)
            if multi:
                s = [i for i in s if i != c["id"]] if c["id"] in s else [*s, c["id"]]
                self.ctx.select(s)
            elif c["id"] not in s:
                self.ctx.select([c["id"]])
            if c["id"] in self.ctx.selection:
                clips = {k["id"]: k for t in self.doc["tracks"] if not t["locked"] for k in t["clips"] if k["id"] in self.ctx.selection}
                if clips:
                    self.drag = {"mode": "move", "main": c["id"], "x": e.position().x(), "y": e.position().y(), "clips": clips,
                                 "tracks": {k["id"]: t["id"] for t in self.doc["tracks"] for k in t["clips"] if k["id"] in clips},
                                 "ghost": {}, "click": not multi}
        else:
            if e.position().x() >= HEAD:
                self.ctx.select([])
                self.drag = {"mode": "scrub"}
                self._scrub(e.position().x())
        self.viewport().update()

    def _scrub(self, x: float) -> None:
        self.ctx.player.seek(self._frame(self.t(x)))

    def mouseMoveEvent(self, e: Any) -> None:
        if not self.doc:
            return
        x, y = e.position().x(), e.position().y()
        alt = bool(e.modifiers() & Qt.KeyboardModifier.AltModifier)
        d = self.drag
        if not d:
            h = self.hit(e.position())
            cur = {"left": Qt.CursorShape.SizeHorCursor, "right": Qt.CursorShape.SizeHorCursor, "button": Qt.CursorShape.PointingHandCursor,
                   "key": Qt.CursorShape.PointingHandCursor, "transition": Qt.CursorShape.PointingHandCursor}.get(h[0], Qt.CursorShape.ArrowCursor)
            self.viewport().setCursor(cur)
            tip = h[3] if h[0] == "button" else ""
            if h[0] == "transition":
                tip = f"{TRANSITIONS[h[1]['type']]} · {h[1]['duration']:g}s"
            elif h[0] == "clip":
                c = h[2]
                tip = f"{c['name']}\n{fmt_time(c['start'])} → {fmt_time(c['start'] + c['duration'])}  ({c['duration']:.2f}s)"
            self.viewport().setToolTip(tip)
            return
        m = d["mode"]
        if m == "scrub":
            self._scrub(x)
        elif m == "pan":
            self.horizontalScrollBar().setValue(int(d["v"] - (x - d["x"])))
        elif m == "key":
            _, c = self.ctx.editor.clip(d["id"])
            d["t"] = max(0.0, min(c["duration"], self._frame(c["start"] + d["t0"] + (x - d["x"]) / self.pps) - c["start"]))
            QToolTip.showText(e.globalPosition().toPoint(), fmt_time(c["start"] + d["t"]), self)
        elif m == "trim":
            _, c = self.ctx.editor.clip(d["id"])
            s, en = c["start"], c["start"] + c["duration"]
            dt = (x - d["x"]) / self.pps
            v = (s if d["side"] == "left" else en) + dt
            off, self.snap_line = self._snapped([v], {c["id"]}, alt)
            v = v + off if self.snap_line is not None else self._frame(v)
            lo, hi = self._limits(c)
            if d["side"] == "left":
                s = max(lo, min(v, en - 0.04))
            else:
                en = min(hi, max(v, s + 0.04))
            d["trim"] = (s, en)
            QToolTip.showText(e.globalPosition().toPoint(), f"{fmt_time(s)} → {fmt_time(en)}\nDuração {en - s:.2f}s", self)
        elif m == "move":
            if not d["ghost"] and abs(x - d["x"]) < 4 and abs(y - d["y"]) < 6:
                return
            self._move_ghost(x, y, alt)
            self._auto.start() if x > self.viewport().width() - 30 or (x < HEAD + 20) else self._auto.stop()
            d["last"] = (x, y, alt)
        self.viewport().update()

    def _limits(self, c: dict) -> tuple[float, float]:
        """Até onde as bordas podem ir sem invadir vizinhos nem passar do fim da mídia."""
        lo, hi = 0.0, 1e9
        for tr in self.doc["tracks"]:
            if any(k["id"] == c["id"] for k in tr["clips"]):
                for k in tr["clips"]:
                    if k["id"] != c["id"]:
                        if k["start"] + k["duration"] <= c["start"] + 1e-3:
                            lo = max(lo, k["start"] + k["duration"])
                        elif k["start"] >= c["start"] + c["duration"] - 1e-3:
                            hi = min(hi, k["start"])
        if c["kind"] in ("video", "audio") and not c["keyframes"].get("speed"):
            total = self.doc["assets"].get(c["asset_id"], {}).get("duration", 1e9)
            before = c["source_in"] / c["speed"]
            after = (total - c["source_in"]) / c["speed"] - c["duration"]
            if c["reverse"]:
                before, after = after, before
            lo, hi = max(lo, c["start"] - before), min(hi, c["start"] + c["duration"] + max(0.0, after))
        return lo, hi

    def _move_ghost(self, x: float, y: float, alt: bool) -> None:
        d = self.drag
        main = d["clips"][d["main"]]
        dt = (x - d["x"]) / self.pps
        skip = set(d["clips"])
        cands = [v + dt for c in d["clips"].values() for v in (c["start"], c["start"] + c["duration"])]
        off, self.snap_line = self._snapped(cands, skip, alt)
        s = main["start"] + dt + off
        if self.snap_line is None:
            s = self._frame(s)
        dt = s - main["start"]
        dt = max(dt, -min(c["start"] for c in d["clips"].values()))
        shift = 0
        row = self.row_at(y)
        ids = [t["id"] for t in self.doc["tracks"]]
        types = {t["id"]: t for t in self.doc["tracks"]}
        want = "audio" if main["kind"] == "audio" else "video"
        if row and row[0]["type"] == want:
            shift = ids.index(row[0]["id"]) - ids.index(d["tracks"][d["main"]])
        g = {}
        for cid, c in d["clips"].items():
            i = ids.index(d["tracks"][cid]) + (shift if (c["kind"] == "audio") == (main["kind"] == "audio") else 0)
            tid = ids[i] if 0 <= i < len(ids) and types[ids[i]]["type"] == types[d["tracks"][cid]]["type"] \
                and not types[ids[i]]["locked"] else d["tracks"][cid]
            st = c["start"] + dt
            ok = not any(k["id"] not in skip and k["start"] < st + c["duration"] - 1e-4 and k["start"] + k["duration"] > st + 1e-4
                         for k in types[tid]["clips"])
            g[cid] = (st, tid, ok)
        d["ghost"] = g

    def _auto_scroll(self) -> None:
        d = self.drag
        if not d or d["mode"] != "move" or "last" not in d:
            self._auto.stop()
            return
        x, y, alt = d["last"]
        step = 14 if x > self.viewport().width() - 30 else -14
        sb = self.horizontalScrollBar()
        old = sb.value()
        if step > 0 and old + step > sb.maximum():
            sb.setMaximum(old + step)
        sb.setValue(old + step)
        d["x"] -= sb.value() - old
        self._move_ghost(x, y, alt)
        self.viewport().update()

    def mouseReleaseEvent(self, e: Any) -> None:
        d, self.drag = self.drag, None
        self.snap_line = None
        self._auto.stop()
        if not d:
            return
        if d["mode"] == "move":
            if d["ghost"]:
                self._commit_move(d)
            elif d["click"] and len(self.ctx.selection) > 1:
                self.ctx.select([d["main"]])
        elif d["mode"] == "trim" and d["trim"]:
            _, c = self.ctx.editor.clip(d["id"])
            a, b = d["trim"]
            self._do(lambda: self.ctx.editor.trim_clip(d["id"], a if d["side"] == "left" else None, b if d["side"] == "right" else None))
        elif d["mode"] == "key":
            _, c = self.ctx.editor.clip(d["id"])
            if abs(d["t"] - d["t0"]) > 1e-3:
                def move() -> None:
                    with self.ctx.editor.transaction("Mover keyframe"):
                        for v in list(c["keyframes"].values()):
                            for k in list(v):
                                if abs(k["t"] - d["t0"]) < 1e-3:
                                    self.ctx.editor.update_keyframe(c["id"], k["id"], c["start"] + d["t"])
                self._do(move)
            else:
                self.ctx.player.seek(c["start"] + d["t0"])
        self._ranges()
        self.viewport().update()

    def _commit_move(self, d: dict) -> None:
        g = d["ghost"]
        ed = self.ctx.editor

        def run() -> None:
            if len(g) == 1 or not all(ok for _, _, ok in g.values()):
                with ed.transaction("Mover elemento" if len(g) == 1 else f"Mover {len(g)} elementos"):
                    for cid, (s, tid, ok) in sorted(g.items(), key=lambda kv: kv[1][0], reverse=d["clips"][d["main"]]["start"] < g[d["main"]][0]):
                        ed.move_clip(cid, s, tid, None if ok else "new_track")
            else:
                ed.move_many([{"clip_id": cid, "start": s, "track_id": tid} for cid, (s, tid, _) in g.items()])
        self._do(run)
        if not all(ok for _, _, ok in g.values()):
            self.message.emit("O lugar estava ocupado, então usei outra faixa.", "info")

    def mouseDoubleClickEvent(self, e: Any) -> None:
        h = self.hit(e.position())
        if h[0] == "header":
            self._rename(h[1])
        elif h[0] == "clip":
            self.ctx.player.seek(h[2]["start"])

    def wheelEvent(self, e: Any) -> None:
        dy = e.angleDelta().y() or e.angleDelta().x()
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.set_zoom(self.pps * (1.18 if dy > 0 else 1 / 1.18), e.position().x())
        elif e.modifiers() & Qt.KeyboardModifier.ShiftModifier or not self.verticalScrollBar().maximum() or e.position().y() < RULER:
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - dy)
        else:
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - dy // 2)
        e.accept()

    # ------------------------------------------------------------ ações
    def _do(self, fn: Any) -> Any:
        try:
            return fn()
        except ValueError as ex:
            self.message.emit(str(ex), "error")
        return None

    def _rename(self, tr: dict) -> None:
        n, ok = QInputDialog.getText(self, "Renomear faixa", "Nome da faixa:", text=tr["name"])
        if ok and n.strip():
            self._do(lambda: self.ctx.editor.update_track(tr["id"], name=n.strip()))

    def targets(self) -> list[dict]:
        """Clipes selecionados ou, sem seleção, os que estão sob o cursor."""
        out = []
        for tr in self.doc["tracks"] if self.doc else []:
            for c in tr["clips"]:
                under = c["start"] + 0.02 < self.playhead < c["start"] + c["duration"] - 0.02
                if (c["id"] in self.ctx.selection) if self.ctx.selection else (under and not tr["locked"]):
                    out.append(c)
        return out

    def split(self) -> None:
        cs = [c for c in self.targets() if c["start"] + 0.02 < self.playhead < c["start"] + c["duration"] - 0.02]
        if not cs:
            self.message.emit("Coloque o cursor sobre o elemento que quer dividir.", "warning")
            return

        def run() -> None:
            with self.ctx.editor.transaction("Dividir no cursor"):
                for c in cs:
                    self.ctx.editor.split_clip(c["id"], self.playhead)
        self._do(run)

    def delete(self, ripple: bool = False) -> None:
        if self.sel_transition:
            t, self.sel_transition = self.sel_transition, ""
            self._do(lambda: self.ctx.editor.remove_transition(t))
            self.ctx.selection_changed.emit(self.ctx.selection)
        elif self.ctx.selection:
            ids = list(self.ctx.selection)
            self._do(lambda: self.ctx.editor.remove_clips(ids, ripple))

    def duplicate(self) -> None:
        for i in list(self.ctx.selection):
            self._do(lambda i=i: self.ctx.editor.duplicate_clip(i))

    def copy(self) -> None:
        if self.ctx.selection:
            self.clipboard = list(self.ctx.selection)

    def paste(self) -> None:
        cs = [c for tr in self.doc["tracks"] for c in tr["clips"] if c["id"] in self.clipboard] if self.doc else []
        if not cs:
            return
        t0 = min(c["start"] for c in cs)

        def run() -> None:
            with self.ctx.editor.transaction("Colar"):
                for c in cs:
                    self.ctx.editor.duplicate_clip(c["id"], self.playhead + c["start"] - t0)
        self._do(run)

    def _menu(self, h: tuple, at: QPoint, pos: QPointF) -> None:
        ed, m = self.ctx.editor, QMenu(self)
        if h[0] in ("clip", "left", "right", "key"):
            c = h[2]
            if c["id"] not in self.ctx.selection:
                self.ctx.select([c["id"]])
            m.addAction("Dividir no cursor\tS", self.split)
            m.addAction("Duplicar\tCtrl+D", self.duplicate)
            m.addAction("Copiar\tCtrl+C", self.copy)
            m.addSeparator()
            if c["kind"] != "audio":
                m.addAction("Trazer para a frente", lambda: self._do(lambda: ed.set_layer_order(c["id"], "front")))
                m.addAction("Enviar para o fundo", lambda: self._do(lambda: ed.set_layer_order(c["id"], "back")))
            tm = m.addMenu("Transição com o próximo")
            for k, v in TRANSITIONS.items():
                tm.addAction(v, lambda k=k: self._do(lambda: ed.add_transition(c["id"], None, k, 1.0)))
            a = self.doc["assets"].get(c.get("asset_id") or "") or {}
            if c["kind"] == "video" and a.get("has_audio"):
                m.addAction("Separar o áudio", lambda: self._do(lambda: ed.extract_audio(c["id"])))
            if c["kind"] in ("video", "audio") and a.get("has_audio"):
                m.addAction("Ativar som" if c["muted"] else "Silenciar", lambda: self._do(lambda: ed.set_properties(c["id"], muted=not c["muted"])))
                m.addAction("Detectar batidas", lambda: self._do(lambda: self.ctx.media.detect_beats(c["asset_id"], client="Você", source="usuario")))
                m.addAction("Transcrever a fala", lambda: self._do(lambda: self.ctx.transcripts.start(clip_id=c["id"], client="Você", source="usuario")))
            m.addSeparator()
            if c["kind"] == "image":
                m.addAction("Tirar o fundo", lambda: self._do(lambda: self.ctx.cutout.start(clip_id=c["id"], client="Você", source="usuario")))
            m.addAction("Remover\tDel", self.delete)
            m.addAction("Remover e fechar o espaço\tShift+Del", lambda: self.delete(True))
        elif h[0] == "transition":
            t = h[1]
            tm = m.addMenu("Trocar por")
            for k, v in TRANSITIONS.items():
                tm.addAction(v, lambda k=k: self._do(lambda: ed.update_transition(t["id"], k)))
            m.addAction("Remover transição", lambda: self._do(lambda: ed.remove_transition(t["id"])))
        elif h[0] in ("header", "button"):
            tr = h[1]
            m.addAction("Renomear…", lambda: self._rename(tr))
            m.addAction("Nova faixa de vídeo", lambda: self._do(lambda: ed.add_track("video")))
            m.addAction("Nova faixa de áudio", lambda: self._do(lambda: ed.add_track("audio")))
            m.addSeparator()
            order = [t["id"] for t in self.doc["tracks"] if t["type"] == tr["type"]]
            i = order.index(tr["id"])

            def shift(d: int) -> None:
                o = list(order)
                o.insert(i + d, o.pop(i))
                self._do(lambda: ed.set_track_order(o))
            u = m.addAction("Mover para cima", lambda: shift(-1))
            u.setEnabled(i > 0)
            w = m.addAction("Mover para baixo", lambda: shift(1))
            w.setEnabled(i < len(order) - 1)
            m.addSeparator()
            m.addAction("Remover faixa", lambda: self._do(lambda: ed.remove_track(tr["id"], force=True)))
        else:
            t = self._frame(self.t(pos.x()))
            m.addAction("Colar\tCtrl+V", self.paste).setEnabled(bool(self.clipboard))
            m.addAction("Adicionar marcador aqui", lambda: self._do(lambda: ed.add_marker(t)))
            mk = [x for x in self.doc["markers"] if abs(self.x(x["time"]) - pos.x()) < 8]
            if mk:
                m.addAction("Remover este marcador", lambda: self._do(lambda: ed.remove_marker(mk[0]["id"])))
            m.addAction("Nova faixa de vídeo", lambda: self._do(lambda: ed.add_track("video")))
            m.addAction("Nova faixa de áudio", lambda: self._do(lambda: ed.add_track("audio")))
        m.exec(at)

    # ------------------------------------------------------------ arrastar da biblioteca e do Explorer
    @staticmethod
    def _payload(md: Any) -> dict | None:
        if md.hasFormat(MIME):
            return json.loads(bytes(md.data(MIME)).decode("utf-8"))
        if md.hasUrls():
            fs = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            return {"type": "files", "files": fs} if fs else None
        return None

    def dragEnterEvent(self, e: Any) -> None:
        e.acceptProposedAction() if self.doc and self._payload(e.mimeData()) else e.ignore()

    def dragMoveEvent(self, e: Any) -> None:
        pl = self._payload(e.mimeData())
        if not pl:
            return
        self.drop = self._drop_at(pl, e.position())
        e.acceptProposedAction()
        self.viewport().update()

    def dragLeaveEvent(self, e: Any) -> None:
        self.drop, self.snap_line = None, None
        self.viewport().update()

    def _drop_at(self, pl: dict, pos: QPointF) -> dict:
        rows, dur, kind = self.rows(), 4.0, "video"
        if pl["type"] == "asset":
            a = self.doc["assets"].get(pl["id"], {})
            dur = a.get("duration") or 5.0
            kind = "audio" if a.get("kind") == "audio" else "video"
        t = self.t(pos.x())
        off, self.snap_line = self._snapped([t, t + dur], set(), False)
        t = max(0.0, t + off) if self.snap_line is not None else self._frame(t)
        row = self.row_at(pos.y())
        if not row or row[0]["type"] != kind:
            c = [r for r in rows if r[0]["type"] == kind]
            row = c[-1] if kind == "video" else c[0]
        return {"t": t, "track": row[0]["id"], "y": row[1], "h": row[2], "dur": dur if pl["type"] not in ("effect", "transition") else 0.1,
                "clip": self.hit(pos)}

    def dropEvent(self, e: Any) -> None:
        pl = self._payload(e.mimeData())
        d = self._drop_at(pl, e.position()) if pl else None
        self.drop, self.snap_line = None, None
        self.viewport().update()
        if pl and d:
            e.acceptProposedAction()
            QTimer.singleShot(0, lambda: self.place(pl, d["t"], d["track"], d["clip"]))

    def place(self, pl: dict, t: float, track: str | None, h: tuple | None = None) -> None:
        """Executa a soltura (ou o clique duplo) de um item da biblioteca."""
        ed, k = self.ctx.editor, pl["type"]
        if k == "files":
            self.window().import_files(pl["files"], place_at=t)
            return
        if k == "asset":
            r = self._do(lambda: ed.add_media_clip(pl["id"], t, track, on_overlap="new_track" if track else None))
        elif k == "text":
            st = dict(pl.get("style") or {})
            if 0 < st.get("size", 99) < 1:              # modelos usam fração da altura do projeto
                ps = self.doc["settings"]
                st["size"] = round(st["size"] * min(ps["height"], ps["width"] * 1.1))
            if pl.get("preset"):
                from ..core.model import TEXT_PRESETS, preset_style
                st = {**preset_style(pl["preset"], st["size"]), **st}
                pl.setdefault("anim_in", TEXT_PRESETS[pl["preset"]].get("anim_in"))
            pl = {**pl, "style": st}
            r = self._do(lambda: ed.add_text(pl["content"], t, pl.get("duration", 4.0), track, pl.get("style"), self._rel(pl.get("pos")),
                                             pl.get("anim_in"), pl.get("anim_out"), on_overlap="new_track" if track else None))
        elif k == "shape":
            r = self._do(lambda: ed.add_shape(t, 5.0, track, pl["shape"], on_overlap="new_track" if track else None, name=pl["name"]))
        elif k == "effect":
            c = h[2] if h and h[0] in ("clip", "left", "right", "key") else None
            ids = [c["id"]] if c else list(self.ctx.selection)
            if not ids:
                self.message.emit("Selecione um elemento da timeline para aplicar o efeito.", "warning")
                return
            for i in ids:
                self._do(lambda i=i: ed.add_effect(i, pl["id"]))
            return
        elif k == "transition":
            self._drop_transition(pl["id"], t, h)
            return
        else:
            return
        if r:
            self.ctx.select([r["clip_id"]])

    def _rel(self, pos: Any) -> dict | None:
        if not pos:
            return None
        s = self.doc["settings"]
        return {"x": s["width"] * pos[0], "y": s["height"] * pos[1]}

    def _drop_transition(self, typ: str, t: float, h: tuple | None) -> None:
        """Usa o corte mais próximo do ponto (ou o corte depois do elemento selecionado)."""
        best = None
        only = {h[1]["id"]} if h and len(h) > 1 and isinstance(h[1], dict) and "clips" in h[1] else None
        for tr in self.doc["tracks"]:
            if only and tr["id"] not in only:
                continue
            for a, b in zip(tr["clips"], tr["clips"][1:]):
                if abs(a["start"] + a["duration"] - b["start"]) < 0.05:
                    if h is None and self.ctx.selection and not ({a["id"], b["id"]} & set(self.ctx.selection)):
                        continue
                    d = abs(b["start"] - t)
                    if best is None or d < best[0]:
                        best = (d, a, b)
        if not best:
            self.message.emit("Transições ficam entre dois elementos encostados na mesma faixa.", "warning")
            return
        a, b = best[1], best[2]
        self._do(lambda: self.ctx.editor.add_transition(a["id"], b["id"], typ, min(1.0, 1.9 * min(a["duration"], b["duration"]))))
