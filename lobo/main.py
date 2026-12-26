"""Inicialização do editor com interface."""
from __future__ import annotations

import faulthandler
import os
import sys
import threading
import traceback
from typing import Any

from . import APP_NAME, paths


def _packaged() -> bool:
    """True quando o processo nasceu dentro de um app da loja (ex.: Claude Desktop), que redireciona o AppData."""
    if sys.platform != "win32":
        return False
    import ctypes
    n = ctypes.c_uint32(0)
    try:
        return ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(n), None) != 15700
    except AttributeError:
        return False


def _single_instance(app: Any, on_show: Any) -> bool:
    """Uma janela por vez: a segunda abertura só traz a primeira para a frente."""
    import hashlib
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    key = "lobo-video-editor-" + hashlib.sha1(str(paths.app_home()).lower().encode()).hexdigest()[:12]
    s = QLocalSocket()
    s.connectToServer(key)
    if s.waitForConnected(400):
        s.write(b"show")
        s.waitForBytesWritten(400)
        return False
    QLocalServer.removeServer(key)
    srv = QLocalServer(app)
    srv.listen(key)
    srv.newConnection.connect(lambda: (srv.nextPendingConnection().close(), on_show()))
    app._instance_server = srv
    return True


def main() -> int:
    if _packaged() and not os.environ.get("LOBO_NO_RELAUNCH"):
        from .mcpserver.bridge import launch_editor
        launch_editor()
        return 0
    log = paths.logs_dir() / "editor.log"
    f = open(log, "a", encoding="utf-8", buffering=1)
    if sys.stdout is None or paths.is_frozen():
        sys.stdout = sys.stderr = f
    faulthandler.enable(f)

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Lobo.VideoEditor")
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    win: list[Any] = []

    def show() -> None:
        if win:
            w = win[0]
            w.showNormal() if w.isMinimized() else w.show()
            w.raise_()
            w.activateWindow()
    if not _single_instance(app, show):
        return 0
    from .context import AppContext
    from .mcpserver.server import McpService
    from .ui import theme
    from .ui.main_window import MainWindow
    from PySide6.QtGui import QColor, QPalette
    pal = QPalette()
    for r, c in ((QPalette.ColorRole.Window, theme.BG0), (QPalette.ColorRole.Base, theme.BG0), (QPalette.ColorRole.AlternateBase, theme.BG1), (QPalette.ColorRole.Button, theme.BG2),
                 (QPalette.ColorRole.Text, theme.TEXT), (QPalette.ColorRole.WindowText, theme.TEXT), (QPalette.ColorRole.ButtonText, theme.TEXT), (QPalette.ColorRole.Highlight, theme.ACCENT),
                 (QPalette.ColorRole.HighlightedText, "#1b1407"), (QPalette.ColorRole.PlaceholderText, theme.FAINT), (QPalette.ColorRole.ToolTipBase, theme.BG3), (QPalette.ColorRole.ToolTipText, theme.TEXT)):
        pal.setColor(r, QColor(c))
    app.setPalette(pal)
    app.setStyleSheet(theme.stylesheet())
    app.setWindowIcon(theme.app_icon())
    ctx = AppContext()

    def hook(t: Any, e: Any, tb: Any) -> None:
        if isinstance(e, ValueError) and win:              # erro de uso em uma ação da interface
            win[0].toast(str(e), "error")
            return
        s = "".join(traceback.format_exception(t, e, tb))
        print(s, file=sys.stderr)
        ctx.hub.log("sistema", "erro_interno", f"{t.__name__}: {e}", status="error", result=s[-3000:])
    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)

    crashed = ctx.projects.crashed_session()
    ctx.server = McpService(ctx)
    w = MainWindow(ctx)
    win.append(w)
    ctx.server.changed.connect(w.bus.server.emit)
    w.show()
    w._server()
    threading.Thread(target=ctx.server.start, daemon=True).start()
    threading.Timer(4.0, ctx.exports.detect).start()

    def restore() -> None:
        if crashed and not ctx.editor.doc:
            ctx.hub.log("sistema", "recuperar_sessao", "O editor não foi encerrado corretamente da última vez; reabrindo o projeto.", status="warning")
            w.open_project(crashed)
    QTimer.singleShot(300, restore)
    code = app.exec()
    f.flush()
    os._exit(code)              # threads de decodificação não devem segurar o encerramento


if __name__ == "__main__":
    main()
