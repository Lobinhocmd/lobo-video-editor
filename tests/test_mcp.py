"""Servidor MCP, autorização, ponte do Claude Desktop, legendas e configuração."""
import base64
import http.client
import json
import subprocess
import sys
import time

import cv2
import numpy as np
import pytest

from conftest import ROOT, frame_no


class Bridge:
    """Fala com a ponte como o Claude Desktop faz: uma linha JSON por mensagem."""

    def __init__(self):
        self.p = subprocess.Popen([sys.executable, str(ROOT / "lobo_cli.py"), "mcp-bridge"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.n = 0
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "claude-ai", "version": "1"}})

    def rpc(self, method, params=None):
        self.n += 1
        self.p.stdin.write((json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}}) + "\n").encode())
        self.p.stdin.flush()
        while True:
            r = json.loads(self.p.stdout.readline())
            if r.get("id") == self.n:
                assert "error" not in r, r
                return r["result"]

    def call(self, tool, ok=True, **a):
        r = self.rpc("tools/call", {"name": tool, "arguments": a})
        assert bool(r.get("isError")) != ok, r
        t = r["content"][0]["text"]
        self.images = [c for c in r["content"] if c["type"] == "image"]
        return json.loads(t) if ok else t

    def close(self):
        self.p.stdin.close()
        self.p.wait(10)


@pytest.fixture(scope="module")
def br(_ctx):
    b = Bridge()
    yield b
    b.close()


def http_post(port, path="/mcp", host=None, headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **(headers or {})}
    if host:
        h["Host"] = host
    c.request("POST", path, json.dumps(body or {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}), h)
    r = c.getresponse()
    r.read()
    return r.status


def test_so_aceita_quem_tem_a_chave(_ctx):
    s = _ctx.server
    assert http_post(s.port) == 401
    assert http_post(s.port, "/mcp?token=errada") == 401
    assert http_post(s.port, f"/mcp?token={s.token}") == 200
    assert http_post(s.port, headers={"Authorization": f"Bearer {s.token}"}) == 200
    assert http_post(s.port, f"/mcp?token={s.token}", host="site-malicioso.com") == 421
    assert http_post(s.port, f"/mcp?token={s.token}", headers={"Origin": "https://site-malicioso.com"}) == 403


def test_ferramentas_pedidas_existem(br):
    want = """create_project open_project save_project get_project_info list_project_assets get_timeline get_timeline_tracks get_clip_info
    add_video_clip remove_clip split_clip trim_clip move_clip change_clip_duration set_track_order add_image_overlay add_text_overlay set_layer_order
    set_element_position set_element_scale set_element_opacity remove_overlay add_keyframe update_keyframe remove_keyframe animate_position
    animate_opacity animate_scale add_transition set_fade add_video_effect remove_effect add_audio trim_audio set_audio_volume set_audio_fade
    extract_audio get_audio_waveform start_transcription get_transcription_status get_transcription_segment search_transcription export_subtitles
    add_subtitles_to_timeline capture_frame get_video_thumbnail export_video get_export_status cancel_export get_editor_status get_playhead_position
    set_playhead_position get_selected_element get_system_resources""".split()
    ts = {t["name"]: t for t in br.rpc("tools/list")["tools"]}
    assert not set(want) - set(ts)
    assert all(t.get("description") and t["inputSchema"]["type"] == "object" for t in ts.values())


def test_fluxo_completo_pela_ponte(ctx, media, br):
    br.call("create_project", name="Pela IA", width=640, height=360)
    a = br.call("import_media", path=str(media["video"]))
    v = br.call("add_video_clip", asset_id=a["asset_id"])
    br.call("split_clip", clip_id=v["clip_id"], time="00:00:02")
    n = len(ctx.editor.undo_stack)
    i = br.call("add_image_overlay", path=str(media["image"]), start=1, duration=3, x=0, y=0, anchor="top_left", width=50, fade_in=0.2)
    assert i["position"] == [25, 25] and i["size_px"] == [50, 50]
    assert len(ctx.editor.undo_stack) == n + 2, "importar + inserir"
    br.call("animate_position", clip_id=i["clip_id"], start=1.5, to_x=325, speed=150)
    info = br.call("get_clip_info", clip_id=i["clip_id"])
    assert [k["time"] for k in info["keyframes"]["x"]] == [1.5, 3.5]
    br.call("add_text_overlay", text="Olá", start=0, duration=2, animation_in="pop", background_color="#112233")
    assert ctx.hub.snapshot()[-1].client == "Claude Desktop"
    f = br.call("capture_frame", time=3.0, width=640)
    img = cv2.imdecode(np.frombuffer(base64.b64decode(br.images[0]["data"]), np.uint8), 1)
    assert frame_no(img) == 90 and f["width"] == 640
    br.call("get_contact_sheet", count=4)
    assert len(br.images) == 1
    t = br.call("get_timeline")
    assert t["duration"] == 4 and [x["track_id"] for x in t["tracks"]][:3] == ["V3", "V2", "V1"]
    r = br.call("export_video", output="pela ia")
    s = br.call("get_export_status", job_id=r["job_id"], wait_seconds=25)
    while s["status"] in ("queued", "running"):
        s = br.call("get_export_status", job_id=r["job_id"], wait_seconds=25)
    assert s["status"] == "done", s
    assert s["result"]["frames"] == 120
    e = br.call("estimate_export")
    assert e["estimated_seconds"] > 0
    br.call("save_project")


def test_erros_explicam_o_que_fazer(ctx, br):
    assert "get_timeline" in br.call("split_clip", ok=False, clip_id="xxx", time=1)
    assert "video" in br.call("add_track", ok=False, type="zzz")
    assert "Arquivo não encontrado" in br.call("import_media", ok=False, path=str(ROOT / "nada.mp4"))
    assert "vazia" in br.call("export_video", ok=False)
    last = [a for a in ctx.hub.snapshot() if a.tool == "add_track"][-1]
    assert last.status == "error" and "type" in last.error


def test_recursos_do_sistema(br):
    r = br.call("get_system_resources")
    assert r["ram"]["total_gb"] > 1 and r["cpu"]["threads"] >= 1 and r["gpu"] and r["video_encoders"]["h264"]


def test_silencios_e_forma_de_onda(ctx, media, br):
    v = br.call("add_audio", path=str(media["video"]), start=1)
    ctx.media.wait_ready()
    w = br.call("get_audio_waveform", clip_id=v["clip_id"], points=20)
    assert len(w["levels_db"]) == 20 and w["peak_db"] == pytest.approx(-8, abs=1.5) and not w["silences"]


def test_legendas_seguem_os_cortes(ctx, media, br, tmp_path):
    srt = tmp_path / "x.srt"
    srt.write_text("1\n00:00:00,500 --> 00:00:01,000\nPrimeira fala\n\n2\n00:00:02,000 --> 00:00:03,000\nSegunda opção é esta\n", encoding="utf-8")
    a = br.call("import_media", path=str(media["video"]))["asset_id"]
    v = br.call("add_video_clip", asset_id=a, start=10, source_in=1.5)
    br.call("set_clip_speed", clip_id=v["clip_id"], speed=2)
    br.call("import_subtitles", path=str(srt), asset_id=a)
    m = br.call("search_transcription", query="segunda opcao")["matches"]
    assert m[0]["timeline_positions"][0]["time"] == pytest.approx(10.25, abs=0.01)
    r = br.call("add_subtitles_to_timeline")
    assert r["count"] == 1
    c = ctx.editor.clip(r["clip_ids"][0])[1]
    assert c["start"] == pytest.approx(10.25, abs=0.02) and c["duration"] == pytest.approx(0.5, abs=0.02)
    e = br.call("export_subtitles", format="vtt")
    assert "00:00:10.250" in open(e["file"], encoding="utf-8").read()


def test_reiniciar_servidor_e_reconectar(ctx, br):
    ctx.server.restart()
    assert ctx.server.running
    assert br.call("get_editor_status")["project"]["name"] == "Projeto de teste"


def test_config_do_claude_preserva_o_resto(tmp_path):
    from lobo.mcpserver import claude_config as cc
    f = tmp_path / "claude_desktop_config.json"
    orig = {"mcpServers": {"outro": {"command": "x", "args": ["é"]}}, "preferencias": {"a": 1}}
    f.write_text(json.dumps(orig), encoding="utf-8")
    r = cc.install(f)
    d = json.loads(f.read_text(encoding="utf-8"))
    assert d["mcpServers"].pop(cc.NAME) == cc.entry() and d == orig
    assert json.loads(open(r["backup"], encoding="utf-8").read()) == orig and cc.status(f)["current"]
    assert cc.uninstall(f) and json.loads(f.read_text(encoding="utf-8")) == orig
    f.write_text("{ruim", encoding="utf-8")
    with pytest.raises(ValueError):
        cc.install(f)
    assert f.read_text(encoding="utf-8") == "{ruim"


def test_painel_registra_inicio_progresso_e_fim(ctx):
    seen = []
    off = ctx.hub.changed.connect(lambda a, k: seen.append((a.tool, k, a.status)))
    j = ctx.jobs.submit("tarefa_x", "Teste", lambda job: ctx.jobs.progress(job, 0.5, "meio"))
    while not j.ended:
        time.sleep(0.01)
    time.sleep(0.05)
    off()
    s = [x for x in seen if x[0] == "tarefa_x"]
    assert s[0] == ("tarefa_x", "add", "running") and s[-1] == ("tarefa_x", "update", "done")


def test_legendas_cabem_em_video_vertical(ctx, media, br, tmp_path):
    from lobo.render.textdraw import qimage_array
    ctx.projects.create("Vertical", 1080, 1920)
    ctx.editor.set_backdrop(mode="off")
    srt = tmp_path / "v.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:03,500\nEu fiz engenharia reversa do jogo para entender como ele promete que ninguém paga por vantagem e fatura tanto\n", encoding="utf-8")
    br.call("import_subtitles", path=str(srt))
    r = br.call("add_subtitles_to_timeline")
    for i in r["clip_ids"]:
        c = ctx.editor.clip(i)[1]
        im = qimage_array(ctx.capture(lambda k: k.render(ctx.editor.doc, c["start"] + 0.05, 1080, 1920)))[:, :, :3].max(2)
        cols = np.where((im > 120).any(0))[0]
        assert cols.min() > 20 and cols.max() < 1060, c["text"]["content"]
        assert len(c["text"]["content"]) >= 12


def test_fim_de_frase_solto_vai_para_a_legenda_anterior():
    from lobo.subtitles import to_captions
    w = lambda t, a: [[a + i * 0.2, a + i * 0.2 + 0.2, " " + x] for i, x in enumerate(t.split())]
    segs = [{"i": 0, "start": 0.0, "end": 1.6, "text": "e um modelo devolve dois números", "words": w("e um modelo devolve dois números", 0)},
            {"i": 1, "start": 1.6, "end": 2.0, "text": "sobre você.", "words": w("sobre você.", 1.6)}]
    c = to_captions(segs)
    assert len(c) == 1 and c[0]["text"].replace("\n", " ") == "e um modelo devolve dois números sobre você."


def test_exportar_nao_deixa_o_projeto_salvo_como_nao_salvo(ctx, media):
    ctx.editor.add_shape(0, 0.5)
    ctx.projects.save()
    j, _ = ctx.exports.start("salvo", hardware="off")
    while not j.ended:
        time.sleep(0.05)
    assert j.status == "done" and not ctx.editor.dirty and ctx.editor.doc["exports"]


def _falas(ctx, media):
    """Transcrição pronta, com tempo e confiança por palavra."""
    a = ctx.media.import_file(str(media["video"]))
    ctx.editor.add_media_clip(a["id"], 1.0)
    w = [[0.1, 0.4, " Will", .4], [0.4, 0.8, " Drift", .3], [0.8, 1.2, " tem", .99], [1.2, 1.9, " ronqueada", .35], [1.9, 2.4, " com", .98], [2.4, 3.0, " bote.", .45]]
    d = {"id": "transc_teste", "name": "x", "source": "asset", "asset_id": a["id"], "model": "base", "language": "pt", "created": "", "status": "done",
         "segments": [{"i": 0, "start": 0.1, "end": 3.0, "text": "Will Drift tem ronqueada com bote.", "words": w}]}
    ctx.transcripts._store(ctx.projects.folder, d)
    return d


def test_ia_corrige_legendas_sem_perder_o_tempo(ctx, media, br):
    _falas(ctx, media)
    s = br.call("get_transcription_segment")["segments"][0]
    assert s["doubtful_words"] == ["Will", "Drift", "ronqueada", "bote"]
    br.call("add_subtitles_to_timeline")
    r = br.call("correct_transcription", replacements=[{"find": "will drift", "replace_with": "Wild Rift"}, {"find": "bote", "replace_with": "bot"}])
    assert r["replacements"] == 2 and r["timeline_captions_changed"] == 1
    c = br.call("get_subtitles")["subtitles"][0]
    assert c["text"].split() == ["Wild", "Rift", "tem", "ronqueada", "com", "bot."] and c["doubtful_words"] == ["ronqueada"]
    n = len(ctx.editor.undo_stack)
    br.call("correct_subtitles", edits=[{"clip_id": c["clip_id"], "text": "Wild Rift tem ranqueada com muito bot."}])
    assert len(ctx.editor.undo_stack) == n + 1
    w = ctx.editor.clip(c["clip_id"])[1]["words"]
    assert [x[2] for x in w] == ["Wild", "Rift", "tem", "ranqueada", "com", "muito", "bot."]
    assert w[3][:2] == [1.1, 1.8] and all(a[1] <= b[0] + 1e-6 for a, b in zip(w, w[1:]))
    assert not br.call("get_subtitles")["subtitles"][0].get("doubtful_words")
    f = br.call("export_subtitles")["file"]
    assert "ranqueada com muito bot" in open(f, encoding="utf-8").read().replace("\n", " ")
    assert "vazio" in br.call("correct_subtitles", ok=False, edits=[{"clip_id": c["clip_id"], "text": "  "}])


def test_palavra_falada_muda_de_cor_na_hora_certa(ctx, media, br):
    from lobo.render.textdraw import qimage_array
    _falas(ctx, media)
    ctx.editor.update_track("V1", hidden=True)
    cid = br.call("add_subtitles_to_timeline", preset="tiktok", style={"highlight_color": "#ff0000", "shadow_opacity": 0, "outline_width": 0})["clip_ids"][0]
    ctx.editor.set_properties(cid, anim_in={"type": "none"})

    def red(t):
        im = qimage_array(ctx.capture(lambda k: k.render(ctx.editor.doc, t, 640, 360))).astype(int)
        m = (im[:, :, 2] > 150) & (im[:, :, 1] < 60)
        ys, xs = np.where(m)
        return (ys.mean(), xs.mean(), len(xs)) if len(xs) else None
    a, b, c = red(1.3), red(1.6), red(3.7)
    assert a and b and c and b[1] > a[1] + 5 and c != b, "o destaque anda com a fala"
    for mode in ("box", "progress", "reveal", "none"):
        br.call("set_text_style", style={"highlight_mode": mode})
        assert (red(3.7) is None) == (mode in ("reveal", "none")), mode
    assert red(3.7) is None


def test_estilo_em_todas_as_legendas_e_em_textos_comuns(ctx, media, br):
    from lobo.core.model import TEXT_PRESETS
    from lobo.render.textdraw import qimage_array
    ctx.editor.add_text_batch([{"start": i, "duration": 0.9, "content": f"legenda {i}"} for i in range(4)], {}, {})
    t = br.call("add_text_overlay", text="Título\nem duas linhas", start=0, duration=4, preset="neon", size=40, y=80)["clip_id"]
    assert ctx.editor.clip(t)[1]["text"]["outline_color"] == "#00b7ff"
    n = len(ctx.editor.undo_stack)
    r = br.call("set_text_style", preset="caixa", style={"font": "Arial", "outline_width": 3, "outline_color": "azul"}, animation_in="slide_up", y=300)
    assert r["changed"] == 4 and len(ctx.editor.undo_stack) == n + 1
    ids = ctx.editor.subtitle_ids()
    for i in ids:
        c = ctx.editor.clip(i)[1]
        assert (c["text"]["font"], c["text"]["bg_opacity"], c["text"]["outline_color"], c["anim_in"]["type"], c["props"]["y"]) == ("Arial", .72, "#0000ff", "slide_up", 300)
        assert c["text"]["content"].startswith("legenda")
    seen = set()
    for k in TEXT_PRESETS:
        br.call("set_text_style", clip_ids=[t], preset=k)
        im = qimage_array(ctx.capture(lambda q: q.render(ctx.editor.doc, 2.5, 640, 360)))
        seen.add(im.tobytes())
    assert len(seen) == len(TEXT_PRESETS), "cada modelo tem uma aparência própria"
    assert "Disponíveis" in br.call("set_text_style", ok=False, preset="nada")


def test_ultimo_bloco_nao_fica_com_uma_palavra():
    from lobo.subtitles import to_captions
    c = to_captions([{"i": 0, "start": 0, "end": 4, "text": "histórico de ranqueada e até horário de trabalho."}], max_line=20)
    assert len(c) == 2 and min(len(x["text"]) for x in c) > 16
    assert " ".join(x["text"].replace("\n", " ") for x in c) == "histórico de ranqueada e até horário de trabalho."


def test_corte_no_meio_da_fala_nao_repete_a_legenda(ctx, media, br):
    _falas(ctx, media)
    v = ctx.editor.track("V1")["clips"][0]["id"]
    ctx.editor.split_clip(v, 2.5)
    r = br.call("add_subtitles_to_timeline")
    assert r["count"] == 1
    c = ctx.editor.clip(r["clip_ids"][0])[1]
    assert c["start"] == pytest.approx(1.1, abs=.02) and c["duration"] == pytest.approx(2.9, abs=.03)
    assert [w[0] for w in c["words"]] == pytest.approx([0, .3, .7, 1.1, 1.8, 2.3], abs=.03)


def test_lista_de_ferramentas_com_editor_fechado_e_a_desta_versao(ctx, monkeypatch, tmp_path):
    from lobo import paths
    from lobo.mcpserver.bridge import Bridge as Ponte
    from lobo.mcpserver.tools import REGISTRY
    velho = tmp_path / "tools.json"
    velho.write_text('{"tools": []}', encoding="utf-8")
    monkeypatch.setattr(paths, "tools_cache_file", lambda: velho)
    assert {t["name"] for t in Ponte.known_tools()["tools"]} == set(REGISTRY), "rode docs/gerar_ferramentas.py"
