"""Janela de busca e download do YouTube."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLineEdit, QProgressBar, QSlider, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from ..player import Listener
from ..youtube_rules import LABELS, video_url
from . import theme
from .common import button, confirm, label

DATA = Qt.ItemDataRole.UserRole
COLORS = {"creative_commons": "#6fd0ab", "declarada_livre": "#b9d77a", "protegido": "#f2a93b"}


def _clock(s: float) -> str:
    return f"{int(s) // 60}:{int(s) % 60:02d}"


class _Seek(QSlider):
    """Barra de tempo em que o clique já leva ao ponto."""

    def mousePressEvent(self, e: Any) -> None:
        self.setValue(round(self.maximum() * min(1.0, max(0.0, e.position().x() / max(1, self.width())))))
        super().mousePressEvent(e)


class YouTubeDialog(QDialog):
    def __init__(self, ctx: Any, parent: QWidget) -> None:
        super().__init__(parent)
        self.ctx, self.job, self.last = ctx, None, None
        self.ear, self.pjob, self.heard = Listener(ctx.player), None, ""      # prévia: som, busca em andamento e link
        self.setWindowTitle("Baixar do YouTube")
        self.resize(760, 520)
        v = QVBoxLayout(self)
        v.setSpacing(9)
        h = QHBoxLayout()
        self.kind = QComboBox()
        for k, n in (("music", "Música"), ("sfx", "Efeito sonoro"), ("video", "Vídeo")):
            self.kind.addItem(n, k)
        self.q = QLineEdit()
        self.q.setPlaceholderText("O que você procura? Ou cole aqui o link de um vídeo")
        self.q.returnPressed.connect(self._search)
        self.q.textChanged.connect(lambda _t: self._buttons())
        self.go = button("Procurar", self._search, primary=True)
        self.go.setAutoDefault(False)
        h.addWidget(self.kind)
        h.addWidget(self.q, 1)
        h.addWidget(self.go)
        v.addLayout(h)
        self.all = QCheckBox("Mostrar também o que tem direitos autorais")
        self.all.setChecked(ctx.youtube.policy == "liberado")
        if ctx.youtube.policy == "livre":
            self.all.setEnabled(False)
            self.all.setToolTip("Nas Configurações está marcado \"Só conteúdo livre\".")
        v.addWidget(self.all)
        self.list = QTreeWidget()
        self.list.setHeaderLabels(["", "Título", "Canal", "Duração", "Licença"])
        self.list.setIconSize(QSize(16, 16))
        self.list.setRootIsDecorated(False)
        hd = self.list.header()
        hd.setStretchLastSection(False)
        hd.setMinimumSectionSize(30)
        hd.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for i, w in ((0, 34), (2, 150), (3, 70), (4, 150)):
            self.list.setColumnWidth(i, w)
        self.list.itemSelectionChanged.connect(self._buttons)
        self.list.itemClicked.connect(lambda i, c: self._listen(i.data(0, DATA)["url"]) if c == 0 else None)
        self.list.itemDoubleClicked.connect(lambda i, c: self._listen(i.data(0, DATA)["url"]) if c else None)
        QShortcut(QKeySequence(Qt.Key.Key_Space), self.list, lambda: self._listen(), context=Qt.ShortcutContext.WidgetShortcut)
        v.addWidget(self.list, 1)
        h = QHBoxLayout()
        self.pl = button("Ouvir", lambda: self._listen(), "play", tip="Ouvir antes de baixar (espaço)")
        self.pl.setAutoDefault(False)
        self.pl.setMinimumWidth(104)
        self.seek = _Seek(Qt.Orientation.Horizontal)
        self.seek.setRange(0, 1000)
        self.seek.setEnabled(False)
        self.seek.valueChanged.connect(lambda x: self.time.setText(f"{_clock(x / 1000 * self.ear.duration)} / {_clock(self.ear.duration)}"))
        self.seek.sliderReleased.connect(lambda: self.ear.seek(self.seek.value() / 1000 * self.ear.duration))
        self.time = label("0:00 / 0:00", "dim")
        self.time.setMinimumWidth(84)
        for w, k in ((self.pl, 0), (self.seek, 1), (self.time, 0)):
            h.addWidget(w, k)
        v.addLayout(h)
        self.tick = QTimer(self)
        self.tick.setInterval(80)
        self.tick.timeout.connect(self._tick)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        v.addWidget(self.bar)
        self.info = label("A licença é a que o autor informou no YouTube. Quando for Creative Commons, coloque o crédito na descrição do seu vídeo.", "dim", True)
        v.addWidget(self.info)
        h = QHBoxLayout()
        self.open = button("Abrir no YouTube", lambda: QDesktopServices.openUrl(QUrl(self._url() or "")), "link")
        self.credit = button("Copiar créditos", self._credits, "copy", tip="Textos de crédito do que você já baixou e usou neste projeto")
        self.stop = button("Cancelar download", lambda: self.job and ctx.jobs.cancel(self.job.id))
        self.stop.hide()
        self.snd, self.vid = button("Baixar só o som", lambda: self._get("audio"), "import"), button("Baixar o vídeo", lambda: self._get("video"), "import")
        for b in (self.open, self.credit):
            h.addWidget(b)
        h.addStretch(1)
        for b in (self.stop, self.snd, self.vid):
            h.addWidget(b)
        for b in (self.open, self.credit, self.stop, self.snd, self.vid):
            b.setAutoDefault(False)
        v.addLayout(h)
        parent.bus.job.connect(self._job)
        self._buttons()
        self.q.setFocus()

    def _link(self) -> str | None:
        try:
            return video_url(self.q.text()) if "youtu" in self.q.text() else None
        except ValueError:
            return None

    def _url(self) -> str | None:
        it = self.list.selectedItems()
        return self._link() or (it[0].data(0, DATA)["url"] if it else None)

    def _buttons(self) -> None:
        busy = bool(self.job and not self.job.ended)
        ok = bool(self._url())
        self.open.setEnabled(ok)
        self._icons()
        self.snd.setEnabled(ok and not busy)
        self.vid.setEnabled(ok and not busy)
        self.go.setEnabled(not busy and bool(self.q.text().strip()) and not self._link())
        self.stop.setVisible(busy)
        self.bar.setVisible(busy)

    # ------------------------------------------------------------ ouvir antes de baixar
    def _listen(self, url: str | None = None) -> None:
        url = url or self._url()
        if not url:
            return
        if self.pjob and not self.pjob.ended:
            self.ctx.jobs.cancel(self.pjob.id)
            same, self.pjob = self.heard == url, None
            if same:                                 # segundo clique enquanto carrega: desiste
                self.heard = ""
                self._say("")
                self._icons()
                return
        if url == self.heard and self.ear.path:
            self.ear.toggle()
            self._sound()
            return
        self.ear.stop()
        self.heard = url
        try:
            self.pjob = self.ctx.youtube.preview(url)
        except ValueError as e:
            self.heard = ""
            self._say(str(e), True)
            return
        self._say("Buscando o som para você ouvir…")
        self._sound()
        self._previewed(self.pjob)

    def _previewed(self, j: Any) -> None:
        if not j.ended:
            return
        self.pjob = None
        if j.status != "done":
            self.heard = ""
            if j.status == "error":
                self._say(j.error, True)
            self._icons()
            return
        src = j.result["source"]
        for i in self._rows():                        # a página do vídeo diz a licença com mais certeza que a busca
            d = i.data(0, DATA)
            if d["url"] == j.result["url"]:
                self._license(i, {**d, "license": src["license"]})
        try:
            self.ear.load(j.result["file"])
        except Exception as e:
            self.heard = ""
            self._say(f"Não consegui tocar este som: {e}", True)
            self._icons()
            return
        self._say(f"\"{src['title']}\" · {LABELS[src['license']]}. Gostou? Clique em \"Baixar só o som\" ou \"Baixar o vídeo\".")
        if self.isVisible():
            self.ear.play()
        self._sound()

    def _sound(self) -> None:
        if self.ear.error:
            self._say(self.ear.error, True)
        self.seek.setEnabled(bool(self.ear.path))
        self.tick.start() if self.ear.playing else self.tick.stop()
        self._tick()
        self._icons()

    def _tick(self) -> None:
        was = self.tick.isActive()
        on = self.ear.poll()
        if not self.seek.isSliderDown():
            self.seek.blockSignals(True)
            self.seek.setValue(round(1000 * self.ear.position() / self.ear.duration) if self.ear.duration else 0)
            self.seek.blockSignals(False)
            self.time.setText(f"{_clock(self.ear.position())} / {_clock(self.ear.duration)}")
        if was and not on:
            self.tick.stop()
            self._icons()

    def _rows(self) -> list[QTreeWidgetItem]:
        return [self.list.topLevelItem(i) for i in range(self.list.topLevelItemCount())]

    def _icons(self) -> None:
        loading = bool(self.pjob and not self.pjob.ended)
        for i in self._rows():
            mine = i.data(0, DATA)["url"] == self.heard
            i.setIcon(0, theme.icon("more" if mine and loading else "pause" if mine and self.ear.playing else "play",
                                    theme.ACCENT if mine else theme.TEXT, size=16))
        mine = self._url() == self.heard and bool(self.heard)
        self.pl.setEnabled(bool(self._url()))
        self.pl.setText("Carregando" if mine and loading else "Pausar" if mine and self.ear.playing else "Ouvir")
        self.pl.setIcon(theme.icon("pause" if mine and self.ear.playing else "play"))

    def _license(self, i: QTreeWidgetItem, r: dict[str, Any]) -> None:
        i.setData(0, DATA, r)
        i.setText(4, ("⚠ " if r.get("warning") else "") + LABELS[r["license"]])
        i.setForeground(4, QColor(COLORS[r["license"]]))
        i.setToolTip(4, r.get("warning", ""))

    def _say(self, text: str, error: bool = False) -> None:
        self.info.setText(text)
        self.info.setStyleSheet("color: #f07a6a;" if error else "")

    def _search(self) -> None:
        if self._link():
            self._say("Link reconhecido. Ouça antes ou baixe só o som ou o vídeo.")
            return
        if self.q.text().strip() and not (self.job and not self.job.ended):
            self.ear.stop()
            self.heard = ""
            self.list.clear()
            self._sound()
            self._start(lambda: self.ctx.youtube.search(self.q.text(), self.kind.currentData(), 15, self.all.isChecked(), source="usuario"))

    def _get(self, what: str, authorized: bool = False) -> None:
        url = self._url()
        if not url or (self.job and not self.job.ended):
            return
        it = self.list.selectedItems()
        d = it[0].data(0, DATA) if it and not self._link() else None
        if d and d["license"] == "protegido" and not authorized and self.ctx.youtube.policy == "perguntar":
            if not self._ask(d["title"]):
                return
            authorized = True
        self.last = (url, what)
        self._start(lambda: self.ctx.youtube.download(url, what, authorized, source="usuario"))

    def _ask(self, title: str) -> bool:
        return confirm(self, "Conteúdo com direitos autorais", f"\"{title}\" não é marcado como livre. Se você publicar o vídeo, ele pode ser "
                       "bloqueado, perder o som ou receber reivindicação do dono.\n\nQuer usar mesmo assim?", "Usar mesmo assim")

    def _start(self, fn: Any) -> None:
        try:
            self.job = fn()
        except ValueError as e:
            self._say(str(e), True)
            return
        self._say("Começando…")
        self._buttons()
        self._job(self.job)

    def _job(self, j: Any) -> None:
        if j is self.pjob:
            self._previewed(j)
            return
        if j is not self.job:
            return
        if not j.ended:
            self.bar.setValue(int(j.progress * 1000))
            self._say(j.message)
            self._buttons()
            return
        self.job = None
        self._buttons()
        if j.status == "cancelled":
            self._say("Cancelado.")
        elif j.status == "error":
            if (j.partial or {}).get("blocked") and self.ctx.youtube.policy == "perguntar" and self.last:
                if self._ask(j.partial["title"]):
                    url, what = self.last
                    self._start(lambda: self.ctx.youtube.download(url, what, True, source="usuario"))
                else:
                    self._say("Não baixei: tem direitos autorais.")
                return
            self._say(j.error, True)
        elif j.kind == "search_youtube":
            self._fill(j.result["results"])
        else:
            self._say(f"Pronto: \"{j.result['name']}\" está em Mídias. Licença: {j.result['license_label']}.")

    def _fill(self, rows: list[dict[str, Any]]) -> None:
        for r in rows:
            i = QTreeWidgetItem(["", r["title"], r["channel"], _clock(r["duration"] or 0), ""])
            i.setToolTip(0, "Ouvir")
            i.setToolTip(1, r["title"])
            self._license(i, r)
            self.list.addTopLevelItem(i)
        if rows:
            self.list.setCurrentItem(self.list.topLevelItem(0))
            self._say("Clique no ▶ para ouvir antes de baixar. O selo é dado por quem postou: desconfie de artista, filme ou jogo famoso e dos itens com ⚠.")
        else:
            self._say("Nada encontrado. Tente palavras mais simples ou em inglês.")

    def _credits(self) -> None:
        from PySide6.QtGui import QGuiApplication
        c = self.ctx.youtube.credits(True)
        if c:
            QGuiApplication.clipboard().setText("\n".join(x["credit"] for x in c))
        self._say(f"Créditos de {len(c)} item(ns) copiados." if c else "Nada do YouTube está sendo usado na timeline ainda.")

    def reject(self) -> None:
        self.ear.pause()
        self._sound()
        self.hide()                       # o download continua; a janela reabre onde estava
