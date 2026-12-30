"""Pistas para cortar bem: momentos de som forte e trocas de cena dentro de um trecho."""
from __future__ import annotations

from typing import Any

import numpy as np

SR = 48000


def loud_moments(pcm: np.ndarray, a: float, b: float, count: int = 8) -> list[dict[str, float]]:
    """Instantes em que o som sobe de repente (batida, impacto, grito), do mais forte para o mais fraco."""
    hop = SR // 20
    x = pcm[int(a * SR): int(b * SR)]
    n = len(x) // hop
    if n < 4:
        return []
    e = np.empty(n, np.float32)
    for i in range(0, n, 2000):                               # em blocos, para trechos longos não encherem a memória
        k = min(n, i + 2000)
        y = np.asarray(x[i * hop: k * hop], np.float32).mean(axis=1).reshape(k - i, hop)
        e[i:k] = np.sqrt((y ** 2).mean(axis=1))
    db = 20 * np.log10(e / 32768 + 1e-6)
    before = np.array([db[max(0, i - 6): i].mean() if i else db[0] for i in range(n)])
    rise = db - before
    out: list[tuple[float, int]] = []
    for i in np.argsort(-(rise + 0.5 * db)):
        if rise[i] < 6 or db[i] < -40:
            continue
        if all(abs(i - j) > 12 for _, j in out):
            out.append((float(db[i]), int(i)))
            if len(out) >= count:
                break
    return [{"time": round(a + i * hop / SR, 2), "db": round(d, 1)} for d, i in out]


def scene_cuts(path: str, a: float, b: float, limit: int = 60) -> list[float]:
    """Instantes das trocas de cena entre a e b."""
    import av

    from .probe import container_start
    times, small = [], []
    with av.open(path) as c:
        s = c.streams.video[0]
        s.cctx.thread_type = "AUTO"
        base = container_start(c)
        if a > 0.5:
            c.seek(int((a + base - 0.2) * 1e6), backward=True)
        for f in c.decode(s):
            t = (f.time or 0.0) - base
            if t < a - 0.1:
                continue
            if t > b:
                break
            times.append(t)
            small.append(f.reformat(48, 27, "rgb24").to_ndarray())
    if len(small) < 3:
        return []
    v = np.stack(small).astype(np.int16)
    d = np.abs(np.diff(v, axis=0)).mean(axis=(1, 2, 3))
    out: list[float] = []
    for i in np.where(d > 18)[0]:
        near = np.concatenate([d[max(0, i - 8): i], d[i + 1: i + 9]])
        if d[i] > 3 * (np.median(near) + 1) and (not out or times[i + 1] - out[-1] > 0.2):
            out.append(round(times[i + 1], 3))
    return out[:limit]


def describe(ctx: Any, asset: dict[str, Any], a: float, b: float) -> dict[str, Any]:
    r: dict[str, Any] = {}
    if asset.get("has_audio"):
        pcm = ctx.media.store.ensure_raw(asset["id"], ctx.media.path(asset))
        r["loud_moments"] = loud_moments(pcm, a, b)
    if asset["kind"] == "video":
        r["scene_cuts"] = scene_cuts(ctx.media.path(asset), a, b)
    return r
