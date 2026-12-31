"""FFmpeg e FFprobe diretos para a IA (só com permissão) e partes para o usuário verificar."""
import time

import pytest

from conftest import make_video
from lobo import ffmpeg_cli as fc
from lobo.core.editor import EditorError
from lobo.mcpserver import tools as t

has = pytest.mark.skipif(not (fc.find() and fc.find("ffprobe")), reason="sem ffmpeg neste PC")


@pytest.fixture
def on(ctx):
    ctx.settings.set(fc.SETTING, True)
    yield ctx
    ctx.settings.set(fc.SETTING, False)


@pytest.fixture
def vid(ctx, tmp_path):
    a = ctx.media.import_file(str(make_video(tmp_path / "vídeo d'água.mp4", 2)))
    ctx.media.wait_ready(20)
    return a["id"]


def test_desligado_por_padrao_e_a_ia_nao_liga(ctx, vid):
    from lobo.config import DEFAULTS
    assert DEFAULTS[fc.SETTING] is False
    for f in (lambda: t.run_ffmpeg(["-i", f"{{{vid}}}"], "a.mp4"), lambda: t.run_ffprobe([f"{{{vid}}}"])):
        with pytest.raises(EditorError, match="não liberou"):
            f()


@pytest.mark.parametrize("args", [
    ["-i", "https://exemplo.com/a.mp4"], ["-i", "http:exemplo.com/a"], ["-i", "tcp://1.2.3.4:80"], ["-i", "concat:a.mp4|http://x/y"],
    ["-f", "gdigrab", "-i", "desktop"], ["-f", "dshow", "-i", "audio=Microfone"], ["-f", "lavfi", "-i", "ddagrab"],
    ["-f", "lavfi", "-i", "movie=x:f=dshow"], ["-i", "roteiro.vpy"], ["-f", "lavfi", "-i", "movie=a.avs"],
    ["-i", "a.mp4", "C:\\Users\\x\\b.mp4"], ["-i", "a.mp4", "-vn", "b.mp3"], ["-i", "a.mp4", "-passlogfile", "C:\\x\\log"],
    ["-i", "a.mp4", "-attach", "/etc/passwd"], ["-i", "a.mp4", "-segment_list", "..\\..\\x.txt"],
    ["-i", "a.mp4", "-vf", "metadata=print:file='C\\:/Users/x/doc.txt'"], ["-i", "a.mp4", "-lavfi", "ssim=stats_file=../../x.log"],
    ["-i", "a.mp4", "-vf", "frei0r=filter_name=x"], ["-report"], ["-i", "a.mp4", "-progress", "x"], ["-i", "a.mp4", "-/vf", "x.txt"],
    ["-protocol_whitelist", "http", "-i", "a.m3u8"], ["-i", "a.mp4", "-f", "tee"], ["-i", "a.mp4", "-filter_complex_script", "x"],
    ["-i", "-"], ["-i", "a.mp4", "-f"],
])
def test_o_que_nao_pode(args):
    with pytest.raises(EditorError):
        fc.check(args)


@pytest.mark.parametrize("args", [
    ["-ss", "00:00:01", "-i", "C:\\Users\\zé\\a b.mp4", "-map", "0:v:0", "-c:v", "libx264", "-crf", "20", "-an"],
    ["-i", "a.mp4", "-vf", "subtitles=a.srt:force_style='FontSize=20',drawtext=fontfile='C\\:/Windows/Fonts/arial.ttf':text=oi"],
    ["-i", "a.mp4", "-vf", "vidstabdetect=result=mov.trf"], ["-f", "lavfi", "-i", "testsrc=d=1:s=64x64"],
    ["-i", "a.mp4", "-metadata", "comment=16:9 / teste", "-aspect", "16:9"], ["-i", "a.wav", "-af", "aresample=async=1:first_pts=0"],
])
def test_o_que_pode(args):
    out = fc.check(args)
    assert [a for a in out if a in args] and out.count("-protocol_whitelist") == args.count("-i")


@pytest.mark.parametrize("n", ["../a.mp4", "C:\\a.mp4", "a.exe", "a.bat", "sem", ".mp4", "a|b.mp4", "pipe:1"])
def test_nome_de_saida(n):
    with pytest.raises(EditorError):
        fc.clean_output(n)


@has
def test_cria_importa_e_nunca_substitui(on, vid, tmp_path):
    r = t.run_ffmpeg(["ffmpeg", "-y", "-i", f"{{{vid}}}", "-vf", "hflip,scale=160:-2", "-c:a", "copy"], "virado.mp4", name="Virado")
    a = on.editor.asset(r["assets"][0]["asset_id"])
    assert a["name"] == "Virado" and a["width"] == 160 and abs(a["duration"] - 2) < .2 and a["path"].startswith("assets/generated/ffmpeg_")
    fs = [t.run_ffmpeg(["-i", f"{{{vid}}}", "-t", "0.5"], "x.mp3", save_to="downloads", import_result=False)["files"][0]["path"] for _ in range(2)]
    assert fs[0] != fs[1] and fs[1].endswith("x (2).mp3") and str(on.settings.export_dir) in fs[0]
    r = t.run_ffmpeg(["-i", f"{{{vid}}}", "-vf", "fps=2"], "q_%02d.png", import_result=False)
    assert r["files_total"] >= 3


@has
def test_caminho_dentro_do_filtro_analise_e_erro(on, vid):
    for q in ("'", ""):                                                        # espaço, acento e apóstrofo no nome, com e sem aspas
        r = t.run_ffmpeg(["-f", "lavfi", "-i", f"movie={q}{{{vid}}}{q}", "-frames:v", "1"], "m.png")
        assert r["assets"][0]["kind"] == "image"
    r = t.run_ffmpeg(["-i", f"{{{vid}}}", "-af", "volumedetect"])
    assert "mean_volume" in r["log"] and "files" not in r
    g = on.projects.folder / "assets" / "generated"
    n = len(list(g.iterdir()))
    with pytest.raises(EditorError, match="falhou"):
        t.run_ffmpeg(["-i", f"{{{vid}}}", "-vf", "filtro_que_nao_existe"], "z.mp4")
    assert len(list(g.iterdir())) == n                                        # não deixa sobras


@has
def test_ffprobe(on, vid):
    import json
    r = t.run_ffprobe(["-v", "error", "-show_streams", "-of", "json", f"{{{vid}}}"])
    assert json.loads(r["output"])["streams"][0]["width"] == 320
    with pytest.raises(EditorError):
        t.run_ffprobe(["-show_format", "https://exemplo.com/a.mp4"])


@has
def test_cancelar_para_o_processo(on, vid):
    j = on.ffmpeg.run(["-re", "-f", "lavfi", "-i", "testsrc=d=60"], "longo.mp4")
    end = time.time() + 10
    while not j._proc and time.time() < end:
        time.sleep(.05)
    time.sleep(.5)
    on.jobs.cancel(j.id)
    while not j.ended and time.time() < end:
        time.sleep(.05)
    assert j.status == "cancelled" and not list((on.projects.folder / "assets" / "generated").glob("ffmpeg_*/longo.mp4"))


# ------------------------------------------------------------ verificação pelo usuário
def test_pedido_resposta_e_novo_pedido(ctx, vid):
    t.add_video_clip(vid, start=0)
    P = t.ReviewPart
    r = t.request_review([P(start=1, end=9, message="O corte ficou bom?"), P(start=0, end="0:00.5", message="Som alto?")])["reviews"]
    assert r[0]["end"] == pytest.approx(2, abs=.1)                              # não passa do fim do vídeo
    a, b = r[0]["review_id"], r[1]["review_id"]
    assert t.get_editor_status()["reviews"]["waiting_for_user"] == 2
    ctx.editor.answer_review(a, False, "mais lento")
    ctx.editor.answer_review(b, True)
    g = {x["review_id"]: x for x in t.get_reviews()["reviews"]}
    assert g[a]["status"] == "mudar" and g[a]["user_answer"] == "mais lento" and g[b]["status"] == "aprovado"
    assert t.get_editor_status()["reviews"]["changes_requested"][0]["review_id"] == a
    assert t.request_review([P(start=1, end=2, message="E agora?", review_id=a)])["reviews"][0]["status"] == "pendente"
    assert len(t.get_reviews()["reviews"]) == 2
    ctx.projects.save()
    assert t.remove_reviews()["removed"] == 2
    ctx.editor.undo()
    assert len(ctx.editor.doc["reviews"]) == 2
    with pytest.raises(EditorError):
        t.request_review([P(start=50, end=60, message="x")])


def test_projeto_antigo_sem_a_lista_continua_abrindo(ctx, vid):
    t.add_video_clip(vid, start=0)
    d = dict(ctx.editor.doc)
    d.pop("reviews")
    ctx.editor.doc = d
    assert t.get_reviews()["reviews"] == []
    t.request_review([t.ReviewPart(start=0, end=1, message="ok?")])
    assert len(ctx.editor.doc["reviews"]) == 1


def test_ver_so_a_parte_para_no_fim(ctx, vid, monkeypatch):
    from lobo import player
    monkeypatch.setattr(player.AudioOut, "start", lambda self: False)
    t.add_video_clip(vid, start=0)
    ctx.player.play_range(0.3, 0.8)
    end = time.time() + 5
    while ctx.player.playing and time.time() < end:
        time.sleep(.01)
    assert not ctx.player.playing and ctx.player.pos == pytest.approx(0.8, abs=.02) and ctx.player.until is None
    ctx.player.play()                                                           # depois disso, toca normal
    time.sleep(.4)
    assert ctx.player.playing and ctx.player.pos > 0.9
    ctx.player.pause()
