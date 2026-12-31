"""Catálogo de efeitos de vídeo e áudio: parâmetros, limites e rótulos (fonte única para UI, motor e MCP)."""
from __future__ import annotations

from typing import Any

P = tuple[float, float, float, str]   # padrão, mínimo, máximo, rótulo

VIDEO_EFFECTS: dict[str, dict[str, Any]] = {
    "brightness": {"label": "Brilho", "params": {"amount": (0.2, -1, 1, "Intensidade")}},
    "contrast": {"label": "Contraste", "params": {"amount": (1.3, 0, 3, "Intensidade")}},
    "saturation": {"label": "Saturação", "params": {"amount": (1.4, 0, 4, "Intensidade")}},
    "hue": {"label": "Matiz", "params": {"degrees": (30, -180, 180, "Graus")}},
    "temperature": {"label": "Temperatura", "params": {"amount": (0.3, -1, 1, "Frio ↔ quente")}},
    "grayscale": {"label": "Preto e branco", "params": {"amount": (1, 0, 1, "Intensidade")}},
    "sepia": {"label": "Sépia", "params": {"amount": (1, 0, 1, "Intensidade")}},
    "invert": {"label": "Inverter cores", "params": {"amount": (1, 0, 1, "Intensidade")}},
    "blur": {"label": "Desfoque", "params": {"radius": (12, 0, 200, "Raio (px)")}},
    "sharpen": {"label": "Nitidez", "params": {"amount": (0.8, 0, 4, "Intensidade")}},
    "vignette": {"label": "Vinheta", "params": {"amount": (0.6, 0, 1, "Intensidade")}},
    "pixelate": {"label": "Pixelar", "params": {"size": (16, 1, 200, "Tamanho do bloco (px)")}},
    "grain": {"label": "Granulado", "params": {"amount": (0.15, 0, 1, "Intensidade")}},
    "mirror_h": {"label": "Espelhar na horizontal", "params": {}},
    "mirror_v": {"label": "Espelhar na vertical", "params": {}},
    "chroma_key": {"label": "Fundo verde (chroma key)", "params": {
        "color": ("#00ff00", None, None, "Cor a remover"), "tolerance": (0.25, 0, 1, "Tolerância"),
        "softness": (0.1, 0, 1, "Suavidade")}},
    "round_corners": {"label": "Cantos arredondados", "params": {"radius": (40, 0, 1000, "Raio (px)")}},
}

BANDS = {"principais": "Batidas principais", "grave": "Grave (bumbo)", "medio": "Médio (voz, caixa)", "agudo": "Agudo (chimbal)", "todas": "Todas as pancadas"}


def _beat(label: str, amount: P, duration: float) -> dict[str, Any]:
    return {"label": label, "params": {"amount": amount, "duration": (duration, 0.05, 2, "Duração (s)"),
                                       "every": (1, 1, 16, "A cada (batidas)"), "band": ("principais", BANDS, None, "Reage a")}}


# reagem às batidas detectadas na música da timeline (render/beatfx.py)
BEAT_EFFECTS: dict[str, dict[str, Any]] = {
    "beat_zoom": _beat("Pulsar (zoom)", (0.15, 0, 1, "Força"), 0.3),
    "beat_jump": _beat("Pular", (0.06, 0, 0.5, "Altura"), 0.3),
    "beat_shake": _beat("Tremer", (0.035, 0, 0.3, "Força"), 0.3),
    "beat_tilt": _beat("Balançar", (6, 0, 90, "Graus"), 0.35),
    "beat_stretch": _beat("Esticar (gelatina)", (0.2, 0, 0.8, "Força"), 0.45),
    "beat_warp": _beat("Distorcer (ondas)", (0.6, 0, 3, "Força"), 0.35),
    "beat_bulge": _beat("Inchar (lente)", (0.6, 0, 1.5, "Força"), 0.3),
    "beat_glitch": _beat("Glitch", (0.7, 0, 3, "Força"), 0.25),
    "beat_flash": _beat("Clarão", (0.35, 0, 1, "Força"), 0.2),
}
VIDEO_EFFECTS.update(BEAT_EFFECTS)

AUDIO_EFFECTS: dict[str, dict[str, Any]] = {
    "lowpass": {"label": "Passa-baixa (abafar)", "params": {"frequency": (1200, 50, 20000, "Frequência (Hz)")}},
    "highpass": {"label": "Passa-alta (tirar graves)", "params": {"frequency": (120, 20, 10000, "Frequência (Hz)")}},
    "bass": {"label": "Graves", "params": {"gain_db": (6, -20, 20, "Ganho (dB)")}},
    "treble": {"label": "Agudos", "params": {"gain_db": (4, -20, 20, "Ganho (dB)")}},
    "echo": {"label": "Eco", "params": {"delay_ms": (300, 20, 2000, "Atraso (ms)"), "decay": (0.35, 0.05, 0.9, "Força")}},
    "compressor": {"label": "Compressor (nivelar)", "params": {
        "threshold_db": (-20, -60, 0, "Limiar (dB)"), "ratio": (4, 1, 20, "Proporção")}},
    "denoise": {"label": "Reduzir ruído", "params": {"amount_db": (12, 1, 60, "Redução (dB)")}},
    "normalize": {"label": "Normalizar volume", "params": {}},
    "telephone": {"label": "Voz de telefone", "params": {}},
}


def effect_kind(etype: str) -> str:
    if etype in VIDEO_EFFECTS:
        return "video"
    if etype in AUDIO_EFFECTS:
        return "audio"
    raise ValueError(f"Efeito desconhecido: '{etype}'. Vídeo: {', '.join(VIDEO_EFFECTS)}. "
                     f"Áudio: {', '.join(AUDIO_EFFECTS)}.")


def spec(etype: str) -> dict[str, Any]:
    return VIDEO_EFFECTS.get(etype) or AUDIO_EFFECTS[etype]


def validate_params(etype: str, params: dict[str, Any] | None, base: dict[str, Any] | None = None) -> dict[str, Any]:
    effect_kind(etype)
    sp = spec(etype)["params"]
    out = dict(base) if base is not None else {k: v[0] for k, v in sp.items()}
    for k, v in (params or {}).items():
        if k not in sp:
            raise ValueError(f"O efeito '{etype}' não tem o parâmetro '{k}'. "
                             f"Parâmetros: {', '.join(sp) or 'nenhum'}.")
        d, lo, hi, _ = sp[k]
        if isinstance(lo, dict):
            out[k] = str(v).strip().lower()
            if out[k] not in lo:
                raise ValueError(f"'{k}' de '{etype}' deve ser um destes: {', '.join(lo)} (recebido {v}).")
        elif isinstance(d, str):
            out[k] = str(v)
        else:
            f = float(v)
            if not lo <= f <= hi:
                raise ValueError(f"'{k}' de '{etype}' deve ficar entre {lo} e {hi} (recebido {v}).")
            out[k] = f
    return out


def describe() -> dict[str, Any]:
    def one(cat: dict[str, Any]) -> dict[str, Any]:
        return {k: {"nome": v["label"], "parametros": {
            pk: ({"padrao": pv[0], "opcoes": pv[1], "descricao": pv[3]} if isinstance(pv[1], dict) else
                 {"padrao": pv[0], "min": pv[1], "max": pv[2], "descricao": pv[3]}) for pk, pv in v["params"].items()}}
            for k, v in cat.items()}
    return {"video": one(VIDEO_EFFECTS), "audio": one(AUDIO_EFFECTS)}
