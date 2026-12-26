"""Pastas de projeto: criar, abrir, salvar, salvamento automático e recuperação."""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from .. import paths
from ..config import Settings, atomic_write
from .editor import Editor, EditorError
from .events import ActivityHub, Signal
from .model import backdrop_active, doc_duration, iter_clips, migrate, new_document, new_id, now_iso, slug

SUBDIRS = ("assets/videos", "assets/images", "assets/audio", "assets/subtitles", "assets/generated", "thumbnails",
           "cache", "exports")
KIND_DIR = {"video": "videos", "image": "images", "audio": "audio", "generated": "generated", "subtitle": "subtitles"}


def dumps(doc: dict[str, Any]) -> str:
    return json.dumps(doc, ensure_ascii=False, indent=2)


def resolve(folder: Path | str, rel: str) -> Path:
    p = Path(rel)
    return p if p.is_absolute() else Path(folder) / p


class ProjectManager:
    def __init__(self, settings: Settings, editor: Editor, hub: ActivityHub) -> None:
        self.settings, self.editor, self.hub = settings, editor, hub
        self.folder: Path | None = None
        self.opened = Signal()          # (folder | None)
        self.saved = Signal()
        self._lock = threading.RLock()
        self._autosaved_rev = -1
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._autosave_loop, daemon=True, name="autosave")
        self._thread.start()

    # ------------------------------------------------------------ consulta
    def list_projects(self) -> list[dict[str, Any]]:
        out = []
        roots = [p for p in self.settings.projects_dir.iterdir() if p.is_dir()]
        for r in self.settings.get("recent_projects", []):
            if Path(r).is_dir() and Path(r) not in roots:
                roots.append(Path(r))
        for p in roots:
            f = p / "project.json"
            if not f.exists():
                continue
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                out.append({"id": d["id"], "name": d["name"], "folder": str(p), "modified": d.get("modified", ""),
                            "duration": round(doc_duration(d), 3),
                            "resolution": f"{d['settings']['width']}x{d['settings']['height']}",
                            "clips": sum(1 for _ in iter_clips(d)),
                            "has_recovery": (p / "cache" / "autosave.json").exists() and p != self.folder})
            except (OSError, ValueError, KeyError):
                out.append({"id": "", "name": p.name, "folder": str(p), "error": "project.json ilegível"})
        out.sort(key=lambda x: x.get("modified", ""), reverse=True)
        return out

    def _find(self, ref: str) -> Path:
        p = Path(ref)
        if p.name == "project.json" and p.exists():
            return p.parent
        if p.is_absolute() and (p / "project.json").exists():
            return p
        for it in self.list_projects():
            if ref in (it["id"], Path(it["folder"]).name) or it["name"].lower() == ref.lower():
                return Path(it["folder"])
        names = ", ".join(f"'{i['name']}'" for i in self.list_projects()[:10]) or "nenhum"
        raise EditorError(f"Projeto '{ref}' não encontrado. Projetos: {names}.")

    # ------------------------------------------------------------ ciclo de vida
    def create(self, name: str, width: int = 1920, height: int = 1080, fps: float = 30.0,
               background: str = "#000000", save_current: bool = True) -> dict[str, Any]:
        name = str(name).strip()
        if not name:
            raise EditorError("Dê um nome ao projeto.")
        if not (16 <= int(width) <= 7680 and 16 <= int(height) <= 7680 and 1 <= float(fps) <= 120):
            raise EditorError("Resolução deve ficar entre 16 e 7680 px e fps entre 1 e 120.")
        with self._lock:
            if save_current:
                self._leave()
            root = self.settings.projects_dir
            base = slug(name)
            folder, n = root / base, 2
            while folder.exists():
                folder, n = root / f"{base} ({n})", n + 1
            for s in SUBDIRS:
                (folder / s).mkdir(parents=True, exist_ok=True)
            from .editor import _color
            doc = new_document(name, int(width) // 2 * 2, int(height) // 2 * 2, float(fps), _color(background))
            atomic_write(folder / "project.json", dumps(doc))
            self._enter(folder, doc)
        return self.info()

    def open(self, ref: str, recover: bool | None = None, save_current: bool = True) -> dict[str, Any]:
        """recover: None = recupera se houver alterações não salvas; False = ignora a recuperação."""
        with self._lock:
            folder = self._find(ref)
            if self.folder and folder.resolve() == self.folder.resolve() and self.editor.doc:
                return {**self.info(), "already_open": True}
            try:
                doc = migrate(json.loads((folder / "project.json").read_text(encoding="utf-8")))
            except (OSError, ValueError) as e:
                bak = folder / "project.backup.json"
                if not bak.exists():
                    raise EditorError(f"Não consegui ler o projeto: {e}") from e
                doc = migrate(json.loads(bak.read_text(encoding="utf-8")))
                self.hub.log("sistema", "abrir_projeto", "project.json estava ilegível; usei a cópia de segurança.",
                             status="warning")
            recovered = False
            auto = folder / "cache" / "autosave.json"
            if auto.exists():
                if recover is not False:
                    try:
                        ad = migrate(json.loads(auto.read_text(encoding="utf-8")))
                        if ad["id"] == doc["id"] and ad["modified"] >= doc["modified"]:
                            doc, recovered = ad, True
                    except (OSError, ValueError):
                        pass
                else:
                    auto.unlink(missing_ok=True)
            if save_current:
                self._leave()
            for s in SUBDIRS:
                (folder / s).mkdir(parents=True, exist_ok=True)
            for a in doc["assets"].values():
                a["missing"] = not resolve(folder, a["path"]).exists()
            self._enter(folder, doc)
            if recovered:
                self.editor.saved_revision = -1          # continua "não salvo" até o usuário salvar
                self.hub.log("sistema", "recuperar_projeto",
                             f"Alterações não salvas de \"{doc['name']}\" foram recuperadas.", status="warning")
        return {**self.info(), "recovered": recovered}

    def _enter(self, folder: Path, doc: dict[str, Any]) -> None:
        self.folder = folder
        self.settings.add_recent(str(folder))
        self.editor.load(doc)
        self._autosaved_rev = self.editor.revision
        self._write_session()
        self.opened.emit(folder)

    def _leave(self) -> None:
        if self.folder and self.editor.doc and self.editor.dirty:
            self.save()

    def close(self, save: bool) -> None:
        with self._lock:
            if self.folder and self.editor.doc:
                if save and self.editor.dirty:
                    self.save()
                if not save:
                    (self.folder / "cache" / "autosave.json").unlink(missing_ok=True)
            self.folder = None
            self.editor.load(None)
            self._session_file().unlink(missing_ok=True)
            self.opened.emit(None)

    def save(self) -> dict[str, Any]:
        with self._lock:
            if not self.folder or not self.editor.doc:
                raise EditorError("Nenhum projeto aberto para salvar.")
            with self.editor.lock:
                doc, rev = self.editor.doc, self.editor.revision
            f = self.folder / "project.json"
            if f.exists():
                try:
                    shutil.copyfile(f, self.folder / "project.backup.json")
                except OSError:
                    pass
            atomic_write(f, dumps(doc))
            self.editor.saved_revision = rev
            self._autosaved_rev = rev
            (self.folder / "cache" / "autosave.json").unlink(missing_ok=True)
        self.saved.emit()
        return {"saved": str(f), "time": now_iso()}

    def set_meta_saved(self, fn: Any) -> None:
        """Registro automático (exportação, transcrição): não deixa um projeto já salvo como 'não salvo'."""
        with self._lock:
            clean = not self.editor.dirty
            self.editor.set_meta(fn)
            if clean and self.folder:
                self.save()

    def rename(self, name: str) -> None:
        name = name.strip()
        if name:
            self.editor.set_meta(lambda d: d.__setitem__("name", name))
            self.save()

    def info(self) -> dict[str, Any]:
        d = self.editor.require()
        s = d["settings"]
        return {
            "id": d["id"], "name": d["name"], "folder": str(self.folder), "width": s["width"], "height": s["height"],
            "fps": s["fps"], "background": s["background"],
            "backdrop": {**s["backdrop"], "showing_now": backdrop_active(d)}, "duration": round(doc_duration(d), 4),
            "tracks": [t["id"] for t in d["tracks"]], "clips": sum(1 for _ in iter_clips(d)),
            "assets": len(d["assets"]), "unsaved_changes": self.editor.dirty,
            "missing_assets": [a["name"] for a in d["assets"].values() if a.get("missing")],
            "exports": d["exports"][-5:],
        }

    # ------------------------------------------------------------ autosave e recuperação
    def _session_file(self) -> Path:
        return paths.config_dir() / "session.json"

    def _write_session(self) -> None:
        atomic_write(self._session_file(), json.dumps({"folder": str(self.folder), "pid": os.getpid()}))

    def crashed_session(self) -> str | None:
        """Pasta do projeto que estava aberto se o editor não foi encerrado corretamente."""
        try:
            d = json.loads(self._session_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if d.get("pid") == os.getpid():
            return None
        f = Path(d.get("folder", ""))
        return str(f) if (f / "project.json").exists() else None

    def autosave_now(self) -> bool:
        with self._lock:
            ed = self.editor
            if not self.folder or ed.doc is None or not ed.dirty or ed.revision == self._autosaved_rev:
                return False
            with ed.lock:
                doc, rev = ed.doc, ed.revision
            atomic_write(self.folder / "cache" / "autosave.json", dumps(doc))
            self._autosaved_rev = rev
            return True

    def _autosave_loop(self) -> None:
        last = time.time()
        while not self._stop.wait(1.0):
            if time.time() - last < float(self.settings.get("autosave_seconds", 20)):
                continue
            last = time.time()
            try:
                self.autosave_now()
            except Exception as e:                       # disco cheio etc.: avisa e segue tentando
                self.hub.log("sistema", "autosave", f"Falha no salvamento automático: {e}", status="error")

    def shutdown(self) -> None:
        self._stop.set()

    # ------------------------------------------------------------ arquivos de mídia
    def store_file(self, src: Path, kind: str) -> tuple[str, str]:
        """Coloca o arquivo em assets/. Retorna (caminho no projeto, modo).

        Link físico não gasta disco; se não der (outro disco), copia até o limite configurado e, acima dele,
        apenas referencia o original.
        """
        assert self.folder is not None
        src = src.resolve()
        dest_dir = self.folder / "assets" / KIND_DIR[kind]
        try:
            return str(src.relative_to(self.folder.resolve())).replace("\\", "/"), "projeto"
        except ValueError:
            pass
        dest, n = dest_dir / src.name, 2
        while dest.exists():
            dest, n = dest_dir / f"{src.stem} ({n}){src.suffix}", n + 1
        rel = str(dest.relative_to(self.folder)).replace("\\", "/")
        try:
            os.link(src, dest)
            return rel, "link"
        except OSError:
            pass
        size = src.stat().st_size
        free = shutil.disk_usage(self.folder).free
        if size <= float(self.settings.get("copy_media_up_to_mb", 300)) * 1048576 and free > size * 2 + 500 * 1048576:
            shutil.copy2(src, dest)
            return rel, "copia"
        return str(src), "referencia"

    def new_generated_path(self, prefix: str, ext: str) -> Path:
        assert self.folder is not None
        return self.folder / "assets" / "generated" / f"{slug(prefix)}_{new_id('x')[2:]}{ext}"
