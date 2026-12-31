"""Imagem que pula, treme ou distorce nas batidas da música."""
import cv2
import numpy as np
import pytest

from conftest import make_video
from lobo.core.catalog import BEAT_EFFECTS
from lobo.mcpserver import tools as t
from lobo.render import beatfx
from lobo.render.compositor import Compositor
from lobo.render.textdraw import qimage_array
from test_batidas import song  # noqa: F401

HITS = [1.0, 2.0, 3.0, 4.0, 5.0]


@pytest.fixture
def proj(ctx, song, tmp_path):  # noqa: F811
    """Foto de tela cheia por 6 s e uma música com batida em cada segundo inteiro."""
    a = song[0]
    st = ctx.editor.doc["settings"]
    y, x = np.mgrid[0:st["height"], 0:st["width"]]
    img = np.dstack([x * 200 // st["width"] + 40, y * 200 // st["height"] + 40, ((x // 40 + y // 40) % 2) * 150 + 60]).astype(np.uint8)
    f = tmp_path / "foto.png"
    cv2.imencode(".png", img)[1].tofile(str(f))
    t.add_audio(a["id"], start=0, source_out=6)
    ctx.editor.set_beats(a["id"], {"bpm": 60.0, "sensitivity": 0.5, "hits": [[h, "grave", 100, 1] for h in HITS] + [[2.5, "agudo", 80, 0]]})
    i = ctx.media.import_file(str(f))
    ctx.media.wait_ready(20)
    c = t.add_image_overlay(0, 6, i["id"])
    comp = Compositor(ctx.projects.folder)
    s = 640 / st["width"]
    yield c["clip_id"], lambda at: qimage_array(comp.render(ctx.editor.doc, at, 640, int(st["height"] * s))).astype(int).copy()
    comp.close()


def diff(a, b):
    return np.abs(a[:, :, :3] - b[:, :, :3]).mean()


@pytest.mark.parametrize("kind", [k[5:] for k in BEAT_EFFECTS])
def test_cada_efeito_mexe_na_batida_e_volta_ao_normal(ctx, proj, kind):
    cid, shot = proj
    calm = shot(0.5)
    r = t.add_beat_effect([kind], clip_ids=[cid])
    assert r["beats_in_part"] == 5
    assert diff(shot(2.0 + 2 / 30), calm) > 1.0                               # logo depois da batida
    assert diff(shot(2.0 - 1 / 30), calm) == 0 == diff(shot(2.95), calm)      # antes dela e quando acaba
    p = shot(2.0 + 2 / 30)
    assert min(p[0].min(), p[-1].min(), p[:, 0].min(), p[:, -1].min()) > 25 if kind != "glitch" else True     # sem borda preta à mostra
    assert (p[:, :, 3] == 255).all()


def test_so_na_parte_pedida_e_divisao_mantem(ctx, proj):
    cid, shot = proj
    calm = shot(0.5)
    r = t.add_beat_effect(["zoom"], start=2.5, end=4.5)
    assert r["beats_in_part"] == 2 and all(3 <= x < 4.3 for x in r["look_at"])
    on = lambda: [diff(shot(h + 1 / 30), calm) > 1 for h in HITS]  # noqa: E731
    assert on() == [False, False, True, True, False]
    ctx.editor.split_clip(cid, 3.5)
    assert on() == [False, False, True, True, False]
    ctx.editor.undo()
    fx = r["applied"][0]
    weak = diff(shot(3 + 1 / 30), calm)
    ctx.editor.update_effect(cid, fx["effect_id"], {"amount": 0.4})           # o controle do painel muda a força sem mudar o trecho
    assert diff(shot(3 + 1 / 30), calm) > weak and on() == [False, False, True, True, False]
    # o mesmo efeito por cima substitui; em outra parte, soma
    assert t.add_beat_effect(["zoom"], start=3.5, end=6)["replaced"] == 1
    assert on() == [False, False, False, True, True]
    assert t.add_beat_effect(["shake"], start=0, end=1.5)["replaced"] == 0
    assert on() == [True, False, False, True, True]
    ctx.editor.undo()
    assert on() == [False, False, False, True, True]
    assert t.remove_beat_effects()["removed"] == 1 and on() == [False] * 5


def test_acompanha_a_musica_e_escolhe_as_batidas(ctx, proj):
    cid, shot = proj
    calm = shot(0.2)
    t.add_beat_effect(["jump"], every=2)
    assert [diff(shot(h + 2 / 30), calm) > 1 for h in HITS] == [True, False, True, False, True]
    t.add_beat_effect(["jump"], band="agudo")
    assert [diff(shot(h + 2 / 30), calm) > 1 for h in (2.0, 2.5, 3.0)] == [False, True, False]
    t.add_beat_effect(["jump"])
    m = next(c for tr in ctx.editor.doc["tracks"] for c in tr["clips"] if c["kind"] == "audio")
    ctx.editor.move_clip(m["id"], 0.4)
    assert diff(shot(2.0 + 2 / 30), calm) == 0 and diff(shot(2.4 + 2 / 30), calm) > 1


def test_clarao_tem_limite_por_seguranca(ctx, proj, song):  # noqa: F811
    ctx.editor.set_beats(song[0]["id"], {"bpm": 60.0, "sensitivity": 0.5, "hits": [[k / 10, "grave", 100, 1] for k in range(1, 50)]})
    ts, _ = beatfx.pulses(ctx.editor.doc, gap=beatfx.FLASH_GAP)
    assert np.diff(ts).min() >= 0.33


def test_detecta_sozinho_e_avisa_sem_musica(ctx, song, tmp_path):  # noqa: F811
    v = ctx.media.import_file(str(make_video(tmp_path / "v.mp4", 6)))
    ctx.media.wait_ready(20)
    t.add_video_clip(v["id"], start=0)
    aud = [c for tr in ctx.editor.doc["tracks"] for c in tr["clips"] if c["kind"] == "audio"]
    if not aud and not (ctx.editor.doc["assets"][v["id"]].get("has_audio")):
        with pytest.raises(ValueError, match="música"):
            t.add_beat_effect(["zoom"])
    t.add_audio(song[0]["id"], start=0, source_out=6)
    r = t.add_beat_effect(["shake", "glitch"], intensity=1.5)
    assert r["beats_in_part"] >= 8 and len(r["applied"]) == 2
    with pytest.raises(ValueError):
        ctx.editor.add_effect(r["applied"][0]["clip_id"], "beat_zoom", {"band": "nada"})


def test_exporta_igual_a_previa(ctx, proj, tmp_path):
    from lobo.media.decoder import VideoReader
    cid, shot = proj
    t.add_beat_effect(["zoom", "warp"], start=1.5)
    out = tmp_path / "ritmo.mp4"
    j = t.export_video(str(out), hardware="off")
    s = {}
    for _ in range(4):
        s = t.get_export_status(j["job_id"], 25)
        if s["status"] not in ("running", "queued"):
            break
    assert out.exists(), s
    r = VideoReader(str(out))
    for at in (2 + 2.5 / 30, 2.8 + .5 / 30):
        a = cv2.resize(np.asarray(r.get(at, 640, 360))[:, :, :3], (640, 360)).astype(int)
        b = shot(int(at * 30) / 30)
        b = cv2.resize(b[:, :, :3].astype(np.uint8), (640, 360)).astype(int)
        assert np.abs(a - b).mean() < 6


@pytest.mark.parametrize("kind", ["beat_warp", "beat_bulge", "beat_glitch"])
def test_imagem_sem_fundo_nao_ganha_sujeira_nas_bordas(kind):
    a = np.zeros((200, 200), np.uint8)
    cv2.circle(a, (100, 100), 60, 255, -1)
    img = cv2.merge([a // 2, a // 3, a, a])
    before = img.copy()
    out = beatfx.distort(img, kind, {"env": 1.0, "n": 3, "age": 0.05, "x": 0.1, "amount": 0.7}, False)
    assert (img == before).all() and (out != img).any()
    assert (out[:, :, :3].max(axis=2) <= out[:, :, 3].astype(int) + 1).all()
