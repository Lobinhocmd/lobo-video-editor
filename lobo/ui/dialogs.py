"""Tela inicial, exportação e conexão com IA."""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout,
                               QLineEdit, QListWidget, QListWidgetItem, QMenu, QProgressBar, QPushButton, QToolButton, QVBoxLayout,
                               QWidget)

from ..core.model import doc_duration, fmt_time
from ..mcpserver import claude_config
from ..youtube_rules import POLICIES
from . import theme
from .common import Spin, button, confirm, label


class Home(QWidget):
    """O que aparece quando nenhum projeto está aberto."""
    open_project = Signal(str)
    create = Signal(str, int, int, float)

    def __init__(self, ctx: Any) -> None:
        super().__init__()
        self.ctx = ctx
        out = QHBoxLayout(self)
        out.addStretch(1)
        box = QWidget()
        box.setMaximumWidth(860)
        box.setMinimumWidth(640)
        v = QVBoxLayout(box)
        v.setSpacing(12)
        v.addStretch(1)
        h = QHBoxLayout()
        ic = label("")
        ic.setPixmap(theme.app_icon().pixmap(QSize(56, 56)))
        h.addWidget(ic)
        t = QVBoxLayout()
        t.setSpacing(0)
        t.addWidget(label("Lobo Video Editor", "h1"))
        t.addWidget(label("Crie um projeto para começar, ou peça para a IA conectada criar um para você.", "dim"))
        h.addLayout(t, 1)
        v.addLayout(h)
        v.addSpacing(8)
        f = QHBoxLayout()
        self.name = QLineEdit("Meu vídeo")
        self.name.setMinimumHeight(34)
        self.name.setAccessibleName("Nome do projeto")
        self.name.selectAll()
        self.fps = QComboBox()
        for x in ("30", "60", "24", "25", "29.97"):
            self.fps.addItem(f"{x} quadros/s", float(x))
        self.fps.setMinimumHeight(34)
        f.addWidget(label("Nome"))
        f.addWidget(self.name, 1)
        f.addWidget(self.fps)
        v.addLayout(f)
        g = QGridLayout()
        g.setSpacing(10)
        for i, (n, d, w, hh) in enumerate((("Paisagem", "YouTube, TV, aulas\n1920 × 1080", 1920, 1080), ("Vertical", "Shorts, Reels, TikTok\n1080 × 1920", 1080, 1920),
                                           ("Quadrado", "Feed de redes sociais\n1080 × 1080", 1080, 1080))):
            b = QToolButton()
            b.setText(f"{n}\n{d}")
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setIcon(self._ratio(w, hh))
            b.setIconSize(QSize(72, 72))
            b.setMinimumHeight(158)
            b.setSizePolicy(b.sizePolicy().Policy.Expanding, b.sizePolicy().Policy.Fixed)
            b.clicked.connect(lambda _c, w=w, hh=hh: self.create.emit(self.name.text().strip() or "Meu vídeo", w, hh, self.fps.currentData()))
            g.addWidget(b, 0, i)
        v.addLayout(g)
        r = QHBoxLayout()
        self.rl = label("Projetos recentes", "section")
        r.addWidget(self.rl, 1)
        r.addWidget(button("Abrir outro projeto", self._browse, "folder"))
        v.addLayout(r)
        self.list = QListWidget()
        self.list.setMinimumHeight(170)
        self.list.itemActivated.connect(lambda i: self.open_project.emit(i.data(Qt.ItemDataRole.UserRole)))
        self.list.itemClicked.connect(lambda i: self.open_project.emit(i.data(Qt.ItemDataRole.UserRole)))
        v.addWidget(self.list, 2)
        v.addStretch(1)
        out.addWidget(box, 6)
        out.addStretch(1)

    @staticmethod
    def _ratio(w: int, h: int) -> Any:
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
        pm = QPixmap(144, 144)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        k = 120 / max(w, h)
        p.setPen(QPen(QColor(theme.ACCENT), 5))
        p.setBrush(QColor(theme.ACCENT_LO))
        p.drawRoundedRect(QRectF(72 - w * k / 2, 72 - h * k / 2, w * k, h * k), 8, 8)
        p.end()
        return QIcon(pm)

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Escolha a pasta do projeto", str(self.ctx.settings.projects_dir))
        if d:
            self.open_project.emit(d)

    def reload(self) -> None:
        self.list.clear()
        ps = [p for p in self.ctx.projects.list_projects() if not p.get("error")]
        for p in ps[:30]:
            when = p["modified"].replace("T", " às ")[:-3]
            i = QListWidgetItem(theme.icon("media", theme.DIM), f"{p['name']}     {p['resolution'].replace('x', '×')} · {fmt_time(p['duration'])[:8]} · {when}"
                                + ("     (tem alterações para recuperar)" if p["has_recovery"] else ""))
            i.setData(Qt.ItemDataRole.UserRole, p["folder"])
            i.setToolTip(p["folder"])
            self.list.addItem(i)
        self.rl.setVisible(bool(ps))
        self.list.setVisible(bool(ps))


class ExportDialog(QDialog):
    def __init__(self, ctx: Any, parent: QWidget) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.job: Any = None
        self.setWindowTitle("Exportar vídeo")
        self.setMinimumWidth(520)
        d = ctx.editor.require()
        s, last = d["settings"], d.get("export") or {}
        v = QVBoxLayout(self)
        v.setSpacing(10)
        v.addWidget(label(f"Duração: {fmt_time(doc_duration(d))}", "dim"))
        f = QFormLayout()
        f.setSpacing(9)
        v.addLayout(f)
        self.path = QLineEdit(str(ctx.exports.output_path(None, "mp4", False)))
        h = QHBoxLayout()
        h.addWidget(self.path, 1)
        h.addWidget(button("Escolher", self._browse))
        f.addRow("Salvar em", h)
        self.fmt = QComboBox()
        for n, x, c in (("MP4 (H.264) — abre em qualquer lugar", "mp4", "h264"), ("MP4 (H.265) — arquivo menor", "mp4", "h265"), ("MOV (H.264)", "mov", "h264"),
                        ("MKV (H.264)", "mkv", "h264"), ("WebM (VP9) — lento", "webm", "h264"), ("Só o som: MP3", "mp3", ""), ("Só o som: WAV", "wav", "")):
            self.fmt.addItem(n, (x, c))
        self.fmt.currentIndexChanged.connect(self._fmt)
        f.addRow("Formato", self.fmt)
        self.res = QComboBox()
        w, hh = s["width"], s["height"]
        for n, k in ((f"Do projeto ({w}×{hh})", 1.0), ("4K", 2160 / min(w, hh)), ("1080p", 1080 / min(w, hh)), ("720p", 720 / min(w, hh)), ("480p", 480 / min(w, hh))):
            if k == 1.0 and self.res.count():
                continue
            a, b = round(w * k / 2) * 2, round(hh * k / 2) * 2
            self.res.addItem(n if not self.res.count() else f"{n} ({a}×{b})", (a, b))
        self.res.addItem("Personalizada", None)
        self.res.currentIndexChanged.connect(self._res)
        f.addRow("Resolução", self.res)
        self.cw, self.ch = Spin(64, 7680, 2, 0, " px"), Spin(64, 7680, 2, 0, " px")
        self.cw.setValue(w)
        self.ch.setValue(hh)
        self.custom = QWidget()
        ch = QHBoxLayout(self.custom)
        ch.setContentsMargins(0, 0, 0, 0)
        for x in (self.cw, label("×"), self.ch):
            ch.addWidget(x)
        f.addRow("", self.custom)
        self.custom.hide()
        self.fps = QComboBox()
        for x in dict.fromkeys([s["fps"], 24.0, 30.0, 60.0]):
            self.fps.addItem(f"{x:g} quadros/s" + (" (do projeto)" if x == s["fps"] else ""), x)
        f.addRow("Quadros", self.fps)
        self.q = QComboBox()
        for n, k in (("Alta (recomendada)", "alta"), ("Máxima (arquivo grande)", "maxima"), ("Média", "media"), ("Baixa (arquivo pequeno)", "baixa")):
            self.q.addItem(n, k)
        self.q.setCurrentIndex(max(0, self.q.findData(last.get("quality", "alta"))))
        f.addRow("Qualidade", self.q)
        self.sp = QComboBox()
        for n, k in (("Equilibrada", "equilibrado"), ("Mais rápida", "rapido"), ("Mais lenta, arquivo melhor", "melhor")):
            self.sp.addItem(n, k)
        f.addRow("Velocidade", self.sp)
        self.hw = QCheckBox("Usar a placa de vídeo quando possível (mais rápido)")
        self.hw.setChecked(last.get("hardware", "auto") != "off")
        f.addRow("", self.hw)
        self.snd = QComboBox()
        for n, k in (("Com som, 192 kbps", 192), ("Com som, 320 kbps", 320), ("Com som, 128 kbps", 128), ("Sem som", 0)):
            self.snd.addItem(n, k)
        f.addRow("Som", self.snd)
        self.info = label("", "dim", True)
        v.addWidget(self.info)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        v.addWidget(self.bar)
        h = QHBoxLayout()
        self.est = button("Estimar tempo", self._estimate, tip="Renderiza alguns trechos e calcula quanto vai demorar")
        h.addWidget(self.est)
        h.addStretch(1)
        self.no = button("Cancelar", self._cancel)
        self.go = button("Exportar", self._go, "export", True)
        self.go.setDefault(True)
        h.addWidget(self.no)
        h.addWidget(self.go)
        v.addLayout(h)
        self.t = QTimer(self)
        self.t.setInterval(250)
        self.t.timeout.connect(self._tick)
        self.done_path = ""

    def _browse(self) -> None:
        x = self.fmt.currentData()[0]
        p, _ = QFileDialog.getSaveFileName(self, "Salvar vídeo como", self.path.text(), f"Vídeo (*.{x})")
        if p:
            self.path.setText(p)

    def _fmt(self) -> None:
        x, c = self.fmt.currentData()
        self.path.setText(str(Path(self.path.text()).with_suffix("." + x)))
        for w in (self.res, self.fps, self.q, self.sp, self.hw, self.est):
            w.setEnabled(bool(c))

    def _res(self) -> None:
        self.custom.setVisible(self.res.currentData() is None)

    def _kw(self) -> dict[str, Any]:
        x, c = self.fmt.currentData()
        wh = self.res.currentData() or (int(self.cw.value()), int(self.ch.value()))
        kw: dict[str, Any] = {"format": x, "audio": bool(self.snd.currentData()), "audio_bitrate_kbps": self.snd.currentData() or None}
        if c:
            kw.update(codec=c, width=wh[0], height=wh[1], fps=self.fps.currentData(), quality=self.q.currentData(), preset=self.sp.currentData(),
                      hardware="auto" if self.hw.isChecked() else "off")
        return kw

    def _start(self, fn: Any) -> None:
        try:
            self.job = fn()
        except (ValueError, OSError) as e:
            self.info.setText(str(e))
            self.info.setStyleSheet(f"color: {theme.ERR};")
            return
        self.info.setStyleSheet("")
        self.bar.show()
        self.go.setEnabled(False)
        self.est.setEnabled(False)
        self.t.start()

    def _estimate(self) -> None:
        self._start(lambda: self.ctx.exports.estimate(client="Você", source="usuario", **self._kw()))

    def _go(self) -> None:
        if self.done_path:
            self.window().parent().reveal(self.done_path)
            self.accept()
            return
        p = Path(self.path.text())
        ow = p.exists() and confirm(self, "Substituir arquivo", f"\"{p.name}\" já existe nessa pasta.", "Substituir", "Salvar com outro nome")

        def run() -> Any:
            j, out = self.ctx.exports.start(self.path.text(), ow, client="Você", source="usuario", **self._kw())
            self.path.setText(str(out))
            self.no.setText("Continuar editando")
            return j
        self._start(run)

    def _cancel(self) -> None:
        if self.job and not self.job.ended and self.job.kind == "estimate_export":
            self.ctx.jobs.cancel(self.job.id)
        self.reject()

    def _tick(self) -> None:
        j = self.job
        self.bar.setValue(int(j.progress * 1000))
        eta = f" — faltam cerca de {_dur(j.eta)}" if j.eta and j.eta > 1 and not j.ended else ""
        self.info.setText(j.message + eta)
        if not j.ended:
            return
        self.t.stop()
        self.bar.hide()
        self.go.setEnabled(True)
        self.est.setEnabled(True)
        if j.status == "error":
            self.info.setText(j.error)
            self.info.setStyleSheet(f"color: {theme.ERR};")
        elif j.status == "cancelled":
            self.info.setText("Cancelada.")
        elif j.kind == "estimate_export":
            r = j.result
            self.info.setText(f"Deve levar cerca de {_dur(r['estimated_seconds'])} e gerar um arquivo de uns {r['estimated_size_mb']:g} MB "
                              f"({r['render_fps']:g} quadros por segundo, usando {'a placa de vídeo' if r['encoder'].split('_')[-1] in ('amf', 'nvenc', 'qsv') else 'o processador'}).")
        else:
            r = j.result
            self.info.setText(f"Pronto em {_dur(r['elapsed_s'])}: {r['output']} ({r['size_mb']:g} MB)")
            self.info.setStyleSheet(f"color: {theme.OK};")
            self.done_path = r["output"]
            self.go.setText("Mostrar na pasta")
            self.no.setText("Fechar")


def _dur(s: float) -> str:
    s = int(round(s))
    return f"{s} s" if s < 60 else f"{s // 60} min {s % 60:02d} s" if s < 3600 else f"{s // 3600} h {s // 60 % 60:02d} min"


class ConnectDialog(QDialog):
    """Opção A: Claude Desktop automático. Opção B: endereço para colar em outro cliente."""

    def __init__(self, ctx: Any, parent: QWidget) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle("Conectar IA")
        self.setMinimumWidth(610)
        self.cfg = Path(ctx.settings.get("claude_config") or "") if ctx.settings.get("claude_config") else claude_config.find()
        v = QVBoxLayout(self)
        v.setSpacing(12)
        self.state = label("", "", True)
        v.addWidget(self.state)

        def card(title: str, text: str) -> QVBoxLayout:
            f = QFrame()
            f.setObjectName("panel")
            f.setStyleSheet(f"QFrame#panel {{ background: {theme.BG1}; border: 1px solid {theme.LINE}; border-radius: 8px; }}")
            c = QVBoxLayout(f)
            c.setContentsMargins(16, 13, 16, 14)
            c.setSpacing(8)
            c.addWidget(label(title, "h2"))
            c.addWidget(label(text, "dim", True))
            v.addWidget(f)
            return c
        a = card("Claude Desktop", "Configura tudo sozinho. O resto da sua configuração é preservado e uma cópia de segurança é criada antes. "
                                   "Funciona mesmo que a porta mude, e o Claude abre o editor quando precisar dele.")
        self.cl = label("", "", True)
        a.addWidget(self.cl)
        h = QHBoxLayout()
        self.btn = button("Conectar ao Claude Desktop", self._install, "link", True)
        h.addWidget(self.btn)
        h.addWidget(button("Escolher o arquivo", self._choose, tip="Selecione o claude_desktop_config.json manualmente"))
        self.rm = button("Desconectar", self._remove)
        h.addWidget(self.rm)
        h.addStretch(1)
        a.addLayout(h)
        b = card("Outro programa (conexão manual)", "Cole este endereço no cliente MCP deste computador. O transporte é Streamable HTTP. "
                                                    "O endereço contém uma chave: quem a tiver neste PC pode controlar o editor.")
        h = QHBoxLayout()
        self.url = QLineEdit()
        self.url.setReadOnly(True)
        h.addWidget(self.url, 1)
        h.addWidget(button("Copiar", self._copy, "copy"))
        b.addLayout(h)
        h = QHBoxLayout()
        self.tok = QCheckBox("Exigir a chave de autorização")
        self.tok.setChecked(bool(ctx.settings.get("mcp_require_token", True)))
        self.tok.setToolTip("Sem a chave, qualquer programa deste computador consegue controlar o editor")
        self.tok.clicked.connect(self._token)
        h.addWidget(self.tok)
        h.addStretch(1)
        m = QPushButton("Mais opções")
        mm = QMenu(m)
        mm.addAction("Reiniciar o servidor MCP", self._restart)
        mm.addAction("Gerar uma chave nova", self._newkey)
        mm.addAction("Usar uma porta livre diferente", self._newport)
        m.setMenu(mm)
        h.addWidget(m)
        b.addLayout(h)
        b.addWidget(label("O ChatGPT só aceita servidores MCP publicados na internet, então não alcança este endereço local diretamente.", "dim", True))
        h = QHBoxLayout()
        h.addStretch(1)
        h.addWidget(button("Fechar", self.accept))
        v.addLayout(h)
        self.t = QTimer(self)
        self.t.setInterval(1000)
        self.t.timeout.connect(self.refresh)
        self.t.start()
        self.refresh()

    def refresh(self) -> None:
        s = self.ctx.server
        cs = s.active_clients()
        if s.running:
            who = ", ".join(sorted({c.name for c in cs}))
            self.state.setText(f"<span style='color:{theme.OK}'>●</span> Servidor MCP ativo na porta {s.port}. " + (f"Conectado agora: <b>{who}</b>." if cs else "Nenhuma IA conectada no momento."))
        else:
            self.state.setText(f"<span style='color:{theme.ERR}'>●</span> Servidor MCP parado. {s.error}")
        self.url.setText(s.full_url)
        st = claude_config.status(self.cfg)
        self.rm.setVisible(st["configured"])
        self.btn.setEnabled(st["found"] and not st["current"])
        if not st["found"]:
            self.cl.setText("Não encontrei o Claude Desktop neste computador. Se ele estiver instalado, use Escolher o arquivo.")
        elif st.get("error"):
            self.cl.setText(f"<span style='color:{theme.ERR}'>Não consegui ler a configuração: {st['error']}</span>")
        elif st["current"]:
            on = any(c.name == "Claude Desktop" for c in cs)
            self.cl.setText(f"<span style='color:{theme.OK}'>✓ Configurado.</span> " + ("O Claude Desktop está conectado." if on else
                            "Se as ferramentas ainda não aparecem no Claude, feche-o por completo (ícone perto do relógio → Sair) e abra de novo."))
        elif st["configured"]:
            self.cl.setText("A configuração aponta para outra cópia do editor. Clique em Conectar para atualizar.")
        else:
            self.cl.setText(f"Arquivo encontrado: {st['path']}")

    def _choose(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Escolha o claude_desktop_config.json", str(self.cfg.parent) if self.cfg else str(Path.home()), "Configuração (*.json)")
        if p:
            self.cfg = Path(p)
            self.ctx.settings.set("claude_config", p)
            self.refresh()

    def _install(self) -> None:
        try:
            r = claude_config.install(self.cfg)
            self.ctx.hub.log("mcp", "conectar_claude", f"Claude Desktop configurado em {r['path']}", status="done", source="usuario", client="Você", result=r)
            self.parent().toast("Pronto. Agora feche o Claude Desktop por completo e abra de novo.", "ok")
        except (ValueError, OSError) as e:
            self.parent().toast(str(e), "error")
        self.refresh()

    def _remove(self) -> None:
        try:
            claude_config.uninstall(self.cfg)
        except (ValueError, OSError) as e:
            self.parent().toast(str(e), "error")
        self.refresh()

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.url.text())
        self.parent().toast("Endereço copiado.", "ok")

    def _token(self, on: bool) -> None:
        self.ctx.settings.set("mcp_require_token", on)
        self.refresh()

    def _restart(self) -> None:
        threading.Thread(target=self.ctx.server.restart, daemon=True).start()

    def _newkey(self) -> None:
        self.ctx.server.new_token()
        self.refresh()

    def _newport(self) -> None:
        self.ctx.settings.set("mcp_last_port", 0)
        self._restart()


class SettingsDialog(QDialog):
    def __init__(self, ctx: Any, parent: QWidget) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle("Configurações")
        self.setMinimumWidth(560)
        v = QVBoxLayout(self)
        f = QFormLayout()
        f.setSpacing(10)
        v.addLayout(f)

        def folder(key: str, cur: Path) -> QHBoxLayout:
            e = QLineEdit(str(cur))
            e.setReadOnly(True)

            def pick() -> None:
                d = QFileDialog.getExistingDirectory(self, "Escolha a pasta", e.text())
                if d:
                    e.setText(d)
                    ctx.settings.set(key, d)
            h = QHBoxLayout()
            h.addWidget(e, 1)
            h.addWidget(button("Mudar", pick))
            return h
        f.addRow("Novos projetos em", folder("projects_dir", ctx.settings.projects_dir))
        f.addRow("Vídeos exportados em", folder("export_dir", ctx.settings.export_dir))
        a = Spin(5, 600, 5, 0, " s")
        a.setValue(ctx.settings.get("autosave_seconds"))
        a.valueChanged.connect(lambda x: ctx.settings.set("autosave_seconds", int(x)))
        f.addRow("Salvamento automático a cada", a)
        c = Spin(0, 100000, 50, 0, " MB")
        c.setValue(ctx.settings.get("copy_media_up_to_mb"))
        c.setToolTip("Só vale para mídias em outro disco. No mesmo disco, o projeto usa um atalho que não ocupa espaço.")
        c.valueChanged.connect(lambda x: ctx.settings.set("copy_media_up_to_mb", int(x)))
        f.addRow("Copiar mídias de outro disco até", c)
        yt = QComboBox()
        for k, n in POLICIES.items():
            yt.addItem(n, k)
        yt.setCurrentIndex(max(0, yt.findData(ctx.youtube.policy)))
        yt.setToolTip("Vale para você e para a IA. A IA não consegue mudar esta opção.")
        yt.activated.connect(lambda _i: ctx.settings.set("youtube_policy", yt.currentData()))
        f.addRow("Downloads do YouTube", yt)
        ff = QVBoxLayout()
        ff.setSpacing(4)
        self.ff = QCheckBox("Deixar a IA usar comandos do FFmpeg")
        self.ff.setChecked(bool(ctx.settings.get("ai_ffmpeg")))
        self.ff.setToolTip("Para o que o editor não faz sozinho. A IA não consegue ligar esta opção.\nOs comandos aparecem no painel de Atividades; "
                           "não usam internet, tela, câmera nem microfone, e nunca substituem arquivos.")
        self.ff.toggled.connect(lambda on: ctx.settings.set("ai_ffmpeg", on))
        ff.addWidget(self.ff)
        r = QHBoxLayout()
        self.ff_st = label("", "dim", True)
        self.ff_get = button("Baixar (cerca de 90 MB)", self._get_ffmpeg)
        r.addWidget(self.ff_st, 1)
        r.addWidget(self.ff_get)
        ff.addLayout(r)
        f.addRow("FFmpeg", ff)
        self._ff_status()
        self.enc = label("", "dim", True)
        f.addRow("Codificadores de vídeo", self.enc)
        self._enc()
        h = QHBoxLayout()
        h.addWidget(button("Testar placa de vídeo de novo", self._detect))
        h.addWidget(button("Limpar cache deste projeto", self._clean, tip="Apaga sons decodificados. Eles são refeitos quando necessário."))
        h.addWidget(button("Pasta de logs", lambda: parent.open_path(__import__("lobo.paths", fromlist=["x"]).logs_dir())))
        h.addStretch(1)
        v.addLayout(h)
        h = QHBoxLayout()
        h.addStretch(1)
        h.addWidget(button("Fechar", self.accept, primary=True))
        v.addLayout(h)

    def _ff_status(self) -> None:
        from ..ffmpeg_cli import find, version
        ok = bool(find() and find("ffprobe"))
        self.ff_st.setText(f"Encontrado neste PC (versão {version()})" if ok else "Não encontrado neste PC. Baixe para a IA poder usar.")
        self.ff_get.setVisible(not ok and sys.platform == "win32")

    def _get_ffmpeg(self) -> None:
        j = self.ctx.ffmpeg.download()
        self.ff_get.setEnabled(False)
        t = QTimer(self)

        def tick() -> None:
            self.ff_st.setText(j.message if not j.ended else j.error)
            if j.ended:
                t.stop()
                self.ff_get.setEnabled(True)
                if j.status == "done":
                    self._ff_status()
        t.timeout.connect(tick)
        t.start(300)

    def _enc(self) -> None:
        e = self.ctx.exports.encoders
        self.enc.setText(", ".join(x for l in e.values() for x in l) if e else "Ainda não testados")

    def _detect(self) -> None:
        self.enc.setText("Testando…")

        def run() -> None:
            self.ctx.exports.detect(True)
            self.parent().bus.call.emit(self._enc)
        threading.Thread(target=run, daemon=True).start()

    def _clean(self) -> None:
        p = self.ctx.projects.folder
        if not p:
            return
        used = {self.ctx.media.store.processed_path(c)[0].name for t in self.ctx.editor.doc["tracks"] for c in t["clips"]
                if c["kind"] in ("video", "audio") and self.ctx.media.store.processed_path(c)}
        used |= {f"pcm_{a}.raw" for a in self.ctx.editor.doc["assets"]}
        n = 0
        for f in (p / "cache").glob("*.raw"):
            if f.name not in used:
                try:
                    n += f.stat().st_size
                    f.unlink()
                except OSError:
                    pass
        self.parent().toast(f"{n / 1048576:.0f} MB liberados.", "ok")
        time.sleep(0)
