"""Tira o fundo de uma imagem com uma rede de recorte (ONNX), no próprio computador."""
from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .common import emit

_REL = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/"
# nome: (arquivo, bytes, sha256, tamanho de entrada, média, desvio)
MODELS: dict[str, tuple[str, int, str, int, tuple, tuple]] = {
    "melhor": ("isnet-general-use.onnx", 178648008, "60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a", 1024,
               (0.5, 0.5, 0.5), (1.0, 1.0, 1.0)),
    "leve": ("u2netp.onnx", 4574861, "309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8", 320,
             (0.485, 0.456, 0.406), (0.229, 0.224, 0.225)),
}
RAM_MB = {"melhor": 900, "leve": 300}


def model_file(root: Path, name: str) -> Path:
    return root / "recorte" / MODELS[name][0]


def model_ready(root: Path, name: str) -> bool:
    f = model_file(root, name)
    return f.exists() and f.stat().st_size == MODELS[name][1]


def _model(root: Path, name: str) -> Path:
    f = model_file(root, name)
    if model_ready(root, name):
        return f
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp, total, h, n = f.with_suffix(".tmp"), MODELS[name][1], hashlib.sha256(), 0
    try:
        with urllib.request.urlopen(_REL + f.name, timeout=30) as r, open(tmp, "wb") as o:
            while True:
                b = r.read(1 << 20)
                if not b:
                    break
                o.write(b)
                h.update(b)
                n += len(b)
                emit("progress", stage=f"Baixando o modelo de recorte ({n / 1048576:.0f} de {total / 1048576:.0f} MB, só na primeira vez)", p=0.75 * n / total)
        if h.hexdigest() != MODELS[name][2]:
            raise RuntimeError("o arquivo veio diferente do esperado")
        os.replace(tmp, f)
    except Exception as e:
        raise RuntimeError(f"Não consegui baixar o modelo de recorte. Verifique a internet e tente de novo. Detalhe: {e}") from e
    finally:
        tmp.unlink(missing_ok=True)
    return f


def matte(bgr: np.ndarray, model: Path, name: str) -> np.ndarray:
    """Opacidade de cada ponto (0 a 1)."""
    import onnxruntime as ort
    _, _, _, size, mean, std = MODELS[name]
    so = ort.SessionOptions()
    so.enable_cpu_mem_arena = so.enable_mem_pattern = False            # usa bem menos memória
    so.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
    s = ort.InferenceSession(str(model), so, providers=["CPUExecutionProvider"])
    x = cv2.cvtColor(cv2.resize(bgr, (size, size), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB).astype(np.float32)
    x = (x / max(float(x.max()), 1.0) - np.array(mean, np.float32)) / np.array(std, np.float32)
    y = s.run(None, {s.get_inputs()[0].name: x.transpose(2, 0, 1)[None].astype(np.float32)})[0][0, 0]
    lo, hi = float(y.min()), float(y.max())
    y = (y - lo) / (hi - lo) if hi - lo > 0.05 else np.zeros_like(y)
    a = cv2.resize(y, (bgr.shape[1], bgr.shape[0]), interpolation=cv2.INTER_CUBIC)
    return np.clip((a - 0.04) / 0.92, 0, 1)                            # limpa a névoa quase transparente


def clean_edges(bgr: np.ndarray, a: np.ndarray) -> np.ndarray:
    """Na borda, troca a cor misturada com o fundo pela cor do próprio assunto; evita o contorno claro ou escuro."""
    solid = (a > 0.95).astype(np.float32)
    r = max(3, round(max(a.shape) / 160)) | 1
    k = (r * 2 + 1, r * 2 + 1)
    w = cv2.blur(solid, k)
    near = cv2.blur(bgr.astype(np.float32) * solid[:, :, None], k) / np.maximum(w, 1e-4)[:, :, None]
    mix = ((a < 0.95) & (w > 0.02)).astype(np.float32) * (1 - a)
    return (bgr * (1 - mix[:, :, None]) + near * mix[:, :, None]).clip(0, 255).astype(np.uint8)


def main(job_file: str) -> int:
    job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    img = cv2.imdecode(np.fromfile(job["input"], np.uint8), cv2.IMREAD_UNCHANGED)
    if img is None:
        raise ValueError("Não consegui abrir a imagem.")
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    old = img[:, :, 3].astype(np.float32) / 255 if img.shape[2] == 4 else None
    bgr = img[:, :, :3]
    m = _model(Path(job["models_dir"]), job["model"])
    emit("progress", stage="Recortando o fundo", p=0.8)
    a = matte(bgr, m, job["model"])
    if old is not None:
        a = np.minimum(a, old)
    out = np.dstack([clean_edges(bgr, a), np.round(a * 255).astype(np.uint8)])
    ys, xs = np.where(a > 0.1)
    box = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1] if len(xs) else None
    if job.get("crop") and box:
        pad = max(2, round(max(a.shape) * 0.01))
        x0, y0, x1, y1 = max(0, box[0] - pad), max(0, box[1] - pad), min(a.shape[1], box[2] + pad), min(a.shape[0], box[3] + pad)
        out = out[y0:y1, x0:x1]
    ok, buf = cv2.imencode(".png", out)
    if not ok:
        raise RuntimeError("Falha ao gravar a imagem.")
    buf.tofile(job["output"])
    emit("result", data={"kept_percent": round(float(a.mean()) * 100, 1), "box": box, "width": out.shape[1], "height": out.shape[0]})
    return 0
