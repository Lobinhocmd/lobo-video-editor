"""Motor de edição, projetos e recuperação."""
import json

import numpy as np
import pytest

from lobo.core.anim import source_time, value_at
from lobo.core.editor import EditorError
from lobo.core.model import doc_duration


def imp(ctx, p):
    return ctx.media.import_file(str(p))["id"]


def clip(ctx, i):
    return ctx.editor.clip(i)[1]


def test_dividir_preserva_conteudo_e_animacao(ctx, media):
    ed = ctx.editor
    v = ed.add_media_clip(imp(ctx, media["video"]), 1.0)["clip_id"]
    ed.add_keyframe(v, "x", 1.0, 100, "ease_in_out")
    ed.add_keyframe(v, "x", 4.0, 500)
    c0 = json.loads(json.dumps(clip(ctx, v)))
    ts = np.arange(0, 3.9, 0.13)
    before = [(value_at(c0, "x", t), source_time(c0, t)) for t in ts]
    r = ed.split_clip(v, 2.7)["right"]["clip_id"]
    a, b = clip(ctx, v), clip(ctx, r)
    assert a["duration"] == pytest.approx(1.7) and b["start"] == pytest.approx(2.7)
    for t, (x, s) in zip(ts, before):
        c, o = (a, 0) if t < 1.7 else (b, 1.7)
        assert value_at(c, "x", t - o) == pytest.approx(x, abs=1e-6)
        assert source_time(c, t - o) == pytest.approx(s, abs=1e-6)


def test_dividir_reverso_e_velocidade_variavel(ctx, media):
    ed = ctx.editor
    v = ed.add_media_clip(imp(ctx, media["video"]), 0, source_in=0.5, source_out=3.5)["clip_id"]
    ed.set_speed(v, 1.5, reverse=True)
    c0 = json.loads(json.dumps(clip(ctx, v)))
    r = ed.split_clip(v, 0.8)["right"]["clip_id"]
    assert source_time(clip(ctx, v), 0.3) == pytest.approx(source_time(c0, 0.3))
    assert source_time(clip(ctx, r), 0.3) == pytest.approx(source_time(c0, 1.1))
    w = ed.add_media_clip(imp(ctx, media["video"]), 10)["clip_id"]
    ed.add_keyframe(w, "speed", 10, 0.5)
    ed.add_keyframe(w, "speed", 13, 1.0)
    c0 = json.loads(json.dumps(clip(ctx, w)))
    r = ed.split_clip(w, 12)["right"]["clip_id"]
    assert source_time(clip(ctx, r), 0.5) == pytest.approx(source_time(c0, 2.5), abs=0.01)


def test_ocupado_da_erro_util_e_opcoes(ctx, media):
    ed, a = ctx.editor, imp(ctx, media["video"])
    v = ed.add_media_clip(a, 0, "V1")["clip_id"]
    with pytest.raises(EditorError, match="on_overlap"):
        ed.add_media_clip(a, 2, "V1")
    assert ed.add_media_clip(a, 2, "V1", on_overlap="new_track")["track_id"] != "V1"
    r = ed.add_media_clip(a, 2, "V1", source_out=1, on_overlap="ripple")
    cl = ed.track("V1")["clips"]
    assert [round(c["start"], 3) for c in cl] == [0, 2, 3] and cl[1]["id"] == r["clip_id"] and cl[0]["id"] == v
    ed.add_media_clip(a, 0.5, "V1", source_out=2, on_overlap="overwrite")
    cl = ed.track("V1")["clips"]
    assert [(round(c["start"], 2), round(c["duration"], 2)) for c in cl] == [(0, 0.5), (0.5, 2), (2.5, 0.5), (3, 2)]


def test_erro_nao_deixa_edicao_pela_metade(ctx, media):
    ed = ctx.editor
    v = ed.add_media_clip(imp(ctx, media["video"]), 0)["clip_id"]
    doc, n = ed.doc, len(ed.undo_stack)
    with pytest.raises(EditorError):
        ed.set_properties(v, {"x": 10, "opacity": 7})
    with pytest.raises(EditorError):
        with ed.transaction("x"):
            ed.set_properties(v, {"x": 10})
            ed.split_clip(v, 99)
    assert ed.doc is doc and len(ed.undo_stack) == n


def test_transicao_exige_encostados_e_some_ao_separar(ctx, media):
    ed, a = ctx.editor, imp(ctx, media["video"])
    v = ed.add_media_clip(a, 0, source_out=2)["clip_id"]
    w = ed.add_media_clip(a, 2.5, "V1", source_out=2)["clip_id"]
    with pytest.raises(EditorError, match="espaço"):
        ed.add_transition(v)
    ed.move_clip(w, 2.0)
    ed.add_transition(v, w, "wipe_left", 1)
    assert len(ed.doc["transitions"]) == 1
    r = ed.split_clip(v, 1)["right"]["clip_id"]
    assert ed.doc["transitions"][0]["from_clip"] == r
    ed.move_clip(w, 3.0)
    assert not ed.doc["transitions"]
    ed.undo()
    assert len(ed.doc["transitions"]) == 1


def test_remover_varios_trechos(ctx, media):
    ed = ctx.editor
    ed.add_media_clip(imp(ctx, media["video"]), 0)
    ed.add_text("oi", 3, 1)
    r = ed.delete_ranges([(0.5, 1), (2, 2.5), (0.8, 1.2)])
    assert r["removed_seconds"] == pytest.approx(1.2) and doc_duration(ed.doc) == pytest.approx(2.8)
    assert next(c for t in ed.doc["tracks"] for c in t["clips"] if c["kind"] == "text")["start"] == pytest.approx(1.8)
    assert ed.undo() and doc_duration(ed.doc) == pytest.approx(4)


def test_animar_como_no_pedido(ctx, media):
    ed = ctx.editor
    i = ed.add_media_clip(imp(ctx, media["image"]), 5, duration=5, props={"x": 100, "y": 200})["clip_id"]
    ed.animate(i, {"x": (100, 800), "y": (200, 200)}, 5, 3, "linear")
    c = clip(ctx, i)
    assert [value_at(c, "x", t) for t in (0, 1.5, 3, 4.5)] == pytest.approx([100, 450, 800, 800])
    with pytest.raises(EditorError, match="depois do fim"):
        ed.animate(i, {"x": (0, 1)}, 9, 5)


def test_camadas(ctx, media):
    ed, a = ctx.editor, imp(ctx, media["image"])
    x, y, z = (ed.add_media_clip(a, 0)["clip_id"] for _ in range(3))
    order = lambda: [c["id"] for t in ed.doc["tracks"] if t["type"] == "video" for c in t["clips"]]
    assert order() == [z, y, x]
    ed.set_layer_order(x, "front")
    assert order() == [x, z, y]
    ed.set_layer_order(z, "back")
    assert order() == [x, y, z]
    ed.set_layer_order(z, "above", y)
    assert order() == [x, z, y]


def test_velocidade_e_corte_no_limite_da_midia(ctx, media):
    ed = ctx.editor
    v = ed.add_media_clip(imp(ctx, media["video"]), 0, source_in=1, source_out=3)["clip_id"]
    ed.set_speed(v, 2)
    assert clip(ctx, v)["duration"] == pytest.approx(1)
    ed.trim_clip(v, new_end=1.5)
    with pytest.raises(EditorError, match="conteúdo suficiente"):
        ed.trim_clip(v, new_end=1.8)


def test_salvar_abrir_recuperar(ctx, media):
    ed, pj = ctx.editor, ctx.projects
    v = ed.add_media_clip(imp(ctx, media["video"]), 0)["clip_id"]
    pj.save()
    folder = pj.folder
    ed.set_properties(v, {"x": 123})
    assert pj.autosave_now() and (folder / "cache" / "autosave.json").exists()
    pj.folder = None                                     # simula queda: nada é salvo ao sair
    ed.load(None)
    r = pj.open(str(folder))
    assert r["recovered"] and clip(ctx, v)["props"]["x"] == 123 and ed.dirty
    pj.save()
    assert not (folder / "cache" / "autosave.json").exists()
    (folder / "project.json").write_text("{quebrado", encoding="utf-8")
    pj.close(False)
    assert pj.open(str(folder))["clips"] == 1            # cópia de segurança


def test_arquivo_original_intacto(ctx, media):
    b = media["video"].read_bytes()
    v = ctx.editor.add_media_clip(imp(ctx, media["video"]), 0)["clip_id"]
    ctx.editor.split_clip(v, 1)
    ctx.editor.remove_asset(ctx.editor.doc["tracks"][1]["clips"][0]["asset_id"], True)
    assert media["video"].read_bytes() == b


def test_historico_compartilha_o_que_nao_mudou(ctx):
    ed = ctx.editor
    a = ed.add_shape(0, 1, "V1")["clip_id"]
    b = ed.add_shape(2, 1, "V1")["clip_id"]
    antes = clip(ctx, b)
    foto = json.dumps(ed.doc, sort_keys=True)
    ed.set_properties(a, {"x": 5})
    assert clip(ctx, b) is antes
    ed.set_properties(b, {"x": 7})
    ed.undo(2)
    assert json.dumps(ed.doc, sort_keys=True) == foto
    ed.redo(2)
    assert clip(ctx, a)["props"]["x"] == 5 and clip(ctx, b)["props"]["x"] == 7
