"""Codificação do vídeo final com PyAV: software (x264/x265/VP9) ou placa de vídeo (AMD/NVIDIA/Intel)."""
from __future__ import annotations

import io
import queue
import threading
import time
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable

import av
import numpy as np
from av.video.reformatter import VideoReformatter

from ..core.model import backdrop_active, doc_duration
from ..media.audio_store import SR, AudioStore
from . import mixer
from .compositor import Compositor
from .textdraw import qimage_array

FORMATS = {"mp4": "mp4", "mov": "mov", "mkv": "matroska", "webm": "webm"}
AUDIO_FORMATS = {"mp3": ("mp3", "libmp3lame"), "wav": ("wav", "pcm_s16le"), "m4a": ("ipod", "aac")}
QUALITY = {"baixa": 28, "media": 23, "alta": 19, "maxima": 15}
HW = {"h264": ("h264_amf", "h264_nvenc", "h264_qsv"), "h265": ("hevc_amf", "hevc_nvenc", "hevc_qsv")}
_WARM = 10
SW = {"h264": "libx264", "h265": "libx265", "vp9": "libvpx-vp9"}


def fps_fraction(fps: float) -> Fraction:
    for base in (24, 30, 48, 60, 120):
        if abs(fps - base * 1000 / 1001) < 0.005:
            return Fraction(base * 1000, 1001)
    return Fraction(fps).limit_denominator(1000)


def _options(codec: str, q: int, preset: str, bitrate: int | None) -> dict[str, str]:
    if codec.endswith("_amf"):
        o = {"quality": {"rapido": "speed", "equilibrado": "balanced"}.get(preset, "quality"), "usage": "transcoding"}
        o.update({"rc": "vbr_peak"} if bitrate else {"rc": "cqp", "qp_i": str(q), "qp_p": str(q + 2)})
        if codec.startswith("h264") and not bitrate:
            o["qp_b"] = str(q + 4)
        return o
    if codec.endswith("_nvenc"):
        return {"preset": {"rapido": "p2", "equilibrado": "p4"}.get(preset, "p6"),
                **({} if bitrate else {"rc": "constqp", "qp": str(q)})}
    if codec.endswith("_qsv"):
        return {"preset": {"rapido": "veryfast", "equilibrado": "medium"}.get(preset, "slow"),
                **({} if bitrate else {"global_quality": str(q)})}
    if codec == "libvpx-vp9":
        return {"deadline": "realtime" if preset == "rapido" else "good", "cpu-used": "6" if preset == "rapido" else "4",
                "row-mt": "1", **({} if bitrate else {"crf": str(min(63, q + 10)), "b": "0"})}
    pr = {"rapido": "veryfast", "equilibrado": "fast"}.get(preset, "medium")
    o = {"preset": pr, **({} if bitrate else {"crf": str(q + (3 if codec == "libx265" else 0))})}
    if codec == "libx265":
        o["x265-params"] = "log-level=error"
    return o


def _add_video(c: Any, codec: str, w: int, h: int, rate: Fraction, q: int, preset: str, bitrate: int | None) -> Any:
    s = c.add_stream(codec, rate=rate, options=_options(codec, q, preset, bitrate))
    s.cctx.width, s.cctx.height = w, h
    s.cctx.pix_fmt = "nv12" if codec.endswith(("_amf", "_qsv")) else "yuv420p"
    cc = s.codec_context
    cc.time_base = 1 / rate
    cc.colorspace = cc.color_primaries = cc.color_trc = 1       # BT.709
    cc.color_range = 1                                          # faixa limitada (padrão de vídeo)
    cc.gop_size = max(1, int(round(float(rate) * 2)))
    if bitrate:
        cc.bit_rate = bitrate
    if codec in ("libx265", "hevc_amf", "hevc_nvenc", "hevc_qsv"):
        try:
            cc.codec_tag = "hvc1"
        except Exception:
            pass
    return s


def test_encoder(codec: str) -> bool:
    """Codifica alguns quadros de verdade: 'existe na biblioteca' não garante que a placa aceite."""
    try:
        b = io.BytesIO()
        with av.open(b, "w", format="mp4") as c:
            s = _add_video(c, codec, 640, 360, Fraction(30), 24, "rapido", None)
            for i in range(5):
                f = av.VideoFrame.from_ndarray(np.full((360, 640, 4), 40 * i, np.uint8), format="bgra")
                f = f.reformat(format=s.cctx.pix_fmt, dst_colorspace=1)
                f.pts, f.time_base = i, Fraction(1, 30)
                c.mux(s.encode(f))
            c.mux(s.encode(None))
        return len(b.getvalue()) > 500
    except Exception:
        return False


def detect_encoders() -> dict[str, list[str]]:
    out = {}
    for fam in ("h264", "h265"):
        out[fam] = [c for c in HW[fam] if test_encoder(c)] + ([SW[fam]] if test_encoder(SW[fam]) else [])
    out["vp9"] = [SW["vp9"]] if SW["vp9"] in av.codecs_available else []
    return out


class Exporter:
    def __init__(self, doc: dict[str, Any], folder: str, st: dict[str, Any],
                 progress: Callable[..., None] = lambda **k: None) -> None:
        self.doc, self.folder, self.st, self.progress = doc, folder, st, progress
        self.w, self.h = int(st["width"]) // 2 * 2, int(st["height"]) // 2 * 2
        self.rate = fps_fraction(float(st["fps"]))
        self.start = max(0.0, float(st.get("start") or 0))
        end = st.get("end")
        self.end = min(doc_duration(doc), float(end)) if end else doc_duration(doc)
        if self.end - self.start < 0.02:
            raise ValueError("Não há nada para exportar: a timeline está vazia nesse intervalo.")
        self.total = max(1, int(round((self.end - self.start) * float(self.rate))))
        self.q = int(st.get("crf") or QUALITY.get(st.get("quality", "alta"), 19))
        self.store = AudioStore(Path(folder))
        self.audio = bool(st.get("audio", True))

    def prepare_audio(self) -> None:
        from ..core.projects import resolve
        clips = [(c, a) for _, c, a in mixer.audible_clips(self.doc)] if self.audio or backdrop_active(self.doc) else []
        for i, (c, a) in enumerate(clips):
            self.progress(stage="Preparando áudio", p=i / max(1, len(clips)) * 0.02)
            self.store.ensure_clip(c, str(resolve(self.folder, a["path"])))

    def codec_candidates(self) -> list[str]:
        fam, hw = self.st.get("codec", "h264"), self.st.get("hardware", "auto")
        if self.st["format"] == "webm":
            fam = "vp9"
        known = (self.st.get("encoders") or {}).get(fam)
        sw = [SW[fam]]
        if hw == "off" or fam == "vp9":
            return sw
        hws = [c for c in (known if known is not None else HW[fam]) if c in HW[fam]]
        if hw == "on" and not hws:
            raise ValueError("Nenhum codificador de placa de vídeo funcionou neste computador. Use hardware='off'.")
        return hws + sw

    def _frames(self, idx: list[int], out: "queue.Queue[Any]", stop: threading.Event, stats: dict[str, float]) -> None:
        comp = Compositor(self.folder, readers=4, threads=0)
        comp.store = self.store
        ref = VideoReformatter()
        try:
            for n, i in enumerate(idx):
                if stop.is_set():
                    break
                t0 = time.perf_counter()
                t = self.start + i / float(self.rate) + 1e-6
                img = comp.render(self.doc, t, self.w, self.h)
                f = av.VideoFrame.from_ndarray(qimage_array(img), format="bgra")
                f = ref.reformat(f, format=self.pix, dst_colorspace=1, dst_color_range=1)
                f.pts, f.time_base = n, 1 / self.rate
                stats["compose"] = stats.get("compose", 0) + time.perf_counter() - t0
                while not stop.is_set():
                    try:
                        out.put(f, timeout=0.5)
                        break
                    except queue.Full:
                        continue
            out.put(None)
        except Exception as e:
            out.put(e)
        finally:
            comp.close()

    def run(self, path: str) -> dict[str, Any]:
        self.prepare_audio()
        if self.st["format"] in AUDIO_FORMATS:
            return self._run_audio(path)
        last: Exception | None = None
        for codec in self.codec_candidates():
            try:
                return self._encode(path, codec, list(range(self.total)))
            except (av.error.FFmpegError, ValueError) as e:       # driver recusou: tenta o próximo
                last = e
                self.progress(stage=f"{codec} não funcionou ({e}); tentando outro codificador", p=0.02)
        raise RuntimeError(f"Falha ao codificar o vídeo: {last}")

    def _encode(self, target: Any, codec: str, idx: list[int], fmt: str | None = None) -> dict[str, Any]:
        fmt = fmt or self.st["format"]
        opts = {"movflags": "+faststart"} if fmt in ("mp4", "mov") and isinstance(target, str) else {}
        br = int(float(self.st["video_bitrate_kbps"]) * 1000) if self.st.get("video_bitrate_kbps") else None
        t0 = time.time()
        stats: dict[str, float] = {}
        enc_time = 0.0
        size = 0
        with av.open(target, "w", format=FORMATS[fmt], container_options=opts) as c:
            v = _add_video(c, codec, self.w, self.h, self.rate, self.q, self.st.get("preset", "equilibrado"), br)
            self.pix = v.cctx.pix_fmt
            a = None
            if self.audio:
                a = c.add_stream("libopus" if fmt == "webm" else "aac", rate=SR, layout="stereo")
                a.bit_rate = int(float(self.st.get("audio_bitrate_kbps") or 192) * 1000)
            q: queue.Queue[Any] = queue.Queue(maxsize=6)
            stop = threading.Event()
            th = threading.Thread(target=self._frames, args=(idx, q, stop, stats), daemon=True)
            th.start()
            asink = _AudioSink(self, a, c) if a is not None else None
            n, last_p = 0, 0.0
            mark = steady = 0.0                      # ritmo depois do aquecimento (abrir arquivos, ligar o codificador)
            try:
                while True:
                    f = q.get()
                    if f is None:
                        break
                    if isinstance(f, Exception):
                        raise RuntimeError(f"Erro ao compor o quadro {n}: {f}") from f
                    e0 = time.perf_counter()
                    for pkt in v.encode(f):
                        size += pkt.size
                        c.mux(pkt)
                    enc_time += time.perf_counter() - e0
                    n += 1
                    if n == _WARM:
                        mark = time.perf_counter()
                    elif n > _WARM:
                        steady = (n - _WARM) / (time.perf_counter() - mark)
                    if asink:
                        asink.until(n / float(self.rate))
                    now = time.time()
                    if now - last_p > 0.4:
                        last_p = now
                        r = n / (now - t0)
                        self.progress(stage="Renderizando", p=0.02 + 0.97 * n / len(idx), frame=n, total=len(idx),
                                      fps=round(r, 1), eta=round((len(idx) - n) / r, 1), encoder=codec)
                for pkt in v.encode(None):
                    size += pkt.size
                    c.mux(pkt)
                if asink:
                    asink.finish(len(idx) / float(self.rate))
                self.progress(stage="Finalizando arquivo", p=0.99, encoder=codec)
            finally:
                stop.set()
                th.join(timeout=20)
        el = time.time() - t0
        return {"encoder": codec, "hardware": codec in HW["h264"] + HW["h265"], "frames": n, "elapsed_s": round(el, 2),
                "average_fps": round(n / max(el, 1e-6), 1), "compose_s": stats.get("compose", 0), "encode_s": enc_time, "steady_fps": steady,
                "video_bytes": size, "width": self.w, "height": self.h, "fps": round(float(self.rate), 3),
                "duration": round(self.total / float(self.rate), 3)}

    def _run_audio(self, path: str) -> dict[str, Any]:
        fmt, codec = AUDIO_FORMATS[self.st["format"]]
        t0, dur = time.time(), self.end - self.start
        with av.open(path, "w", format=fmt) as c:
            a = c.add_stream(codec, rate=SR, layout="stereo")
            if codec != "pcm_s16le":
                a.bit_rate = int(float(self.st.get("audio_bitrate_kbps") or 192) * 1000)
            sink = _AudioSink(self, a, c)
            t = 0.0
            while t < dur:
                t = min(dur, t + 2.0)
                sink.until(t)
                self.progress(stage="Exportando áudio", p=0.02 + 0.97 * t / dur)
            sink.finish(dur)
        return {"encoder": codec, "hardware": False, "elapsed_s": round(time.time() - t0, 2), "duration": round(dur, 3)}

    def estimate(self) -> dict[str, Any]:
        """Renderiza amostras reais da timeline e projeta tempo e tamanho."""
        self.prepare_audio()
        per = 36
        if self.total <= per * 4:
            groups = [list(range(self.total))]
        else:
            groups = [list(range(int(self.total * p), int(self.total * p) + per)) for p in (0.08, 0.35, 0.62, 0.88)]
        audio, self.audio = self.audio, False
        report, self.progress = self.progress, lambda **k: None
        last: Exception | None = None
        for codec in self.codec_candidates():
            try:
                comp = enc = secs = 0.0
                by = n = 0
                for g in groups:
                    r = self._encode(io.BytesIO(), codec, [i for i in g if i < self.total], "mp4" if codec != SW["vp9"] else "webm")
                    secs += r["frames"] / (r["steady_fps"] or r["average_fps"])
                    comp, enc, by, n = comp + r["compose_s"], enc + r["encode_s"], by + r["video_bytes"], n + r["frames"]
                    report(stage="Medindo", p=0.1 + 0.8 * n / sum(map(len, groups)))
                per_frame = secs / n
                dur = self.total / float(self.rate)
                ab = float(self.st.get("audio_bitrate_kbps") or 192) * 125 * dur if audio else 0
                return {"encoder": codec, "estimated_seconds": round(self.total * per_frame + 2, 1),
                        "estimated_size_mb": round((by / n * self.total + ab) / 1048576, 1),
                        "render_fps": round(1 / per_frame, 1), "realtime_factor": round(1 / per_frame / float(self.rate), 2),
                        "bottleneck": "composição (CPU)" if comp > enc else "codificação",
                        "total_frames": self.total, "video_duration_s": round(dur, 2), "sampled_frames": n}
            except (av.error.FFmpegError, ValueError) as e:
                last = e
        raise RuntimeError(f"Não consegui medir: {last}")


class _AudioSink:
    def __init__(self, ex: Exporter, stream: Any, container: Any) -> None:
        self.ex, self.s, self.c = ex, stream, container
        self.done = 0
        self.first = int(round(ex.start * SR))
        self.fifo = av.AudioFifo()
        self.fmt = stream.codec_context.format.name if stream.codec_context.format else "fltp"
        self.rs = av.AudioResampler(format=self.fmt, layout="stereo", rate=SR)
        if not stream.codec_context.is_open:
            stream.codec_context.open()
        self.size = stream.codec_context.frame_size or 1024

    def until(self, t: float, flush: bool = False) -> None:
        want = int(round(t * SR))
        while self.done < want and (flush or want - self.done >= SR // 10):
            n = min(SR // 2, want - self.done)
            x = mixer.mix(self.ex.doc, self.ex.store, self.first + self.done, n)
            f = av.AudioFrame.from_ndarray(np.ascontiguousarray(x.reshape(1, -1)), format="flt", layout="stereo")
            f.sample_rate, f.pts, f.time_base = SR, self.done, Fraction(1, SR)
            self.done += n
            for r in self.rs.resample(f):
                self.fifo.write(r)
            self._drain(False)

    def _drain(self, partial: bool) -> None:
        while self.fifo.samples >= self.size or (partial and self.fifo.samples > 0):
            f = self.fifo.read(min(self.size, self.fifo.samples))
            self.c.mux(self.s.encode(f))

    def finish(self, t: float) -> None:
        self.until(t, True)
        for r in self.rs.resample(None):
            self.fifo.write(r)
        self._drain(True)
        self.c.mux(self.s.encode(None))
