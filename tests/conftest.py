import os
import sys
import tempfile
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_T = tempfile.mkdtemp(prefix="lobo-testes-")
os.environ["LOBO_HOME"] = str(Path(_T) / "app")
os.environ["LOBO_DOWNLOADS"] = str(Path(_T) / "Downloads")
if sys.platform != "win32":
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

import av
import cv2
import numpy as np
import pytest


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication
    yield QApplication.instance() or QApplication([])


def make_video(path: Path, seconds: float = 4, fps: int = 30, w: int = 320, h: int = 180, audio: bool = True, tone: float = 440.0) -> Path:
    """Cada quadro tem o próprio número codificado em blocos claros/escuros, para conferir o tempo exato."""
    n = int(seconds * fps)
    with av.open(str(path), "w") as c:
        v = c.add_stream("libx264", rate=fps, options={"crf": "12", "preset": "veryfast", "g": "25"})
        v.cctx.width, v.cctx.height, v.cctx.pix_fmt = w, h, "yuv420p"
        a = c.add_stream("aac", rate=48000, layout="stereo") if audio else None
        for i in range(n):
            img = np.full((h, w, 3), 60, np.uint8)
            for b in range(10):
                x = b * w // 10
                img[: h // 2, x : x + w // 10] = 235 if i >> b & 1 else 16
            for p in v.encode(av.VideoFrame.from_ndarray(img, format="rgb24")):
                c.mux(p)
        for p in v.encode(None):
            c.mux(p)
        if a:
            t = np.arange(int(seconds * 48000)) / 48000
            s = (0.4 * np.sin(2 * np.pi * tone * t)).astype(np.float32)
            for i in range(0, len(s), 1024):
                k = s[i : i + 1024]
                f = av.AudioFrame.from_ndarray(np.stack([k, k]), format="fltp", layout="stereo")
                f.sample_rate, f.pts, f.time_base = 48000, i, Fraction(1, 48000)
                for p in a.encode(f):
                    c.mux(p)
            for p in a.encode(None):
                c.mux(p)
    return path


def frame_no(bgr: np.ndarray) -> int:
    h, w = bgr.shape[:2]
    return sum(1 << b for b in range(10) if bgr[h // 4, int((b + 0.5) * w / 10), :3].mean() > 125)


@pytest.fixture(scope="session")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("mídia ação")
    im = np.zeros((100, 100, 4), np.uint8)
    im[:] = (0, 0, 255, 255)
    cv2.imencode(".png", im)[1].tofile(str(d / "quadrado vermelho.png"))
    return {"video": make_video(d / "vídeo um.mp4"), "video2": make_video(d / "dois.mp4", 3, tone=880), "mudo": make_video(d / "mudo.mp4", 2, audio=False),
            "image": d / "quadrado vermelho.png"}


@pytest.fixture(scope="session")
def _ctx(qapp):
    from lobo.context import AppContext
    from lobo.mcpserver.server import McpService
    c = AppContext()
    c.server = McpService(c)
    c.server.start()
    yield c
    c.shutdown()


@pytest.fixture
def ctx(_ctx):
    _ctx.projects.create("Projeto de teste", 640, 360, 30)
    _ctx.editor.doc["settings"]["backdrop"]["mode"] = "off"        # os testes de imagem conferem cores sobre preto
    yield _ctx
    for j in _ctx.jobs.active():
        _ctx.jobs.cancel(j.id)
    _ctx.media.wait_ready(20)
