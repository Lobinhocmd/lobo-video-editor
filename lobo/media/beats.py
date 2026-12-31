"""Batidas de uma música por detecção de pancadas (onset detection).

O FFmpeg separa o som em grave, médio e agudo. Em cada faixa, o volume é medido a cada 10 ms e cada subida brusca é uma
pancada. As mais fortes, de preferência graves, viram as batidas principais; onde o grave some, valem as agudas.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Any, Callable

import av
import numpy as np

SR = 48000
HOP = SR // 100                          # 10 ms
FINE = SR // 1000                        # 1 ms, para acertar o começo da pancada
BANDS = ("grave", "medio", "agudo")
_FILTERS = {"grave": [("lowpass", "f=150:p=2")] * 2,
            "medio": [("highpass", "f=250:p=2"), ("lowpass", "f=3000:p=2")],
            "agudo": [("highpass", "f=6000:p=2")] * 2}
MAIN_GAP = 0.28


def _envelopes(pcm: np.ndarray, band: str, cancelled: Callable[[], bool] | None = None) -> np.ndarray:
    """Energia média por milissegundo da faixa."""
    g = av.filter.Graph()
    src = g.add_abuffer(format="flt", sample_rate=SR, layout="mono", time_base=Fraction(1, SR))
    last = src
    for name, args in _FILTERS[band]:
        f = g.add(name, args)
        last.link_to(f)
        last = f
    sink = g.add("abuffersink")
    last.link_to(sink)
    g.configure()
    out: list[np.ndarray] = []
    rest = np.zeros(0, np.float32)

    def pull() -> None:
        nonlocal rest
        while True:
            try:
                f = sink.pull()
            except (av.error.BlockingIOError, av.error.EOFError):
                return
            x = np.concatenate([rest, f.to_ndarray().reshape(-1).astype(np.float32)])
            k = len(x) // FINE * FINE
            out.append((x[:k].reshape(-1, FINE) ** 2).mean(axis=1))
            rest = x[k:]
    n = SR * 2
    for i in range(0, len(pcm), n):
        if cancelled and cancelled():
            raise InterruptedError("cancelado")
        x = (np.asarray(pcm[i:i + n], np.float32).mean(axis=1) / 32768)[None]
        f = av.AudioFrame.from_ndarray(np.ascontiguousarray(x), format="flt", layout="mono")
        f.sample_rate, f.pts = SR, i
        src.push(f)
        pull()
    src.push(None)
    pull()
    return np.concatenate(out) if out else np.zeros(0, np.float32)


def _onsets(ms: np.ndarray, sensitivity: float) -> list[tuple[float, float]]:
    """[(tempo, força 0–100)] das subidas bruscas de volume em uma faixa."""
    n = len(ms) // 10
    if n < 20:
        return []
    e = ms[:n * 10].reshape(n, 10).mean(axis=1)
    db = 10 * np.log10(e + 1e-10)
    top = float(np.percentile(db, 99))
    if top < -60:                                                    # faixa praticamente vazia
        return []
    db = np.maximum(db, top - 42)
    pad = np.concatenate([np.full(6, db[0]), db])
    before = np.min(np.stack([pad[6 - k: 6 - k + n] for k in range(2, 6)]), axis=0)      # o mais baixo dos 50 ms anteriores
    peak = np.maximum(db, np.concatenate([db[1:], db[-1:]]))
    rise = np.maximum(0.0, peak - before)
    # o normal do trecho: som contínuo que oscila não é batida
    w = 75
    pr = np.pad(rise, w, mode="reflect")
    usual = np.array([np.median(pr[i:i + 2 * w + 1]) for i in range(0, n, 10)]).repeat(10)[:n]
    need = 3.0 + (1 - sensitivity) * 7.0 + usual
    out: list[tuple[float, float]] = []
    for i in np.where((rise > need) & (peak > top - 26 - 10 * sensitivity))[0]:
        a, b = max(0, i - 4), min(n, i + 5)
        if rise[i] < rise[a:b].max() or (out and i * 0.01 - out[-1][0] < 0.06):
            continue
        # ponto exato: onde o volume passa de um terço da subida
        j0, j1 = max(0, i * 10 - 40), min(len(ms), i * 10 + 40)
        amp = np.sqrt(np.convolve(ms[j0:j1], np.ones(4) / 4, "same"))
        k = int(np.argmax(amp))
        lo = float(amp[:k + 1].min())
        up = np.where(amp[:k + 1] <= lo + (amp[k] - lo) * 0.33)[0]
        t = (j0 + (int(up[-1]) + 1 if len(up) else k)) / 1000
        force = 100 * min(1.0, 0.55 * min(1.0, rise[i] / 24) + 0.45 * min(1.0, max(0.0, (peak[i] - top + 24) / 24)))
        if out and t - out[-1][0] < 0.05:
            continue
        out.append((round(t, 3), round(force, 1)))
    return out


def _bpm(low: np.ndarray, high: np.ndarray) -> float | None:
    """Andamento aproximado, pela repetição das subidas de volume."""
    def flux(ms: np.ndarray) -> np.ndarray:
        n = len(ms) // 10
        d = np.log1p(200 * np.sqrt(ms[:n * 10].reshape(n, 10).mean(axis=1)))
        return np.maximum(0, np.diff(d, prepend=d[:1]))
    x = flux(low) + 0.5 * flux(high)
    if len(x) < 800 or x.max() <= 0:
        return None
    x = x - x.mean()
    m = 1 << int(np.ceil(np.log2(2 * len(x))))
    ac = np.fft.irfft(np.abs(np.fft.rfft(x, m)) ** 2)[:400]
    if ac[0] <= 0:
        return None
    best, score = None, 0.0
    for b in np.arange(70, 180.5, 0.5):
        lag = 6000 / b
        s = sum(np.interp(lag * k, np.arange(400), ac) for k in (1, 2, 4) if lag * k < 399) / ac[0]
        s *= np.exp(-0.5 * (np.log2(b / 120) / 0.7) ** 2)
        if s > score:
            best, score = float(b), s
    return best if score > 0.12 else None


def choose(hits: list[list[Any]], a: float = 0.0, b: float = 1e9, gap: float = MAIN_GAP, count: int | None = None) -> list[list[Any]]:
    """As melhores pancadas entre a e b, com pelo menos gap segundos entre elas: primeiro as graves; nos vazios, as outras."""
    pool = [h for h in hits if a - 1e-6 <= h[0] <= b + 1e-6]
    got: list[list[Any]] = []

    def take(cands: list[list[Any]], room: float) -> None:
        for h in sorted(cands, key=lambda h: -h[2]):
            if all(abs(h[0] - g[0]) >= room - 1e-6 for g in got):
                got.append(h)
    low = [h for h in pool if h[1] == "grave"]
    ref = float(np.percentile([h[2] for h in low], 75)) if low else 0.0
    take([h for h in low if h[2] >= max(35.0, ref * 0.6)], gap)
    beat = max(gap, float(np.median(np.diff(sorted(g[0] for g in got)))) if len(got) > 2 else gap)
    base = list(got)
    for band in ("agudo", "medio"):
        # só onde não há grave por perto
        free = [h for h in pool if h[1] == band and h[2] >= 45 and all(abs(h[0] - g[0]) > beat * 0.9 for g in base)]
        take(free, gap)
    if count and len(got) > count:
        got = sorted(got, key=lambda h: -(h[2] + (15 if h[1] == "grave" else 0)))
        keep: list[list[Any]] = []
        room = (min(b, max(h[0] for h in got)) - max(a, min(h[0] for h in got))) / count * 0.6
        while len(keep) < count and room > gap * 0.5:                # espalha pelo trecho em vez de juntar tudo no refrão
            keep = []
            for h in got:
                if all(abs(h[0] - g[0]) >= room for g in keep):
                    keep.append(h)
            room *= 0.8
        got = sorted(keep, key=lambda h: -h[2])[:count]
    return sorted(got, key=lambda h: h[0])


def detect(pcm: np.ndarray, sensitivity: float = 0.5, progress: Callable[[float], None] | None = None,
           cancelled: Callable[[], bool] | None = None) -> dict[str, Any]:
    """{"bpm", "hits": [[tempo, faixa, força, principal]]}, com pancadas simultâneas de faixas diferentes unidas."""
    env = {}
    for i, b in enumerate(BANDS):
        env[b] = _envelopes(pcm, b, cancelled)
        if progress:
            progress((i + 1) / 3.5)
    raw = sorted(([t, b, f] for b in BANDS for t, f in _onsets(env[b], sensitivity)), key=lambda h: h[0])
    hits: list[list[Any]] = []
    for h in raw:
        g = hits[-1] if hits else None
        if g and h[0] - g[0] < 0.035:                                 # a mesma pancada ouvida em outra faixa
            if g[1] != "grave" and (h[1] == "grave" or h[2] > g[2]):
                t = min(g[0], h[0])
                g[1], g[2] = h[1], max(h[2], g[2] if h[1] != "grave" else h[2])
                g[0] = t
            continue
        hits.append(h)
    main = {id(h) for h in choose(hits)}
    return {"bpm": _bpm(env["grave"], env["agudo"]), "sensitivity": sensitivity,
            "hits": [[round(float(h[0]), 3), h[1], int(round(h[2])), 1 if id(h) in main else 0] for h in hits][:6000]}
