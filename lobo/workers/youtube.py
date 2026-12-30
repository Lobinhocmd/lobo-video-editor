"""Processo que fala com o YouTube pelo yt-dlp: busca, consulta de licença e download."""
from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus

from ..youtube_rules import DOUBT, LIMITED, _plain, classify, doubtful, video_url
from .common import emit

LIMITS = {"sfx": (0.2, 30), "music": (30, 900), "video": (2, 1800)}


def _filter(cc: bool, length: int = 0) -> str:
    """Parâmetro 'sp' dos filtros da busca do YouTube: só vídeos, Creative Commons e duração (1 = curtos, 3 = médios)."""
    f = b"\x10\x01" + (bytes([0x18, length]) if length else b"") + (b"\x30\x01" if cc else b"")
    return quote(base64.b64encode(b"\x12" + bytes([len(f)]) + f).decode())


# ---------------------------------------------------------------- componentes atualizáveis
def _tools(job: dict[str, Any]) -> Path:
    p = Path(job["tools_dir"])
    p.mkdir(parents=True, exist_ok=True)
    return p


def _vers(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v))


def _load(folder: Path) -> None:
    """Importa os pacotes desta pasta mesmo quando o executável já traz uma versão embutida."""
    import importlib.util
    for name in ("yt_dlp_ejs", "yt_dlp"):
        spec = importlib.util.spec_from_file_location(name, folder / name / "__init__.py", submodule_search_locations=[str(folder / name)])
        if spec is None or spec.loader is None:
            raise ImportError(name)
        m = importlib.util.module_from_spec(spec)
        sys.modules[name] = m
        spec.loader.exec_module(m)


def _use_newest(job: dict[str, Any]) -> None:
    """Dá preferência à versão baixada do yt-dlp quando for mais nova que a embutida."""
    ds = sorted((d for d in _tools(job).glob("yt-dlp-*") if (d / ".ok").exists()), key=lambda d: _vers(d.name), reverse=True)
    if not ds:
        return
    import importlib.metadata as md
    try:
        mine = md.version("yt-dlp")
    except md.PackageNotFoundError:
        mine = "0"
    if _vers(ds[0].name) > _vers(mine):
        try:
            _load(ds[0])
        except Exception as e:               # versão nova incompatível com este programa: volta à embutida
            print("yt-dlp novo não abriu:", e, file=sys.stderr)
            for m in [m for m in sys.modules if m.split(".")[0] in ("yt_dlp", "yt_dlp_ejs")]:
                del sys.modules[m]


def _pypi(name: str, match: str) -> tuple[str, bytes]:
    """Baixa o pacote oficial do PyPI e confere o SHA-256 publicado."""
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/json", timeout=30) as r:
        d = json.load(r)
    f = next(x for x in d["urls"] if x["filename"].endswith(match))
    with urllib.request.urlopen(f["url"], timeout=60) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != f["digests"]["sha256"]:
        raise RuntimeError(f"O pacote {name} veio corrompido; nada foi instalado.")
    return d["info"]["version"], data


def _unzip(data: bytes, dest: Path) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for n in z.namelist():
            if n.startswith(("/", "\\")) or ".." in Path(n).parts:
                raise RuntimeError("Pacote com caminhos inválidos.")
        z.extractall(dest)


def update(job: dict[str, Any]) -> str:
    emit("progress", stage="Atualizando o yt-dlp", p=0.02)
    v, data = _pypi("yt-dlp", "py3-none-any.whl")
    d = _tools(job) / f"yt-dlp-{v}"
    if not (d / ".ok").exists():
        shutil.rmtree(d, ignore_errors=True)
        _unzip(data, d)
        _unzip(_pypi("yt-dlp-ejs", "py3-none-any.whl")[1], d)
        (d / ".ok").write_text(v)
        for old in _tools(job).glob("yt-dlp-*"):
            if old != d:
                shutil.rmtree(old, ignore_errors=True)
    return v


def _runtime(job: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Interpretador de JavaScript que o yt-dlp usa no YouTube: Deno, Node 22+ ou o Deno baixado na primeira vez."""
    exe = "deno.exe" if sys.platform == "win32" else "deno"
    local = _tools(job) / "deno" / exe
    p = shutil.which("deno") or (str(local) if local.exists() else None)
    if p:
        return {"deno": {"path": p}}
    n = shutil.which("node")
    if n:
        try:
            flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            v = subprocess.run([n, "--version"], capture_output=True, text=True, timeout=10, creationflags=flags).stdout
            if _vers(v) >= (22,):
                return {"node": {"path": n}}
        except (OSError, subprocess.TimeoutExpired):
            pass
    if sys.platform != "win32":
        return {}
    emit("progress", stage="Baixando um componente do YouTube (Deno, 43 MB, só na primeira vez)", p=0.03)
    _, data = _pypi("deno", "win_amd64.whl")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        name = next(x for x in z.namelist() if x.endswith("deno.exe"))
        local.parent.mkdir(parents=True, exist_ok=True)
        tmp = local.with_suffix(".tmp")
        tmp.write_bytes(z.read(name))
        os.replace(tmp, local)
    return {"deno": {"path": str(local)}}


class _Log:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def debug(self, m: str) -> None:
        pass

    def warning(self, m: str) -> None:
        self.lines.append(m)
        print("aviso:", m, file=sys.stderr)

    def error(self, m: str) -> None:
        self.lines.append(m)
        print("erro:", m, file=sys.stderr)


def _ydl(job: dict[str, Any], **extra: Any) -> Any:
    import yt_dlp
    return yt_dlp.YoutubeDL({"quiet": True, "no_warnings": False, "logger": _Log(), "noplaylist": True, "socket_timeout": 20, "retries": 2,
                             "fragment_retries": 4, "extractor_retries": 0, "sleep_interval_requests": 0.2, "cachedir": str(_tools(job) / "cache"), "js_runtimes": _runtime(job), "fixup": "never",
                             "noprogress": True, "ignoreconfig": True, "restrictfilenames": True, "windowsfilenames": True, **extra})


# ---------------------------------------------------------------- busca
_SOUND = re.compile(r"\b(?:sounds?|som|sons|efeitos?|effects?|effetto|efectos?|sfx|fx|audio|noises?|ruidos?|barulhos?|foley)\b")


def _row(e: dict[str, Any], cc: bool = False, audio: bool = True) -> dict[str, Any]:
    if cc:
        e = {**e, "license": "Creative Commons"}
    r = {"url": f"https://www.youtube.com/watch?v={e['id']}", "title": e.get("title") or "", "channel": e.get("channel") or e.get("uploader") or "",
         "duration": e.get("duration"), "license": classify(e, audio)}
    if r["license"] != "protegido" and doubtful(r["title"]):
        r["warning"] = DOUBT
    if e.get("view_count"):
        r["views"] = e["view_count"]
    return r


def search(job: dict[str, Any]) -> dict[str, Any]:
    q, kind, n = job["query"], job["kind"], int(job["limit"])
    lo, hi = LIMITS[kind]
    hi = float(job.get("max_duration") or hi)
    out: dict[str, dict[str, Any]] = {}
    hint = {"sfx": "sound effect", "music": "music", "video": ""}[kind]
    short = 1 if kind != "video" or hi <= 240 else 0

    def url(text: str, cc: bool, length: int) -> tuple[str, bool]:
        return f"https://www.youtube.com/results?search_query={quote_plus(' '.join(text.split()))}&sp={_filter(cc, length)}", cc
    queries = [url(q, True, short), url(f"{q} {hint} no copyright", False, short)]
    if job.get("include_protected"):
        queries.append(url(q, False, 0))
    elif kind == "music" and hi > 240:
        queries.append(url(q, True, 3))              # faixas mais longas, só se as curtas não bastarem
    errors = []
    with _ydl(job, extract_flat="in_playlist", playlistend=max(20, n * 2)) as y:
        for i, (u, cc) in enumerate(queries):
            if i == 2 and not job.get("include_protected") and len(out) >= n:
                break
            emit("progress", stage="Procurando no YouTube", p=0.1 + 0.8 * i / len(queries))
            try:
                for e in (y.extract_info(u, download=False) or {}).get("entries") or []:
                    d = (e or {}).get("duration")
                    if not e or not re.fullmatch(r"[\w-]{11}", str(e.get("id"))) or not d or not lo <= d <= hi:
                        continue                                       # ao vivo, canais, listas e durações fora do tipo
                    r = _row(e, cc, kind != "video")
                    if (r["license"] != "protegido" or job.get("include_protected")) and r["url"] not in out:
                        out[r["url"]] = r
            except Exception as ex:
                errors.append(str(ex))
    if not out and errors:
        raise RuntimeError(errors[0])
    rows = list(out.values())

    words = re.findall(r"\w{3,}", _plain(q))

    def related(r: dict[str, Any]) -> bool:
        """O filtro Creative Commons, com poucos resultados, traz vídeos sem relação com o pedido."""
        if kind == "music":
            return True                              # nome de música raramente repete o clima pedido
        t = _plain(f"{r['title']} {r['channel']}")
        return bool(_SOUND.search(t)) if kind == "sfx" else any(w in t for w in words)

    def rank(r: dict[str, Any]) -> int:           # melhor caso: selo Creative Commons e o próprio título diz que é livre
        if r["license"] == "protegido":
            return 5
        both = r["license"] == "creative_commons" and classify({"title": r["title"], "channel": r["channel"]}) != "protegido"
        return (3 if "warning" in r else 0) + (0 if both else 1)
    rows.sort(key=rank)
    off = [r for r in rows if not related(r) and r["license"] != "protegido"]
    rows = [r for r in rows if r not in off]
    off = [r for r in off if any(w in _plain(r["title"]) for w in words)] or (off if not rows else [])     # têm a palavra: ficam no fim
    if not job.get("include_protected"):
        return {"results": (rows + off)[:n]}
    free, own = [r for r in rows if r["license"] != "protegido"], [r for r in rows if r["license"] == "protegido"]
    k = max(n - len(own), n // 2)
    return {"results": (free[:k] + own[:n - len(free[:k])] + off)[:n]}


# ---------------------------------------------------------------- download
def _mux(v: Path, a: Path, dest: Path) -> None:
    """Junta imagem e som sem recodificar."""
    import av
    with av.open(str(v)) as iv, av.open(str(a)) as ia, av.open(str(dest), "w") as o:
        sv, sa = iv.streams.video[0], ia.streams.audio[0]
        ov, oa = o.add_stream_from_template(sv), o.add_stream_from_template(sa)

        def pk(c: Any, s: Any, d: Any) -> Any:
            for p in c.demux(s):
                if p.dts is not None:
                    t = float(p.dts * p.time_base)
                    p.stream = d
                    yield t, p
        ga, gb = pk(iv, sv, ov), pk(ia, sa, oa)
        x, y = next(ga, None), next(gb, None)
        while x or y:
            if y is None or (x is not None and x[0] <= y[0]):
                o.mux(x[1])
                x = next(ga, None)
            else:
                o.mux(y[1])
                y = next(gb, None)


def parse_json3(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Legendas do YouTube (formato json3) como segmentos de transcrição, com o tempo das palavras quando existe."""
    ev = [e for e in data.get("events") or [] if e.get("segs") and "".join(s.get("utf8", "") for s in e["segs"]).strip()]
    out: list[dict[str, Any]] = []
    for n, e in enumerate(ev):
        t = e.get("tStartMs", 0) / 1000
        end = t + (e.get("dDurationMs") or 2000) / 1000
        if n + 1 < len(ev):
            end = min(end, max(t + 0.1, ev[n + 1].get("tStartMs", 0) / 1000))      # as automáticas ficam na tela por cima da próxima
        ws = [[t + s.get("tOffsetMs", 0) / 1000, s["utf8"].strip()] for s in e["segs"] if s.get("utf8", "").strip()]
        seg: dict[str, Any] = {"i": len(out), "start": round(t, 3), "end": round(end, 3),
                               "text": " ".join("".join(s.get("utf8", "") for s in e["segs"]).split())}
        if len(ws) > 1 and any(s.get("tOffsetMs") for s in e["segs"]):
            w1 = [min(end, x[0]) for x in ws[1:]] + [end]
            seg["words"] = [[round(a, 3), round(max(a + 0.02, min(b, a + 1.5)), 3), " " + w, 1.0] for (a, w), b in zip(ws, w1)]
        out.append(seg)
    return out


def _captions(y: Any, info: dict[str, Any]) -> dict[str, Any] | None:
    """Legendas no idioma original do vídeo: as do autor, se houver; senão, as automáticas."""
    subs = {k: v for k, v in (info.get("subtitles") or {}).items() if k != "live_chat"}
    autos = info.get("automatic_captions") or {}
    lang = (info.get("language") or "").split("-")[0]
    orig = next((k for k in autos if k.endswith("-orig")), None)
    lang = lang or (orig or "").split("-")[0]
    pick = next((k for k in subs if lang and k.split("-")[0] == lang), None)
    src, auto = (subs.get(pick), False) if pick else (autos.get(orig or lang), True)
    if not src and len(subs) == 1:
        pick, src, auto = next(iter(subs)), next(iter(subs.values())), False
    u = next((f["url"] for f in src or [] if f.get("ext") == "json3"), None)
    if not u:
        return None
    try:
        segs = parse_json3(json.loads(y.urlopen(u).read().decode("utf-8")))
    except Exception as e:                       # sem legendas não é motivo para perder o download
        print("legendas:", e, file=sys.stderr)
        return None
    return {"language": (pick or orig or lang).split("-")[0], "automatic": auto, "segments": segs} if segs else None


def download(job: dict[str, Any]) -> dict[str, Any]:
    url, audio = video_url(job["url"]), job["type"] == "audio"
    tmp = Path(job["temp_dir"])
    tmp.mkdir(parents=True, exist_ok=True)
    h = int(job.get("max_height") or 1080)
    af = "ba[ext=m4a][protocol^=http]/ba[protocol^=http]/ba"
    vf = (f"bv*[height<={h}][vcodec^=avc1][protocol^=http]/bv*[height<={h}][vcodec^=vp9][protocol^=http]/bv*[height<={h}][protocol^=http]/"
          f"b[height<={h}]/bv*[height<={h}]/b")
    got: dict[str, str] = {}
    last = [0.0]

    def hook(d: dict[str, Any]) -> None:
        if d["status"] == "finished":
            got[d["info_dict"]["format_id"]] = d["filename"]
        elif d["status"] == "downloading" and time.time() - last[0] > 0.4:
            last[0] = time.time()
            tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            f = d.get("downloaded_bytes", 0) / tot if tot else 0
            base, span = (0.1, 0.85) if audio else (0.1, 0.65) if not got else (0.75, 0.15)
            emit("progress", stage=f"Baixando ({d.get('downloaded_bytes', 0) / 1048576:.1f}" + (f" de {tot / 1048576:.1f}" if tot else "") + " MB)",
                 p=base + span * min(1.0, f), eta=d.get("eta"))
    with _ydl(job, format=f"({af})/b" if audio else f"({vf}),({af})/({vf})", outtmpl=str(tmp / "%(id)s.f%(format_id)s.%(ext)s"),
              progress_hooks=[hook], extractor_args={"youtube": {"skip": ["hls"]}} if audio else {}) as y:      # som não precisa das listas HLS
        emit("progress", stage="Consultando o vídeo e a licença", p=0.05)
        info = y.extract_info(url, download=False, process=False)
        lic = classify(info, audio)
        meta = {"site": "YouTube", "url": url, "title": info.get("title") or "Sem título", "channel": info.get("channel") or info.get("uploader") or "",
                "license": lic, "license_text": info.get("license") or "Licença padrão do YouTube", "duration": info.get("duration")}
        emit("info", meta=meta)
        if lic == "protegido" and not job.get("allow_protected"):
            return {"blocked": True, "source": meta}
        if info.get("is_live") or info.get("live_status") == "is_upcoming":
            raise ValueError("Transmissões ao vivo não podem ser baixadas.")
        if (info.get("duration") or 0) > float(job.get("max_seconds") or 7200):
            raise ValueError(f"O vídeo tem {info['duration'] / 60:.0f} minutos; o limite é {float(job.get('max_seconds') or 7200) / 60:.0f}.")
        r = y.process_ie_result(copy.deepcopy(info), download=False)
        fs = r.get("requested_formats") or [r]
        size = sum(f.get("filesize") or f.get("filesize_approx") or 0 for f in fs)
        free = shutil.disk_usage(tmp).free
        if size and size * 2.2 > free:
            raise ValueError(f"Falta espaço em disco: o arquivo tem cerca de {size / 1048576:.0f} MB.")
        keep = {k: info.get(k) for k in ("subtitles", "automatic_captions", "language")}
        y.process_ie_result(info, download=True)                 # reaproveita a consulta: um pedido só ao YouTube
        cap = None if audio else _captions(y, keep)
    files = [Path(p) for p in got.values() if Path(p).exists()]
    if not files:
        raise RuntimeError("O download não gerou nenhum arquivo.")
    from ..media.probe import probe
    ps = {p: probe(p) for p in files}
    v = next((p for p in files if ps[p]["has_video"]), None)
    a = next((p for p in files if not ps[p]["has_video"]), None)
    if audio:
        out = a or v
    elif v is None:
        raise RuntimeError("Este vídeo não tem imagem disponível para baixar.")
    elif a is not None and not ps[v]["has_audio"]:
        emit("progress", stage="Juntando imagem e som", p=0.92)
        ok = ps[v]["codec"] in ("h264", "hevc", "av1") and ps[a].get("audio_codec") == "aac"
        out = tmp / f"final{'.mp4' if ok else '.mkv'}"
        _mux(v, a, out)
    else:
        out = v
    return {"file": str(out), "source": meta, "captions": cap}


def main(job_file: str) -> int:
    job = json.loads(Path(job_file).read_text(encoding="utf-8"))
    fn = {"search": search, "download": download}[job["action"]]
    _use_newest(job)
    try:
        r = fn(job)
    except ValueError:
        raise
    except Exception as e:
        # O YouTube muda com frequência: tenta uma vez com a versão mais nova do yt-dlp.
        print("primeira tentativa:", e, file=sys.stderr)
        if _friendly(e) == LIMITED or not _maybe_outdated(e):
            raise RuntimeError(_friendly(e)) from e       # insistir não ajuda e aumentaria o limite
        import yt_dlp.version as cur
        try:
            new = update(job)
        except Exception as u:
            print("atualização:", u, file=sys.stderr)
            raise RuntimeError(_friendly(e)) from e
        if _vers(new) <= _vers(cur.__version__):
            raise RuntimeError(_friendly(e)) from e
        emit("restart", version=new)              # o processo recomeça já com a versão nova
        return 0
    emit("result", data=r)
    return 0


def _maybe_outdated(e: Exception) -> bool:
    """Privado, removido, sem internet... não se resolvem com uma versão nova do yt-dlp."""
    return _friendly(e).startswith("O YouTube recusou")


def _friendly(e: Exception) -> str:
    s = re.sub(r"\x1b\[[0-9;]*m|^ERROR:\s*", "", str(e)).strip()
    low = s.lower()
    if "private" in low:
        return "Este vídeo é privado."
    if "sign in to confirm your age" in low or "age-restricted" in low:
        return "Este vídeo tem restrição de idade e não pode ser baixado aqui."
    if "not a bot" in low or "error 429" in low or "too many requests" in low:
        return LIMITED
    if "unavailable" in low or "removed" in low:
        return "Este vídeo não está disponível (removido ou bloqueado na sua região)."
    if "getaddrinfo" in low or "urlopen" in low or "timed out" in low or "connect" in low:
        return "Não consegui acessar o YouTube. Verifique a internet."
    return "O YouTube recusou o pedido: " + s[:300]
