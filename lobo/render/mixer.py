"""Mixagem de áudio da timeline. A mesma função serve a pré-visualização e a exportação."""
from __future__ import annotations

from typing import Any

import numpy as np

from ..core.anim import source_times, value_at
from ..media.audio_store import SR, AudioStore

_CTRL = 0.005       # resolução das curvas de volume (5 ms)


def _transition_windows(doc: dict[str, Any]) -> dict[str, dict[str, tuple[float, float]]]:
    """Por clipe: janelas (início, fim) em que ele entra ('in') ou sai ('out') por transição."""
    out: dict[str, dict[str, tuple[float, float]]] = {}
    pos = {c["id"]: c for tr in doc["tracks"] for c in tr["clips"]}
    for t in doc["transitions"]:
        b = pos.get(t["to_clip"])
        if not b or t["from_clip"] not in pos:
            continue
        w = (b["start"] - t["duration"] / 2, b["start"] + t["duration"] / 2)
        out.setdefault(t["from_clip"], {})["out"] = w
        out.setdefault(t["to_clip"], {})["in"] = w
    return out


def audible_clips(doc: dict[str, Any]):
    solo = any(t["solo"] for t in doc["tracks"])
    for tr in doc["tracks"]:
        if tr["muted"] or (solo and not tr["solo"]):
            continue
        for c in tr["clips"]:
            if c["kind"] not in ("video", "audio") or c.get("muted"):
                continue
            a = doc["assets"].get(c["asset_id"] or "")
            if a and a.get("has_audio"):
                yield tr, c, a


def mix(doc: dict[str, Any], store: AudioStore, first: int, count: int) -> np.ndarray:
    """count amostras estéreo float32 a partir da amostra 'first' da timeline."""
    out = np.zeros((count, 2), np.float32)
    t0, t1 = first / SR, (first + count) / SR
    win = _transition_windows(doc)
    for tr, c, _ in audible_clips(doc):
        w = win.get(c["id"], {})
        s = min(c["start"], w["in"][0]) if "in" in w else c["start"]
        e = max(c["start"] + c["duration"], w["out"][1]) if "out" in w else c["start"] + c["duration"]
        if e <= t0 or s >= t1:
            continue
        got = store.for_clip(c)
        if got is None or len(got[0]) == 0:
            continue
        pcm, div = got
        i0 = max(0, int(np.ceil(s * SR - 1e-6)) - first)
        i1 = min(count, int(np.ceil(e * SR - 1e-6)) - first)
        if i1 <= i0:
            continue
        n = i1 - i0
        local0 = (first + i0) / SR - c["start"]
        if not c["reverse"] and not c["keyframes"].get("speed") and abs(c["speed"] / div - 1) < 1e-9:
            p0 = first + i0 + int(round((c["source_in"] / div - c["start"]) * SR))     # deslocamento fixo entre blocos
            a, b = max(0, p0), min(len(pcm), p0 + n)
            x = np.zeros((n, 2), np.float32)
            if b > a:
                x[a - p0:b - p0] = pcm[a:b]
        else:
            ts = local0 + np.arange(n) / SR
            pos = source_times(c, ts) / div * SR
            k = np.floor(pos).astype(np.int64)
            fr = (pos - k).astype(np.float32)[:, None]
            ok = (k >= 0) & (k < len(pcm) - 1)
            x = np.zeros((n, 2), np.float32)
            if ok.any():
                lo, hi = int(k[ok].min()), int(k[ok].max()) + 2
                seg = np.asarray(pcm[lo:hi], dtype=np.float32)
                kk = k[ok] - lo
                x[ok] = seg[kk] * (1 - fr[ok]) + seg[kk + 1] * fr[ok]
        x *= (tr["volume"] / 32768.0)
        # curva de ganho em pontos de controle
        m = max(2, int(np.ceil(n / SR / _CTRL)) + 1)
        ct = local0 + np.linspace(0, n / SR, m)
        kv, kp = c["keyframes"].get("volume"), c["keyframes"].get("pan")
        g = np.array([value_at(c, "volume", float(v), 1.0) for v in ct]) if kv else np.full(m, c["props"]["volume"])
        d = c["duration"]
        if c["audio_fade_in"] > 0:
            g = g * np.clip(ct / c["audio_fade_in"], 0, 1)
        if c["audio_fade_out"] > 0:
            g = g * np.clip((d - ct) / c["audio_fade_out"], 0, 1)
        gt = ct + c["start"]
        if "in" in w:
            g = g * np.sin(np.clip((gt - w["in"][0]) / (w["in"][1] - w["in"][0]), 0, 1) * np.pi / 2)
        if "out" in w:
            g = g * np.cos(np.clip((gt - w["out"][0]) / (w["out"][1] - w["out"][0]), 0, 1) * np.pi / 2)
        pan = np.array([value_at(c, "pan", float(v)) for v in ct]) if kp else np.full(m, c["props"].get("pan", 0.0))
        gl, gr = g * np.minimum(1, 1 - pan), g * np.minimum(1, 1 + pan)
        if np.ptp(gl) < 1e-6 and np.ptp(gr) < 1e-6:
            x[:, 0] *= gl[0]
            x[:, 1] *= gr[0]
        else:
            xs = np.linspace(0, m - 1, n)
            x[:, 0] *= np.interp(xs, np.arange(m), gl)
            x[:, 1] *= np.interp(xs, np.arange(m), gr)
        out[i0:i1] += x
    pk = np.abs(out).max() if count else 0
    if pk > 0.98:                                   # limitador suave: evita estouro ao somar faixas
        a = np.abs(out)
        over = a > 0.9
        out[over] = np.sign(out[over]) * (0.9 + 0.1 * np.tanh((a[over] - 0.9) / 0.1))
    return out
