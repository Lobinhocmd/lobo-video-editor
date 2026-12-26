"""Processo de exportação: não divide memória nem trava a interface."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from .common import emit, qt_app


def main(job_file: str) -> int:
    job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    app = qt_app()
    from ..render.encode import Exporter
    ex = Exporter(job["doc"], job["folder"], job["settings"], lambda **k: emit("progress", **k))
    if job.get("mode") == "estimate":
        emit("result", data=ex.estimate())
        return 0
    out = Path(job["output"])
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(f".{out.stem}.parte{out.suffix}")
    try:
        r = ex.run(str(part))
        os.replace(part, out)
    finally:
        part.unlink(missing_ok=True)
    r.update(output=str(out), size_mb=round(out.stat().st_size / 1048576, 2))
    emit("result", data=r)
    del app
    return 0


def encoders(_: str = "") -> int:
    from ..render.encode import detect_encoders
    emit("result", data=detect_encoders())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
