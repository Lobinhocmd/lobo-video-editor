"""Regras de licença, download para o projeto (sem internet) e fundo automático."""
import json
import wave

import numpy as np
import pytest

from conftest import ROOT, make_video
from lobo.core.model import backdrop_active, migrate
from lobo.render.compositor import Compositor, qimage_array
from lobo.workers import youtube as wk
from lobo.youtube_rules import allowed, classify, video_url


@pytest.mark.parametrize("info,audio,want", [
    ({"license": "Creative Commons Attribution license (reuse allowed)"}, True, "creative_commons"),
    ({"title": "Chill Beat [No Copyright Music]"}, True, "declarada_livre"),
    ({"title": "Música sem direitos autorais"}, True, "declarada_livre"),
    ({"title": "Whoosh", "description": "This sound is royalty free"}, True, "declarada_livre"),
    ({"title": "Artista - Sucesso (Official Video)", "description": "℗ 2024 Gravadora"}, True, "protegido"),
    ({"title": "Sucesso", "description": "No copyright infringement intended. I don't own this song"}, True, "protegido"),
    ({"title": "Hit", "description": "Não possuo os direitos autorais desta música"}, True, "protegido"),
    ({"title": "Meu vlog", "description": "Music: Song by X, no copyright music"}, False, "protegido"),      # fala da música, não do vídeo
    ({"title": "Hit", "description": "feel free to use the timestamps"}, True, "protegido")])
def test_classifica_a_licenca(info, audio, want):
    assert classify(info, audio) == want


def test_regra_do_usuario_manda():
    assert [allowed("protegido", p, a) for p in ("livre", "perguntar", "liberado") for a in (False, True)] == [False, False, False, True, True, True]
    assert all(allowed("creative_commons", p, False) for p in ("livre", "perguntar", "liberado"))


def test_so_aceita_link_de_video_do_youtube():
    w = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    for u in ("https://youtu.be/dQw4w9WgXcQ?t=3", "youtube.com/shorts/dQw4w9WgXcQ", w + "&list=PLabc", "https://music.youtube.com/watch?v=dQw4w9WgXcQ"):
        assert video_url(u) == w
    for u in ("https://exemplo.com/watch?v=dQw4w9WgXcQ", "file:///c:/x", "https://www.youtube.com/@canal", "https://youtube.com.mal.com/watch?v=dQw4w9WgXcQ"):
        with pytest.raises(ValueError):
            video_url(u)


@pytest.fixture
def fake(ctx, media, monkeypatch):
    """Troca o processo do YouTube por um que devolve um arquivo local."""
    seen = []

    def run(job, cmd, payload, ev):
        seen.append(payload)
        src = {"site": "YouTube", "url": payload["url"], "title": "Som: teste/1", "channel": "Canal", "license": fake_license[0],
               "license_text": "x", "duration": 4}
        if src["license"] == "protegido" and not payload["allow_protected"]:
            return {"blocked": True, "source": src}
        from pathlib import Path
        import shutil
        d = Path(payload["temp_dir"])
        d.mkdir(parents=True)
        shutil.copy(media["video"], d / "a.mp4")
        return {"file": str(d / "a.mp4"), "source": src}
    fake_license = ["creative_commons"]
    monkeypatch.setattr(ctx.jobs, "run_worker", run)
    yield fake_license, seen
    ctx.settings.set("youtube_policy", "perguntar")


U = "https://youtu.be/dQw4w9WgXcQ"


def test_download_entra_na_biblioteca_com_credito(ctx, fake):
    from lobo.mcpserver import tools as t
    r = t.download_youtube(U)
    a = ctx.editor.doc["assets"][r["asset_id"]]
    assert a["kind"] == "audio" and a["storage"] == "projeto" and (ctx.projects.folder / a["path"]).exists()
    assert not list((ctx.projects.folder / "cache").glob("yt_*"))
    assert t.get_media_credits()["items"] == []
    t.add_audio(r["asset_id"])
    c = t.get_media_credits()["text"]
    assert "Canal" in c and "youtube.com/watch?v=dQw4w9WgXcQ" in c and "creativecommons.org" in c
    with pytest.raises(ValueError, match="já está na biblioteca"):
        t.download_youtube(U)
    ctx.projects.save()
    assert json.loads((ctx.projects.folder / "project.json").read_text("utf-8"))["assets"][a["id"]]["source"]["license"] == "creative_commons"


def test_protegido_so_com_autorizacao(ctx, fake):
    from lobo.mcpserver import tools as t
    fake[0][0] = "protegido"
    with pytest.raises(ValueError, match="direitos autorais.*user_allowed_copyright"):
        t.download_youtube(U)
    assert not ctx.editor.doc["assets"]
    ctx.settings.set("youtube_policy", "livre")
    with pytest.raises(ValueError, match="só permite conteúdo livre"):
        t.download_youtube(U, user_allowed_copyright=True)
    ctx.settings.set("youtube_policy", "perguntar")
    a = ctx.editor.require()["assets"]
    r = t.download_youtube(U, "video", user_allowed_copyright=True)
    a = ctx.editor.doc["assets"][r["asset_id"]]
    assert a["kind"] == "video" and a["source"]["authorized_by_user"]
    ctx.editor.remove_asset(a["id"], True)
    ctx.settings.set("youtube_policy", "liberado")
    assert t.download_youtube(U)["license"] == "protegido"


def test_junta_imagem_e_som_sem_recodificar(tmp_path):
    from lobo.media.probe import probe
    v, a = make_video(tmp_path / "v.mp4", 3, audio=False), make_video(tmp_path / "a.mp4", 3)
    wk._mux(v, a, tmp_path / "f.mp4")
    p = probe(tmp_path / "f.mp4")
    assert p["has_video"] and p["has_audio"] and abs(p["duration"] - 3) < 0.1 and p["codec"] == "h264"


@pytest.mark.parametrize("kind", ["audio", "video"])
def test_download_completo_com_o_yt_dlp_de_verdade(tmp_path, monkeypatch, kind):
    """Só a consulta ao YouTube é trocada; formatos, transferência e junção são os reais, de um servidor local."""
    import functools
    import http.server
    import threading

    import yt_dlp
    from lobo.media.probe import probe
    srv = tmp_path / "srv"
    srv.mkdir()
    make_video(srv / "v360.mp4", 3, w=640, h=360, audio=False)
    make_video(srv / "v1080.mp4", 3, w=1920, h=1080, audio=False)
    make_video(srv / "a.m4a.mp4", 3, w=64, h=64)
    import av
    with av.open(str(srv / "a.m4a.mp4")) as i, av.open(str(srv / "a.m4a"), "w", format="ipod") as o:
        s = o.add_stream_from_template(i.streams.audio[0])
        for p in i.demux(i.streams.audio[0]):
            if p.dts is not None:
                p.stream = s
                o.mux(p)

    class H(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a): pass
    h = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(H, directory=str(srv)))
    threading.Thread(target=h.serve_forever, daemon=True).start()
    b = f"http://127.0.0.1:{h.server_port}/"
    calls = []

    def extract(self, url, download=True, process=True, **k):
        calls.append(url)
        return {"id": "dQw4w9WgXcQ", "title": "Ondas / mar: teste?", "channel": "Canal", "license": "Creative Commons Attribution license (reuse allowed)",
                "duration": 3, "extractor": "youtube", "extractor_key": "Youtube", "webpage_url": url, "formats": [
                    {"format_id": "140", "url": b + "a.m4a", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 128, "protocol": "http"},
                    {"format_id": "134", "url": b + "v360.mp4", "ext": "mp4", "vcodec": "avc1.4d", "acodec": "none", "width": 640, "height": 360, "protocol": "http"},
                    {"format_id": "137", "url": b + "v1080.mp4", "ext": "mp4", "vcodec": "avc1.64", "acodec": "none", "width": 1920, "height": 1080, "protocol": "http"}]}
    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", extract)
    monkeypatch.setattr(wk, "_runtime", lambda j: {})
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    r = wk.download({"url": U, "type": kind, "max_height": 480, "temp_dir": str(tmp_path / "t"), "tools_dir": str(tmp_path / "x")})
    h.shutdown()
    p = probe(r["file"])
    assert len(calls) == 1 and r["source"]["license"] == "creative_commons" and p["has_audio"] and abs(p["duration"] - 3) < 0.15
    assert p["kind"] == kind and (kind == "audio" or (p["height"] == 360 and p["codec"] == "h264"))


def test_yt_dlp_mais_novo_substitui_o_embutido(tmp_path):
    """A atualização baixada precisa valer mesmo com uma versão já embutida no programa."""
    import subprocess
    import sys
    d = tmp_path / "yt-dlp-9999.1.1"
    for n in ("yt_dlp", "yt_dlp_ejs"):
        (d / n).mkdir(parents=True)
        (d / n / "__init__.py").write_text("from .sub import V\n")
        (d / n / "sub.py").write_text("V = 'nova'\n")
    code = f"from lobo.workers.youtube import _use_newest as u; u({{'tools_dir': {str(tmp_path)!r}}}); import yt_dlp; print(getattr(yt_dlp, 'V', 'embutida'))"
    run = lambda: subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    assert run() == "embutida"                      # sem o marcador .ok, a instalação ficou incompleta
    (d / ".ok").write_text("x")
    assert run() == "nova"
    (d / "yt_dlp" / "sub.py").write_text("import modulo_que_nao_existe\n")
    assert run() == "embutida"


def test_limite_do_youtube_e_respeitado(ctx, monkeypatch):
    """Depois de um 'não é um robô', o editor não insiste nem tenta outro caminho."""
    from lobo.mcpserver import tools as t
    from lobo.youtube_rules import LIMITED
    e = Exception("ERROR: [youtube] x: Sign in to confirm you\u2019re not a bot. Use --cookies")
    assert wk._friendly(e) == LIMITED and not wk._maybe_outdated(e)
    assert wk._maybe_outdated(Exception("ERROR: nsig extraction failed"))
    n = []

    def run(*a):
        n.append(1)
        raise RuntimeError(LIMITED)
    monkeypatch.setattr(ctx.jobs, "run_worker", run)
    for _ in range(3):
        with pytest.raises(ValueError, match="Não insista agora"):
            t.download_youtube(U)
    assert len(n) == 1
    ctx.youtube._limited_until = 0.0


def test_selo_livre_em_obra_dos_outros_vai_para_o_fim(monkeypatch):
    from lobo.youtube_rules import doubtful
    assert doubtful("The Godfather Part III Soundtrack") and doubtful("Bohemian Rhapsody - Queen [Solo]")
    assert not doubtful("'Ignis' [Epic Cinematic CC-BY] - Scott Buckley") and not doubtful("lukrembo - castle")
    T = ["Godfather Soundtrack", "lukrembo - castle", "Chill [No Copyright]"]

    class Y:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def extract_info(self, u, download):
            return {"entries": [{"id": f"{i:011d}", "title": x, "duration": 100, "channel": "c"} for i, x in enumerate(T)]}
    monkeypatch.setattr(wk, "_ydl", lambda *a, **k: Y())
    r = wk.search({"query": "x", "kind": "music", "limit": 5})["results"]
    assert [x["title"] for x in r] == T[::-1] and "warning" in r[-1] and "warning" not in r[0]


def test_filtros_da_busca():
    assert wk._filter(True) == "EgQQATAB" and wk._filter(True, 1) == "EgYQARgBMAE%3D" and wk._filter(False, 1) == "EgQQARgB"


def test_ouvir_antes_reaproveita_o_som_e_mantem_a_regra(ctx, fake):
    import time
    from lobo.mcpserver import tools as t
    fake[0][0] = "protegido"

    def wait(j):
        while not j.ended:
            time.sleep(0.02)
        return j
    j = wait(ctx.youtube.preview(U))
    assert j.status == "done" and j.result["source"]["license"] == "protegido"
    assert not ctx.editor.doc["assets"] and str(ctx.projects.folder) not in j.result["file"]      # não entra no projeto
    with pytest.raises(ValueError, match="direitos autorais"):                                    # ouvir não é autorizar
        t.download_youtube(U)
    r = t.download_youtube(U, user_allowed_copyright=True)
    assert ctx.editor.doc["assets"][r["asset_id"]]["kind"] == "audio" and len(fake[1]) == 1       # um pedido só ao YouTube
    from pathlib import Path
    assert Path(j.result["file"]).exists()                                                        # ainda dá para ouvir
    ctx.youtube.close()
    assert not Path(j.result["file"]).exists()


def test_previa_toca_pausa_e_pula(ctx, song, monkeypatch):
    """Saída de som falsa: confere as amostras entregues, sem placa de som."""
    import time

    from lobo import player
    got = []

    def start(self):
        self.stream = type("S", (), {"latency": 0.0, "abort": lambda s: None, "close": lambda s: None})()
        self.played, self._stamp = 0, (0, 0.0)
        return True
    monkeypatch.setattr(player.AudioOut, "start", start)
    p = player.Listener(ctx.player)
    p.load(str(song))
    assert abs(p.duration - 4) < 0.05

    def pump(sec):
        out = np.zeros((player.BLOCK, 2), np.float32)
        end = time.time() + 3
        n = 0
        while n < sec * 48000 and time.time() < end:
            if p.out.q:
                p.out._cb(out, player.BLOCK, None, None)
                got.append(out.copy())
                n += player.BLOCK
            elif p._done:
                break
            else:
                time.sleep(0.002)
    assert p.play()
    pump(1.0)
    assert np.abs(np.concatenate(got)).max() < 0.01                 # os 2 primeiros segundos são silêncio
    p.pause()
    assert not p.playing and 0.9 < p.pos < 1.15
    got.clear()
    p.seek(2.5)
    p.play()
    pump(9)
    x = np.concatenate(got)
    assert np.abs(x[:4800]).max() > 0.2 and abs(len(x) / 48000 - 1.5) < 0.15
    assert p.poll() is False and p.pos == 0.0


def test_resultado_sem_relacao_nao_fica_no_topo(monkeypatch):
    rows = {True: [("TO YOU, YOUR CHRISTMAS GIFT! Dog Begging For Belly Rubs", "Nathaniel"), ("VENTO 2.0 TDI 0-100Km/h", "Carros")],
            False: [("Strong Wind Sound Effect No Copyright", "Audio Wind"), ("Efeito Sonoro de Vento", "Games")]}

    class Y:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def extract_info(self, u, download):
            cc = "EgYQARgBMAE" in u
            return {"entries": [{"id": f"{int(cc)}{i:010d}", "title": a, "duration": 10, "channel": b} for i, (a, b) in enumerate(rows[cc])]}
    monkeypatch.setattr(wk, "_ydl", lambda *a, **k: Y())
    for inc in (True, False):
        r = wk.search({"query": "vento", "kind": "sfx", "limit": 15, "include_protected": inc})["results"]
        assert r[0]["title"].startswith("Strong Wind") and not any("Dog" in x["title"] for x in r)
        assert r[-1]["title"].startswith("VENTO 2.0")                 # tem a palavra, mas não é efeito sonoro


# ------------------------------------------------------------ fundo automático
@pytest.fixture
def song(tmp_path):
    t = np.arange(48000 * 4) / 48000
    s = (np.sin(2 * np.pi * 440 * t) * (t > 2) * 12000).astype("<i2")
    f = tmp_path / "musica.wav"
    with wave.open(str(f), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(48000), w.writeframes(s.tobytes())
    return f


def test_fundo_aparece_so_quando_nao_ha_video(ctx, media, song):
    ed = ctx.editor
    ctx.projects.create("Só som", 640, 360, 30)
    assert not backdrop_active(ed.doc)                                   # timeline vazia
    ed.add_media_clip(ctx.media.import_file(str(song))["id"], 0)
    assert backdrop_active(ed.doc)
    im = ed.add_media_clip(ctx.media.import_file(str(media["image"]))["id"], 0)      # logo pequeno não conta
    assert backdrop_active(ed.doc)
    ed.set_properties(im["clip_id"], {"scale": 8})
    assert not backdrop_active(ed.doc)
    ed.undo()
    v = ed.add_media_clip(ctx.media.import_file(str(media["video"]))["id"], 0)
    assert not backdrop_active(ed.doc)
    ed.remove_clips([v["clip_id"]])
    assert backdrop_active(ed.doc)
    ed.set_project_settings(background="#ff0000")                          # escolheu uma cor lisa
    assert not backdrop_active(ed.doc)


def test_barras_acompanham_o_som_e_sao_iguais_na_exportacao(ctx, song):
    ctx.projects.create("Só som", 640, 360, 30)
    ctx.editor.add_media_clip(ctx.media.import_file(str(song))["id"], 0)
    assert ctx.media.wait_ready(20)
    c = Compositor(ctx.projects.folder)
    c.store = ctx.media.store
    d = ctx.editor.doc

    def low(t):
        return qimage_array(c.render(d, t, 640, 360))[:, :, :3].astype(int)
    ctx.editor.set_backdrop(visualizer="none")
    n = ctx.editor.doc
    quiet, loud = [np.abs(low(t) - qimage_array(c.render(n, t, 640, 360))[:, :, :3])[250:].max() for t in (1.0, 3.0)]
    assert quiet == 0 and loud > 40
    assert np.array_equal(low(3.0), low(3.0))
    c.close()


def test_projeto_antigo_continua_sem_fundo(ctx):
    d = json.loads(json.dumps(ctx.editor.doc))
    del d["settings"]["backdrop"]
    assert migrate(d)["settings"]["backdrop"]["mode"] == "off"
