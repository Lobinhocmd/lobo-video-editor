"""Painel de atividades: tudo o que a IA, o usuário e o editor estão fazendo, em tempo real."""
from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QFileDialog, QHBoxLayout, QHeaderView, QPushButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..core.events import Activity
from . import theme
from .common import flat, label

FILTERS = [("Tudo", lambda a: True), ("IA (MCP)", lambda a: a.source == "ia" or a.category == "mcp"),
           ("Edição", lambda a: a.category == "edicao"), ("Renderização", lambda a: a.category == "render"),
           ("Áudio e fala", lambda a: a.category in ("audio", "transcricao")), ("Erros", lambda a: a.status == "error"),
           ("Avisos", lambda a: a.status == "warning")]
STATE = {"running": ("●  Em andamento", theme.ACCENT), "done": ("✓  Concluído", theme.OK), "error": ("✕  Falhou", theme.ERR),
         "warning": ("!  Aviso", theme.WARN), "info": ("i  Informação", theme.INFO)}
MAX = 1500


class LogPanel(QWidget):
    toggled = Signal(bool)

    def __init__(self, ctx: Any) -> None:
        super().__init__()
        self.ctx = ctx
        self.setObjectName("panel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 3, 6, 4)
        v.setSpacing(3)
        h = QHBoxLayout()
        h.setSpacing(6)
        self.fold = flat("down", "Minimizar o painel", self.toggle, size=16)
        h.addWidget(self.fold)
        h.addWidget(label("Atividades", "h2"))
        self.now = label("", "dim")
        self.now.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.now.setMinimumWidth(40)
        h.addWidget(self.now, 1)
        self.tools = QWidget()
        t = QHBoxLayout(self.tools)
        t.setContentsMargins(0, 0, 0, 0)
        t.setSpacing(4)
        self.group = QButtonGroup(self)
        for i, (n, _) in enumerate(FILTERS):
            b = QPushButton(n)
            b.setObjectName("chip")
            b.setCheckable(True)
            self.group.addButton(b, i)
            t.addWidget(b)
        self.group.button(0).setChecked(True)
        self.group.idClicked.connect(lambda _i: self.refilter())
        self.follow = flat("scroll", "Rolagem automática: ligada. Clique para pausar.", None, True, 16)
        self.follow.setChecked(True)
        self.follow.toggled.connect(self._follow)
        t.addSpacing(6)
        t.addWidget(self.follow)
        t.addWidget(flat("copy", "Copiar as atividades visíveis (ou as selecionadas)", self.copy, size=16))
        t.addWidget(flat("save", "Salvar as atividades em um arquivo .log ou .txt", self.export, size=16))
        t.addWidget(flat("trash", "Limpar a lista (o arquivo de log continua guardado)", self.clear, size=16))
        h.addWidget(self.tools)
        v.addLayout(h)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Hora", "Quem", "Ferramenta", "O que está acontecendo", "Situação", "Tempo"])
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setUniformRowHeights(True)
        self.tree.setIndentation(16)
        self.tree.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        hd = self.tree.header()
        for i, w in enumerate((92, 118, 176, 420, 168, 74)):
            hd.resizeSection(i, w)
        hd.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hd.setStretchLastSection(False)
        self.tree.itemExpanded.connect(self._details)
        v.addWidget(self.tree, 1)
        self.items: dict[int, tuple[QTreeWidgetItem, Activity]] = {}
        self.dirty: dict[int, Activity] = {}
        self.latest: Activity | None = None
        self.mono = QFont("Consolas")
        self.mono.setPixelSize(12)
        self.timer = QTimer(self)
        self.timer.setInterval(120)
        self.timer.timeout.connect(self._flush)
        self.timer.start()
        self.open = True

    # ------------------------------------------------------------ eventos
    def on_activity(self, a: Activity, _kind: str) -> None:
        self.dirty[a.id] = a
        self.latest = a if a.source == "ia" or self.latest is None or self.latest.status != "running" else self.latest

    def _flush(self) -> None:
        if self.latest:
            a = self.latest
            s = f"{a.client} · {a.title}" + (f" — {a.progress * 100:.0f}%" if a.progress is not None and a.status == "running" else "")
            self.now.setText(self.now.fontMetrics().elidedText(s, Qt.TextElideMode.ElideRight, max(40, self.now.width() - 4)))
            self.now.setStyleSheet(f"color: {STATE[a.status][1] if a.status in ('error', 'running') else theme.DIM};")
        running = [x for x in self.items.values() if x[1].status == "running"]
        for it, a in running:
            it.setText(5, self._dur(a))
        if not self.dirty:
            return
        batch, self.dirty = self.dirty, {}
        self.tree.setUpdatesEnabled(False)
        new = []
        for i, a in sorted(batch.items()):
            if i in self.items:
                self._fill(self.items[i][0], a)
            else:
                it = QTreeWidgetItem()
                it.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
                self.items[i] = (it, a)
                self._fill(it, a)
                new.append(it)
        self.tree.addTopLevelItems(new)
        f = FILTERS[self.group.checkedId()][1]
        for i, a in batch.items():
            self.items[i][0].setHidden(not f(a))
        while len(self.items) > MAX:
            k = next(iter(self.items))
            self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(self.items.pop(k)[0]))
        self.tree.setUpdatesEnabled(True)
        if new and self.follow.isChecked():
            self.tree.scrollToBottom()

    @staticmethod
    def _dur(a: Activity) -> str:
        e = a.elapsed
        if a.status not in ("running", "done", "error") or a.tool in ("edicao_manual", "conexao"):
            return ""
        return f"{e * 1000:.0f} ms" if e < 1 else f"{e:.1f} s" if e < 100 else f"{int(e // 60)}min {int(e % 60)}s"

    def _fill(self, it: QTreeWidgetItem, a: Activity) -> None:
        it.setText(0, dt.datetime.fromtimestamp(a.started).strftime("%H:%M:%S"))
        it.setText(1, a.client)
        it.setText(2, a.tool)
        it.setFont(2, self.mono)
        it.setText(3, a.error.replace("\n", " ") if a.error else a.title + (f" — {a.message}" if a.message and a.status == "running" else ""))
        it.setToolTip(3, a.title + (f"\n{a.message}" if a.message else "") + (f"\nErro: {a.error}" if a.error else ""))
        n, c = STATE[a.status]
        if a.status == "running" and a.progress is not None:
            k = int(round(a.progress * 10))
            n = "▰" * k + "▱" * (10 - k) + f" {a.progress * 100:.0f}%"
        it.setText(4, n)
        it.setForeground(4, QColor(c))
        it.setText(5, self._dur(a))
        it.setForeground(1, QColor(theme.ACCENT_HI if a.source == "ia" else theme.TEXT if a.source == "usuario" else theme.DIM))
        for k in (0, 5):
            it.setForeground(k, QColor(theme.FAINT))
        it.setForeground(3, QColor(theme.ERR if a.error else theme.TEXT))
        if it.isExpanded():
            self._details(it)

    def _details(self, it: QTreeWidgetItem) -> None:
        a = next((x for i, x in self.items.values() if i is it), None)
        if not a:
            return
        it.takeChildren()

        def add(k: str, v: str, col: str = theme.DIM) -> None:
            c = QTreeWidgetItem(["", "", k, v])
            c.setForeground(2, QColor(theme.FAINT))
            c.setForeground(3, QColor(col))
            c.setFont(3, self.mono)
            c.setToolTip(3, v[:3000])
            it.addChild(c)

        def block(k: str, o: Any) -> None:
            lines = json.dumps(o, ensure_ascii=False, indent=2, default=str).splitlines()
            for i, ln in enumerate(lines[:400]):
                add(k if i == 0 else "", ln)
            if len(lines) > 400:
                add("", f"… mais {len(lines) - 400} linhas (use Copiar para ver tudo)")
        add("Descrição", a.title, theme.TEXT)
        if a.target:
            add("Elemento/arquivo", a.target)
        t0 = dt.datetime.fromtimestamp(a.started).strftime("%H:%M:%S.%f")[:-3]
        t1 = dt.datetime.fromtimestamp(a.ended).strftime("%H:%M:%S.%f")[:-3] if a.ended else "em andamento"
        add("Horário", f"{t0} → {t1}")
        if a.message:
            add("Mensagem", a.message)
        if a.error:
            add("Erro", a.error, theme.ERR)
        if a.params:
            block("Parâmetros", a.params)
        if a.result is not None:
            block("Resultado", a.result)

    # ------------------------------------------------------------ ações
    def refilter(self) -> None:
        f = FILTERS[self.group.checkedId()][1]
        for it, a in self.items.values():
            it.setHidden(not f(a))
        if self.follow.isChecked():
            self.tree.scrollToBottom()

    def _follow(self, on: bool) -> None:
        self.follow.setToolTip("Rolagem automática: ligada. Clique para pausar." if on else "Rolagem automática: pausada. Clique para retomar.")
        if on:
            self.tree.scrollToBottom()

    def visible_text(self, selected: bool = True) -> str:
        sel = {id(i if i.parent() is None else i.parent()) for i in self.tree.selectedItems()} if selected else set()
        return "\n".join(a.to_text() for it, a in self.items.values() if (id(it) in sel if sel else not it.isHidden()))

    def copy(self) -> None:
        QGuiApplication.clipboard().setText(self.visible_text())
        self.window().toast("Atividades copiadas.", "ok")

    def export(self) -> None:
        d = self.ctx.settings.export_dir / f"lobo-atividades-{time.strftime('%Y%m%d-%H%M%S')}.log"
        p, _ = QFileDialog.getSaveFileName(self, "Salvar atividades", str(d), "Log (*.log);;Texto (*.txt)")
        if p:
            Path(p).write_text(self.visible_text(False) + "\n", encoding="utf-8")
            self.window().toast(f"Atividades salvas em {p}", "ok")

    def clear(self) -> None:
        self.items = {k: v for k, v in self.items.items() if v[1].status == "running"}
        keep = [v[0] for v in self.items.values()]
        for i in reversed(range(self.tree.topLevelItemCount())):
            if self.tree.topLevelItem(i) not in keep:
                self.tree.takeTopLevelItem(i)

    def toggle(self) -> None:
        self.set_open(not self.open)

    def set_open(self, on: bool) -> None:
        self.open = on
        self.tree.setVisible(on)
        self.tools.setVisible(on)
        self.fold.setIcon(theme.icon("down" if on else "up", size=16))
        self.fold.setToolTip("Minimizar o painel" if on else "Expandir o painel")
        self.setMaximumHeight(16777215 if on else 40)
        self.setMinimumHeight(100 if on else 40)
        self.toggled.emit(on)
