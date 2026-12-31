"""Batidas no tempo da timeline e conferência dos cortes contra elas."""
from __future__ import annotations

from typing import Any

import numpy as np

from .anim import source_times

NEAR = 0.5        # um corte sem batida a até meio segundo não está "fora do ritmo": ali não há música batendo
STRONG = 60       # pancada audível: vale para conferir um corte mesmo quando uma vizinha mais forte é a principal


def clip_hits(c: dict[str, Any], a: dict[str, Any]) -> list[list[Any]]:
    """Batidas da mídia que caem dentro do elemento, já no tempo da timeline: [tempo, faixa, força, principal]."""
    hits = (a.get("beats") or {}).get("hits") or []
    if not hits:
        return []
    if not c["keyframes"].get("speed"):
        sp, s0 = c["speed"] or 1.0, float(source_times(c, np.array([0.0]))[0])
        k = -1.0 if c["reverse"] else 1.0
        out = [[c["start"] + k * (h[0] - s0) / sp, *h[1:]] for h in hits]
    else:
        ts = np.arange(0, c["duration"] + 0.005, 0.005)
        ss = source_times(c, ts)
        if c["reverse"]:
            ts, ss = ts[::-1], ss[::-1]
        lo, hi = float(ss[0]), float(ss[-1])
        out = [[c["start"] + float(np.interp(h[0], ss, ts)), *h[1:]] for h in hits if lo <= h[0] <= hi]
    e = c["start"] + c["duration"]
    return sorted((h for h in out if c["start"] - 1e-6 <= h[0] < e), key=lambda h: h[0])


def beat_clips(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Sons da timeline com batidas detectadas, do mais longo para o mais curto."""
    out = [c for tr in doc["tracks"] for c in tr["clips"]
           if c["kind"] in ("audio", "video") and (doc["assets"].get(c.get("asset_id") or "") or {}).get("beats") and not c["muted"] and not tr["muted"]]
    return sorted(out, key=lambda c: -c["duration"])


def music(doc: dict[str, Any] | None, prefer: Any = ()) -> dict[str, Any] | None:
    """O som que dá o ritmo: um dos preferidos (a seleção) ou o áudio mais longo da timeline."""
    cs = [c for tr in (doc or {}).get("tracks", []) for c in tr["clips"]
          if c["kind"] in ("audio", "video") and ((doc or {})["assets"].get(c["asset_id"]) or {}).get("has_audio")]
    pick = [c for c in cs if c["id"] in prefer] or [c for c in cs if c["kind"] == "audio"] or cs
    return max(pick, key=lambda c: c["duration"], default=None)


def main_visuals(doc: dict[str, Any], a: float = 0.0, b: float = 1e9) -> list[dict[str, Any]]:
    """Vídeos e imagens da faixa que tem mais trechos, entre a e b."""
    trs = sorted((t for t in doc["tracks"] if t["type"] == "video" and not t["hidden"]),
                 key=lambda t: -sum(c["kind"] in ("video", "image") for c in t["clips"]))
    return [c for t in trs[:1] for c in sorted(t["clips"], key=lambda c: c["start"])
            if c["kind"] in ("video", "image") and c["start"] < b - 1e-3 and c["start"] + c["duration"] > a + 1e-3]


def timeline_beats(doc: dict[str, Any], main_only: bool = True) -> list[list[Any]]:
    out = [h for c in beat_clips(doc) for h in clip_hits(c, doc["assets"][c["asset_id"]]) if h[3] or not main_only]
    return sorted(out, key=lambda h: h[0])


def cuts(doc: dict[str, Any], track_id: str | None = None) -> list[dict[str, Any]]:
    """Trocas de imagem: o começo de cada vídeo ou imagem que entra depois do início."""
    trs = [t for t in doc["tracks"] if t["type"] == "video" and not t["hidden"] and (not track_id or t["id"] == track_id)]
    if not track_id:                                         # a faixa com mais trechos é a que dá o ritmo
        trs = sorted(trs, key=lambda t: -sum(c["kind"] in ("video", "image") for c in t["clips"]))[:1]
    out = []
    for tr in trs:
        cs = sorted((c for c in tr["clips"] if c["kind"] in ("video", "image")), key=lambda c: c["start"])
        for prev, c in zip([None, *cs], cs):
            if c["start"] > 0.02:
                glued = prev is not None and abs(prev["start"] + prev["duration"] - c["start"]) < 0.002
                out.append({"time": c["start"], "clip_id": c["id"], "name": c["name"], "track_id": tr["id"], "previous": prev["id"] if glued else None})
    return out


def check(doc: dict[str, Any], track_id: str | None = None, tolerance: float | None = None) -> list[dict[str, Any]]:
    """Cada corte com a pancada forte (principal ou não) mais próxima e a diferença (positiva = corte atrasado). ok é None quando não há batida por perto."""
    bs = np.array([h[0] for h in timeline_beats(doc, False) if h[3] or h[2] >= STRONG])
    tol = tolerance if tolerance is not None else max(0.034, 1.02 / doc["settings"]["fps"])
    out = []
    for c in cuts(doc, track_id):
        if len(bs):
            b = float(bs[np.argmin(np.abs(bs - c["time"]))])
            off = c["time"] - b
            out.append({**c, "beat": round(b, 3), "offset": round(off, 4), "ok": None if abs(off) > max(NEAR, tol) else bool(abs(off) <= tol)})
    return out
