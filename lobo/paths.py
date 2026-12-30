"""Locais de armazenamento do aplicativo (só biblioteca padrão: a ponte MCP também usa)."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def app_home() -> Path:
    """%APPDATA%/Lobo/VideoEditor (ou LOBO_HOME, usado nos testes)."""
    override = os.environ.get("LOBO_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "Lobo" / "VideoEditor"
    return Path.home() / ".local" / "share" / "Lobo" / "VideoEditor"


def sub(*parts: str) -> Path:
    p = app_home().joinpath(*parts)
    p.mkdir(parents=True, exist_ok=True)
    return p


def config_dir() -> Path: return sub("config")
def logs_dir() -> Path: return sub("logs")
def mcp_dir() -> Path: return sub("mcp")
def cache_dir() -> Path: return sub("cache")
def temp_dir() -> Path: return sub("cache", "temp")
def models_dir() -> Path: return sub("models")
def default_projects_dir() -> Path: return sub("Projects")


def server_info_file() -> Path: return mcp_dir() / "server.json"
def tools_cache_file() -> Path: return mcp_dir() / "tools.json"
def bundled_tools_file() -> Path:
    return install_dir() / "_internal" / "lobo_tools.json" if is_frozen() else install_dir() / "build_assets" / "lobo_tools.json"


def token_file() -> Path: return mcp_dir() / "token.txt"


_KNOWN = {"Downloads": "374DE290-123F-4565-9164-39C4925E467B", "Videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
          "Desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641"}


def user_dir(name: str) -> Path:
    """Pasta pessoal do Windows (Downloads, Videos, Desktop), mesmo que o usuário a tenha mudado de lugar."""
    if os.environ.get("LOBO_DOWNLOADS"):                     # testes: nunca olha as pastas reais
        d = Path(os.environ["LOBO_DOWNLOADS"])
        return d if name == "Downloads" else d.parent / name
    if sys.platform == "win32":
        try:
            import ctypes
            import uuid
            g = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(_KNOWN[name]).bytes_le)
            out = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
                p = Path(out.value)
                ctypes.windll.ole32.CoTaskMemFree(out)
                return p
        except Exception:
            pass
    return Path.home() / name


def downloads_dir() -> Path:
    return user_dir("Downloads")


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def install_dir() -> Path:
    return Path(sys.executable).parent if is_frozen() else Path(__file__).resolve().parent.parent


def cli_command() -> list[str]:
    """Comando que executa os processos auxiliares (exportação, transcrição, ponte MCP)."""
    if is_frozen():
        name = "lobo-cli.exe" if sys.platform == "win32" else "lobo-cli"
        return [str(install_dir() / name)]
    return [sys.executable, str(install_dir() / "lobo_cli.py")]


def gui_command() -> list[str]:
    if is_frozen():
        name = "LoboVideoEditor.exe" if sys.platform == "win32" else "LoboVideoEditor"
        return [str(install_dir() / name)]
    exe = sys.executable
    if sys.platform == "win32":
        w = Path(exe).with_name("pythonw.exe")
        exe = str(w) if w.exists() else exe
    return [exe, str(install_dir() / "lobo_gui.py")]
