"""Leitura de informações de arquivos de mídia com PyAV (bibliotecas do FFmpeg embutidas)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import av

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpg", ".mpeg", ".wmv", ".flv", ".ts", ".mts", ".3gp",
             ".gif"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".wma", ".aiff", ".aif"}
MEDIA_EXT = IMAGE_EXT | VIDEO_EXT | AUDIO_EXT


class MediaError(ValueError):
    pass


def container_start(c: av.container.InputContainer) -> float:
    return (c.start_time or 0) / av.time_base


def frame_rotation(frame: Any) -> int:
    """Rotação (0/90/180/270, sentido anti-horário) gravada por celulares."""
    try:
        return int(round((frame.rotation or 0) / 90.0)) * 90 % 360
    except Exception:
        return 0


def probe(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.is_file():
        raise MediaError(f"Arquivo não encontrado: {p}")
    if p.stat().st_size == 0:
        raise MediaError(f"O arquivo está vazio: {p.name}")
    if p.suffix.lower() in IMAGE_EXT:
        return _probe_image(p)
    try:
        with av.open(str(p)) as c:
            vs = next((s for s in c.streams.video if not (int(s.disposition) & 1024)), None)   # 1024 = capa de música
            aus = c.streams.audio[0] if c.streams.audio else None
            if vs is None and aus is None:
                raise MediaError(f"{p.name} não tem vídeo nem áudio que eu consiga ler.")
            info: dict[str, Any] = {
                "kind": "video" if vs else "audio", "has_video": bool(vs), "has_audio": bool(aus),
                "size_bytes": p.stat().st_size, "container": c.format.name,
            }
            durs = []
            if c.duration:
                durs.append(c.duration / av.time_base)
            for s in (vs, aus):
                if s is not None and s.duration and s.time_base:
                    durs.append(float(s.duration * s.time_base))
            dur = durs[0] if durs else 0.0
            if vs:
                rate = vs.average_rate or vs.guessed_rate or vs.base_rate
                info.update(width=vs.codec_context.width, height=vs.codec_context.height, codec=vs.codec_context.name,
                            fps=round(float(rate), 4) if rate else 30.0, pix_fmt=vs.codec_context.pix_fmt or "")
                sar = vs.sample_aspect_ratio
                if sar and sar not in (0, 1):
                    info["width"] = int(round(info["width"] * float(sar)))
                rot = 0
                for frame in c.decode(vs):
                    rot = frame_rotation(frame)
                    break
                else:
                    raise MediaError(f"Não consegui decodificar nenhum quadro de {p.name}.")
                if rot in (90, 270):
                    info["width"], info["height"] = info["height"], info["width"]
                info["rotation"] = rot
            if aus:
                info.update(audio_codec=aus.codec_context.name, sample_rate=aus.codec_context.sample_rate,
                            channels=aus.codec_context.channels)
            if dur <= 0:
                dur = _scan_duration(p)
            info["duration"] = round(dur, 6)
            return info
    except MediaError:
        raise
    except (av.error.FFmpegError, OSError, ValueError) as e:
        raise MediaError(f"Não consegui abrir {p.name}: {e}") from e


def _scan_duration(p: Path) -> float:
    end = 0.0
    with av.open(str(p)) as c:
        base = container_start(c)
        for pkt in c.demux():
            if pkt.pts is not None:
                end = max(end, float((pkt.pts + (pkt.duration or 0)) * pkt.time_base) - base)
    return end


def _probe_image(p: Path) -> dict[str, Any]:
    import cv2
    img = read_image(p)
    if img is None:
        raise MediaError(f"Não consegui ler a imagem {p.name}.")
    del cv2
    return {"kind": "image", "has_video": False, "has_audio": False, "size_bytes": p.stat().st_size,
            "width": img.shape[1], "height": img.shape[0], "duration": 0.0, "codec": p.suffix.lower().lstrip(".")}


def read_image(p: str | Path):
    """Lê a imagem como BGRA pré-multiplicada (uint8). Aceita caminhos com acentos no Windows."""
    import cv2
    import numpy as np
    try:
        data = np.fromfile(str(p), dtype=np.uint8)
    except OSError:
        return None
    probe_ = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
    if probe_ is None:
        return None
    if probe_.ndim == 3 and probe_.shape[2] == 4:
        img = probe_
        if img.dtype != np.uint8:
            img = (img / 257).astype(np.uint8)
        return premultiply(img)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)           # aplica a orientação EXIF
    return cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)


def premultiply(img):
    import cv2
    a = img[:, :, 3]
    if a.min() == 255:
        return img
    a3 = cv2.merge([a, a, a, np_full(a)])
    return cv2.multiply(img, a3, scale=1 / 255.0)


def np_full(a):
    import numpy as np
    return np.full_like(a, 255)
