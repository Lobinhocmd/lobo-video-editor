"""Janela principal."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
                               QAbstractSpinBox, QComboBox, QSplitter, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from .. import APP_NAME
from ..core.catalog import BEAT_EFFECTS
from ..core.model import doc_duration
from . import theme
from .common import Debounce, QtBus, Slider, button, flat, label
from .dialogs import ConnectDialog, ExportDialog, Home, SettingsDialog
from .library import Library
from .logs import LogPanel
from .preview import Preview
from .properties import Properties
from .review import ReviewBar
from .timeline import Timeline


class MainWindow(QMainWindow):
    def __init__(self, ctx: Any) -> None:
        super().__init__()
        self.ctx = ctx
        self.bus = QtBus(ctx)
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(theme.app_icon())
        self.resize(1360, 820)
        self.setMinimumSize(1020, 640)
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self._topbar())
        self.pages = QStackedWidget()
        v.addWidget(self.pages, 1)
        self.home = Home(ctx)
        self.home.create.connect(self._create)
        self.home.open_project.connect(self.open_project)
        self.pages.addWidget(self.home)
        self.library, self.preview, self.props = Library(ctx), Preview(ctx), Properties(ctx)
        self.timeline, self.logs = Timeline(ctx), LogPanel(ctx)
        self.top = QSplitter(Qt.Orientation.Horizontal)
        for w in (self.library, self.preview, self.props):
            self.top.addWidget(w)
        self.top.setStretchFactor(1, 1)
        self.top.setSizes([290, 740, 310])
        tl = QWidget()
        tl.setObjectName("panel")
        tl.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        tv = QVBoxLayout(tl)
        tv.setContentsMargins(1, 3, 1, 1)
        tv.setSpacing(2)
        self.reviews = ReviewBar(ctx, self.timeline)
        self.reviews.message.connect(self.toast)
        tv.addWidget(self.reviews)
        tv.addLayout(self._tlbar())
        tv.addWidget(self.timeline, 1)
        self.edit = QSplitter(Qt.Orientation.Vertical)
        self.edit.addWidget(self.top)
        self.edit.addWidget(tl)
        self.edit.setStretchFactor(0, 3)
        self.edit.setStretchFactor(1, 2)
        self.edit.setSizes([345, 330])
        ed = QWidget()
        ev = QVBoxLayout(ed)
        ev.setContentsMargins(7, 7, 7, 0)
        ev.addWidget(self.edit)
        self.pages.addWidget(ed)
        # o painel de atividades fica visível também na tela inicial
        self.vs = QSplitter(Qt.Orientation.Vertical)
        v.removeWidget(self.pages)
        self.vs.addWidget(self.pages)
        lw = QWidget()
        lv = QVBoxLayout(lw)
        lv.setContentsMargins(7, 3, 7, 6)
        lv.addWidget(self.logs)
        self.vs.addWidget(lw)
        self.vs.setStretchFactor(0, 1)
        self.vs.setCollapsible(0, False)
        self.vs.setCollapsible(1, False)
        self.vs.setSizes([680, 128])
        self._log_h = 150
        self.logs.toggled.connect(self._logs_toggled)
        v.addWidget(self.vs, 1)
        v.addWidget(self._statusbar())
        self._toast = QLabel(self)
        self._toast.setWordWrap(True)
        self._toast.hide()
        self._toast_t = QTimer(self)
        self._toast_t.setSingleShot(True)
        self._toast_t.timeout.connect(self._toast.hide)
        self._wire()
        self._shortcuts()
        g = ctx.settings.get("window") or {}
        if g.get("geometry"):
            self.restoreGeometry(QByteArray.fromBase64(g["geometry"].encode()))
        self.logs.set_open(g.get("logs", True))
        self._on_project(ctx.projects.folder)
        self.res_t = QTimer(self)
        self.res_t.setInterval(2000)
        self.res_t.timeout.connect(self._resources)
        self.res_t.start()

    # ------------------------------------------------------------ montagem
    def _topbar(self) -> QWidget:
        w = QWidget()
        w.setObjectName("bar")
        w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        h = QHBoxLayout(w)
        h.setContentsMargins(10, 6, 10, 6)
        h.setSpacing(5)
        self.b_file = QToolButton()
        self.b_file.setText(" Projeto")
        self.b_file.setIcon(theme.app_icon())
        self.b_file.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.b_file.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        m = QMenu(self)
        m.addAction("Novo ou recente…", self.go_home)
        self.a_save = m.addAction("Salvar\tCtrl+S", self.save)
        m.addAction("Abrir a pasta do projeto", lambda: self.open_path(self.ctx.projects.folder or self.ctx.settings.projects_dir))
        m.addSeparator()
        m.addAction("Configurações…", lambda: SettingsDialog(self.ctx, self).exec())
        m.addAction("Atalhos do teclado", self._help)
        m.addSeparator()
        m.addAction("Sair", self.close)
        self.b_file.setMenu(m)
        h.addWidget(self.b_file)
        self.b_undo = flat("undo", "Desfazer (Ctrl+Z)", lambda: self.ctx.editor.undo())
        self.b_redo = flat("redo", "Refazer (Ctrl+Y)", lambda: self.ctx.editor.redo())
        self.b_hist = flat("down", "Histórico de alterações", self._history, size=13)
        for b in (self.b_undo, self.b_redo, self.b_hist):
            h.addWidget(b)
        h.addStretch(1)
        self.name = label("", "h2")
        self.dirty = label("", "dim")
        h.addWidget(self.name)
        h.addSpacing(6)
        h.addWidget(self.dirty)
        h.addStretch(1)
        h.addWidget(button("Conectar IA", self.connect_ai, "link", tip="Ligar o Claude Desktop ou outro cliente MCP a este editor"))
        self.b_exp = button("Exportar", self.export, "export", True, "Gerar o arquivo de vídeo final (Ctrl+E)")
        h.addWidget(self.b_exp)
        return w

    def _tlbar(self) -> QHBoxLayout:
        h = QHBoxLayout()
        h.setContentsMargins(8, 0, 10, 0)
        h.setSpacing(3)
        t = self.timeline
        for ic, n, tip, fn in (("split", "Dividir", "Divide o elemento no cursor (S)", t.split), ("trash", "Remover", "Remove o selecionado (Del). Shift+Del também fecha o espaço.", t.delete),
                               ("copy", "Duplicar", "Duplica o selecionado (Ctrl+D)", t.duplicate)):
            b = QToolButton()
            b.setObjectName("flat")
            b.setText(n)
            b.setIcon(theme.icon(ic, size=16))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setToolTip(tip)
            b.clicked.connect(lambda _c, fn=fn: fn())
            h.addWidget(b)
        b = QToolButton()
        b.setObjectName("flat")
        b.setText("Faixa")
        b.setIcon(theme.icon("plus", size=16))
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        b.setToolTip("Adicionar uma faixa")
        b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        m = QMenu(b)
        m.addAction("Faixa de vídeo", lambda: self.ctx.editor.add_track("video"))
        m.addAction("Faixa de áudio", lambda: self.ctx.editor.add_track("audio"))
        b.setMenu(m)
        h.addWidget(b)
        b = QToolButton()
        b.setObjectName("flat")
        b.setText("Batidas")
        b.setIcon(theme.icon("beat", size=16))
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        b.setToolTip("Achar as batidas da música e conferir se os cortes caem nelas")
        b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        m = QMenu(b)
        m.addAction("Detectar batidas da música", self._find_beats)
        m.addAction("Encaixar os cortes nas batidas", self._snap_beats)
        fx = m.addMenu("Fazer a imagem reagir")
        fx.setToolTipsVisible(True)
        for k, e in BEAT_EFFECTS.items():
            fx.addAction(e["label"], lambda k=k: self._beat_effect(k))
        m.addAction("Tirar os efeitos de batida", self._no_beat_effects)
        m.addSeparator()
        show = m.addAction("Mostrar batidas na timeline")
        show.setCheckable(True)
        show.toggled.connect(lambda on: (setattr(t, "show_beats", on), t.viewport().update()))
        m.aboutToShow.connect(lambda: show.setChecked(t.show_beats))
        b.setMenu(m)
        h.addWidget(b)
        h.addStretch(1)
        sn = flat("magnet", "Encaixe automático nas bordas (segure Alt para ignorar)", lambda on: setattr(t, "snap", on), True, 16)
        sn.setChecked(True)
        h.addWidget(sn)
        h.addWidget(flat("fit", "Mostrar a timeline inteira (Shift+Z)", t.zoom_fit, size=16))
        h.addWidget(flat("minus", "Diminuir o zoom (Ctrl+roda do mouse)", lambda: t.set_zoom(t.pps / 1.4), size=16))
        self.zoom = Slider()
        self.zoom.setRange(0, 1000)
        self.zoom.setFixedWidth(120)
        self.zoom.setToolTip("Zoom da timeline")
        self.zoom.valueChanged.connect(lambda x: self.zoom.hasFocus() and t.set_zoom(0.5 * 1600 ** (x / 1000)))

        def sync(p: float) -> None:
            import math
            self.zoom.blockSignals(True)
            self.zoom.setValue(int(math.log(p / 0.5) / math.log(1600) * 1000))
            self.zoom.blockSignals(False)
        t.zoom_changed.connect(sync)
        sync(t.pps)
        h.addWidget(self.zoom)
        h.addWidget(flat("plus", "Aumentar o zoom (Ctrl+roda do mouse)", lambda: t.set_zoom(t.pps * 1.4), size=16))
        return h

    def _statusbar(self) -> QWidget:
        w = QWidget()
        w.setObjectName("status")
        w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        h = QHBoxLayout(w)
        h.setContentsMargins(12, 3, 12, 3)
        h.setSpacing(8)
        self.mcp = label("")
        self.mcp.setToolTip("Servidor que permite à IA controlar o editor")
        h.addWidget(self.mcp)
        cp = flat("copy", "Copiar o endereço MCP completo", self._copy_url, size=14)
        h.addWidget(cp)
        h.addStretch(1)
        self.job = label("", "dim")
        h.addWidget(self.job)
        self.b_stop = flat("close", "Cancelar a tarefa em andamento", self._cancel_job, size=13)
        self.b_stop.hide()
        h.addWidget(self.b_stop)
        h.addSpacing(10)
        self.resl = label("", "dim")
        h.addWidget(self.resl)
        return w

    def _wire(self) -> None:
        b = self.bus
        self._doc_later = Debounce(15, self._doc_changed, self)
        b.doc.connect(self._doc_later)
        b.selection.connect(lambda _s: (self.timeline.viewport().update(), self.props.refresh(), self.preview.canvas.update()))
        b.position.connect(self._position)
        b.playing.connect(self.preview.set_playing)
        b.rate.connect(self.preview.show_rate)
        b.frame.connect(lambda img, _t: self.preview.canvas.set_frame(img))
        b.media.connect(self._media)
        b.job.connect(self._job)
        b.activity.connect(self.logs.on_activity)
        b.server.connect(self._server)
        b.project.connect(self._on_project)
        b.saved.connect(self._title)
        b.toast.connect(self.toast)
        for w in (self.timeline, self.library, self.props, self.preview.canvas):
            w.message.connect(self.toast)
        self.preview.cam.clicked.connect(self._snapshot)
        for a in self.ctx.hub.snapshot():
            self.logs.on_activity(a, "add")
        self._reload_assets = Debounce(60, self.library.reload_assets, self)
        self._reload_caps = Debounce(120, self.library.reload_captions, self)
        self.library.group.idClicked.connect(lambda i: i == 4 and self.library.reload_captions())
        self._props_later = Debounce(80, self.props.update_values, self)

    def _find_beats(self) -> None:
        if not self.timeline.music():
            self.toast("Coloque uma música na timeline primeiro.", "warning")
            return
        self.timeline.find_beats()

    def _beat_effect(self, kind: str) -> None:
        """Vale para os elementos selecionados ou, sem seleção, para os vídeos e imagens da faixa principal."""
        doc = self.ctx.editor.doc
        ids = [c["id"] for tr in (doc or {}).get("tracks", []) for c in tr["clips"] if c["id"] in self.ctx.selection and c["kind"] != "audio"]
        try:
            r = self.ctx.editor.add_beat_effects([{"type": kind}], ids or None)
        except (ValueError, AttributeError) as e:
            self.toast(str(e) if isinstance(e, ValueError) else "Abra um projeto primeiro.", "warning")
            return
        self.toast(f"{BEAT_EFFECTS[kind]['label']} no ritmo em {len(r['applied'])} elemento(s). A força fica no painel à direita.", "info")

    def _no_beat_effects(self) -> None:
        doc = self.ctx.editor.doc
        ids = [c["id"] for tr in (doc or {}).get("tracks", []) for c in tr["clips"] if c["id"] in self.ctx.selection and c["kind"] != "audio"]
        try:
            self.toast(f"{self.ctx.editor.remove_beat_effects(ids or None)['removed']} efeito(s) de batida removido(s).", "info")
        except (ValueError, AttributeError) as e:
            self.toast(str(e) if isinstance(e, ValueError) else "Abra um projeto primeiro.", "warning")

    def _snap_beats(self) -> None:
        try:
            r = self.ctx.editor.snap_cuts()
        except (ValueError, AttributeError) as e:
            self.toast(str(e) if isinstance(e, ValueError) else "Abra um projeto primeiro.", "warning")
            return
        n, k = len(r["moved"]), len(r["skipped"])
        self.toast((f"{n} corte(s) encaixado(s) nas batidas." if n else "Nenhum corte precisou mudar.") +
                   (f" {k} ficaram como estavam, por estarem longe de uma batida." if k else ""), "info")

    def _shortcuts(self) -> None:
        t, p = self.timeline, self.ctx.player

        def typing() -> bool:
            f = QApplication.focusWidget()
            return isinstance(f, (QLineEdit, QPlainTextEdit, QAbstractSpinBox)) or (isinstance(f, QComboBox) and f.isEditable())

        def add(keys: str, fn: Any, always: bool = False) -> None:
            s = QShortcut(QKeySequence(keys), self)
            s.activated.connect(lambda: fn())
            if not always:
                self._sc.append(s)
        self._sc: list[QShortcut] = []
        add("Space", p.toggle)
        add("S", t.split)
        add("Del", t.delete)
        add("Backspace", t.delete)
        add("Shift+Del", lambda: t.delete(True))
        add("Left", lambda: self.preview.step(-1))
        add("Right", lambda: self.preview.step(1))
        add("Shift+Left", lambda: self.preview.step(-10))
        add("Shift+Right", lambda: self.preview.step(10))
        add("Home", lambda: p.seek(0))
        add("End", lambda: p.seek(1e9))
        add("M", lambda: self.ctx.editor.doc and self.ctx.editor.add_marker(p.pos))
        add("Shift+Z", t.zoom_fit)
        add("Ctrl+Z", lambda: self.ctx.editor.undo())
        add("Ctrl+Y", lambda: self.ctx.editor.redo())
        add("Ctrl+Shift+Z", lambda: self.ctx.editor.redo())
        add("Ctrl+C", t.copy)
        add("Ctrl+V", t.paste)
        add("Ctrl+D", t.duplicate)
        add("Ctrl+A", lambda: self.ctx.editor.doc and self.ctx.select([c["id"] for tr in self.ctx.editor.doc["tracks"] for c in tr["clips"]]))
        add("Ctrl++", lambda: t.set_zoom(t.pps * 1.4))
        add("Ctrl+=", lambda: t.set_zoom(t.pps * 1.4))
        add("Ctrl+-", lambda: t.set_zoom(t.pps / 1.4))
        add("Ctrl+S", self.save, True)
        add("Ctrl+E", self.export, True)
        add("Ctrl+I", self.library.pick, True)
        # enquanto o usuário digita em um campo, as teclas vão para o campo
        QApplication.instance().focusChanged.connect(lambda _a, _b: [s.setEnabled(not typing()) for s in self._sc])

    # ------------------------------------------------------------ eventos
    def _doc_changed(self) -> None:
        ed = self.ctx.editor
        self.timeline.reload()
        self.timeline._beats_for_effects()
        self.reviews.refresh()
        self.props.refresh()
        self.preview.canvas.update()
        self.preview.show_time(self.ctx.player.clock())
        self._reload_assets()
        if self.library.stack.currentIndex() == 4:
            self._reload_caps()
        self.b_undo.setEnabled(bool(ed.undo_stack))
        self.b_redo.setEnabled(bool(ed.redo_stack))
        self.b_undo.setToolTip(f"Desfazer: {ed.undo_stack[-1].label} (Ctrl+Z)" if ed.undo_stack else "Desfazer (Ctrl+Z)")
        self.b_exp.setEnabled(bool(ed.doc and doc_duration(ed.doc) > 0))
        self._title()

    def _title(self) -> None:
        d = self.ctx.editor.doc
        self.name.setText(d["name"] if d else "")
        self.dirty.setText(("alterações não salvas" if self.ctx.editor.dirty else "salvo") if d else "")
        self.a_save.setEnabled(bool(d))
        self.setWindowTitle(f"{d['name']} — {APP_NAME}" if d else APP_NAME)

    def _on_project(self, folder: Any) -> None:
        self.timeline.pix.clear()
        self.timeline.sel_transition = ""
        self.ctx.select([])
        self.pages.setCurrentIndex(1 if folder else 0)
        if folder:
            self._doc_changed()
            self.library.reload_assets()
            self.library.reload_captions()
            QTimer.singleShot(50, self.timeline.zoom_fit)
        else:
            self.home.reload()
            self.home.name.setFocus()
            self._doc_changed()

    def _position(self, t: float) -> None:
        self.timeline.set_playhead(t, self.ctx.player.playing)
        self.preview.show_time(t)
        self._props_later()
        if not self.ctx.player.playing:
            self.preview.canvas.update()

    def _media(self, aid: str, kind: str) -> None:
        self.timeline.pix.pop(aid, None)
        self.timeline.viewport().update()
        self._reload_assets()
        if kind != "thumbs":
            self.ctx.player.refresh()

    def _job(self, j: Any) -> None:
        self.library.on_job(j)
        act = self.ctx.jobs.active()
        cur = next((x for x in act if x.status == "running" and x.kind != "analisar_midia"), act[0] if act else None)
        self._cur = cur
        self.b_stop.setVisible(bool(cur and cur.kind in ("export_video", "start_transcription", "estimate_export")))
        if cur:
            eta = f", faltam {int(cur.eta // 60)}:{int(cur.eta % 60):02d}" if cur.eta and cur.eta > 1 else ""
            self.job.setText(f"{cur.title}: {cur.progress * 100:.0f}%{eta}")
            self.job.setStyleSheet(f"color: {theme.ACCENT_HI};")
        else:
            self.job.setText("")
        if j.kind == "export_video" and j.ended and not (getattr(self, "_exp", None) and self._exp.isVisible()):
            if j.status == "done":
                self.toast(f"Vídeo exportado: {j.result['output']}", "ok")
            elif j.status == "error":
                self.toast(f"A exportação falhou: {j.error}", "error")

    def _server(self) -> None:
        s = self.ctx.server
        cs = s.active_clients() if s else []
        if s and s.running:
            who = ", ".join(sorted({c.name for c in cs}))
            self.mcp.setText(f"<span style='color:{theme.OK if cs else theme.DIM}'>●</span> MCP {s.url} &nbsp;"
                             + (f"<b>{who}</b> conectado" if cs else f"<span style='color:{theme.DIM}'>nenhuma IA conectada</span>"))
        else:
            self.mcp.setText(f"<span style='color:{theme.ERR}'>●</span> Servidor MCP parado")

    def _resources(self) -> None:
        def run() -> None:
            q = self.ctx.resources.quick()
            t = f"CPU {q['cpu']:.0f}%   RAM {q['ram']:.0f}%" + (f"   GPU {q['gpu']:.0f}%" if "gpu" in q else "")
            tip = f"{q['ram_free_gb']:.1f} GB de RAM livres"
            self.bus.call.emit(lambda: (self.resl.setText(t), self.resl.setToolTip(tip),
                                        self.resl.setStyleSheet(f"color: {theme.WARN if q['ram'] > 92 else theme.DIM};"), self._server()))
        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------ ações
    def _create(self, name: str, w: int, h: int, fps: float) -> None:
        self._try(lambda: self.ctx.projects.create(name, w, h, fps))

    def _try(self, fn: Any) -> Any:
        try:
            return fn()
        except (ValueError, OSError) as e:
            self.toast(str(e), "error")
            return None

    def open_project(self, ref: str) -> None:
        r = self._try(lambda: self.ctx.projects.open(ref))
        if r and r.get("recovered"):
            self.toast("Recuperei alterações que não tinham sido salvas.", "ok")

    def go_home(self) -> None:
        if self._close_project():
            self.home.reload()

    def _close_project(self) -> bool:
        if not self.ctx.editor.doc:
            return True
        save = True
        if self.ctx.editor.dirty:
            m = QMessageBox(self)
            m.setWindowTitle("Salvar projeto")
            m.setText(f"Salvar as alterações de \"{self.ctx.editor.doc['name']}\"?")
            y = m.addButton("Salvar", QMessageBox.ButtonRole.AcceptRole)
            n = m.addButton("Não salvar", QMessageBox.ButtonRole.DestructiveRole)
            m.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
            m.exec()
            if m.clickedButton() not in (y, n):
                return False
            save = m.clickedButton() is y
        self.ctx.projects.close(save)
        return True

    def save(self) -> None:
        if self.ctx.editor.doc and self._try(self.ctx.projects.save):
            self.toast("Projeto salvo.", "ok")

    def export(self) -> None:
        d = self.ctx.editor.doc
        if d and doc_duration(d) > 0:
            self.ctx.player.pause()
            self._exp = ExportDialog(self.ctx, self)
            self._exp.show()

    def connect_ai(self) -> None:
        ConnectDialog(self.ctx, self).exec()

    def import_files(self, files: list[str], place_at: float | None = None) -> None:
        """Importa em segundo plano; com place_at, coloca na timeline em sequência."""
        if not self.ctx.editor.doc:
            return

        def run() -> None:
            t = place_at
            for f in files:
                try:
                    a = self.ctx.media.import_file(f)
                    if t is not None:
                        tr = "audio" if a["kind"] == "audio" else "video"
                        base = [x["id"] for x in self.ctx.editor.doc["tracks"] if x["type"] == tr]
                        r = self.ctx.editor.add_media_clip(a["id"], t, None if a["kind"] == "image" else (base[-1] if tr == "video" else base[0]),
                                                           on_overlap=None if a["kind"] == "image" else "new_track")
                        t = r["end"]
                except (ValueError, OSError) as e:
                    self.bus.toast.emit(str(e), "error")
        threading.Thread(target=run, daemon=True).start()

    def _snapshot(self) -> None:
        from ..mcpserver.tools import capture_frame
        if not self.ctx.editor.doc or doc_duration(self.ctx.editor.doc) <= 0:
            return

        def run() -> None:
            try:
                r = capture_frame(None, None, 320, True, True)
                self.bus.toast.emit(f"Quadro salvo em {r[0]['file']}", "ok")
            except (ValueError, OSError, RuntimeError) as e:
                self.bus.toast.emit(str(e), "error")
        threading.Thread(target=run, daemon=True).start()

    def _cancel_job(self) -> None:
        if getattr(self, "_cur", None):
            self.ctx.jobs.cancel(self._cur.id)

    def _copy_url(self) -> None:
        QGuiApplication.clipboard().setText(self.ctx.server.full_url)
        self.toast("Endereço MCP copiado, com a chave de autorização.", "ok")

    def _history(self) -> None:
        m = QMenu(self)
        ed = self.ctx.editor
        for i, h in enumerate(ed.undo_stack[::-1][:20]):
            m.addAction(("IA: " if h.source == "ia" else "") + h.label, lambda i=i: ed.undo(i + 1))
        if not ed.undo_stack:
            m.addAction("Nenhuma alteração ainda").setEnabled(False)
        else:
            m.setToolTip("Clique para voltar a antes dessa alteração")
        m.exec(self.b_hist.mapToGlobal(self.b_hist.rect().bottomLeft()))

    def _help(self) -> None:
        rows = [("Espaço", "Reproduzir / pausar"), ("S", "Dividir no cursor"), ("Del", "Remover"), ("Shift+Del", "Remover e fechar o espaço"), ("← →", "Quadro anterior / próximo"),
                ("Home / End", "Início / fim"), ("Ctrl+Z / Ctrl+Y", "Desfazer / refazer"), ("Ctrl+C / Ctrl+V", "Copiar / colar no cursor"), ("Ctrl+D", "Duplicar"), ("M", "Marcador no cursor"),
                ("Ctrl+roda", "Zoom da timeline"), ("Shift+Z", "Ver a timeline inteira"), ("Alt ao arrastar", "Ignorar o encaixe"), ("Ctrl+I / Ctrl+S / Ctrl+E", "Importar / salvar / exportar")]
        QMessageBox.information(self, "Atalhos do teclado", "<table cellpadding=4>" + "".join(f"<tr><td><b>{a}</b></td><td>{b}</td></tr>" for a, b in rows) + "</table>")

    def _logs_toggled(self, on: bool) -> None:
        s = self.vs.sizes()
        if not on and s[1] > 60:
            self._log_h = s[1]
        h = self._log_h if on else 50
        self.vs.widget(1).setMaximumHeight(16777215 if on else 50)
        self.vs.setSizes([max(200, sum(s) - h), h])

    def toast(self, text: str, kind: str = "info") -> None:
        c = {"ok": theme.OK, "error": theme.ERR, "warning": theme.WARN}.get(kind, theme.INFO)
        self._toast.setStyleSheet(f"background: {theme.BG3}; border: 1px solid {c}; border-radius: 8px; padding: 9px 14px;")
        self._toast.setText(text)
        self._toast.setFixedWidth(min(560, self._toast.fontMetrics().horizontalAdvance(text) + 44))
        self._toast.adjustSize()
        self._toast.move((self.width() - self._toast.width()) // 2, 58)
        self._toast.show()
        self._toast.raise_()
        self._toast_t.start(9000 if kind == "error" else 4500)

    def open_path(self, p: Any) -> None:
        if sys.platform == "win32":
            os.startfile(str(p))
        else:
            subprocess.Popen(["xdg-open", str(p)])

    def reveal(self, p: str) -> None:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", str(Path(p))])
        else:
            self.open_path(Path(p).parent)

    def closeEvent(self, e: Any) -> None:
        run = [j for j in self.ctx.jobs.active() if j.kind in ("export_video", "start_transcription")]
        if run:
            from .common import confirm
            if not confirm(self, "Tarefa em andamento", f"\"{run[0].title}\" ainda não terminou. Se sair agora, ela será cancelada.", "Sair mesmo assim", "Continuar"):
                e.ignore()
                return
        g = bytes(self.saveGeometry().toBase64()).decode()
        if not self._close_project():
            e.ignore()
            return
        self.ctx.settings.set("window", {"geometry": g, "logs": self.logs.open})
        self.hide()
        self.res_t.stop()
        self.ctx.shutdown()
        e.accept()
