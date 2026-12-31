"""Composição, som e exportação: confere pixels, quadros e amostras do resultado."""
import av
import numpy as np
import pytest

from conftest import frame_no
from lobo.media.audio_store import SR
from lobo.render import mixer
from lobo.render.compositor import Compositor
from lobo.render.textdraw import qimage_array


def imp(ctx, p):
    return ctx.media.import_file(str(p))["id"]


@pytest.fixture
def comp(ctx):
    c = Compositor(ctx.projects.folder)
    yield c
    c.close()


def px(comp, ctx, t, w=640, h=360):
    return qimage_array(comp.render(ctx.editor.doc, t, w, h)).astype(np.int32)


def test_quadro_exato_indo_e_voltando(ctx, media, comp):
    ctx.editor.add_media_clip(imp(ctx, media["video"]), 1, source_in=0.5)
    for n in (0, 1, 2, 50, 51, 7, 90, 30, 29):
        assert frame_no(px(comp, ctx, 1 + n / 30 + 1e-6)) == 15 + n


def test_velocidade_e_reverso_mostram_o_quadro_certo(ctx, media, comp):
    v = ctx.editor.add_media_clip(imp(ctx, media["video"]), 0)["clip_id"]
    ctx.editor.set_speed(v, 2)
    assert frame_no(px(comp, ctx, 1 + 1e-6)) == 60
    ctx.editor.set_speed(v, 1, reverse=True)
    assert abs(frame_no(px(comp, ctx, 1 + 1e-6)) - 90) <= 1


def test_imagem_na_posicao_animada(ctx, media, comp):
    i = ctx.editor.add_media_clip(imp(ctx, media["image"]), 0, duration=4, props={"x": 100, "y": 200})["clip_id"]
    ctx.editor.animate(i, {"x": (100, 500)}, 0, 2, "linear")
    for t, x in ((0, 100), (1, 300), (2, 500), (3, 500)):
        red = np.argwhere(px(comp, ctx, t)[:, :, 2] > 200)
        assert red.mean(0) == pytest.approx([199.5, x - 0.5], abs=1.2) and len(red) == pytest.approx(10000, abs=250)


def test_ordem_das_faixas_opacidade_e_fade(ctx, media, comp):
    ed = ctx.editor
    s = ed.add_shape(0, 4, None, {"width": 640, "height": 360, "color": "#00ff00"})["clip_id"]
    i = ed.add_media_clip(imp(ctx, media["image"]), 0, duration=4)["clip_id"]
    assert tuple(px(comp, ctx, 1)[180, 320, :3]) == (0, 0, 255)
    ed.set_properties(i, {"opacity": 0.5})
    assert px(comp, ctx, 1)[180, 320, :3] == pytest.approx([0, 127, 128], abs=2)
    ed.set_layer_order(s, "front")
    assert tuple(px(comp, ctx, 1)[180, 320, :3]) == (0, 255, 0)
    ed.set_fade(s, 1, 0)
    ed.set_layer_order(i, "front")
    assert px(comp, ctx, 0.5)[20, 20, 1] == pytest.approx(127, abs=2)


def test_transicoes_comecam_em_a_e_terminam_em_b(ctx, media, comp):
    from lobo.core.model import TRANSITIONS
    ed = ctx.editor
    a = ed.add_shape(0, 2, "V1", {"width": 640, "height": 360, "color": "#ff0000"})["clip_id"]
    b = ed.add_shape(2, 2, "V1", {"width": 640, "height": 360, "color": "#0000ff"})["clip_id"]
    for k in TRANSITIONS:
        ed.add_transition(a, b, k, 1)
        s, m, e = (px(comp, ctx, t) for t in (1.501, 2.0, 2.499))
        assert s[180, 320, 2] > 240 and s[180, 320, 0] < 12, k
        assert e[180, 320, 0] > 240 and e[180, 320, 2] < 12, k
        assert not np.array_equal(m, s) and not np.array_equal(m, e), k
        assert (m[:, :, 3] == 255).all(), k


def test_todos_os_efeitos_de_video(ctx, media, comp):
    from lobo.core.catalog import BEAT_EFFECTS, VIDEO_EFFECTS
    ed = ctx.editor
    v = ed.add_media_clip(imp(ctx, media["video"]), 0)["clip_id"]
    t = ed.add_text("Transparência", 0, 4, style={"color": "#c86432"})["clip_id"]
    base = px(comp, ctx, 1.4)
    for k in VIDEO_EFFECTS.keys() - BEAT_EFFECTS.keys():          # os de batida precisam de música: test_ritmo.py
        for c in (v, t):
            f = ed.add_effect(c, k)["effect_id"]
            im = px(comp, ctx, 1.4)
            if k not in ("chroma_key", "saturation", "grayscale", "hue") and (k, c) != ("round_corners", t):
                assert np.abs(im - base).max() > 2, (k, c)
            ed.remove_effect(c, f)
    f = ed.add_effect(v, "blur", {"radius": 0})["effect_id"]
    ed.animate(v, {f"{f}.radius": (0, 60)}, 0, 2)
    edge = [int(np.abs(np.diff(px(comp, ctx, x)[60, :, 0])).max()) for x in (0.05, 1.0, 1.9)]
    assert edge[0] > 60 and edge[0] > edge[1] > edge[2] and edge[2] < 20, edge


def test_chroma_key(ctx, media, comp):
    ed = ctx.editor
    ed.add_shape(0, 2, "V1", {"width": 640, "height": 360, "color": "#ff0000"})
    g = ed.add_shape(0, 2, "V2", {"width": 640, "height": 360, "color": "#00ff00"})["clip_id"]
    ed.add_effect(g, "chroma_key")
    assert px(comp, ctx, 1)[100, 100, :3] == pytest.approx([0, 0, 255], abs=3)


def rms(x):
    return float(np.sqrt((x ** 2).mean()))


def prep(ctx):
    assert ctx.media.wait_ready(60)
    from lobo.core.projects import resolve
    for _, c, a in mixer.audible_clips(ctx.editor.doc):
        ctx.media.store.ensure_clip(c, str(resolve(ctx.projects.folder, a["path"])))


def test_mixagem_sem_emendas_volume_e_fade(ctx, media):
    ed = ctx.editor
    v = ed.add_media_clip(imp(ctx, media["video"]), 0.123)["clip_id"]
    prep(ctx)
    st, d = ctx.media.store, ed.doc
    full = mixer.mix(d, st, 0, SR * 3)
    parts = np.vstack([mixer.mix(d, st, i, 1024) for i in range(0, SR * 3, 1024)])[: SR * 3]
    assert np.abs(full - parts).max() < 1e-4
    assert rms(full[SR : SR * 2]) == pytest.approx(0.4 / 2 ** 0.5, rel=0.03) and np.abs(full[: int(0.1 * SR)]).max() < 1e-3
    r = ed.split_clip(v, 1.5)
    cut = mixer.mix(ed.doc, st, 0, SR * 3)
    assert np.abs(cut - full).max() < 0.03, "dividir não pode criar estalo"
    ed.set_properties(r["right"]["clip_id"], {"volume": 0.5})
    ed.set_fade(v, 1, None, "audio")
    x = mixer.mix(ed.doc, st, 0, SR * 3)
    assert rms(x[int(1.6 * SR) : int(2.4 * SR)]) == pytest.approx(rms(full[SR : SR * 2]) / 2, rel=0.03)
    assert rms(x[int(0.13 * SR) : int(0.2 * SR)]) < 0.03
    ed.update_track("V1", muted=True)
    assert mixer.mix(ed.doc, st, SR, 4800).max() == 0


def freq(x):
    s = np.abs(np.fft.rfft(x[:, 0] * np.hanning(len(x))))
    return np.argmax(s) * SR / len(x)


def test_velocidade_mantem_ou_muda_o_tom(ctx, media):
    ed = ctx.editor
    v = ed.add_media_clip(imp(ctx, media["video"]), 0)["clip_id"]
    ed.set_speed(v, 1.5)
    prep(ctx)
    assert freq(mixer.mix(ed.doc, ctx.media.store, SR, SR)) == pytest.approx(440, abs=8)
    ed.set_speed(v, 1.5, preserve_pitch=False)
    assert freq(mixer.mix(ed.doc, ctx.media.store, SR, SR)) == pytest.approx(660, abs=5)


def test_todos_os_efeitos_de_audio(ctx, media):
    from lobo.core.catalog import AUDIO_EFFECTS
    ed = ctx.editor
    v = ed.add_media_clip(imp(ctx, media["video"]), 0)["clip_id"]
    for k in AUDIO_EFFECTS:
        f = ed.add_effect(v, k)["effect_id"]
        prep(ctx)
        assert ctx.media.store.for_clip(ed.clip(v)[1]) is not None, k
        assert rms(mixer.mix(ed.doc, ctx.media.store, SR, SR)) > 0.001, k
        ed.remove_effect(v, f)


@pytest.mark.parametrize("fmt,codec,hw", [("mp4", "h264", "auto"), ("mp4", "h264", "off"), ("mp4", "h265", "off"), ("mkv", "h264", "off"), ("webm", "h264", "off")])
def test_exportacao_tem_os_quadros_e_o_som_certos(ctx, media, fmt, codec, hw):
    ed = ctx.editor
    a = imp(ctx, media["video"])
    ed.add_media_clip(a, 0, source_in=1, source_out=3)
    ed.add_media_clip(imp(ctx, media["video2"]), 2, "V1", source_out=1)
    job, out = ctx.exports.start(f"saída {codec} {hw}", format=fmt, codec=codec, hardware=hw, quality="maxima", preset="rapido")
    import time
    end = time.time() + 150
    while not job.ended and time.time() < end:
        time.sleep(0.1)
    assert job.status == "done", job.error
    print(job.result)
    with av.open(str(out)) as c:
        fr = [f.to_ndarray(format="bgr24") for f in c.decode(video=0)]
    assert len(fr) == 90 and fr[0].shape == (360, 640, 3)
    assert [frame_no(fr[i]) for i in (0, 1, 30, 59, 60, 89)] == [30, 31, 60, 89, 0, 29]
    with av.open(str(out)) as c:
        rs = av.AudioResampler(format="flt", layout="stereo", rate=SR)
        s = np.concatenate([r.to_ndarray().reshape(-1, 2) for f in c.decode(audio=0) for r in rs.resample(f)])
    assert len(s) / SR == pytest.approx(3, abs=0.06)
    assert freq(s[SR // 2 : SR * 3 // 2]) == pytest.approx(440, abs=4) and freq(s[int(2.2 * SR) : int(2.8 * SR)]) == pytest.approx(880, abs=4)


def test_cor_da_exportacao_confere(ctx):
    ed = ctx.editor
    ed.add_shape(0, 0.5, "V1", {"width": 640, "height": 360, "color": "#3366cc"})
    import time
    job, out = ctx.exports.start("cor", quality="maxima", hardware="off")
    while not job.ended:
        time.sleep(0.05)
    assert job.status == "done", job.error
    from lobo.media.decoder import VideoReader
    r = VideoReader(out)
    assert r.get(0.2, 640, 360)[100, 100, :3].astype(int) == pytest.approx([0xCC, 0x66, 0x33], abs=3)
    r.close()


def test_cancelar_apaga_o_parcial(ctx, media):
    import time
    ctx.editor.add_media_clip(imp(ctx, media["video"]), 0)
    ctx.editor.add_text("longo", 0, 600)
    job, out = ctx.exports.start("cancelada", width=1920, height=1080, hardware="off")
    end = time.time() + 60
    while job.progress < 0.021 and time.time() < end and not job.ended:
        time.sleep(0.05)
    ctx.jobs.cancel(job.id)
    while not job.ended and time.time() < end:
        time.sleep(0.05)
    assert job.status == "cancelled"
    time.sleep(0.3)
    assert not list(out.parent.glob("*cancelada*")) and not list(out.parent.glob(".cancelada*"))
