"""Áudio decodificado em cache (PCM 48 kHz estéreo 16 bits) para mixagem precisa e forma de onda."""
from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import uuid
from pathlib import Path
from typing import Any, Callable

import av
import numpy as np

from .probe import container_start

SR = 48000
PEAKS_PER_SEC = 100


def _replace(tmp: Path, dest: Path) -> None:
    for i in range(20):
        try:
            os.replace(tmp, dest)
            return
        except PermissionError:
            if dest.exists():          # outro processo já gerou o mesmo arquivo
                tmp.unlink(missing_ok=True)
                return
            threading.Event().wait(0.05)
    raise PermissionError(f"Não consegui gravar {dest}")


def decode_pcm(src: str, dest: Path, progress: Callable[[float], None] | None = None,
               cancelled: Callable[[], bool] | None = None) -> None:
    tmp = dest.with_name(dest.name + f".{uuid.uuid4().hex[:6]}.tmp")
    try:
        with av.open(src) as c, open(tmp, "wb") as out:
            s = c.streams.audio[0]
            s.cctx.thread_type = "AUTO"
            base = container_start(c)
            total = (c.duration or 0) / av.time_base
            rs = av.AudioResampler(format="s16", layout="stereo", rate=SR)
            written, first, last_p = 0, True, 0.0
            it = c.decode(s)
            while True:
                try:
                    f = next(it)
                except (StopIteration, av.error.EOFError):
                    break
                except av.error.InvalidDataError:
                    continue
                if cancelled and cancelled():
                    raise InterruptedError("cancelado")
                t = (float(f.pts * f.time_base) - base) if f.pts is not None else written / SR
                if first:
                    if t > 0.001:                       # áudio que começa depois do vídeo
                        n = int(round(t * SR))
                        out.write(bytes(n * 4))
                        written += n
                    first = False
                else:
                    gap = int(round(t * SR)) - written
                    if gap > SR // 10:                  # buraco no meio do arquivo: mantém o sincronismo
                        out.write(bytes(gap * 4))
                        written += gap
                for r in rs.resample(f):
                    b = r.to_ndarray().tobytes()
                    out.write(b)
                    written += len(b) // 4
                if progress and total and t / total - last_p > 0.02:
                    last_p = t / total
                    progress(min(1.0, last_p))
            for r in rs.resample(None):
                out.write(r.to_ndarray().tobytes())
        _replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def _filters(fx: list[dict[str, Any]], tempo: float) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for f in fx:
        p, t = f["params"], f["type"]
        if t == "lowpass":
            out.append(("lowpass", f"f={p['frequency']}"))
        elif t == "highpass":
            out.append(("highpass", f"f={p['frequency']}"))
        elif t == "bass":
            out.append(("bass", f"g={p['gain_db']}"))
        elif t == "treble":
            out.append(("treble", f"g={p['gain_db']}"))
        elif t == "echo":
            out.append(("aecho", f"0.9:0.9:{p['delay_ms']}:{p['decay']}"))
        elif t == "compressor":
            out.append(("acompressor", f"threshold={10 ** (p['threshold_db'] / 20):.6f}:ratio={p['ratio']}"
                                       ":attack=10:release=200:makeup=2"))
        elif t == "denoise":
            out.append(("afftdn", f"nr={max(0.01, p['amount_db'])}:nf=-40"))
        elif t == "normalize":
            out.append(("dynaudnorm", "f=250:g=15"))
        elif t == "telephone":
            out += [("highpass", "f=400"), ("lowpass", "f=3200"), ("volume", "1.4")]
    while tempo > 2.0:
        out.append(("atempo", "2.0"))
        tempo /= 2.0
    while tempo < 0.5:
        out.append(("atempo", "0.5"))
        tempo /= 0.5
    if abs(tempo - 1) > 1e-6:
        out.append(("atempo", f"{tempo:.6f}"))
    return out


def process_pcm(src: Path, dest: Path, fx: list[dict[str, Any]], tempo: float) -> None:
    """Aplica efeitos e/ou mudança de velocidade sem alterar o tom."""
    g = av.filter.Graph()
    last = g.add_abuffer(sample_rate=SR, format="s16", layout="stereo", time_base=__import__("fractions").Fraction(1, SR))
    for name, args in [*_filters(fx, tempo), ("aformat", f"sample_fmts=s16:sample_rates={SR}:channel_layouts=stereo")]:
        n = g.add(name, args)
        last.link_to(n)
        last = n
    sink = g.add("abuffersink")
    last.link_to(sink)
    g.configure()
    data = np.memmap(src, dtype=np.int16, mode="r")
    tmp = dest.with_name(dest.name + f".{uuid.uuid4().hex[:6]}.tmp")

    def drain(out: Any) -> None:
        while True:
            try:
                out.write(g.pull().to_ndarray().tobytes())
            except (av.error.BlockingIOError, av.error.EOFError):
                return
    try:
        with open(tmp, "wb") as out:
            step = SR // 2 * 2
            for i in range(0, len(data), step):
                chunk = np.array(data[i:i + step])
                f = av.AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="stereo")
                f.sample_rate, f.pts = SR, i // 2
                f.time_base = __import__("fractions").Fraction(1, SR)
                g.push(f)
                drain(out)
            g.push(None)
            drain(out)
        _replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


class AudioStore:
    """Dá acesso ao PCM de cada mídia. ensure* pode demorar; raw()/processed() nunca bloqueiam."""

    def __init__(self, folder: Path) -> None:
        self.dir = Path(folder) / "cache"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._maps: dict[str, np.ndarray] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def _lock(self, k: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(k, threading.Lock())

    def raw_path(self, asset_id: str) -> Path:
        return self.dir / f"pcm_{asset_id}.raw"

    def _map(self, p: Path) -> np.ndarray | None:
        m = self._maps.get(p.name)
        if m is not None:
            return m
        try:
            n = p.stat().st_size // 4
        except OSError:
            return None
        m = np.zeros((0, 2), np.int16) if n == 0 else np.memmap(p, dtype=np.int16, mode="r", shape=(n, 2))
        self._maps[p.name] = m
        return m

    def raw(self, asset_id: str) -> np.ndarray | None:
        return self._map(self.raw_path(asset_id))

    def ensure_raw(self, asset_id: str, src: str, progress: Callable[[float], None] | None = None,
                   cancelled: Callable[[], bool] | None = None) -> np.ndarray:
        p = self.raw_path(asset_id)
        with self._lock(p.name):
            if not p.exists():
                decode_pcm(src, p, progress, cancelled)
        return self._map(p)

    @staticmethod
    def needs(clip: dict[str, Any]) -> tuple[list[dict[str, Any]], float]:
        """(efeitos de áudio ativos, tempo) que exigem uma versão processada."""
        from ..core.catalog import AUDIO_EFFECTS
        fx = [{"type": f["type"], "params": f["params"]} for f in clip.get("effects", [])
              if f.get("enabled", True) and f["type"] in AUDIO_EFFECTS]
        tempo = 1.0
        if clip.get("preserve_pitch", True) and not clip["keyframes"].get("speed"):
            sp = clip.get("speed", 1.0)
            tempo = 1.0 if abs(sp - 1) < 1e-6 else sp
        return fx, tempo

    def processed_path(self, clip: dict[str, Any]) -> tuple[Path, list, float] | None:
        fx, tempo = self.needs(clip)
        if not fx and tempo == 1.0:
            return None
        h = hashlib.sha1(json.dumps([clip["asset_id"], fx, round(tempo, 6)], sort_keys=True).encode()).hexdigest()[:16]
        return self.dir / f"fx_{h}.raw", fx, tempo

    def ensure_clip(self, clip: dict[str, Any], src: str) -> None:
        self.ensure_raw(clip["asset_id"], src)
        r = self.processed_path(clip)
        if r:
            p, fx, tempo = r
            with self._lock(p.name):
                if not p.exists():
                    process_pcm(self.raw_path(clip["asset_id"]), p, fx, tempo)

    def for_clip(self, clip: dict[str, Any]) -> tuple[np.ndarray, float] | None:
        """(PCM, divisor do tempo de origem) ou None se ainda não estiver pronto."""
        r = self.processed_path(clip)
        if r:
            m = self._map(r[0])
            return None if m is None else (m, r[2])
        m = self.raw(clip["asset_id"])
        return None if m is None else (m, 1.0)

    # ------------------------------------------------------------ forma de onda
    def ensure_peaks(self, asset_id: str) -> np.ndarray:
        """Picos (mín., máx.) por 1/100 s, float32 em [-1, 1]."""
        p = self.dir / f"peaks_{asset_id}.npy"
        with self._lock(p.name):
            if p.exists():
                return np.load(p)
            pcm = self.raw(asset_id)
            if pcm is None:
                raise FileNotFoundError("áudio ainda não processado")
            step = SR // PEAKS_PER_SEC
            n = math.ceil(len(pcm) / step)
            out = np.zeros((n, 2), np.float32)
            block = step * 6000
            for i in range(0, len(pcm), block):
                x = np.asarray(pcm[i:i + block])
                m = math.ceil(len(x) / step)
                if len(x) < m * step:
                    x = np.vstack([x, np.zeros((m * step - len(x), 2), np.int16)])
                x = x.reshape(m, step * 2)
                k = i // step
                out[k:k + m, 0], out[k:k + m, 1] = x.min(1) / 32768.0, x.max(1) / 32768.0
            tmp = p.with_name(p.stem + f".{uuid.uuid4().hex[:6]}.tmp.npy")
            np.save(tmp, out)
            _replace(tmp, p)
            return out
