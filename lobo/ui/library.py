"""Painel esquerdo: mídias, textos, transições, efeitos e legendas."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from PySide6.QtCore import QMimeData, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDrag, QFont, QIcon, QImage, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QMenu, QProgressBar, QStackedWidget, QToolButton,
                               QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from ..core.catalog import AUDIO_EFFECTS, BEAT_EFFECTS, VIDEO_EFFECTS
from ..core.model import TEXT_PRESETS, TRANSITIONS, fmt_time
from ..media.probe import AUDIO_EXT, IMAGE_EXT, VIDEO_EXT
from ..youtube_rules import LABELS
from . import theme
from .common import button, label
from .timeline import MIME

ITEM = Qt.ItemDataRole.UserRole


def _tile(w: int, h: int, bg: str) -> tuple[QPixmap, QPainter]:
    pm = QPixmap(w * 2, h * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(bg))
    p.drawRoundedRect(QRectF(0, 0, w, h), 6, 6)
    return pm, p


class DragList(QListWidget):
    """Grade de itens arrastáveis para a timeline."""
    chosen = Signal(dict)
    menu = Signal(dict, object)

    def __init__(self, icon: QSize, cell: QSize) -> None:
        super().__init__()
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Static)
        self.setIconSize(icon)
        self.setGridSize(cell)
        self.setWordWrap(True)
        self.setUniformItemSizes(True)
        self.setDragEnabled(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.itemDoubleClicked.connect(lambda i: self.chosen.emit(i.data(ITEM)))
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._ctx)

    def _ctx(self, pos: Any) -> None:
        i = self.itemAt(pos)
        if i:
            self.menu.emit(i.data(ITEM), self.viewport().mapToGlobal(pos))

    def keyPressEvent(self, e: Any) -> None:
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentItem():
            self.chosen.emit(self.currentItem().data(ITEM))
        else:
            super().keyPressEvent(e)

    def put(self, payload: dict, text: str, icon: QIcon, tip: str = "") -> QListWidgetItem:
        i = QListWidgetItem(icon, text)
        i.setData(ITEM, payload)
        i.setTextAlignment(int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop))
        i.setToolTip(tip or text)
        self.addItem(i)
        return i

    def startDrag(self, _a: Any) -> None:
        i = self.currentItem()
        if not i:
            return
        md = QMimeData()
        md.setData(MIME, json.dumps(i.data(ITEM), ensure_ascii=False).encode("utf-8"))
        d = QDrag(self)
        d.setMimeData(md)
        d.setPixmap(i.icon().pixmap(self.iconSize()))
        d.exec(Qt.DropAction.CopyAction)


TEXTS = [
    ("Título", {"content": "Título", "style": {"size": 0.12, "bold": True}, "pos": [0.5, 0.45], "anim_in": {"type": "pop", "duration": 0.5}, "anim_out": {"type": "fade", "duration": 0.4}}),
    ("Texto simples", {"content": "Seu texto", "style": {"size": 0.067}, "pos": [0.5, 0.5]}),
    ("Legenda", {"content": "Texto da legenda", "style": {"size": 0.05, "outline_width": 4}, "pos": [0.5, 0.88]}),
    ("Nome na tela", {"content": "Nome\nCargo ou assunto", "style": {"size": 0.042, "align": "left", "bg_opacity": 0.85, "bg_color": "#f2a93b", "color": "#1b1407", "shadow_opacity": 0}, "pos": [0.2, 0.82], "anim_in": {"type": "slide_left", "duration": 0.6}, "anim_out": {"type": "slide_left", "duration": 0.5}}),
    ("Destaque", {"content": "ATENÇÃO!", "style": {"size": 0.1, "color": "#ffe14d", "outline_width": 8}, "pos": [0.5, 0.3], "anim_in": {"type": "zoom", "duration": 0.35}}),
    ("Digitando", {"content": "Texto que vai aparecendo", "style": {"size": 0.055, "font": "Consolas"}, "pos": [0.5, 0.5], "anim_in": {"type": "typewriter", "duration": 1.6}}),
]
SHAPES = [("Retângulo", {"shape": "rect", "width": 600, "height": 260}), ("Círculo", {"shape": "ellipse", "width": 320, "height": 320}),
          ("Cantos redondos", {"shape": "rect", "width": 600, "height": 260, "radius": 40}),
          ("Moldura", {"shape": "rect", "width": 900, "height": 520, "color": "#000000", "stroke_width": 14, "stroke_color": "#f2a93b"})]


class Library(QWidget):
    message = Signal(str, str)

    def __init__(self, ctx: Any) -> None:
        super().__init__()
        self.ctx = ctx
        self.setObjectName("panel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setMinimumWidth(268)
        self.setAcceptDrops(True)
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(6)
        nav = QHBoxLayout()
        nav.setSpacing(2)
        self.stack = QStackedWidget()
        self.group = QButtonGroup(self)
        for i, (ic, n, w) in enumerate((("media", "Mídias", self._media()), ("text", "Textos", self._texts()),
                                        ("transition", "Transições", self._transitions()), ("effects", "Efeitos", self._effects()),
                                        ("captions", "Legendas", self._captions()))):
            b = QToolButton()
            b.setObjectName("nav")
            b.setText(n)
            b.setIcon(theme.icon(ic, theme.DIM, size=20))
            b.setIconSize(QSize(20, 20))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setCheckable(True)
            b.setSizePolicy(b.sizePolicy().Policy.Expanding, b.sizePolicy().Policy.Fixed)
            self.group.addButton(b, i)
            nav.addWidget(b, 1)
            self.stack.addWidget(w)
        self.group.button(0).setChecked(True)
        self.group.idClicked.connect(self.stack.setCurrentIndex)
        v.addLayout(nav)
        v.addWidget(self.stack, 1)

    # ------------------------------------------------------------ mídias
    def _media(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(2, 2, 2, 0)
        h = QHBoxLayout()
        h.setSpacing(6)
        h.addWidget(button("Importar mídia", self.pick, "import", True, "Vídeos, imagens e áudios (Ctrl+I)"), 1)
        h.addWidget(button("YouTube", self.youtube, "video", tip="Procurar e baixar música, efeito sonoro ou vídeo do YouTube"))
        v.addLayout(h)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Procurar na biblioteca")
        self.search.textChanged.connect(lambda _t: self.reload_assets())
        self.search.hide()
        v.addWidget(self.search)
        self.empty = label("Clique em Importar mídia ou arraste arquivos para cá.\n\nDepois, dê dois cliques em uma mídia para colocá-la na timeline.", "dim", True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(self.empty, 1)
        self.assets = DragList(QSize(108, 61), QSize(122, 104))
        self.assets.chosen.connect(lambda p: self.window().timeline.place(p, self._after_end(p), self._end_free(p)))
        self.assets.menu.connect(self._asset_menu)
        v.addWidget(self.assets, 1)
        return w

    def _end_free(self, p: dict) -> str | None:
        """Vídeos e áudios vão para o fim da faixa principal; imagens, sobre o vídeo, no cursor."""
        d = self.ctx.editor.doc
        a = d["assets"].get(p.get("id", ""), {})
        if a.get("kind") == "image":
            return None
        t = "audio" if a.get("kind") == "audio" else "video"
        tr = [x for x in d["tracks"] if x["type"] == t]
        return (tr[-1] if t == "video" else tr[0])["id"]

    def _after_end(self, p: dict) -> float:
        tid = self._end_free(p)
        if tid is None:
            return self.ctx.player.clock()
        tr = self.ctx.editor.track(tid)
        return max((c["start"] + c["duration"] for c in tr["clips"]), default=0.0)

    def youtube(self) -> None:
        if not self.ctx.editor.doc:
            return
        from .youtube import YouTubeDialog
        w = self.window()
        d = getattr(self, "_yt", None)
        if d is None or d.ctx.youtube.policy != self._yt_policy:
            d = self._yt = YouTubeDialog(self.ctx, w)
            self._yt_policy = self.ctx.youtube.policy
        d.show()
        d.raise_()
        d.activateWindow()

    def pick(self) -> None:
        def pat(s: set[str]) -> str:
            return " ".join("*" + e for e in sorted(s))
        fs, _ = QFileDialog.getOpenFileNames(self, "Importar mídia", self.ctx.settings.get("last_import_dir", str(Path.home() / "Videos")),
                                             f"Todas as mídias ({pat(VIDEO_EXT | IMAGE_EXT | AUDIO_EXT)});;Vídeos ({pat(VIDEO_EXT)});;"
                                             f"Imagens ({pat(IMAGE_EXT)});;Áudios ({pat(AUDIO_EXT)})")
        if fs:
            self.ctx.settings.set("last_import_dir", str(Path(fs[0]).parent))
            self.window().import_files(fs)

    def thumb(self, a: dict) -> QIcon:
        pm, p = _tile(108, 61, "#0e1012")
        s = self.ctx.media.strips.get(a["id"])
        if s:
            i = min(s.count - 1, max(0, s.count // 6))
            arr = np.ascontiguousarray(s.img[:, i * s.width:(i + 1) * s.width])
            im = QImage(arr.data, arr.shape[1], arr.shape[0], arr.shape[1] * 3, QImage.Format.Format_BGR888)
            k = min(108 / im.width(), 61 / im.height())
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(QRectF((108 - im.width() * k) / 2, (61 - im.height() * k) / 2, im.width() * k, im.height() * k), im)
        elif a["kind"] == "audio":
            pk = self.ctx.media.peaks.get(a["id"])
            if pk is not None and len(pk):
                p.setPen(QColor("#6fd0ab"))
                m = np.array([np.abs(x).max() for x in np.array_split(pk, 96)])
                for i, val in enumerate(m):
                    p.drawLine(6 + i, int(31 - val * 24), 6 + i, int(31 + val * 24))
            else:
                p.drawPixmap(42, 18, theme.pixmap("music", 24, theme.DIM))
        else:
            p.drawPixmap(42, 18, theme.pixmap("media", 24, theme.FAINT))
        if a["kind"] != "image":
            f = QFont(p.font())
            f.setPixelSize(10)
            p.setFont(f)
            t = fmt_time(a["duration"])[:8]
            t = t[3:] if t.startswith("00:") else t
            r = QRectF(108 - p.fontMetrics().horizontalAdvance(t) - 12, 45, p.fontMetrics().horizontalAdvance(t) + 8, 13)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 190))
            p.drawRoundedRect(r, 3, 3)
            p.setPen(QColor("#fff"))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, t)
        p.end()
        return QIcon(pm)

    def reload_assets(self) -> None:
        d = self.ctx.editor.doc
        self.assets.clear()
        q = self.search.text().lower()
        al = list(d["assets"].values()) if d else []
        self.search.setVisible(len(al) > 8)
        for a in al:
            if q in a["name"].lower():
                info = f"{a['name']}\n" + (f"{a.get('width')}×{a.get('height')}" if a["kind"] != "audio" else "Áudio")
                if a["kind"] == "video":
                    info += f" · {a.get('fps'):g} fps · {a.get('codec')}"
                if a.get("source"):
                    info += f"\nYouTube · {a['source']['channel']} · {LABELS[a['source']['license']]}"
                info += "\nDois cliques: colocar na timeline"
                self.assets.put({"type": "asset", "id": a["id"]}, ("⚠ " if a.get("missing") else "") + a["name"], self.thumb(a), info)
        self.empty.setVisible(not al)
        self.assets.setVisible(bool(al))

    def _asset_menu(self, p: dict, at: Any) -> None:
        a = self.ctx.editor.doc["assets"].get(p["id"])
        if not a:
            return
        m, tl = QMenu(self), self.window().timeline
        m.addAction("Colocar no fim da timeline", lambda: tl.place(p, self._after_end(p), self._end_free(p)))
        m.addAction("Colocar no cursor", lambda: tl.place(p, self.ctx.player.clock(), None))
        if a.get("has_audio"):
            m.addAction("Transcrever a fala", lambda: self.transcribe(a["id"]))
        if a["kind"] == "image":
            m.addAction("Tirar o fundo", lambda: self._cutout(a["id"]))
        m.addSeparator()
        m.addAction("Remover da biblioteca", lambda: self._remove(a))
        m.exec(at)

    def _cutout(self, asset_id: str) -> None:
        try:
            self.ctx.cutout.start(asset_id, client="Você", source="usuario")
        except ValueError as e:
            self.message.emit(str(e), "error")
            return
        self.message.emit("Tirando o fundo. A imagem recortada aparece aqui em Mídias quando terminar.", "info")

    def _remove(self, a: dict) -> None:
        from .common import confirm
        used = sum(c.get("asset_id") == a["id"] for t in self.ctx.editor.doc["tracks"] for c in t["clips"])
        if used and not confirm(self, "Remover mídia", f"\"{a['name']}\" aparece {used} vez(es) na timeline. Esses elementos também serão removidos.", "Remover tudo"):
            return
        self.ctx.editor.remove_asset(a["id"], True)

    # ------------------------------------------------------------ textos, transições e efeitos
    def _texts(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(2, 2, 2, 0)
        v.addWidget(label("Dois cliques para adicionar no cursor, ou arraste para a timeline.", "dim", True))
        l = DragList(QSize(118, 62), QSize(130, 92))
        for n, d in TEXTS:
            st = d["style"]
            pm, p = _tile(118, 62, "#2a2f37")
            f = QFont(st.get("font", "Segoe UI"))
            f.setPixelSize(max(10, int(st["size"] * 170)))
            f.setBold(st.get("bold", True))
            p.setFont(f)
            if st.get("bg_opacity"):
                p.setBrush(QColor(st["bg_color"]))
                p.drawRoundedRect(QRectF(10, 15, 98, 32), 4, 4)
                f.setPixelSize(10)
                p.setFont(f)
            p.setPen(QColor(st.get("color", "#ffffff")))
            p.drawText(QRectF(4, 4, 110, 54), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), d["content"] if len(d["content"]) < 14 or st.get("bg_opacity") else "Abc…")
            p.end()
            l.put({"type": "text", "name": n, **d}, n, QIcon(pm))
        from .properties import preset_icon
        for k, pr in TEXT_PRESETS.items():
            l.put({"type": "text", "name": pr["label"], "content": "Seu texto aqui", "preset": k, "style": {"size": 0.08}, "pos": [0.5, 0.5]}, pr["label"], preset_icon(k))
        for n, s in SHAPES:
            pm, p = _tile(118, 62, "#2a2f37")
            p.setBrush(QColor(s.get("color", theme.ACCENT)))
            if s.get("stroke_width"):
                p.setPen(QColor(s["stroke_color"]))
            r = QRectF(38, 10, 42, 42) if s["shape"] == "ellipse" else QRectF(24, 14, 70, 34)
            p.drawEllipse(r) if s["shape"] == "ellipse" else p.drawRoundedRect(r, 8 if s.get("radius") else 0, 8 if s.get("radius") else 0)
            p.end()
            l.put({"type": "shape", "name": n, "shape": s}, n, QIcon(pm))
        l.chosen.connect(lambda p: self._place(p))
        v.addWidget(l, 1)
        return w

    def _place(self, p: dict) -> None:
        if not self.ctx.editor.doc:
            return
        self.window().timeline.place(p, self.ctx.player.clock(), None)

    def _transitions(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(2, 2, 2, 0)
        v.addWidget(label("Dois cliques: aplica no corte mais próximo do cursor. Ou arraste até o encontro de dois elementos.", "dim", True))
        l = DragList(QSize(108, 58), QSize(122, 104))
        l.setTextElideMode(Qt.TextElideMode.ElideNone)
        for k, n in TRANSITIONS.items():
            l.put({"type": "transition", "id": k}, n, QIcon(self._tr_icon(k)))
        l.chosen.connect(lambda p: self.window().timeline.place(p, self.ctx.player.clock(), None))
        v.addWidget(l, 1)
        return w

    @staticmethod
    def _tr_icon(k: str) -> QPixmap:
        A, B = QColor("#35608f"), QColor("#b8763a")
        pm, p = _tile(108, 58, "#35608f")
        from PySide6.QtGui import QPainterPath
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, 108, 58), 6, 6)
        p.setClipPath(clip)
        r = QRectF(0, 0, 108, 58)
        if k in ("crossfade", "blur"):
            g = QLinearGradient(20 if k == "crossfade" else 0, 0, 88 if k == "crossfade" else 108, 0)
            g.setColorAt(0, A)
            g.setColorAt(1, B)
            p.fillRect(r, g)
        elif k.startswith("fade_"):
            g = QLinearGradient(0, 0, 108, 0)
            g.setColorAt(0, A)
            g.setColorAt(0.5, QColor("#000" if k == "fade_black" else "#fff"))
            g.setColorAt(1, B)
            p.fillRect(r, g)
        elif k == "circle":
            p.setBrush(B)
            p.drawEllipse(QRectF(34, 9, 40, 40))
        elif k == "zoom":
            p.setBrush(B)
            p.drawRect(QRectF(30, 15, 48, 28))
        else:
            d = k.split("_")[1]
            q = {"left": QRectF(54, 0, 54, 58), "right": QRectF(0, 0, 54, 58), "up": QRectF(0, 29, 108, 29), "down": QRectF(0, 0, 108, 29)}[d]
            p.fillRect(q, B)
            ic = {"left": "prev", "right": "next", "up": "up", "down": "down"}[d]
            p.drawPixmap(44, 19, theme.pixmap(ic, 20, "#ffffff"))
        p.end()
        return pm

    def _effects(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(2, 2, 2, 0)
        v.addWidget(label("Selecione um elemento e dê dois cliques no efeito, ou arraste o efeito até ele. Ajuste depois no painel à direita.", "dim", True))
        l = QListWidget()
        l.setDragEnabled(False)
        for title, cat in (("NO RITMO DA MÚSICA", BEAT_EFFECTS), ("IMAGEM", {k: e for k, e in VIDEO_EFFECTS.items() if k not in BEAT_EFFECTS}), ("SOM", AUDIO_EFFECTS)):
            h = QListWidgetItem(title)
            h.setFlags(Qt.ItemFlag.NoItemFlags)
            h.setForeground(QColor(theme.FAINT))
            l.addItem(h)
            for k, e in cat.items():
                i = QListWidgetItem(theme.icon("beat" if cat is BEAT_EFFECTS else "volume" if cat is AUDIO_EFFECTS else "effects", theme.DIM), e["label"])
                i.setData(ITEM, {"type": "effect", "id": k})
                l.addItem(i)
        l.itemDoubleClicked.connect(lambda i: i.data(ITEM) and self.window().timeline.place(i.data(ITEM), 0, None))
        l.setDragEnabled(True)

        def drag(_a: Any) -> None:
            it = l.currentItem()
            if it and it.data(ITEM):
                md = QMimeData()
                md.setData(MIME, json.dumps(it.data(ITEM)).encode())
                d = QDrag(l)
                d.setMimeData(md)
                d.exec(Qt.DropAction.CopyAction)
        l.startDrag = drag                              # type: ignore[method-assign]
        v.addWidget(l, 1)
        return w

    # ------------------------------------------------------------ legendas
    def _captions(self) -> QWidget:
        from ..transcription import MODELS
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(4, 2, 4, 0)
        v.setSpacing(7)
        self.cap_new = QWidget()
        nv = QVBoxLayout(self.cap_new)
        nv.setContentsMargins(0, 0, 0, 0)
        nv.setSpacing(6)
        r = QHBoxLayout()
        self.cap_model = QComboBox()
        nm = {"tiny": "Muito rápido", "base": "Equilibrado", "small": "Mais preciso", "medium": "Muito preciso", "large-v3-turbo": "Máxima precisão"}
        from ..workers.transcribe import MODEL_MB, MODEL_RAM_MB
        for m in MODELS:
            self.cap_model.addItem(nm[m], m)
            self.cap_model.setItemData(self.cap_model.count() - 1, f"Modelo {m}: download de {MODEL_MB[m]} MB na primeira vez, usa cerca de {MODEL_RAM_MB[m]} MB de RAM", Qt.ItemDataRole.ToolTipRole)
        self.cap_model.setCurrentIndex(self.cap_model.findData(self.ctx.settings.get("whisper_model", "base")))
        self.cap_model.setToolTip("Quanto mais preciso, mais lento e mais memória usa")
        self.cap_model.currentIndexChanged.connect(lambda _i: self.ctx.settings.set("whisper_model", self.cap_model.currentData()))
        self.cap_lang = QComboBox()
        for n, c in (("Português", "pt"), ("Detectar idioma", ""), ("Inglês", "en"), ("Espanhol", "es"), ("Francês", "fr"), ("Italiano", "it"), ("Alemão", "de"), ("Japonês", "ja")):
            self.cap_lang.addItem(n, c)
        r.addWidget(self.cap_model, 1)
        r.addWidget(self.cap_lang, 1)
        nv.addLayout(r)
        self.cap_voc = QLineEdit(self.ctx.settings.get("vocabulary", ""))
        self.cap_voc.setPlaceholderText("Nomes e gírias do vídeo (opcional)")
        self.cap_voc.setToolTip("Separe por vírgula. Ajuda a escrever certo nomes de pessoas, jogos e marcas. Ex.: Wild Rift, ranqueada, bot")
        self.cap_voc.editingFinished.connect(lambda: self.ctx.settings.set("vocabulary", self.cap_voc.text()))
        nv.addWidget(self.cap_voc)
        self.cap_go = button("Transcrever o vídeo", self.transcribe, "captions", True, "Transforma a fala em texto neste computador, sem enviar nada para a internet")
        nv.addWidget(self.cap_go)
        v.addWidget(self.cap_new)
        self.cap_again = button("Nova transcrição", lambda: self._cap_show_new(True), "captions", tip="Mostra as opções para transcrever de novo")
        v.addWidget(self.cap_again)
        self._cap_new_open = False
        self.cap_bar = QProgressBar()
        self.cap_bar.setRange(0, 1000)
        self.cap_bar.hide()
        self.cap_msg = label("", "dim", True)
        self.cap_msg.hide()
        v.addWidget(self.cap_bar)
        v.addWidget(self.cap_msg)
        self.cap_q = QLineEdit()
        self.cap_q.setPlaceholderText("Procurar uma fala")
        self.cap_q.textChanged.connect(lambda _t: self.reload_captions())
        v.addWidget(self.cap_q)
        self.cap_list = QTreeWidget()
        self.cap_list.setHeaderHidden(True)
        self.cap_list.setColumnCount(2)
        self.cap_list.setRootIsDecorated(False)
        self.cap_list.setWordWrap(True)
        self.cap_list.setColumnWidth(0, 46)
        self.cap_list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.cap_list.itemClicked.connect(lambda i, _c: self._cap_seek(i))
        self.cap_list.itemDoubleClicked.connect(lambda i, _c: self.cap_list.editItem(i, 1))
        self.cap_list.itemChanged.connect(self._cap_edited)
        v.addWidget(self.cap_list, 1)
        self.cap_hint = label("Dois cliques corrige · amarelo: confira", "dim", True)
        v.addWidget(self.cap_hint)
        b = QHBoxLayout()
        self.cap_preset = QComboBox()
        for k, x in TEXT_PRESETS.items():
            self.cap_preset.addItem(x["label"], k)
        self.cap_preset.setToolTip("Estilo das legendas. Dá para mudar tudo depois.")
        self.cap_add = button("Pôr na timeline", self._cap_add, "plus", True, tip="Cria legendas editáveis em uma faixa nova")
        self.cap_preset.setMinimumContentsLength(6)
        self.cap_preset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        b.addWidget(self.cap_preset, 1)
        b.addWidget(self.cap_add)
        v.addLayout(b)
        b = QHBoxLayout()
        self.cap_style = button("Estilo", self._cap_style, "text", tip="Mudar fonte, cores, borda e animação de todas as legendas")
        self.cap_rep = button("Trocar", self._cap_replace, "redo", tip="Trocar uma palavra em todas as legendas")
        self.cap_srt = button("SRT", self._cap_srt, "save", tip="Salva o arquivo de legendas em Downloads")
        for x in (self.cap_style, self.cap_rep, self.cap_srt):
            b.addWidget(x)
        v.addLayout(b)
        return w

    def transcribe(self, asset_id: str | None = None) -> None:
        if not self.ctx.editor.doc:
            return
        self.group.button(4).setChecked(True)
        self.stack.setCurrentIndex(4)
        cid = None
        if not asset_id and len(self.ctx.selection) == 1:
            _, c = self.ctx.editor.clip(self.ctx.selection[0])
            if c["kind"] in ("video", "audio"):
                cid = c["id"]
        try:
            r = self.ctx.transcripts.start(asset_id, cid, self.cap_model.currentData(), self.cap_lang.currentData() or None,
                                           vocabulary=self.cap_voc.text(), client="Você", source="usuario")
            if r.get("warning"):
                self.message.emit(r["warning"], "warning")
        except ValueError as e:
            self.message.emit(str(e), "warning")

    def on_job(self, j: Any) -> None:
        if j.kind != "start_transcription":
            return
        run = not j.ended
        self.cap_bar.setVisible(run)
        self.cap_bar.setValue(int(j.progress * 1000))
        eta = f" · faltam {int(j.eta // 60)}min {int(j.eta % 60)}s" if j.eta and run and j.eta > 1 else ""
        self.cap_msg.setText(f"{j.message}{eta}" if run else (j.error if j.status == "error" else ""))
        self.cap_msg.setVisible(bool(self.cap_msg.text()))
        if j.status == "done":
            self._cap_new_open = False
        self.cap_go.setText("Cancelar transcrição" if run else "Transcrever o vídeo")
        self.cap_go.clicked.disconnect()
        self.cap_go.clicked.connect((lambda: self.ctx.jobs.cancel(j.id)) if run else (lambda: self.transcribe()))
        self.reload_captions()

    def _cap_data(self) -> dict | None:
        try:
            return self.ctx.transcripts.get()
        except ValueError:
            return None

    def reload_captions(self) -> None:
        """Mostra as legendas da timeline; se ainda não houver, as falas transcritas."""
        from ..subtitles import doubtful, norm
        if not self.ctx.editor.doc:
            self.cap_list.clear()
            return
        if self.cap_list.state() == QAbstractItemView.State.EditingState:
            return
        d, caps = self._cap_data(), self.ctx.transcripts.captions()
        rows = [("clip", c["clip_id"], c["start"], c["text"], c.get("doubtful_words")) for c in caps] or \
               [("seg", s["i"], s["start"], s["text"], doubtful(s.get("words"))) for s in (list(d["segments"]) if d else [])]
        q = norm(self.cap_q.text())
        shown = [r for r in rows if not q or q in norm(r[3])][-800:]
        sb = self.cap_list.verticalScrollBar()
        pos, at_end = sb.value(), sb.value() >= sb.maximum() - 4
        self.cap_list.blockSignals(True)
        self.cap_list.clear()
        items = []
        for kind, ref, t, text, bad in shown:
            i = QTreeWidgetItem([fmt_time(t)[3:8], text.replace("\n", " ")])
            i.setData(0, ITEM, {"kind": kind, "ref": ref, "start": t})
            i.setFlags(i.flags() | Qt.ItemFlag.ItemIsEditable)
            i.setForeground(0, QColor(theme.FAINT))
            if bad:
                i.setForeground(1, QColor(theme.ACCENT_HI))
                i.setToolTip(1, "Confira: " + ", ".join(bad))
            items.append(i)
        self.cap_list.addTopLevelItems(items)
        self.cap_list.blockSignals(False)
        if d and d["status"] == "running" and at_end:
            self.cap_list.scrollToBottom()
        else:
            sb.setValue(pos)
        done = bool(d and d["segments"] and d["status"] == "done")
        self.cap_add.setEnabled(done)
        self.cap_style.setEnabled(bool(caps))
        self.cap_rep.setEnabled(bool(caps) or done)
        self.cap_srt.setEnabled(bool(caps) or done)
        self.cap_q.setVisible(len(rows) > 5)
        self.cap_hint.setVisible(bool(rows))
        running = bool(d and d["status"] == "running")
        self.cap_new.setVisible(not rows or running or self._cap_new_open)
        self.cap_again.setVisible(bool(rows) and not running and not self._cap_new_open)

    def _cap_show_new(self, on: bool) -> None:
        self._cap_new_open = on
        self.reload_captions()

    def _cap_edited(self, i: QTreeWidgetItem, col: int) -> None:
        r, text = i.data(0, ITEM), i.text(1).strip()
        try:
            if not text:
                raise ValueError("A legenda não pode ficar vazia. Para apagar, selecione-a na timeline e aperte Del.")
            if r["kind"] == "clip":
                from ..subtitles import _wrap
                _, c = self.ctx.editor.clip(r["ref"])
                old = c["text"]["content"]
                if text == old.replace("\n", " "):
                    return
                two = "\n" in old
                self.ctx.editor.correct_texts([{"clip_id": r["ref"], "text": _wrap(text, max(map(len, old.split("\n"))) + 3) if two else text}])
            else:
                self.ctx.transcripts.correct(None, [{"segment": r["ref"], "text": text}], [])
        except ValueError as e:
            self.message.emit(str(e), "warning")
        QTimer.singleShot(0, self.reload_captions)

    def _cap_replace(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Trocar em todas as legendas")
        f = QFormLayout(dlg)
        a, b = QLineEdit(), QLineEdit()
        a.setPlaceholderText("Como saiu, ex.: ronqueada")
        b.setPlaceholderText("Como deve ficar, ex.: ranqueada")
        a.setMinimumWidth(260)
        f.addRow("Trocar", a)
        f.addRow("Por", b)
        bb = QDialogButtonBox()
        bb.addButton("Trocar tudo", QDialogButtonBox.ButtonRole.AcceptRole)
        bb.addButton("Cancelar", QDialogButtonBox.ButtonRole.RejectRole)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        f.addRow(bb)
        if dlg.exec() != QDialog.DialogCode.Accepted or not a.text().strip():
            return
        pair, n = [(a.text().strip(), b.text().strip())], 0
        try:
            if self._cap_data() and self._cap_data()["status"] == "done":
                n = self.ctx.transcripts.correct(None, [], pair)["replacements"]
            ids = self.ctx.editor.subtitle_ids()
            if ids:
                n = self.ctx.editor.correct_texts([], pair, ids)["replacements"]
            self.message.emit(f"{n} troca(s) feita(s)." if n else f"Não encontrei \"{pair[0][0]}\" nas legendas.", "ok" if n else "info")
        except ValueError as e:
            self.message.emit(str(e), "warning")
        self.reload_captions()

    def _cap_style(self) -> None:
        ids = self.ctx.editor.subtitle_ids()
        if ids:
            t = self.ctx.player.clock()
            now = next((i for i in ids if (c := self.ctx.editor.clip(i)[1])["start"] <= t < c["start"] + c["duration"]), None)
            if now is None:                                  # leva o cursor a uma legenda para o resultado aparecer na tela
                now = ids[0]
                self.ctx.player.seek(self.ctx.editor.clip(now)[1]["start"] + 0.4)
            self.window().props.apply_all = True
            self.ctx.select([now])

    def _cap_seek(self, i: QTreeWidgetItem) -> None:
        r, d = i.data(0, ITEM), self._cap_data()
        t = r["start"]
        if r["kind"] == "clip":
            self.ctx.player.seek(t + 0.02)
            self.ctx.select([r["ref"]])
            return
        if d and d["source"] == "asset":
            from ..core.anim import source_span
            for tr in self.ctx.editor.doc["tracks"]:
                for c in tr["clips"]:
                    if c.get("asset_id") == d["asset_id"] and c["kind"] in ("video", "audio"):
                        a, b = source_span(c)
                        if a <= t < b:
                            self.ctx.player.seek(c["start"] + (t - a) / c["speed"])
                            return
            self.message.emit("Essa fala não está na timeline (foi cortada ou a mídia não foi adicionada).", "info")
            return
        self.ctx.player.seek(t)

    def _cap_add(self) -> None:
        from .common import confirm
        try:
            d, old = self.ctx.transcripts.get(), self.ctx.editor.subtitle_ids()
            if old and not confirm(self, "Legendas", f"A timeline já tem {len(old)} legendas. Substituir pelas novas?", "Substituir"):
                return
            with self.ctx.editor.transaction("Pôr legendas na timeline"):
                if old:
                    self.ctx.editor.remove_clips(old)
                r = self.ctx.transcripts.add_to_timeline(d, preset=self.cap_preset.currentData())
            self.message.emit(f"{r['count']} legendas adicionadas na faixa {r['track_id']}.", "ok")
        except ValueError as e:
            self.message.emit(str(e), "warning")

    def _cap_srt(self) -> None:
        from ..mcpserver.tools import export_subtitles
        try:
            self.message.emit(f"Legendas salvas em {export_subtitles()['file']}", "ok")
        except (ValueError, OSError) as e:
            self.message.emit(str(e), "error")

    # ------------------------------------------------------------ soltar arquivos
    def dragEnterEvent(self, e: Any) -> None:
        if self.ctx.editor.doc and e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e: Any) -> None:
        fs = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if fs:
            self.window().import_files(fs)
