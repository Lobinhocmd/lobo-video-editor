"""Peças de interface reutilizadas e a ponte entre os eventos do motor e o Qt."""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider, QToolButton,
                               QWidget)

from . import theme


class QtBus(QObject):
    """Leva eventos de qualquer thread para a thread da interface."""
    doc = Signal(str)
    selection = Signal(object)
    position = Signal(float)
    playing = Signal(bool)
    rate = Signal(float)
    frame = Signal(object, float)
    media = Signal(str, str)
    job = Signal(object)
    activity = Signal(object, str)
    server = Signal()
    project = Signal(object)
    saved = Signal()
    toast = Signal(str, str)
    call = Signal(object)

    def __init__(self, ctx: Any) -> None:
        super().__init__()
        ctx.editor.changed.connect(self.doc.emit)
        ctx.selection_changed.connect(self.selection.emit)
        ctx.player.position_changed.connect(self.position.emit)
        ctx.player.state_changed.connect(self.playing.emit)
        ctx.player.rate_changed.connect(self.rate.emit)
        ctx.player.frame.connect(self.frame.emit)
        ctx.media.ready.connect(self.media.emit)
        ctx.jobs.changed.connect(self.job.emit)
        ctx.hub.changed.connect(self.activity.emit)
        ctx.projects.opened.connect(self.project.emit)
        ctx.projects.saved.connect(self.saved.emit)
        self.call.connect(lambda fn: fn())


def flat(icon: str, tip: str, fn: Callable | None = None, checkable: bool = False, size: int = 18) -> QToolButton:
    b = QToolButton()
    b.setObjectName("flat")
    b.setIcon(theme.icon(icon, size=size))
    b.setIconSize(QSize(size, size))
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setCheckable(checkable)
    b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    if fn:
        (b.toggled if checkable else b.clicked).connect(fn if checkable else (lambda *_: fn()))
    return b


def button(text: str, fn: Callable | None = None, icon: str = "", primary: bool = False, tip: str = "") -> QPushButton:
    b = QPushButton(text)
    if primary:
        b.setObjectName("primary")
    if icon:
        b.setIcon(theme.icon(icon, "#1b1407" if primary else theme.TEXT))
    if tip:
        b.setToolTip(tip)
    if fn:
        b.clicked.connect(lambda *_: fn())
    return b


def label(text: str, name: str = "", wrap: bool = False) -> QLabel:
    l = QLabel(text)
    if name:
        l.setObjectName(name)
    l.setWordWrap(wrap)
    return l


class Spin(QDoubleSpinBox):
    """Campo numérico que só reage à roda do mouse quando está em foco."""

    def __init__(self, lo: float, hi: float, step: float, dec: int, suffix: str = "") -> None:
        super().__init__()
        self.setRange(lo, hi)
        self.setSingleStep(step)
        self.setDecimals(dec)
        self.setSuffix(suffix)
        self.setKeyboardTracking(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAlignment(Qt.AlignmentFlag.AlignRight)

    def wheelEvent(self, e: Any) -> None:
        if self.hasFocus():
            super().wheelEvent(e)
        else:
            e.ignore()


class Slider(QSlider):
    def __init__(self) -> None:
        super().__init__(Qt.Orientation.Horizontal)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, e: Any) -> None:
        e.ignore()


class NumField(QWidget):
    """Número com controle deslizante opcional e botão de keyframe opcional."""
    edited = Signal(float)
    key_clicked = Signal()

    def __init__(self, lo: float, hi: float, step: float = 1, dec: int = 0, suffix: str = "", factor: float = 1.0,
                 slider: tuple[float, float] | None = None, key: bool = False, tip: str = "") -> None:
        super().__init__()
        self.factor = factor                          # valor mostrado = valor real * factor
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(7)
        self.spin = Spin(lo * factor, hi * factor, step, dec, suffix)
        self.slider: Slider | None = None
        if slider:
            self.sr = slider
            self.slider = Slider()
            self.slider.setRange(0, 1000)
            self.slider.valueChanged.connect(self._from_slider)
            h.addWidget(self.slider, 1)
            self.spin.setFixedWidth(82)
        else:
            self.spin.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        h.addWidget(self.spin)
        self.key: QToolButton | None = None
        if key:
            self.key = flat("key", "Criar keyframe no cursor (anima esta propriedade)", self.key_clicked.emit, size=14)
            h.addWidget(self.key)
        if tip:
            self.spin.setToolTip(tip)
        self.spin.valueChanged.connect(self._from_spin)
        self._quiet = False

    def _from_slider(self, v: int) -> None:
        if not self._quiet:
            x = self.sr[0] + (self.sr[1] - self.sr[0]) * v / 1000
            self.set(x)
            self.edited.emit(x)

    def _from_spin(self, v: float) -> None:
        if not self._quiet:
            x = v / self.factor
            self.set(x)
            self.edited.emit(x)

    def set(self, v: float) -> None:
        self._quiet = True
        if abs(self.spin.value() - v * self.factor) > 10 ** -self.spin.decimals() / 2 and not (
                self.spin.hasFocus() and self.spin.lineEdit().isModified()):
            self.spin.setValue(v * self.factor)
        if self.slider and not self.slider.isSliderDown():
            self.slider.setValue(int(round((v - self.sr[0]) / (self.sr[1] - self.sr[0]) * 1000)))
        self._quiet = False

    def mark_animated(self, animated: bool, on_key: bool) -> None:
        if self.key:
            self.key.setIcon(theme.icon("keyon" if on_key else "key", theme.ACCENT if animated else theme.DIM, size=14))
            self.key.setToolTip("Remover o keyframe do cursor" if on_key else
                                "Criar keyframe no cursor" + ("" if animated else " (anima esta propriedade)"))


class Debounce(QObject):
    """Agrupa chamadas próximas em uma só."""

    def __init__(self, ms: int, fn: Callable[[], None], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.t = QTimer(self)
        self.t.setSingleShot(True)
        self.t.setInterval(ms)
        self.t.timeout.connect(fn)

    def __call__(self, *_: Any) -> None:
        if not self.t.isActive():
            self.t.start()


def confirm(parent: QWidget, title: str, text: str, yes: str, no: str = "Cancelar") -> bool:
    from PySide6.QtWidgets import QMessageBox
    m = QMessageBox(parent)
    m.setWindowTitle(title)
    m.setText(text)
    y = m.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
    m.addButton(no, QMessageBox.ButtonRole.RejectRole)
    m.exec()
    return m.clickedButton() is y
