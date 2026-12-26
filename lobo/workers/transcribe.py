"""Processo de transcrição com Whisper (faster-whisper, na CPU em 8 bits)."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from .common import emit

MODEL_MB = {"tiny": 75, "base": 142, "small": 464, "medium": 1460, "large-v3-turbo": 1550}
MODEL_RAM_MB = {"tiny": 350, "base": 500, "small": 1000, "medium": 2300, "large-v3-turbo": 2500}


def model_dir(root: Path, name: str) -> Path:
    return root / f"whisper-{name}"


def model_ready(root: Path, name: str) -> bool:
    d = model_dir(root, name)
    return (d / "model.bin").exists() and (d / "config.json").exists() and (d / ".ok").exists()


def _download(root: Path, name: str) -> Path:
    d = model_dir(root, name)
    if model_ready(root, name):
        return d
    d.mkdir(parents=True, exist_ok=True)
    total = MODEL_MB[name]
    stop = threading.Event()

    def watch() -> None:
        while not stop.wait(0.7):
            mb = sum(f.stat().st_size for f in d.rglob("*") if f.is_file()) / 1048576
            emit("progress", stage=f"Baixando o modelo '{name}' ({mb:.0f} de ~{total} MB, só na primeira vez)",
                 p=min(0.14, 0.14 * mb / total))
    threading.Thread(target=watch, daemon=True).start()
    try:
        from faster_whisper.utils import download_model
        download_model(name, output_dir=str(d))
    except Exception as e:
        raise RuntimeError(f"Não consegui baixar o modelo '{name}'. Verifique a internet e tente de novo. Detalhe: {e}") from e
    finally:
        stop.set()
    (d / ".ok").write_text("ok")
    return d


def _audio(job: dict[str, Any]) -> np.ndarray:
    """Áudio mono 16 kHz do trecho pedido, a partir do cache PCM ou da mixagem da timeline."""
    import av
    from ..media.audio_store import SR, AudioStore
    st = AudioStore(Path(job["folder"]))
    t0, t1 = float(job.get("start") or 0), job.get("end")
    if job["source"] == "timeline":
        from ..core.model import doc_duration
        from ..core.projects import resolve
        from ..render import mixer
        doc = job["doc"]
        for _, c, a in mixer.audible_clips(doc):
            st.ensure_clip(c, str(resolve(job["folder"], a["path"])))
        total = min(doc_duration(doc), float(t1)) if t1 else doc_duration(doc)

        def read(i: int, n: int) -> np.ndarray:
            return (np.clip(mixer.mix(doc, st, i, n), -1, 1) * 32767).astype(np.int16)
        a0, a1 = int(t0 * SR), int(total * SR)
    else:
        pcm = st.ensure_raw(job["asset_id"], job["path"])

        def read(i: int, n: int) -> np.ndarray:
            return np.array(pcm[i:i + n])
        a0, a1 = int(t0 * SR), min(len(pcm), int(float(t1) * SR)) if t1 else len(pcm)
    rs = av.AudioResampler(format="s16", layout="mono", rate=16000)
    parts = []
    for i in range(a0, a1, SR * 20):
        x = read(i, min(SR * 20, a1 - i))
        f = av.AudioFrame.from_ndarray(x.reshape(1, -1), format="s16", layout="stereo")
        f.sample_rate = SR
        parts += [r.to_ndarray().reshape(-1).copy() for r in rs.resample(f)]
    parts += [r.to_ndarray().reshape(-1).copy() for r in rs.resample(None)]
    if not parts:
        raise ValueError("Não há áudio nesse trecho.")
    return np.concatenate(parts).astype(np.float32) / 32768.0


def main(job_file: str) -> int:
    job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    emit("progress", stage="Preparando áudio", p=0.0)
    audio = _audio(job)
    dur = len(audio) / 16000
    if dur < 0.1:
        raise ValueError("O trecho de áudio é curto demais.")
    d = _download(Path(job["models_dir"]), job["model"])
    emit("progress", stage="Carregando o modelo na memória", p=0.15)
    import psutil
    from faster_whisper import WhisperModel
    cores = psutil.cpu_count(logical=False) or 2
    model = WhisperModel(str(d), device="cpu", compute_type="int8", cpu_threads=max(2, cores - 1))
    emit("progress", stage="Transcrevendo", p=0.16)
    off = float(job.get("start") or 0)
    t0 = time.time()
    segs, info = model.transcribe(audio, language=job.get("language") or None, task=job.get("task", "transcribe"),
                                  vad_filter=True, word_timestamps=bool(job.get("words", True)), beam_size=int(job.get("beam", 2)),
                                  condition_on_previous_text=False, hotwords=job.get("vocabulary") or None)
    emit("language", language=info.language, probability=round(info.language_probability, 3))
    out = []
    for s in segs:
        txt = s.text.strip()
        if not txt:
            continue
        seg: dict[str, Any] = {"i": len(out), "start": round(s.start + off, 3), "end": round(s.end + off, 3), "text": txt}
        if s.words:
            seg["words"] = [[round(w.start + off, 3), round(w.end + off, 3), w.word, round(w.probability, 2)] for w in s.words]
        out.append(seg)
        el = time.time() - t0
        done = min(1.0, s.end / dur)
        emit("segment", segment=seg, p=0.16 + 0.83 * done, eta=round(el / max(done, 0.01) * (1 - done), 1))
    emit("result", data={"language": info.language, "duration": round(dur, 2), "segments": len(out),
                         "elapsed_s": round(time.time() - t0, 1)})
    return 0
