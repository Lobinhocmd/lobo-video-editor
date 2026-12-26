"""Keyframes, interpolação e mapeamento tempo-da-timeline → tempo-da-mídia."""
from __future__ import annotations

import math
from functools import lru_cache
from typing import Any, Callable

import numpy as np


def _bounce(t: float) -> float:
    n, d = 7.5625, 2.75
    if t < 1 / d:
        return n * t * t
    if t < 2 / d:
        t -= 1.5 / d
        return n * t * t + 0.75
    if t < 2.5 / d:
        t -= 2.25 / d
        return n * t * t + 0.9375
    t -= 2.625 / d
    return n * t * t + 0.984375


def _back(t: float) -> float:
    c = 1.70158
    return 1 + (c + 1) * (t - 1) ** 3 + c * (t - 1) ** 2


def _elastic(t: float) -> float:
    if t in (0, 1):
        return t
    return 2 ** (-10 * t) * math.sin((t * 10 - 0.75) * (2 * math.pi) / 3) + 1


EASINGS: dict[str, Callable[[float], float]] = {
    "linear": lambda t: t,
    "smooth": lambda t: t * t * (3 - 2 * t),
    "ease_in": lambda t: t ** 3,
    "ease_out": lambda t: 1 - (1 - t) ** 3,
    "ease_in_out": lambda t: 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2,
    "back": _back,
    "elastic": _elastic,
    "bounce": _bounce,
    "hold": lambda t: 0.0 if t < 1 else 1.0,
}
EASING_LABELS = {
    "linear": "Linear", "smooth": "Suave", "ease_in": "Acelerar (ease-in)", "ease_out": "Desacelerar (ease-out)",
    "ease_in_out": "Acelerar e desacelerar", "back": "Passar e voltar", "elastic": "Elástico", "bounce": "Quicar",
    "hold": "Manter (sem transição)",
}
_ALIASES = {"suave": "smooth", "easein": "ease_in", "easeout": "ease_out", "easeinout": "ease_in_out",
            "ease": "ease_in_out", "step": "hold", "none": "hold", "overshoot": "back"}


def normalize_ease(name: str | None) -> str:
    if not name:
        return "linear"
    k = str(name).strip().lower().replace("-", "_").replace(" ", "_")
    k = _ALIASES.get(k.replace("_", ""), k)
    if k not in EASINGS:
        raise ValueError(f"Interpolação desconhecida: '{name}'. Use uma destas: {', '.join(EASINGS)}.")
    return k


def eval_keyframes(kfs: list[dict[str, Any]], t: float) -> float:
    """kfs ordenados por 't' (segundos relativos ao início do clipe)."""
    if t <= kfs[0]["t"]:
        return kfs[0]["value"]
    if t >= kfs[-1]["t"]:
        return kfs[-1]["value"]
    lo, hi = 0, len(kfs) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if kfs[mid]["t"] <= t:
            lo = mid
        else:
            hi = mid
    a, b = kfs[lo], kfs[hi]
    span = b["t"] - a["t"]
    if span <= 1e-9:
        return b["value"]
    p = EASINGS.get(a.get("ease", "linear"), EASINGS["linear"])((t - a["t"]) / span)
    return a["value"] + (b["value"] - a["value"]) * p


def value_at(clip: dict[str, Any], prop: str, t: float, default: float = 0.0) -> float:
    """Valor de uma propriedade no tempo t (relativo ao clipe), considerando keyframes."""
    kfs = clip.get("keyframes", {}).get(prop)
    if kfs:
        return eval_keyframes(kfs, t)
    if prop == "speed":
        return clip.get("speed", 1.0)
    return clip.get("props", {}).get(prop, default)


def effect_param(clip: dict[str, Any], fx: dict[str, Any], name: str, t: float, default: float = 0.0) -> Any:
    kfs = clip.get("keyframes", {}).get(f"{fx['id']}.{name}")
    if kfs:
        return eval_keyframes(kfs, t)
    return fx.get("params", {}).get(name, default)


# ---------------------------------------------------------------- velocidade
_SPEED_STEP = 0.01


@lru_cache(maxsize=256)
def _speed_table(kfs: tuple[tuple[float, float, str], ...], t0: float, t1: float) -> np.ndarray:
    lst = [{"t": a, "value": b, "ease": c} for a, b, c in kfs]
    n = max(2, int(math.ceil((t1 - t0) / _SPEED_STEP)) + 1)
    ts = t0 + np.arange(n) * _SPEED_STEP
    v = np.array([max(0.0, eval_keyframes(lst, float(x))) for x in ts])
    return np.concatenate([[0.0], np.cumsum((v[1:] + v[:-1]) * 0.5 * _SPEED_STEP)])


# Margem de extrapolação para as transições (o clipe continua além das bordas).
_PAD = 6.0


def source_time(clip: dict[str, Any], t: float) -> float:
    """Tempo na mídia de origem correspondente ao tempo t (relativo ao clipe)."""
    return float(source_times(clip, np.array([t], dtype=np.float64))[0])


def source_times(clip: dict[str, Any], ts: np.ndarray) -> np.ndarray:
    src_in = clip.get("source_in", 0.0)
    kfs = clip.get("keyframes", {}).get("speed")
    dur = clip["duration"]
    if kfs:
        key = tuple((k["t"], k["value"], k.get("ease", "linear")) for k in kfs)
        table = _speed_table(key, -_PAD, dur + _PAD)
        grid = -_PAD + np.arange(len(table)) * _SPEED_STEP
        zero = np.interp(0.0, grid, table)
        if clip.get("reverse"):
            end = np.interp(dur, grid, table)
            return src_in + (end - np.interp(ts, grid, table))
        return src_in + (np.interp(ts, grid, table) - zero)
    sp = clip.get("speed", 1.0)
    if clip.get("reverse"):
        return src_in + (dur - ts) * sp
    return src_in + ts * sp


def source_span(clip: dict[str, Any]) -> tuple[float, float]:
    """Trecho [início, fim] da mídia usado pelo clipe."""
    a, b = source_time(clip, 0.0), source_time(clip, clip["duration"])
    return (min(a, b), max(a, b))
