"""Fila de tarefas em segundo plano (importação, exportação, transcrição) e execução de processos auxiliares."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import psutil

from . import paths
from .core.events import Activity, ActivityHub, Signal


class Cancelled(Exception):
    pass


@dataclass
class Job:
    kind: str
    title: str
    id: str = field(default_factory=lambda: "job_" + uuid.uuid4().hex[:8])
    status: str = "queued"              # queued | running | done | error | cancelled
    progress: float = 0.0
    message: str = "Na fila"
    created: float = field(default_factory=time.time)
    started: float | None = None
    ended: float | None = None
    result: Any = None
    error: str = ""
    eta: float | None = None
    resources: dict[str, Any] = field(default_factory=dict)
    partial: Any = None
    client: str = "Editor"
    activity: Activity | None = None
    _cancel: threading.Event = field(default_factory=threading.Event)
    _proc: Any = None

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    @property
    def elapsed(self) -> float:
        return (self.ended or time.time()) - self.started if self.started else 0.0

    def to_dict(self) -> dict[str, Any]:
        d = {"job_id": self.id, "kind": self.kind, "title": self.title, "status": self.status,
             "progress_percent": round(self.progress * 100, 1), "message": self.message,
             "elapsed_s": round(self.elapsed, 1)}
        if self.eta is not None and self.status == "running":
            d["eta_s"] = round(self.eta, 1)
        if self.resources and self.status == "running":
            d["resources"] = self.resources
        if self.error:
            d["error"] = self.error
        if self.result is not None:
            d["result"] = self.result
        return d


class JobManager:
    def __init__(self, hub: ActivityHub) -> None:
        self.hub = hub
        self.jobs: OrderedDict[str, Job] = OrderedDict()
        self.changed = Signal()             # (Job)
        self._light = ThreadPoolExecutor(2, thread_name_prefix="midia")
        self._heavy = ThreadPoolExecutor(1, thread_name_prefix="pesado")      # uma exportação/transcrição por vez
        self._lock = threading.Lock()
        self._closing = False

    def submit(self, kind: str, title: str, fn: Callable[[Job], Any], *, heavy: bool = False, category: str = "sistema",
               client: str = "Editor", source: str = "sistema", params: dict[str, Any] | None = None,
               target: str = "") -> Job:
        job = Job(kind, title, client=client)
        with self._lock:
            self.jobs[job.id] = job
            for k in [k for k, j in self.jobs.items() if j.ended][:-60]:
                del self.jobs[k]
        job.activity = self.hub.start(category, kind, title, client=client, source=source, params=params, target=target)
        self.hub.update(job.activity, 0.0, "Na fila")
        (self._heavy if heavy else self._light).submit(self._run, job, fn)
        self.changed.emit(job)
        return job

    def _run(self, job: Job, fn: Callable[[Job], Any]) -> None:
        act = job.activity
        assert act is not None
        if job.cancelled or self._closing:
            self._end(job, "cancelled", "Cancelada antes de começar")
            return
        job.status, job.started, job.message = "running", time.time(), "Em andamento"
        self.changed.emit(job)
        try:
            job.result = fn(job)
            job.progress = 1.0
            self._end(job, "done", "Concluída")
        except (Cancelled, InterruptedError):
            self._end(job, "cancelled", "Cancelada")
        except Exception as e:
            if job.cancelled:
                self._end(job, "cancelled", "Cancelada")
            else:
                job.error = str(e) or type(e).__name__
                self._end(job, "error", "Falhou")

    def _end(self, job: Job, status: str, msg: str) -> None:
        job.status, job.message, job.ended = status, msg, time.time()
        act = job.activity
        assert act is not None
        if status == "error":
            self.hub.fail(act, job.error)
        elif status == "cancelled":
            self.hub.finish(act, message="Cancelada", status="warning")
        else:
            self.hub.finish(act, result=job.result, message=msg)
        self.changed.emit(job)

    def progress(self, job: Job, p: float | None = None, message: str | None = None) -> None:
        if job.cancelled:
            raise Cancelled
        if p is not None:
            job.progress = max(0.0, min(1.0, p))
        if message is not None:
            job.message = message
        if job.activity:
            self.hub.update(job.activity, job.progress, job.message)
        self.changed.emit(job)

    def get(self, job_id: str) -> Job:
        j = self.jobs.get(job_id)
        if not j:
            raise ValueError(f"Tarefa '{job_id}' não encontrada. Use list_jobs para ver as tarefas.")
        return j

    def cancel(self, job_id: str) -> Job:
        j = self.get(job_id)
        if j.ended:
            return j
        j._cancel.set()
        if j._proc:
            _kill(j._proc)
        return j

    def active(self) -> list[Job]:
        return [j for j in self.jobs.values() if not j.ended]

    def shutdown(self) -> None:
        self._closing = True
        for j in self.active():
            j._cancel.set()
            if j._proc:
                _kill(j._proc)
        self._light.shutdown(wait=False, cancel_futures=True)
        self._heavy.shutdown(wait=False, cancel_futures=True)

    # ------------------------------------------------------------ processos auxiliares
    def run_worker(self, job: Job, command: str, payload: dict[str, Any], on_event: Callable[[dict[str, Any]], None],
                   ) -> dict[str, Any]:
        """Executa 'lobo-cli <command> <arquivo.json>' e repassa os eventos JSON que ele imprime."""
        f = paths.temp_dir() / f"{job.id}.json"
        f.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        errf = paths.logs_dir() / f"worker-{command}.log"
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "HF_HUB_DISABLE_TELEMETRY": "1",
               "HF_HUB_DISABLE_SYMLINKS_WARNING": "1"}
        final: dict[str, Any] | None = None
        error = ""
        try:
            with open(errf, "w", encoding="utf-8", errors="replace") as err:
                proc = subprocess.Popen([*paths.cli_command(), command, str(f)], stdout=subprocess.PIPE, stderr=err,
                                        stdin=subprocess.DEVNULL, env=env, creationflags=flags, text=True,
                                        encoding="utf-8", errors="replace")
                job._proc = proc
                if job.cancelled:
                    _kill(proc)
                stop = threading.Event()
                threading.Thread(target=_monitor, args=(proc.pid, job, stop), daemon=True).start()
                try:
                    assert proc.stdout is not None
                    for line in proc.stdout:
                        line = line.strip()
                        if not line.startswith("{"):
                            continue
                        try:
                            ev = json.loads(line)
                        except ValueError:
                            continue
                        if ev.get("event") == "result":
                            final = ev["data"]
                        elif ev.get("event") == "error":
                            error = ev["error"]
                        else:
                            on_event(ev)
                except Cancelled:
                    _kill(proc)
                finally:
                    stop.set()
                code = proc.wait()
        finally:
            job._proc = None
            f.unlink(missing_ok=True)
        if job.cancelled:
            raise Cancelled
        if error:
            raise RuntimeError(error)
        if final is None:
            tail = ""
            try:
                tail = " | ".join(errf.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-3:])
            except OSError:
                pass
            hint = " Pode ter faltado memória RAM." if code in (-9, 0xC0000017, 3221225495) else ""
            raise RuntimeError(f"O processo de {command} terminou inesperadamente (código {code}).{hint} {tail}".strip())
        return final


def _monitor(pid: int, job: Job, stop: threading.Event) -> None:
    try:
        p = psutil.Process(pid)
        n = psutil.cpu_count() or 1
        p.cpu_percent()
        while not stop.wait(1.0):
            job.resources = {"cpu_percent": round(p.cpu_percent() / n, 1),
                             "ram_mb": round(p.memory_info().rss / 1048576)}
    except psutil.Error:
        pass


def _kill(proc: Any) -> None:
    try:
        parent = psutil.Process(proc.pid)
        for ch in parent.children(recursive=True):
            ch.kill()
        parent.kill()
    except psutil.Error:
        pass
