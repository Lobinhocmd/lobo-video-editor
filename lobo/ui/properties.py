"""Painel de propriedades do elemento selecionado (ou do projeto, sem seleção)."""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontDatabase, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QFormLayout, QGridLayout, QHBoxLayout, QLineEdit, QMenu,
                               QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from ..core import catalog
from ..core.anim import value_at
from ..core.model import (ANIMATIONS, BACKDROP_MODES, BACKDROP_STYLES, BACKDROP_VIS, BLEND_MODES, FIT_MODES, HIGHLIGHTS,
                          TEXT_DEFAULTS, TEXT_PRESETS, TRANSITIONS, find_clip, preset_style)
from . import theme
from .common import NumField, button, flat, label
from .preview import set_value


class Combo(QComboBox):
    def __init__(self, items: dict[str, str], tip: str = "") -> None:
        super().__init__()
        for k, v in items.items():
            self.addItem(v, k)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(8)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        if tip:
            self.setToolTip(tip)

    def wheelEvent(self, e: Any) -> None:
        e.ignore()


class ColorButton(QPushButton):
    picked = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.col = "#ffffff"
        self.clicked.connect(self._pick)

    def set(self, c: str) -> None:
        self.col = c
        lum = QColor(c).lightnessF()
        self.setText(c.upper())
        self.setStyleSheet(f"background: {c}; color: {'#111' if lum > 0.55 else '#fff'}; border: 1px solid {theme.FAINT}; border-radius: 5px; padding: 4px 8px;")

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self.col), self, "Escolher cor")
        if c.isValid():
            self.set(c.name())
            self.picked.emit(c.name())


_icons: dict[str, QIcon] = {}


def preset_icon(name: str) -> QIcon:
    """Miniatura do modelo, desenhada pelo mesmo motor do vídeo."""
    if name not in _icons:
        from ..render.textdraw import TextRenderer
        t = {**TEXT_DEFAULTS, **preset_style(name, 26), "content": "Lobo uiva", "size": 26}
        img, w, h = TextRenderer(2).text(t, 2.0, 1.0, 0 if t["highlight_mode"] != "reveal" else 0)
        pm = QPixmap(240, 84)
        pm.fill(QColor("#3b4350"))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        k = min(1.0, 232 / img.width(), 80 / img.height())
        p.drawImage(QRectF(120 - img.width() * k / 2, 42 - img.height() * k / 2, img.width() * k, img.height() * k), img)
        p.end()
        pm.setDevicePixelRatio(2)
        _icons[name] = QIcon(pm)
    return _icons[name]


class Properties(QWidget):
    message = Signal(str, str)

    def __init__(self, ctx: Any) -> None:
        super().__init__()
        self.ctx = ctx
        self.setObjectName("panel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setMinimumWidth(290)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 8, 0, 4)
        v.setSpacing(2)
        self.title = label("Projeto", "h2")
        self.title.setContentsMargins(12, 0, 12, 4)
        v.addWidget(self.title)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        v.addWidget(self.scroll, 1)
        self.sig: Any = None
        self.up: list[Callable[[dict, float], None]] = []       # atualizam os campos sem recriar o painel
        self.cid = ""
        self.apply_all = True                                    # estilo de uma legenda vale para todas da faixa

    # ------------------------------------------------------------ ciclo
    def _signature(self) -> Any:
        d = self.ctx.editor.doc
        if not d:
            return None
        tr = self.window().timeline.sel_transition
        if tr and any(t["id"] == tr for t in d["transitions"]):
            return ("tr", tr)
        s = self.ctx.selection
        if len(s) == 1:
            r = find_clip(d, s[0])
            if r:
                c = r[1]
                a = d["assets"].get(c.get("asset_id") or "", {})
                return ("clip", c["id"], tuple((f["id"], f["type"]) for f in c["effects"]), a.get("has_audio"))
        if len(s) > 1 and all((r := find_clip(d, i)) and r[1]["kind"] == "text" for i in s):
            return ("texts", tuple(s))
        return ("multi", tuple(s)) if len(s) > 1 else ("proj", d["id"])

    def refresh(self) -> None:
        sig = self._signature()
        if sig != self.sig:
            self.sig = sig
            self._build()
        self.update_values()

    def update_values(self) -> None:
        d = self.ctx.editor.doc
        if not d or not self.sig:
            return
        if self.sig[0] in ("clip", "texts"):
            r = find_clip(d, self.cid)
            if not r:
                return
            c = r[1]
            t = max(0.0, min(c["duration"], self.ctx.player.clock() - c["start"]))
            for f in self.up:
                f(c, t)
        else:
            for f in self.up:
                f(d, 0.0)

    def _do(self, fn: Callable[[], Any]) -> None:
        try:
            fn()
        except ValueError as e:
            self.message.emit(str(e), "error")
        self.update_values()

    # ------------------------------------------------------------ montagem
    def _build(self) -> None:
        self.up = []
        w = QWidget()
        self.v = QVBoxLayout(w)
        self.v.setContentsMargins(12, 0, 12, 14)
        self.v.setSpacing(5)
        k = self.sig[0] if self.sig else ""
        if k == "clip":
            self.cid = self.sig[1]
            self._clip()
        elif k == "tr":
            self._transition()
        elif k == "texts":
            self.cid = self.sig[1][0]
            self._many_texts()
        elif k == "multi":
            self.title.setText(f"{len(self.sig[1])} elementos selecionados")
            ids = list(self.sig[1])
            self.v.addWidget(button("Dividir no cursor", self.window().timeline.split, "split"))
            self.v.addWidget(button("Duplicar", self.window().timeline.duplicate, "copy"))
            self.v.addWidget(button("Remover", lambda: self._do(lambda: self.ctx.editor.remove_clips(ids)), "trash"))
        elif k == "proj":
            self._project()
        else:
            self.title.setText("Propriedades")
        self.v.addStretch(1)
        self.scroll.setWidget(w)

    def _section(self, t: str) -> QFormLayout:
        self.v.addWidget(label(t, "section"))
        f = QFormLayout()
        f.setContentsMargins(0, 0, 0, 0)
        f.setSpacing(6)
        f.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        f.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.v.addLayout(f)
        return f

    @staticmethod
    def _row(f: QFormLayout, name: str, w: QWidget) -> None:
        l = label(name, "dim")
        l.setMinimumWidth(74)
        f.addRow(l, w)

    def _prop(self, f: QFormLayout, name: str, prop: str, **kw: Any) -> None:
        """Propriedade animável, com botão de keyframe."""
        n = NumField(key=True, **kw)
        cid, ed = self.cid, self.ctx.editor

        def put(x: float) -> None:
            ids = self.ids()
            if len(ids) > 1:
                ed.style_texts(ids, props={prop: x}, _merge=f"p{cid}{prop}")
            else:
                set_value(self.ctx, cid, {prop: x}, merge=f"p{cid}{prop}")
        n.edited.connect(lambda x: self._do(lambda: put(x)))

        def key() -> None:
            _, c = ed.clip(cid)
            t = max(c["start"], min(c["start"] + c["duration"], self.ctx.player.clock()))
            for k in c["keyframes"].get(prop, []):
                if abs(c["start"] + k["t"] - t) < 0.02:
                    ed.remove_keyframes(cid, k["id"])
                    return
            ed.add_keyframe(cid, prop, t, value_at(c, prop, t - c["start"]), "ease_in_out" if not c["keyframes"].get(prop) else None)
        n.key_clicked.connect(lambda: self._do(key))

        def up(c: dict, t: float) -> None:
            n.set(value_at(c, prop, t))
            ks = c["keyframes"].get(prop, [])
            n.mark_animated(bool(ks), any(abs(k["t"] - t) < 0.02 for k in ks))
        self.up.append(up)
        self._row(f, name, n)

    def _meta(self, f: QFormLayout, name: str, get: Callable[[dict], float], put: Callable[[float], Any], **kw: Any) -> NumField:
        n = NumField(**kw)
        n.edited.connect(lambda x: self._do(lambda: put(x)))
        self.up.append(lambda c, _t: n.set(get(c)))
        self._row(f, name, n)
        return n

    def _combo(self, f: QFormLayout, name: str, items: dict[str, str], get: Callable[[dict], str], put: Callable[[str], Any], tip: str = "") -> Combo:
        cb = Combo(items, tip)
        cb.activated.connect(lambda _i: self._do(lambda: put(cb.currentData())))
        self.up.append(lambda c, _t: cb.setCurrentIndex(max(0, cb.findData(get(c)))))
        self._row(f, name, cb)
        return cb

    def _check(self, text: str, get: Callable[[dict], bool], put: Callable[[bool], Any], tip: str = "") -> QCheckBox:
        b = QCheckBox(text)
        b.setToolTip(tip)
        b.clicked.connect(lambda on: self._do(lambda: put(on)))
        self.up.append(lambda c, _t: b.setChecked(bool(get(c))))
        self.v.addWidget(b)
        return b

    def _clip(self) -> None:
        ed, cid = self.ctx.editor, self.cid
        _, c = ed.clip(cid)
        kind = c["kind"]
        self.title.setText({"video": "Vídeo", "image": "Imagem", "text": "Texto", "shape": "Forma", "audio": "Áudio"}[kind])
        asset = ed.doc["assets"].get(c.get("asset_id") or "", {})

        def meta(**kw: Any) -> Any:
            return ed.set_properties(cid, None, _merge=f"m{cid}{','.join(kw)}", **kw)
        if kind == "text":
            self._text(c)
        elif kind == "shape":
            self._shape(c)
        else:
            nm = QLineEdit(c["name"])
            nm.setToolTip("Nome na timeline")
            nm.editingFinished.connect(lambda: nm.text() != ed.clip(cid)[1]["name"] and self._do(lambda: ed.set_properties(cid, name=nm.text())))
            self.v.addWidget(nm)
        f = self._section("Tempo")
        self._meta(f, "Início", lambda c: c["start"], lambda x: ed.move_clip(cid, x), lo=0, hi=360000, step=0.1, dec=3, suffix=" s")
        self._meta(f, "Duração", lambda c: c["duration"], lambda x: ed.change_duration(cid, x), lo=0.02, hi=360000, step=0.1, dec=3, suffix=" s")
        if kind in ("video", "audio"):
            self._meta(f, "Velocidade", lambda c: c["speed"], lambda x: ed.set_speed(cid, x, ripple=True), lo=0.05, hi=16, step=0.05, dec=2, suffix="x",
                       tip="Os próximos elementos da faixa acompanham a nova duração")
            h = QHBoxLayout()
            for text, get, put, tip in (("Manter o tom", lambda c: c["preserve_pitch"], lambda on: ed.set_properties(cid, preserve_pitch=on), "Evita voz fina ou grossa ao mudar a velocidade"),
                                        ("De trás para frente", lambda c: c["reverse"], lambda on: ed.set_speed(cid, ed.clip(cid)[1]["speed"], reverse=on), "")):
                b = self._check(text, get, put, tip)
                self.v.removeWidget(b)
                h.addWidget(b)
            self.v.addLayout(h)
        if kind != "audio":
            s = ed.doc["settings"]
            f = self._section("Posição e tamanho")
            self._prop(f, "X", "x", lo=-100000, hi=100000, step=5, dec=1, suffix=" px", slider=(-s["width"] * .25, s["width"] * 1.25), tip="Centro do elemento; 0 é a borda esquerda")
            self._prop(f, "Y", "y", lo=-100000, hi=100000, step=5, dec=1, suffix=" px", slider=(-s["height"] * .25, s["height"] * 1.25), tip="Centro do elemento; 0 é o topo")
            self._prop(f, "Tamanho", "scale", lo=0, hi=100, step=1, dec=1, suffix=" %", factor=100, slider=(0, 3))
            self._prop(f, "Rotação", "rotation", lo=-36000, hi=36000, step=1, dec=1, suffix=" °", slider=(-180, 180))
            self._prop(f, "Opacidade", "opacity", lo=0, hi=1, step=1, dec=0, suffix=" %", factor=100, slider=(0, 1))
            if kind in ("video", "image"):
                self._combo(f, "Ajuste", FIT_MODES, lambda c: c["fit"], lambda v: ed.set_properties(cid, fit=v))
            self._combo(f, "Mesclagem", BLEND_MODES, lambda c: c["blend"], lambda v: ed.set_properties(cid, blend=v), "Como as cores se misturam com o que está atrás")
            h = QHBoxLayout()
            h.addWidget(button("Centralizar", lambda: self._do(lambda: set_value(self.ctx, cid, {"x": s["width"] / 2, "y": s["height"] / 2}))))
            h.addWidget(button("Frente", lambda: self._do(lambda: ed.set_layer_order(cid, "front")), tip="Trazer para a frente de tudo"))
            h.addWidget(button("Fundo", lambda: self._do(lambda: ed.set_layer_order(cid, "back")), tip="Enviar para trás de tudo"))
            self.v.addLayout(h)
            if kind in ("video", "image"):
                f = self._section("Cortar bordas")
                for n, p in (("Esquerda", "crop_left"), ("Direita", "crop_right"), ("Topo", "crop_top"), ("Base", "crop_bottom")):
                    self._prop(f, n, p, lo=0, hi=1, step=1, dec=0, suffix=" %", factor=100, slider=(0, 0.9))
            f = self._section("Entrada e saída")
            self._anims(f, kind)
            self._meta(f, "Fade-in", lambda c: c["fade_in"], lambda x: meta(fade_in=x), lo=0, hi=600, step=0.1, dec=2, suffix=" s", slider=(0, 5))
            self._meta(f, "Fade-out", lambda c: c["fade_out"], lambda x: meta(fade_out=x), lo=0, hi=600, step=0.1, dec=2, suffix=" s", slider=(0, 5))
        if kind == "audio" or (kind == "video" and asset.get("has_audio")):
            f = self._section("Som")
            self._prop(f, "Volume", "volume", lo=0, hi=10, step=1, dec=0, suffix=" %", factor=100, slider=(0, 2))
            self._prop(f, "Lado E/D", "pan", lo=-1, hi=1, step=5, dec=0, suffix=" %", factor=100, slider=(-1, 1))
            self._meta(f, "Fade-in", lambda c: c["audio_fade_in"], lambda x: meta(audio_fade_in=x), lo=0, hi=600, step=0.1, dec=2, suffix=" s", slider=(0, 5))
            self._meta(f, "Fade-out", lambda c: c["audio_fade_out"], lambda x: meta(audio_fade_out=x), lo=0, hi=600, step=0.1, dec=2, suffix=" s", slider=(0, 5))
            self._check("Silenciar", lambda c: c["muted"], lambda on: ed.set_properties(cid, muted=on))
            if kind == "video":
                self.v.addWidget(button("Separar o áudio do vídeo", lambda: self._do(lambda: ed.extract_audio(cid)), "music"))
        self._effects(c)

    def _effects(self, c: dict) -> None:
        ed, cid = self.ctx.editor, self.cid
        self.v.addWidget(label("Efeitos", "section"))
        for fx in c["effects"]:
            sp = catalog.spec(fx["type"])
            fid, beat = fx["id"], fx["type"] in catalog.BEAT_EFFECTS
            h = QHBoxLayout()
            on = QCheckBox(sp["label"])
            on.setToolTip("Ligar ou desligar este efeito")
            on.clicked.connect(lambda v, fid=fid: self._do(lambda: ed.update_effect(cid, fid, enabled=v)))
            self.up.append(lambda c, _t, fid=fid, on=on: on.setChecked(next((f["enabled"] for f in c["effects"] if f["id"] == fid), False)))
            h.addWidget(on, 1)
            h.addWidget(flat("trash", "Remover efeito", lambda fid=fid: self._do(lambda: ed.remove_effect(cid, fid)), size=15))
            self.v.addLayout(h)
            f = QFormLayout()
            f.setContentsMargins(8, 0, 0, 6)
            self.v.addLayout(f)
            for pn, (df, lo, hi, lb) in sp["params"].items():
                if isinstance(lo, dict):
                    self._combo(f, lb, lo, lambda c, fid=fid, pn=pn, df=df: next((x["params"][pn] for x in c["effects"] if x["id"] == fid), df),
                                lambda v, fid=fid, pn=pn: ed.update_effect(cid, fid, {pn: v}))
                    continue
                if isinstance(df, str):
                    cb = ColorButton()
                    cb.picked.connect(lambda v, fid=fid, pn=pn: self._do(lambda: ed.update_effect(cid, fid, {pn: v})))
                    self.up.append(lambda c, _t, fid=fid, pn=pn, cb=cb: cb.set(next((x["params"][pn] for x in c["effects"] if x["id"] == fid), "#000000")))
                    self._row(f, lb, cb)
                    continue
                n = NumField(lo, hi, 1 if pn == "every" else (hi - lo) / 100, 0 if hi - lo > 50 or pn == "every" else 3 if hi <= 0.5 else 2, slider=(lo, min(hi, max(df * 4, lo + (hi - lo) * .2)) if hi > 1000 else hi))
                key = f"{fid}.{pn}"

                def put(x: float, fid: str = fid, pn: str = pn, key: str = key, beat: bool = beat) -> None:
                    _, k = ed.clip(cid)
                    if key in k["keyframes"] and not beat:
                        ed.add_keyframe(cid, key, max(k["start"], min(k["start"] + k["duration"], self.ctx.player.clock())), x)
                    else:
                        ed.update_effect(cid, fid, {pn: x}, _merge=key)
                n.edited.connect(lambda x, put=put: self._do(lambda: put(x)))

                def up(c: dict, t: float, n: NumField = n, fid: str = fid, pn: str = pn, key: str = key, beat: bool = beat) -> None:
                    fx = next((x for x in c["effects"] if x["id"] == fid), None)
                    if fx:
                        n.set(value_at(c, key, t) if key in c["keyframes"] and not beat else fx["params"][pn])
                self.up.append(up)
                self._row(f, lb, n)
        b = QPushButton("Adicionar efeito")
        b.setIcon(theme.icon("plus"))
        m = QMenu(b)
        if c["kind"] != "audio":
            bm = m.addMenu("No ritmo da música")
            for k, e in catalog.VIDEO_EFFECTS.items():
                (bm if k in catalog.BEAT_EFFECTS else m).addAction(e["label"], lambda k=k: self._do(lambda: ed.add_effect(cid, k)))
        if c["kind"] in ("video", "audio"):
            sm = m.addMenu("Som") if c["kind"] == "video" else m
            for k, e in catalog.AUDIO_EFFECTS.items():
                sm.addAction(e["label"], lambda k=k: self._do(lambda: ed.add_effect(cid, k)))
        b.setMenu(m)
        self.v.addWidget(b)

    def _color(self, f: QFormLayout, name: str, get: Callable[[dict], str], put: Callable[[str], Any]) -> None:
        cb = ColorButton()
        cb.picked.connect(lambda v: self._do(lambda: put(v)))
        self.up.append(lambda c, _t: cb.set(get(c)))
        self._row(f, name, cb)

    def ids(self) -> list[str]:
        """Elementos que recebem a mudança: o selecionado, a seleção de textos ou todas as legendas da faixa."""
        if self.sig and self.sig[0] == "texts":
            return [i for i in self.sig[1] if find_clip(self.ctx.editor.doc, i)]
        r = find_clip(self.ctx.editor.doc, self.cid)
        if r and r[1].get("subtitle") and self.apply_all:
            return self.ctx.editor.subtitle_ids(r[0]["id"])
        return [self.cid]

    def _anims(self, f: QFormLayout, kind: str) -> None:
        ed, cid = self.ctx.editor, self.cid

        def put(k: str, **kw: Any) -> None:
            a = {**ed.clip(cid)[1][k], **kw}
            if kind == "text":
                ed.style_texts(self.ids(), **{k: a}, _merge=f"a{cid}{k}")
            else:
                ed.set_properties(cid, None, **{k: a}, _merge=f"a{cid}{k}")
        for n, k in (("Entrada", "anim_in"), ("Saída", "anim_out")):
            self._combo(f, n, {a: b for a, b in ANIMATIONS.items() if a != "typewriter" or kind == "text"}, lambda c, k=k: c[k]["type"],
                        lambda v, k=k: put(k, type=v))
            self._meta(f, "   duração", lambda c, k=k: c[k]["duration"], lambda x, k=k: put(k, duration=x), lo=0.05, hi=30, step=0.1, dec=2, suffix=" s")

    def _many_texts(self) -> None:
        ids = list(self.sig[1])
        self.title.setText(f"{len(ids)} textos selecionados")
        self.v.addWidget(label("As mudanças valem para todos os selecionados.", "dim", True))
        self._style()
        f = self._section("Posição")
        s = self.ctx.editor.doc["settings"]
        self._prop(f, "X", "x", lo=-100000, hi=100000, step=5, dec=1, suffix=" px", slider=(0, s["width"]))
        self._prop(f, "Y", "y", lo=-100000, hi=100000, step=5, dec=1, suffix=" px", slider=(0, s["height"]))
        self._anims(self._section("Entrada e saída"), "text")
        self.v.addWidget(button("Remover todos", lambda: self._do(lambda: self.ctx.editor.remove_clips(ids)), "trash"))

    def _text(self, c: dict) -> None:
        ed, cid = self.ctx.editor, self.cid
        te = QPlainTextEdit(c["text"]["content"])
        te.setFixedHeight(74)
        te.setPlaceholderText("Digite o texto")
        te.setTabChangesFocus(True)
        te.textChanged.connect(lambda: te.hasFocus() and self._do(lambda: ed.set_text(cid, {"content": te.toPlainText()}, _merge=f"t{cid}")))
        self.up.append(lambda c, _t: None if te.hasFocus() or te.toPlainText() == c["text"]["content"] else te.setPlainText(c["text"]["content"]))
        self.v.addWidget(te)
        if c.get("subtitle"):
            self.title.setText("Legenda")
            b = QCheckBox("Mudar o estilo de todas as legendas juntas")
            b.setChecked(self.apply_all)
            b.setToolTip("O texto acima muda só nesta legenda")
            b.toggled.connect(lambda on: setattr(self, "apply_all", on))
            self.v.addWidget(b)
        self._style()

    def _style(self) -> None:
        """Tudo o que muda a aparência de um texto; vale igual para legendas e textos comuns."""
        ed, cid = self.ctx.editor, self.cid

        def put(**kw: Any) -> None:
            ed.style_texts(self.ids(), kw, _merge=f"t{cid}{','.join(kw)}")

        def num(f: QFormLayout, name: str, key: str, lo: float, hi: float, sl: tuple[float, float], step: float = 1, dec: int = 1, suffix: str = " px",
                factor: float = 1.0, tip: str = "") -> None:
            self._meta(f, name, lambda c: c["text"][key], lambda x: put(**{key: min(hi, max(lo, x))}), lo=lo, hi=hi, step=step, dec=dec, suffix=suffix,
                       factor=factor, slider=sl, tip=tip)

        def col(f: QFormLayout, name: str, key: str) -> None:
            self._color(f, name, lambda c: c["text"][key], lambda v: put(**{key: v}))
        self.v.addWidget(label("Modelos prontos", "section"))
        g = QGridLayout()
        g.setSpacing(5)
        for i, (k, p) in enumerate(TEXT_PRESETS.items()):
            b = QToolButton()
            b.setIcon(preset_icon(k))
            b.setIconSize(QSize(120, 42))
            b.setToolTip(p["label"])
            b.setAccessibleName(p["label"])
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            b.setStyleSheet("padding: 2px;")
            b.clicked.connect(lambda _c, k=k: self._do(lambda: ed.style_texts(self.ids(), preset=k)))
            g.addWidget(b, i // 2, i % 2)
        self.v.addLayout(g)
        f = self._section("Letra")
        fc = Combo({x: x for x in QFontDatabase.families() if not x.startswith("@")})
        fc.setEditable(True)
        fc.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        fc.activated.connect(lambda _i: self._do(lambda: put(font=fc.currentText())))
        self.up.append(lambda c, _t: None if fc.lineEdit().hasFocus() else fc.setEditText(c["text"]["font"]))
        self._row(f, "Fonte", fc)
        num(f, "Tamanho", "size", 1, 2000, (8, 400), 2, 0)
        col(f, "Cor", "color")
        self._combo(f, "Alinhar", {"left": "Esquerda", "center": "Centro", "right": "Direita"}, lambda c: c["text"]["align"], lambda v: put(align=v))
        h = QHBoxLayout()
        for t, k in (("Negrito", "bold"), ("Itálico", "italic"), ("MAIÚSC.", "uppercase")):
            b = self._check(t, lambda c, k=k: c["text"][k], lambda on, k=k: put(**{k: on}))
            self.v.removeWidget(b)
            h.addWidget(b)
        self.v.addLayout(h)
        f = self._section("Palavra em destaque")
        self._combo(f, "Efeito", HIGHLIGHTS, lambda c: c["text"]["highlight_mode"], lambda v: put(highlight_mode=v),
                    "Nas legendas segue a fala; em textos comuns, divide a duração entre as palavras")
        col(f, "Cor", "highlight_color")
        f = self._section("Borda")
        num(f, "Largura", "outline_width", 0, 200, (0, 30))
        col(f, "Cor", "outline_color")
        f = self._section("Sombra")
        num(f, "Força", "shadow_opacity", 0, 1, (0, 1), 5, 0, " %", 100)
        col(f, "Cor", "shadow_color")
        num(f, "Desfoque", "shadow_blur", 0, 400, (0, 60))
        num(f, "Lado", "shadow_x", -1000, 1000, (-40, 40))
        num(f, "Altura", "shadow_y", -1000, 1000, (-40, 40))
        f = self._section("Fundo")
        num(f, "Força", "bg_opacity", 0, 1, (0, 1), 5, 0, " %", 100)
        col(f, "Cor", "bg_color")
        num(f, "Folga", "bg_padding", 0, 1000, (0, 80))
        num(f, "Cantos", "bg_radius", 0, 1000, (0, 80))
        f = self._section("Espaços")
        num(f, "Entre letras", "letter_spacing", -200, 500, (-5, 40))
        num(f, "Entre linhas", "line_spacing", 0.1, 5, (0.6, 2.5), 0.05, 2, "x")
        num(f, "Largura máx.", "max_width", 0, 20000, (0, 1920), 20, 0, tip="Quebra a linha sozinho nesta largura. 0 = sem limite")

    def _shape(self, c: dict) -> None:
        ed, cid = self.ctx.editor, self.cid

        def put(**kw: Any) -> None:
            ed.set_shape(cid, kw, _merge=f"s{cid}{','.join(kw)}")
        f = self._section("Forma")
        self._combo(f, "Tipo", {"rect": "Retângulo", "ellipse": "Elipse"}, lambda c: c["shape"]["shape"], lambda v: put(shape=v))
        self._color(f, "Cor", lambda c: c["shape"]["color"], lambda v: put(color=v))
        for n, k, hi in (("Largura", "width", 2000), ("Altura", "height", 2000), ("Cantos", "radius", 200), ("Contorno", "stroke_width", 60)):
            self._meta(f, n, lambda c, k=k: c["shape"][k], lambda x, k=k: put(**{k: x}), lo=0, hi=20000, step=5, dec=0, suffix=" px", slider=(0, hi))
        self._color(f, "Cor contorno", lambda c: c["shape"]["stroke_color"], lambda v: put(stroke_color=v))

    def _transition(self) -> None:
        ed, tid = self.ctx.editor, self.sig[1]
        self.title.setText("Transição")

        def cur(d: dict) -> dict:
            return next((t for t in d["transitions"] if t["id"] == tid), {"type": "crossfade", "duration": 1})
        f = self._section("Entre dois elementos")
        self._combo(f, "Tipo", TRANSITIONS, lambda d: cur(d)["type"], lambda v: ed.update_transition(tid, v))
        self._meta(f, "Duração", lambda d: cur(d)["duration"], lambda x: ed.update_transition(tid, None, x, _merge=tid), lo=0.05, hi=10, step=0.1, dec=2, suffix=" s", slider=(0.05, 4))
        self.v.addWidget(button("Remover transição", lambda: self._do(lambda: ed.remove_transition(tid)), "trash"))

    def _project(self) -> None:
        ed = self.ctx.editor
        self.title.setText("Projeto")
        nm = QLineEdit(ed.doc["name"])
        nm.setToolTip("Nome do projeto")
        nm.editingFinished.connect(lambda: ed.doc and nm.text().strip() and nm.text() != ed.doc["name"] and self.ctx.projects.rename(nm.text()))
        self.up.append(lambda d, _t: None if nm.hasFocus() else nm.setText(d["name"]))
        self.v.addWidget(nm)
        f = self._section("Formato do vídeo")
        sizes = {"1920x1080": "Paisagem 1920×1080", "1280x720": "Paisagem 1280×720", "3840x2160": "Paisagem 4K 3840×2160", "1080x1920": "Vertical 1080×1920",
                 "1080x1080": "Quadrado 1080×1080", "1080x1350": "Retrato 1080×1350", "custom": "Personalizado"}

        def size(d: dict) -> str:
            k = f"{d['settings']['width']}x{d['settings']['height']}"
            return k if k in sizes else "custom"
        self._combo(f, "Tela", sizes, size, lambda v: v != "custom" and ed.set_project_settings(width=int(v.split("x")[0]), height=int(v.split("x")[1])))
        self._meta(f, "Largura", lambda d: d["settings"]["width"], lambda x: ed.set_project_settings(width=x), lo=16, hi=7680, step=2, dec=0, suffix=" px")
        self._meta(f, "Altura", lambda d: d["settings"]["height"], lambda x: ed.set_project_settings(height=x), lo=16, hi=7680, step=2, dec=0, suffix=" px")
        self._meta(f, "Quadros/s", lambda d: d["settings"]["fps"], lambda x: ed.set_project_settings(fps=x), lo=1, hi=120, step=1, dec=2, suffix=" fps")
        f = self._section("Fundo do vídeo")
        self._combo(f, "Fundo animado", BACKDROP_MODES, lambda d: d["settings"]["backdrop"]["mode"], lambda v: ed.set_backdrop(mode=v))
        self._combo(f, "Cores", {k: v[0] for k, v in BACKDROP_STYLES.items()}, lambda d: d["settings"]["backdrop"]["style"], lambda v: ed.set_backdrop(style=v))
        self._combo(f, "Barras de som", BACKDROP_VIS, lambda d: d["settings"]["backdrop"]["visualizer"], lambda v: ed.set_backdrop(visualizer=v))
        self._color(f, "Cor lisa", lambda d: d["settings"]["background"], lambda v: ed.set_project_settings(background=v))
        self.v.addWidget(label("Clique em um elemento da timeline ou do visualizador para ver e mudar as propriedades dele.", "dim", True))
        fo = button("Abrir a pasta do projeto", lambda: self.window().open_path(self.ctx.projects.folder), "folder")
        self.v.addWidget(fo)
