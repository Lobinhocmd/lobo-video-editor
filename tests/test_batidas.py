"""Detecção de batidas, conferência dos cortes e reprodução lenta."""
import time
import wave

import numpy as np
import pytest

from conftest import make_video
from lobo.core import sync
from lobo.media import beats

SR = 48000


def drums(sec=24, bpm=130.0, quiet=(12, 18)):
    rng = np.random.default_rng(0)
    n, beat = SR * sec, 60 / bpm
    x, t = np.zeros(n), np.arange(n) / SR
    kicks, claps = [], []

    def put(at, s):
        k = int(at * SR)
        seg = x[k:k + len(s)]
        seg += s[:len(seg)]
    tt = np.arange(int(.25 * SR)) / SR
    kick = .7 * np.sin(2 * np.pi * (50 * tt + 3 * (1 - np.exp(-30 * tt)))) * np.exp(-tt * 12)
    for i in range(int(sec / beat) - 1):
        at = 0.13 + i * beat
        if not quiet[0] <= at < quiet[1]:
            put(at, kick)
            kicks.append(at)
        if i % 2:
            put(at, .16 * rng.normal(0, 1, 7200) * np.exp(-np.arange(7200) / SR * 25))
            claps.append(at)
    x += .08 * np.sin(2 * np.pi * 220 * t) * (1 + .3 * np.sin(2.5 * t))
    return (np.clip(x, -1, 1) * 28000).astype(np.int16), kicks, claps


@pytest.fixture
def song(ctx, tmp_path):
    x, k, c = drums()
    f = tmp_path / "musica.wav"
    with wave.open(str(f), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(SR), w.writeframes(x.tobytes())
    a = ctx.media.import_file(str(f))
    assert ctx.media.wait_ready(20)
    return a, k, c


def test_acha_as_pancadas_com_precisao():
    x, kicks, claps = drums()
    r = beats.detect(x[:, None].repeat(2, 1))
    low = np.array([h[0] for h in r["hits"] if h[1] == "grave"])
    assert max(np.abs(low - k).min() for k in kicks) < 0.006                 # todas, com menos de 6 ms de erro
    main = [h for h in r["hits"] if h[3]]
    assert all(min(abs(h[0] - k) for k in kicks + claps) < 0.012 for h in main if h[1] != "agudo")
    hole = [h for h in main if 12.2 < h[0] < 17.8]
    assert hole and all(h[1] != "grave" for h in hole)                       # sem grave, usa as outras faixas
    assert abs(r["bpm"] - 130) <= 1
    few = beats.choose(r["hits"], 0, 24, count=6)
    assert len(few) == 6 and np.diff([h[0] for h in few]).min() > 1


@pytest.mark.parametrize("x", [np.zeros((SR * 3, 2), np.int16), (np.sin(np.arange(SR * 5) * 0.03) * 9000).astype(np.int16)[:, None].repeat(2, 1)])
def test_silencio_e_som_continuo_nao_tem_batida(x):
    assert [h for h in beats.detect(x)["hits"] if 0.2 < h[0] < len(x) / SR - 0.2] == []


def test_tempos_acompanham_corte_e_velocidade(ctx, song):
    from lobo.mcpserver import tools as t
    a, kicks, _ = song
    c = t.add_audio(a["id"], start=2.0, source_in=kicks[4], source_out=kicks[4] + 6)
    r = t.detect_beats(clip_id=c["clip_id"])
    assert r["times_are"] == "timeline" and abs(r["beats"][0]["time"] - 2.0) < 0.01 or abs(r["beats"][0]["time"] - 2.0 - 60 / 130) < 0.01
    ctx.editor.set_speed(c["clip_id"], 2.0)
    r2 = t.detect_beats(asset_id=a["id"], min_gap=0.1)
    d = np.diff([b["time"] for b in r2["beats"] if b["band"] == "grave" and b["strength"] > 60])
    assert abs(np.median(d) - 30 / 130) < 0.01 and abs(r2["bpm_estimate"] - 260) < 3


def test_confere_e_encaixa_os_cortes(ctx, song, tmp_path):
    from lobo.mcpserver import tools as t
    a, kicks, _ = song
    t.add_audio(a["id"], start=0)
    v = ctx.media.import_file(str(make_video(tmp_path / "v.mp4", 20)))
    with pytest.raises(ValueError, match="detect_beats"):
        t.check_beat_sync()
    t.detect_beats(asset_id=a["id"])
    P, b = t.Part, kicks
    # 1º corte na batida; 2º atrasado 100 ms; 3º adiantado 80 ms
    ends = [b[3], b[6] + 0.10, b[9] - 0.08, b[12]]
    ps, s = [], 0.0
    for i, e in enumerate(ends):
        ps.append(P(start=2 + i * 4, end=2 + i * 4 + e - s))
        s = e
    t.add_video_parts(ps, v["id"])
    r = t.check_beat_sync()
    assert [c["ok"] for c in r["cuts"]] == [True, False, False] and [round(c["offset_ms"], -1) for c in r["cuts"][1:]] == [100, -80]
    r = t.check_beat_sync(fix=True)
    assert len(r["moved"]) == 2 and r["on_beat"] == r["total"] == 3
    cs = sorted((c for tr in ctx.editor.doc["tracks"] for c in tr["clips"] if c["kind"] == "video"), key=lambda c: c["start"])
    assert all(abs(x["start"] + x["duration"] - y["start"]) < 1e-3 for x, y in zip(cs, cs[1:]))       # sem buracos
    assert abs(cs[-1]["start"] + cs[-1]["duration"] - b[12]) < 1e-3                                   # o fim não andou
    assert abs(cs[1]["source_in"] - 6) < 0.02 and abs(cs[2]["source_in"] - (10 - 0.10)) < 0.03        # a imagem não escorrega
    ctx.editor.undo()
    assert t.check_beat_sync()["on_beat"] == 1


def test_corte_onde_a_musica_nao_toca_nao_conta(ctx, song, tmp_path):
    from lobo.mcpserver import tools as t
    a, kicks, _ = song
    t.add_audio(a["id"], start=6, source_in=0, source_out=4)
    v = ctx.media.import_file(str(make_video(tmp_path / "v.mp4", 20)))
    t.detect_beats(asset_id=a["id"])
    e = 6 + round(kicks[4] * 30) / 30
    t.add_video_parts([t.Part(start=0, end=2), t.Part(start=3, end=3 + e - 2), t.Part(start=10, end=16), t.Part(start=1, end=2)], v["id"])
    r = t.check_beat_sync(fix=True)
    assert r["on_beat"] == r["total"] == 1 and r["cuts_without_beat_nearby"][0] == 2.0 and len(r["cuts_without_beat_nearby"]) == 2
    assert r["moved"] == []


def test_corte_em_pancada_forte_vizinha_da_principal_esta_certo(ctx, song, tmp_path):
    from lobo.mcpserver import tools as t
    a, _, _ = song
    t.add_audio(a["id"], start=0)
    v = ctx.media.import_file(str(make_video(tmp_path / "v.mp4", 20)))
    ctx.editor.set_beats(a["id"], {"bpm": 103.0, "sensitivity": 0.5, "hits": [
        [1.0, "grave", 81, 1], [1.1, "grave", 80, 0], [3.0, "grave", 90, 1], [3.1, "medio", 30, 0]]})
    t.add_video_parts([t.Part(start=0, end=1.1), t.Part(start=5, end=7), t.Part(start=10, end=12)], v["id"])
    r = t.check_beat_sync()
    assert [(c["beat"], c["ok"]) for c in r["cuts"]] == [(1.1, True), (3.0, False)]                 # a fraca (30) não conta


def test_reproducao_lenta_mantem_som_e_imagem_juntos(ctx, song, monkeypatch):
    from lobo import player
    from lobo.mcpserver import tools as t
    a, kicks, _ = song
    t.add_audio(a["id"], start=0)
    out = []

    def start(self):
        self.q.clear()                                                        # como a saída verdadeira faz ao reiniciar
        self.stream = type("S", (), {"latency": 0.0, "abort": lambda s: None, "close": lambda s: None})()
        self.played, self._stamp = 0, (0, 0.0)
        return True
    monkeypatch.setattr(player.AudioOut, "start", start)
    p = ctx.player
    p.set_rate(0.25)
    p.seek(kicks[3] - 0.2)
    p.play()
    buf = np.zeros((player.BLOCK, 2), np.float32)
    end = time.time() + 5
    while len(out) * player.BLOCK < SR * 2 and time.time() < end:
        if p.audio.q:
            p.audio._cb(buf, player.BLOCK, None, None)
            out.append(buf.copy())
        else:
            time.sleep(0.002)
    pos = p.clock()
    p.pause()
    assert abs(pos - (kicks[3] - 0.2) - 0.5) < 0.05                          # 2 s ouvidos = 0,5 s de vídeo
    x = np.abs(np.concatenate(out)[:, 0])
    hit = np.where(x > 0.35)[0][0] / SR                                       # a pancada soa 4x mais tarde
    assert 0.78 < hit < 0.86
    d = np.abs(np.diff(np.concatenate(out)[:, 0]))
    assert d.max() < 0.12                                                    # sem estalos entre os blocos
    p.set_rate(1.0)
    assert t.playback("pause", speed=0.5)["speed"] == 0.5
    p.set_rate(1.0)
