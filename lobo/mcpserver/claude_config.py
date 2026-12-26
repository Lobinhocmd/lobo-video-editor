"""Conexão automática com o Claude Desktop: localiza e edita claude_desktop_config.json sem perder nada."""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from .. import paths
from ..config import atomic_write

NAME = "lobo-video-editor"


def candidates() -> list[Path]:
    """Locais conhecidos do arquivo, com os existentes primeiro (o mais recente à frente)."""
    out: list[Path] = []
    if sys.platform == "win32":
        la, ra = os.environ.get("LOCALAPPDATA", ""), os.environ.get("APPDATA", "")
        if la:
            out += list(Path(la).glob("Claude-Data/*/claude_desktop_config.json"))
            out += list(Path(la).glob("Packages/Claude_*/LocalCache/Roaming/Claude/claude_desktop_config.json"))
        if ra:
            out.append(Path(ra) / "Claude" / "claude_desktop_config.json")
    elif sys.platform == "darwin":
        out.append(Path.home() / "Library/Application Support/Claude/claude_desktop_config.json")
    else:
        out.append(Path.home() / ".config/Claude/claude_desktop_config.json")
    ex = sorted((p for p in out if p.exists()), key=lambda p: p.stat().st_mtime, reverse=True)
    return ex + [p for p in out if not p.exists()]


def find() -> Path | None:
    c = candidates()
    return c[0] if c and c[0].exists() else None


def read(path: Path) -> dict[str, Any]:
    txt = path.read_text(encoding="utf-8-sig")
    d = json.loads(txt) if txt.strip() else {}
    if not isinstance(d, dict):
        raise ValueError("O arquivo de configuração não tem o formato esperado.")
    return d


def entry() -> dict[str, Any]:
    cmd = [*paths.cli_command(), "mcp-bridge"]
    return {"command": cmd[0], "args": cmd[1:]}


def status(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {"found": False, "configured": False, "path": str(path) if path else "", "current": False}
    try:
        cur = read(path).get("mcpServers", {}).get(NAME)
    except (OSError, ValueError) as e:
        return {"found": True, "configured": False, "path": str(path), "current": False, "error": str(e)}
    return {"found": True, "configured": cur is not None, "path": str(path), "current": cur == entry()}


def install(path: Path) -> dict[str, Any]:
    """Acrescenta (ou atualiza) só a entrada deste editor. Faz cópia de segurança antes."""
    data: dict[str, Any] = {}
    backup = ""
    if path.exists():
        try:
            data = read(path)
        except ValueError as e:
            raise ValueError(f"O arquivo do Claude Desktop está com JSON inválido; não alterei nada. Detalhe: {e}") from e
        backup = str(path.with_name(f"{path.stem}.backup-lobo-{dt.datetime.now():%Y%m%d-%H%M%S}.json"))
        shutil.copy2(path, backup)
    if not isinstance(data.setdefault("mcpServers", {}), dict):
        raise ValueError("A seção mcpServers do arquivo não tem o formato esperado; não alterei nada.")
    data["mcpServers"][NAME] = entry()
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2))
    return {"path": str(path), "backup": backup, "restart_required": True}


def uninstall(path: Path) -> bool:
    data = read(path)
    if NAME not in data.get("mcpServers", {}):
        return False
    shutil.copy2(path, path.with_name(f"{path.stem}.backup-lobo-{dt.datetime.now():%Y%m%d-%H%M%S}.json"))
    del data["mcpServers"][NAME]
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2))
    return True
