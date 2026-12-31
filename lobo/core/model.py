"""Estrutura do projeto (documento JSON legível) e valores padrão."""
from __future__ import annotations

import datetime as dt
import re
import unicodedata
import uuid
from typing import Any

FORMAT = "lobo-video-project"
VERSION = 1

VISUAL_KINDS = ("video", "image", "text", "shape")
ALL_KINDS = (*VISUAL_KINDS, "audio")

# Propriedades numéricas animáveis: (padrão, mínimo, máximo, rótulo)
ANIMATABLE: dict[str, tuple[float, float, float, str]] = {
    "x": (0.0, -100000, 100000, "Posição X"),
    "y": (0.0, -100000, 100000, "Posição Y"),
    "scale": (1.0, 0.0, 100.0, "Escala"),
    "scale_x": (1.0, -100.0, 100.0, "Escala horizontal"),
    "scale_y": (1.0, -100.0, 100.0, "Escala vertical"),
    "rotation": (0.0, -36000, 36000, "Rotação"),
    "opacity": (1.0, 0.0, 1.0, "Opacidade"),
    "crop_left": (0.0, 0.0, 1.0, "Corte esquerda"),
    "crop_right": (0.0, 0.0, 1.0, "Corte direita"),
    "crop_top": (0.0, 0.0, 1.0, "Corte topo"),
    "crop_bottom": (0.0, 0.0, 1.0, "Corte base"),
    "volume": (1.0, 0.0, 10.0, "Volume"),
    "pan": (0.0, -1.0, 1.0, "Balanço E/D"),
    "speed": (1.0, 0.05, 16.0, "Velocidade"),
}
VISUAL_PROPS = tuple(k for k in ANIMATABLE if k not in ("volume", "pan", "speed"))
BLEND_MODES = {"normal": "Normal", "multiply": "Multiplicar", "screen": "Tela (clarear)", "overlay": "Sobrepor",
               "darken": "Escurecer", "lighten": "Clarear", "add": "Somar", "difference": "Diferença",
               "soft_light": "Luz suave", "hard_light": "Luz direta"}
FIT_MODES = {"contain": "Caber inteiro", "cover": "Preencher a tela", "stretch": "Esticar", "none": "Tamanho original"}

TEXT_DEFAULTS: dict[str, Any] = {
    "content": "Seu texto", "font": "Segoe UI", "size": 72, "color": "#ffffff", "bold": True, "italic": False,
    "align": "center", "line_spacing": 1.0, "letter_spacing": 0.0, "max_width": 0,
    "outline_color": "#000000", "outline_width": 0.0,
    "shadow_color": "#000000", "shadow_opacity": 0.6, "shadow_x": 3.0, "shadow_y": 4.0, "shadow_blur": 6.0,
    "bg_color": "#000000", "bg_opacity": 0.0, "bg_padding": 18.0, "bg_radius": 10.0,
    "uppercase": False, "highlight_mode": "none", "highlight_color": "#ff8a1f",
}
# Destaque sincronizado com a fala (ou distribuído pela duração, em textos comuns)
HIGHLIGHTS = {"none": "Nenhum", "word": "Palavra falada muda de cor", "box": "Caixa atrás da palavra falada",
              "progress": "Karaokê (vai pintando)", "reveal": "Palavras aparecem ao falar"}

# Modelos prontos. Medidas terminadas em _k são frações do tamanho da letra.
TEXT_PRESETS: dict[str, dict[str, Any]] = {
    "classica": {"label": "Clássica", "style": {"color": "#ffffff", "outline_color": "#000000", "outline_k": 0.07}},
    "tiktok": {"label": "TikTok (palavra em destaque)", "anim_in": {"type": "pop", "duration": 0.18}, "style": {
        "font": "Segoe UI Black", "uppercase": True, "color": "#ffffff", "outline_color": "#000000", "outline_k": 0.11,
        "highlight_mode": "word", "highlight_color": "#ff8a1f"}},
    "caixa_palavra": {"label": "Caixa na palavra", "style": {
        "font": "Segoe UI Black", "color": "#ffffff", "outline_color": "#000000", "outline_k": 0.08, "highlight_mode": "box",
        "highlight_color": "#7c3aed"}},
    "karaoke": {"label": "Karaokê", "style": {
        "color": "#ffffff", "outline_color": "#1b1b1b", "outline_k": 0.09, "highlight_mode": "progress", "highlight_color": "#ffd83d"}},
    "revelar": {"label": "Palavra por palavra", "style": {
        "font": "Segoe UI Black", "color": "#ffffff", "outline_color": "#000000", "outline_k": 0.1, "highlight_mode": "reveal"}},
    "amarela": {"label": "Amarela de cinema", "style": {"color": "#ffe14d", "outline_color": "#000000", "outline_k": 0.07}},
    "caixa": {"label": "Fundo escuro", "style": {
        "color": "#ffffff", "shadow_opacity": 0.0, "bg_color": "#000000", "bg_opacity": 0.72, "bg_padding_k": 0.35, "bg_radius_k": 0.22}},
    "neon": {"label": "Neon", "anim_in": {"type": "fade", "duration": 0.2}, "style": {
        "color": "#eaffff", "outline_color": "#00b7ff", "outline_k": 0.045, "shadow_color": "#00d5ff", "shadow_opacity": 1.0,
        "shadow_x": 0.0, "shadow_y": 0.0, "shadow_blur_k": 0.45}},
    "minimalista": {"label": "Minimalista", "anim_in": {"type": "fade", "duration": 0.2}, "style": {
        "bold": False, "color": "#ffffff", "shadow_opacity": 0.75, "shadow_blur_k": 0.18}},
    "digitando": {"label": "Máquina de escrever", "anim_in": {"type": "typewriter", "duration": 0.8}, "style": {
        "font": "Consolas", "color": "#7dffa0", "shadow_opacity": 0.0, "bg_color": "#07130b", "bg_opacity": 0.85, "bg_padding_k": 0.35,
        "bg_radius_k": 0.1}},
}


def preset_style(name: str, size: float) -> dict[str, Any]:
    """Estilo completo do modelo para uma letra desse tamanho (o que o modelo não define volta ao padrão)."""
    if name not in TEXT_PRESETS:
        raise ValueError(f"Modelo desconhecido: '{name}'. Disponíveis: {', '.join(TEXT_PRESETS)}.")
    keep = ("content", "size", "align", "max_width", "line_spacing", "letter_spacing", "italic")
    out = {k: v for k, v in TEXT_DEFAULTS.items() if k not in keep}
    for k, v in TEXT_PRESETS[name]["style"].items():
        if k.endswith("_k"):
            base = k[:-2]
            out["outline_width" if base == "outline" else base] = round(size * v, 1)
        else:
            out[k] = v
    return out
SHAPE_DEFAULTS: dict[str, Any] = {"shape": "rect", "width": 400.0, "height": 200.0, "color": "#f2a93b",
                                  "radius": 0.0, "stroke_color": "#000000", "stroke_width": 0.0}
SHAPES = ("rect", "ellipse")

ANIMATIONS = {
    "none": "Nenhuma", "fade": "Aparecer", "slide_left": "Deslizar da esquerda", "slide_right": "Deslizar da direita",
    "slide_up": "Deslizar de cima", "slide_down": "Deslizar de baixo", "zoom": "Zoom", "pop": "Pular (pop)",
    "rotate": "Girar", "typewriter": "Máquina de escrever",
}
TRANSITIONS = {
    "crossfade": "Dissolver (crossfade)", "fade_black": "Passar pelo preto", "fade_white": "Passar pelo branco",
    "wipe_left": "Cortina para a esquerda", "wipe_right": "Cortina para a direita",
    "wipe_up": "Cortina para cima", "wipe_down": "Cortina para baixo",
    "slide_left": "Empurrar para a esquerda", "slide_right": "Empurrar para a direita",
    "slide_up": "Empurrar para cima", "slide_down": "Empurrar para baixo",
    "zoom": "Zoom", "circle": "Círculo abrindo", "blur": "Desfoque",
}


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def now_iso() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def slug(name: str) -> str:
    """Nome de pasta seguro para Windows, mantendo letras e espaços."""
    s = unicodedata.normalize("NFC", name)
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", s).strip(" .")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", s):
        s = "_" + s
    return s[:80].strip(" .") or "Projeto"


def new_track(tid: str, ttype: str, name: str = "") -> dict[str, Any]:
    return {"id": tid, "type": ttype, "name": name or tid, "muted": False, "solo": False, "hidden": False,
            "locked": False, "volume": 1.0, "clips": []}


# Fundo automático: nome, cores (a primeira é a base) e se é claro
BACKDROP_STYLES: dict[str, tuple[str, list[str], bool]] = {
    "aurora": ("Aurora", ["#0b1026", "#1fa38a", "#5b3fd6", "#1b5fc4", "#123a5e"], False),
    "oceano": ("Oceano", ["#04141f", "#0a5f8a", "#12a5b5", "#0b3a6b", "#062a3a"], False),
    "por_do_sol": ("Pôr do sol", ["#1d0d24", "#f0683c", "#c92f6d", "#f2a93b", "#5a1f63"], False),
    "roxo": ("Roxo neon", ["#0d0718", "#7a2ff0", "#d12fb8", "#3a1d9c", "#2a0f4a"], False),
    "floresta": ("Floresta", ["#07140d", "#2f7d4a", "#8a9a3b", "#14523f", "#0d2f22"], False),
    "brasa": ("Brasa", ["#120706", "#b8321c", "#ee8a2a", "#5c1512", "#2a0c0b"], False),
    "grafite": ("Grafite", ["#101114", "#3a3f4a", "#23262e", "#4a4f59", "#191b20"], False),
    "claro": ("Claro", ["#f3efe8", "#ffd9c2", "#cfe3f5", "#e4d6f5", "#fbeecb"], True),
}
BACKDROP_MODES = {"auto": "Se não houver vídeo", "always": "Sempre", "off": "Desligado (cor lisa)"}
BACKDROP_VIS = {"bars": "Barras embaixo", "center": "Barras no centro", "none": "Sem barras"}


def base_size(clip: dict[str, Any], asset: dict[str, Any] | None, pw: int, ph: int) -> tuple[float, float]:
    """Tamanho do elemento (pixels do projeto) quando a escala é 1."""
    w, h = (asset or {}).get("width") or pw, (asset or {}).get("height") or ph
    fit = clip.get("fit", "contain")
    if fit == "none":
        return float(w), float(h)
    if fit == "stretch":
        return float(pw), float(ph)
    k = min(pw / w, ph / h) if fit == "contain" else max(pw / w, ph / h)
    return w * k, h * k


def backdrop_active(doc: dict[str, Any]) -> bool:
    """O fundo animado aparece? No automático, só quando há algo na timeline e nada cobrindo a tela."""
    st = doc["settings"]
    b = st.get("backdrop") or {}
    if b.get("mode", "off") != "auto":
        return b.get("mode") == "always"
    some = False
    for tr, c in iter_clips(doc):
        if tr["type"] == "video" and tr.get("hidden"):
            continue
        some = True
        if c["kind"] == "video":
            return False
        if c["kind"] in ("image", "shape"):
            w, h = ((c["shape"]["width"], c["shape"]["height"]) if c["kind"] == "shape" else
                    base_size(c, doc["assets"].get(c.get("asset_id")), st["width"], st["height"]))
            sc = max([c["props"].get("scale", 1.0)] + [k["value"] for k in c["keyframes"].get("scale", [])])
            sx, sy = c["props"].get("scale_x", 1.0) or 1.0, c["props"].get("scale_y", 1.0) or 1.0
            if w * sc * sx >= st["width"] * 0.9 or h * sc * sy >= st["height"] * 0.9:
                return False
    return some


def new_document(name: str, width: int = 1920, height: int = 1080, fps: float = 30.0,
                 background: str = "#000000") -> dict[str, Any]:
    return {
        "format": FORMAT, "version": VERSION, "id": new_id("proj"), "name": name,
        "created": now_iso(), "modified": now_iso(),
        "settings": {"width": width, "height": height, "fps": fps, "sample_rate": 48000, "background": background,
                     "backdrop": {"mode": "auto" if background.lower() == "#000000" else "off", "style": "aurora", "visualizer": "bars"}},
        "assets": {},
        # Ordem de cima para baixo: a primeira faixa de vídeo fica NA FRENTE das demais.
        "tracks": [new_track("V2", "video"), new_track("V1", "video"), new_track("A1", "audio"),
                   new_track("A2", "audio")],
        "transitions": [], "markers": [], "reviews": [], "transcriptions": [],
        "export": {}, "exports": [],
    }


def new_clip(kind: str, name: str, start: float, duration: float, **extra: Any) -> dict[str, Any]:
    c: dict[str, Any] = {
        "id": new_id(kind), "kind": kind, "name": name, "asset_id": None,
        "start": round(start, 6), "duration": round(duration, 6), "source_in": 0.0, "speed": 1.0, "reverse": False,
        "props": {}, "keyframes": {}, "effects": [],
        "fade_in": 0.0, "fade_out": 0.0, "audio_fade_in": 0.0, "audio_fade_out": 0.0,
        "muted": False, "preserve_pitch": True,
    }
    if kind in VISUAL_KINDS:
        c["props"].update({k: ANIMATABLE[k][0] for k in VISUAL_PROPS})
        c.update({"fit": "contain", "blend": "normal", "layer": 0,
                  "anim_in": {"type": "none", "duration": 0.5}, "anim_out": {"type": "none", "duration": 0.5}})
    if kind in ("video", "audio"):
        c["props"].update({"volume": 1.0, "pan": 0.0})
    c.update(extra)
    return c


def migrate(doc: dict[str, Any]) -> dict[str, Any]:
    """Completa campos ausentes em projetos antigos ou editados à mão."""
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise ValueError("Este arquivo não é um projeto do Lobo Video Editor.")
    if doc.get("version", 0) > VERSION:
        raise ValueError("Este projeto foi criado por uma versão mais nova do editor.")
    base = new_document(doc.get("name", "Projeto"))
    base["settings"]["backdrop"]["mode"] = "off"          # projetos de versões anteriores continuam como estavam
    for k, v in base.items():
        doc.setdefault(k, v)
    for k, v in base["settings"].items():
        doc["settings"].setdefault(k, v)
    for tr in doc["tracks"]:
        for k, v in new_track(tr["id"], tr["type"]).items():
            tr.setdefault(k, v)
        for i, c in enumerate(tr["clips"]):
            ref = new_clip(c["kind"], c.get("name", ""), c["start"], c["duration"])
            for k, v in ref.items():
                if k == "id":
                    c.setdefault("id", v)
                elif k == "props":
                    for pk, pv in v.items():
                        c.setdefault("props", {}).setdefault(pk, pv)
                else:
                    c.setdefault(k, v)
            if c["kind"] == "text":
                c["text"] = {**TEXT_DEFAULTS, **c.get("text", {})}
            if c["kind"] == "shape":
                c["shape"] = {**SHAPE_DEFAULTS, **c.get("shape", {})}
        tr["clips"].sort(key=lambda x: x["start"])
    return doc


def iter_clips(doc: dict[str, Any]):
    for tr in doc["tracks"]:
        for c in tr["clips"]:
            yield tr, c


def doc_duration(doc: dict[str, Any]) -> float:
    return max((c["start"] + c["duration"] for _, c in iter_clips(doc)), default=0.0)


def find_clip(doc: dict[str, Any], clip_id: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    for tr, c in iter_clips(doc):
        if c["id"] == clip_id:
            return tr, c
    return None


def fmt_time(t: float, fps: float | None = None) -> str:
    t = max(0.0, t)
    if fps:
        f = int(round(t * fps))
        base = max(1, int(round(fps)))
        s, fr = divmod(f, base)
        return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}:{fr:02d}"
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def parse_time(v: Any) -> float:
    """Aceita segundos (12.5) ou texto 'MM:SS', 'HH:MM:SS.mmm'."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    s = str(v).strip().replace(",", ".")
    m = re.fullmatch(r"(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)", s)
    if m:
        return int(m[1] or 0) * 3600 + int(m[2]) * 60 + float(m[3])
    try:
        return float(s.rstrip("s"))
    except ValueError:
        raise ValueError(f"Tempo inválido: '{v}'. Use segundos (83.5) ou 'HH:MM:SS.mmm' (00:01:23.500).") from None
