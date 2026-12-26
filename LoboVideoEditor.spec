# PyInstaller: gera uma pasta com dois executáveis que dividem as mesmas bibliotecas.
#   LoboVideoEditor.exe  a interface
#   lobo-cli.exe         exportação, transcrição e ponte do Claude Desktop (sem janela própria)
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules, copy_metadata

datas = collect_data_files("faster_whisper") + copy_metadata("mcp") + [("build_assets/lobo_tools.json", ".")]
binaries = collect_dynamic_libs("ctranslate2") + collect_dynamic_libs("av")
hidden = ["uvicorn.loops.asyncio", "uvicorn.protocols.http.h11_impl", "uvicorn.protocols.http.httptools_impl", "uvicorn.lifespan.on",
          "uvicorn.protocols.websockets.auto", "sounddevice", "PySide6.QtSvg", "PySide6.QtNetwork"]
exclude = ["tkinter", "matplotlib", "IPython", "pytest", "torch", "tensorflow", "scipy", "pandas", "PIL", "sympy", "setuptools", "pip",
           "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtOpenGL", "PySide6.QtDesigner", "PySide6.QtSql", "PySide6.QtTest"]

a = Analysis(["lobo_gui.py"], pathex=["."], binaries=binaries, datas=datas, hiddenimports=hidden, excludes=exclude, noarchive=False)
# O yt-dlp só é usado pelo lobo-cli
yt_data = collect_data_files("yt_dlp_ejs") + copy_metadata("yt-dlp") + copy_metadata("yt-dlp-ejs")
yt_hidden = collect_submodules("yt_dlp") + collect_submodules("yt_dlp_ejs")
b = Analysis(["lobo_cli.py"], pathex=["."], binaries=binaries, datas=datas + yt_data, hiddenimports=hidden + yt_hidden, excludes=exclude, noarchive=False)

DROP = ("Qt6Qml", "Qt6Quick", "Qt6OpenGL", "Qt6Designer", "Qt6Sql", "Qt6Test", "Qt6VirtualKeyboard", "Qt6Pdf", "opengl32sw", "opencv_videoio_ffmpeg")
for x in (a, b):
    x.binaries = [i for i in x.binaries if not any(d.lower() in i[0].lower() for d in DROP)]
    x.datas = [i for i in x.datas if "translations" not in i[0].lower() or "qtbase_pt_br" in i[0].lower()]

gui = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name="LoboVideoEditor", console=False, icon="build_assets/lobo.ico",
          version="build_assets/version.txt", upx=False)
cli = EXE(PYZ(b.pure), b.scripts, [], exclude_binaries=True, name="lobo-cli", console=True, icon="build_assets/lobo.ico",
          version="build_assets/version.txt", upx=False)
COLLECT(gui, a.binaries, a.datas, cli, b.binaries, b.datas, name="LoboVideoEditor", upx=False)
