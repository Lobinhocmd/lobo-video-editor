"""Os cortes não podem travar a reprodução nem mudar o quadro mostrado."""
import time

import numpy as np
import pytest

from conftest import frame_no, make_video
from lobo.media.decoder import VideoReader
from lobo.render.compositor import Compositor, qimage_array
from lobo.render.heads import HEAD, Plan


@pytest.fixture
def longgop(tmp_path):
    """Vídeo como os da internet: um só ponto de entrada a cada 10 segundos."""
    import av
    src = make_video(tmp_path / "src.mp4", 20)
    out = tmp_path / "gop.mp4"
    with av.open(str(src)) as i, av.open(str(out), "w") as o:
        s = o.add_stream("libx264", rate=30, options={"g": "300", "keyint_min": "300", "sc_threshold": "0", "bf": "3", "preset": "veryfast"})
        v = i.streams.video[0]
        s.cctx.width, s.cctx.height, s.cctx.pix_fmt = v.cctx.width, v.cctx.height, "yuv420p"
        for f in i.decode(v):
            for p in s.encode(f):
                o.mux(p)
        for p in s.encode(None):
            o.mux(p)
    return out


def test_pular_quadros_na_busca_nao_muda_o_quadro(longgop):
    r = VideoReader(longgop, 4)
    for t in (9.5, 3.21, 18.9, 0.4, 14.0, 9.9, 10.05, 7.777):
        im = r.get(t + 1e-4, 640, 360)
        assert frame_no(im) == int(t * 30 + 1e-6 + 0.003), t
    r.close()


def _parts(ctx, src):
    a = ctx.media.import_file(str(src))
    assert ctx.media.wait_ready(30)
    ctx.editor.add_media_parts(a["id"], [{"start": 9, "end": 9.5}, {"start": 3, "end": 7}, {"start": 17, "end": 18, "speed": 0.5}, {"start": 12, "end": 12.6}])
    ids = [c["id"] for t in ctx.editor.doc["tracks"] for c in t["clips"]]
    ctx.editor.add_transition(ids[0], ids[1], "crossfade", 0.3)
    return ids


def _wait(h, s=20):
    end = time.time() + s
    while not h.idle() and time.time() < end:
        time.sleep(0.02)
    assert h.idle()


def test_quadro_guardado_e_o_mesmo_do_original(ctx, longgop):
    ids = _parts(ctx, longgop)
    h, doc = ctx.player.heads, ctx.editor.doc
    _wait(h)
    assert all(h.ready(i) for i in ids)
    c = Compositor(ctx.projects.folder)
    seen = 0
    for k in range(int(6.9 * 30)):
        t = k / 30 + 1e-6
        c.heads = None
        a = qimage_array(c.render(doc, t, 640, 360)).copy()
        c.heads = h
        b = qimage_array(c.render(doc, t, 640, 360))
        in_mix = 0.35 <= t <= 0.65
        assert in_mix or frame_no(a) == frame_no(b), t
        assert np.abs(a.astype(int) - b).mean() < 4, t
        seen += 1
    c.close()
    p = Plan(doc, next(x for tr in doc["tracks"] for x in tr["clips"] if x["id"] == ids[1]))
    assert not p.whole and p.n == round(HEAD * 30) and p.off < 0                    # começa junto com a transição


def test_mudar_o_corte_refaz_so_ele(ctx, longgop):
    ids = _parts(ctx, longgop)
    h = ctx.player.heads
    _wait(h)
    old = {i: h.plan(i).key for i in ids}
    c = ctx.editor.clip(ids[3])[1]
    ctx.editor.trim_clip(ids[3], c["start"] + 0.2)
    _wait(h)
    assert h.plan(ids[3]).key != old[ids[3]] and h.ready(ids[3]) and all(h.plan(i).key == old[i] for i in ids[:3])


def test_reproducao_nao_congela_nos_cortes(ctx, longgop, monkeypatch):
    """Simula um decodificador lento para buscar e mede o maior intervalo entre quadros."""
    from lobo import player
    ids = _parts(ctx, longgop)
    p = ctx.player
    p.set_size(320, 180)
    _wait(p.heads)
    real = VideoReader._seek
    seeks = []

    def slow(self, t):
        seeks.append(t)
        time.sleep(0.5)
        real(self, t)
    monkeypatch.setattr(VideoReader, "_seek", slow)
    monkeypatch.setattr(player.AudioOut, "start", lambda self: False)
    got = []
    f = lambda im, t: got.append(time.perf_counter())
    p.frame.connect(f)
    p.seek(0)
    time.sleep(0.8)
    got.clear()
    p.play()
    end = time.time() + 12
    while p.playing and time.time() < end:
        time.sleep(0.02)
    p.frame.disconnect(f)
    gap = max(b - a for a, b in zip(got, got[1:]))
    assert seeks and gap < 0.3, gap
    assert p.comp.pool.active is None or not p.playing
