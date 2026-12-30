"""Assistir a um vídeo por partes, montar trechos e tirar fundo de imagem."""
import json
import shutil
import wave
from pathlib import Path

import cv2
import numpy as np
import pytest

from conftest import frame_no, make_video
from lobo.media import inspect
from lobo.workers import cutout
from lobo.workers.youtube import parse_json3


@pytest.fixture
def tools(ctx, monkeypatch):
    from lobo.mcpserver import tools as t
    return t


@pytest.fixture
def ears(ctx, monkeypatch):
    """Reconhecimento de fala falso: uma frase a cada 2 s, com o tempo do trecho pedido."""
    calls = []

    def run(job, cmd, p, ev):
        assert cmd == "transcribe"
        a, b = p["start"], p["end"]
        calls.append((round(a, 2), round(b, 2)))
        t, n = a, 0
        while t < b - 0.5:
            ev({"event": "segment", "segment": {"i": n, "start": round(t, 3), "end": round(min(t + 1.8, b), 3), "text": f"fala {t:.1f}"}, "p": 0.5})
            t, n = t + 2, n + 1
        return {"language": "pt", "segments": n}
    monkeypatch.setattr(ctx.jobs, "run_worker", run)
    return calls


@pytest.fixture
def longv(ctx, tmp_path):
    v = make_video(tmp_path / "longo.mp4", 30)
    a = ctx.media.import_file(str(v))
    assert ctx.media.wait_ready(30)
    return a


def test_assistir_ouve_so_o_trecho_e_lembra(ctx, tools, longv, ears):
    r = tools.watch_media(longv["id"], start=5, end=11, frames=4)
    info = r[0]
    assert len(r) == 2 and [round(x, 2) for x in info["frame_times"]] == [5.75, 7.25, 8.75, 10.25]
    assert ears == [(4.4, 11.6)] and info["speech"] and info["speech"][0].startswith("[00:04.4")
    tools.watch_media(longv["id"], start=6, end=10, frames=0)               # já ouvido
    assert len(ears) == 1
    info = tools.watch_media(longv["id"], start=9, end="00:20", frames=0)[0]   # só o pedaço que falta
    assert ears[1][0] == 11.0 and ears[1][1] == 20.6 and len(ctx.editor.doc["transcriptions"]) == 1
    d = ctx.transcripts.get(info["transcription_id"])
    st = [s["start"] for s in d["segments"]]
    assert st == sorted(st) and [s["i"] for s in d["segments"]] == list(range(len(st))) and d["ranges"] == [[4.4, 20.6]]
    assert not ctx.editor.doc["tracks"][0]["clips"]                        # assistir não mexe na timeline


def test_transcricao_completa_vale_mais_que_trechos(ctx, tools, longv, ears):
    tools.watch_media(longv["id"], start=0, end=4, frames=0)
    full = {"id": "transc_full", "name": "x", "source": "asset", "asset_id": longv["id"], "model": "base", "language": "pt",
            "segments": [{"i": 0, "start": 1, "end": 2, "text": "completa"}], "created": "", "status": "done"}
    ctx.transcripts._store(ctx.projects.folder, full)
    tools.watch_media(longv["id"], start=0, end=2, frames=0)
    assert tools.watch_media(longv["id"], frames=0)[0]["speech"] == ["[00:01.0–00:02.0] completa"] and len(ears) == 1
    assert ctx.transcripts.get()["id"] == "transc_full"


def test_trecho_longo_nao_trava(ctx, tools, longv, ears, monkeypatch):
    ctx.editor.doc["assets"][longv["id"]]["duration"] = 3600.0
    r = tools.watch_media(longv["id"], frames=0)[0]
    assert "5 minutos" in r["speech_note"] and not ears


def test_legendas_do_youtube_viram_falas_na_hora(ctx, tools, longv, ears):
    j = {"events": [{"tStartMs": 0, "dDurationMs": 100, "id": 1},
                    {"tStartMs": 1000, "dDurationMs": 5000, "segs": [{"utf8": "olha"}, {"utf8": " essa", "tOffsetMs": 400}, {"utf8": " lata", "tOffsetMs": 900}]},
                    {"tStartMs": 3000, "dDurationMs": 10, "aAppend": 1, "segs": [{"utf8": "\n"}]},
                    {"tStartMs": 3500, "dDurationMs": 2000, "segs": [{"utf8": "amassou\ntudo"}]}]}
    s = parse_json3(j)
    assert [(x["start"], x["end"], x["text"]) for x in s] == [(1.0, 3.5, "olha essa lata"), (3.5, 5.5, "amassou tudo")]
    assert s[0]["words"][1][:3] == [1.4, 1.9, " essa"] and "words" not in s[1]
    ctx.transcripts.store_captions(longv, s, "pt", True)
    r = tools.watch_media(longv["id"], frames=0)[0]
    assert r["speech"][0] == "[00:01.0–00:03.5] olha essa lata" and "YouTube" in r["speech_source"] and not ears
    tools.watch_media(longv["id"], start=0, end=5, frames=0, accurate=True)
    assert ears == [(0.0, 5.6)]
    ctx.projects.save()


def test_monta_trechos_de_uma_vez(ctx, tools, longv, comp=None):
    n = len(ctx.editor.doc["tracks"])
    P = tools.Part
    r = tools.add_video_parts([P(start=2, end=3), P(start="00:10", end=12, speed=2), P(start=20, end=20.5, name="Final")], longv["id"], fit="cover")
    assert [(c["start"], c["duration"], c["source"]) for c in r["clips"]] == [(0, 1, [2, 3]), (1, 1, [10, 12]), (2, 0.5, [20, 20.5])]
    from lobo.render.compositor import Compositor, qimage_array
    c = Compositor(ctx.projects.folder)
    for t, src in ((0.5, 2.5), (1.5, 11.0), (2.2, 20.2)):
        assert abs(frame_no(qimage_array(c.render(ctx.editor.doc, t + 1e-4, 640, 360))) - src * 30 % 1024) <= 1
    c.close()
    ctx.editor.undo()                                                    # um passo só
    assert not any(t["clips"] for t in ctx.editor.doc["tracks"]) and len(ctx.editor.doc["tracks"]) == n
    with pytest.raises(ValueError, match="Trecho 2"):
        tools.add_video_parts([P(start=1, end=2), P(start=50, end=60)], longv["id"])
    assert not any(t["clips"] for t in ctx.editor.doc["tracks"])          # tudo ou nada


def test_acha_impactos_e_trocas_de_cena(tmp_path):
    x = np.random.default_rng(1).normal(0, 60, (48000 * 6, 2))
    for t in (1.5, 4.0):
        i = int(t * 48000)
        x[i:i + 9600] += np.random.default_rng(2).normal(0, 9000, (9600, 2))
    m = inspect.loud_moments(x.clip(-32767, 32767).astype(np.int16), 0, 6)
    assert sorted(k["time"] for k in m) == pytest.approx([1.5, 4.0], abs=0.06)
    import av
    f = tmp_path / "c.mp4"
    with av.open(str(f), "w") as c:
        s = c.add_stream("libx264", rate=30)
        s.cctx.width, s.cctx.height, s.cctx.pix_fmt = 160, 90, "yuv420p"
        for i in range(120):
            col = (200, 40, 40) if i < 45 else (40, 40, 200) if i < 90 else (40, 200, 40)
            for p in s.encode(av.VideoFrame.from_ndarray(np.full((90, 160, 3), col, np.uint8), "rgb24")):
                c.mux(p)
        for p in s.encode(None):
            c.mux(p)
    assert inspect.scene_cuts(str(f), 0, 4) == pytest.approx([1.5, 3.0], abs=0.01)
    assert inspect.scene_cuts(str(f), 2, 4) == pytest.approx([3.0], abs=0.01)


def test_lista_videos_do_pc_e_de_outros_projetos(ctx, tools, media, monkeypatch):
    import os
    d = Path(os.environ["LOBO_DOWNLOADS"])
    d.mkdir(parents=True, exist_ok=True)
    (d.parent / "Videos").mkdir(exist_ok=True)
    shutil.copy(media["video"], d.parent / "Videos" / "Viagem.mp4")
    a = ctx.media.import_file(str(media["video"]), "zzz")
    old = ctx.projects.folder
    ctx.projects.create("Outro", 640, 360, 30)
    r = tools.list_media_files(kind="video")
    assert any(f["path"].endswith("Viagem.mp4") for f in r["files"]) and any(str(old) in f["path"] for f in r["files"])
    assert all(f["kind"] == "video" for f in r["files"])
    shutil.rmtree(d.parent / "Videos")


# ------------------------------------------------------------ tirar fundo
@pytest.fixture
def fake_net(ctx, monkeypatch):
    """Roda o recorte de verdade, trocando só a rede: assunto = o que não é verde."""
    def matte(bgr, model, name):
        return (np.abs(bgr.astype(int) - [0, 200, 0]).sum(axis=2) > 60).astype(np.float32)
    monkeypatch.setattr(cutout, "matte", matte)
    monkeypatch.setattr(cutout, "_model", lambda r, n: Path("x"))

    def run(job, cmd, p, ev):
        f = ctx.projects.folder / "cache" / "job.json"
        f.write_text(json.dumps(p), "utf-8")
        got = {}
        monkeypatch.setattr(cutout, "emit", lambda e, **k: got.update(k) if e == "result" else None)
        cutout.main(str(f))
        return got["data"]
    monkeypatch.setattr(ctx.jobs, "run_worker", run)


def test_tira_fundo_e_troca_na_timeline(ctx, tools, fake_net, tmp_path):
    im = np.full((200, 300, 3), (0, 200, 0), np.uint8)
    im[50:150, 100:200] = (30, 30, 220)
    f = tmp_path / "ação.png"
    cv2.imencode(".png", im)[1].tofile(str(f))
    c = tools.add_image_overlay(path=str(f), start=0, x=200, y=100)
    r = tools.remove_image_background(clip_id=c["clip_id"])
    assert len(r) == 2
    _, clip = ctx.editor.clip(c["clip_id"])
    a = ctx.editor.asset(clip["asset_id"])
    out = cv2.imdecode(np.fromfile(ctx.media.path(a), np.uint8), cv2.IMREAD_UNCHANGED)
    assert out.shape == (200, 300, 4) and out[100, 150].tolist() == [30, 30, 220, 255] and out[10, 10, 3] == 0
    assert clip["props"]["x"] == 200 and len(ctx.editor.doc["assets"]) == 2
    ctx.editor.undo()
    assert ctx.editor.asset(ctx.editor.clip(c["clip_id"])[1]["asset_id"])["name"] == "ação.png" and len(ctx.editor.doc["assets"]) == 1
    r = tools.remove_image_background(path=str(f), crop=True)[0]
    assert r["width"] < 120 and r["height"] < 120
    im[:] = (0, 200, 0)
    cv2.imencode(".png", im)[1].tofile(str(tmp_path / "vazia.png"))
    with pytest.raises(ValueError, match="Não encontrei um assunto"):
        tools.remove_image_background(path=str(tmp_path / "vazia.png"))


def test_quadro_de_video_vira_figurinha_sem_fundo(ctx, tools, fake_net, media):
    a = ctx.media.import_file(str(media["video"]))
    with pytest.raises(ValueError, match="informe time"):
        tools.remove_image_background(a["id"])
    r = tools.remove_image_background(a["id"], time=1)[0]
    assert ctx.editor.asset(r["asset_id"])["kind"] == "image"


def test_borda_nao_carrega_a_cor_do_fundo():
    bgr = np.full((60, 60, 3), 255, np.uint8)
    a = np.zeros((60, 60), np.float32)
    bgr[:, :30], a[:, :30] = (20, 20, 200), 1
    bgr[:, 30:32], a[:, 30:32] = (137, 137, 227), 0.5
    out = cutout.clean_edges(bgr, a)
    assert out[30, 10].tolist() == [20, 20, 200] and out[30, 30, 0] < 100
