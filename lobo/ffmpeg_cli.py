"""FFmpeg e FFprobe para a IA, quando o usuário permite nas Configurações.

O editor não precisa do programa ffmpeg (usa a biblioteca). Isto serve para o que as ferramentas prontas não fazem.
Regras: sem shell, só arquivos do computador (nada de rede, tela, câmera ou microfone), nunca substitui arquivos e tudo o que é
criado fica na pasta do projeto ou na de vídeos exportados.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from collections import deque
from pathlib import Path
from typing import Any

from . import paths
from .core.editor import EditorError
from .core.model import new_id
from .jobs import _kill, _monitor

SETTING = "ai_ffmpeg"
OFF = ("O usuário não liberou o FFmpeg para a IA. Se for mesmo necessário, peça a ele para ligar em Projeto > Configurações > "
       "\"Deixar a IA usar comandos do FFmpeg\". Só ele pode ligar. Enquanto isso, use as ferramentas do editor.")
BUILDS = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
OUT_EXT = set("mp4 mkv mov webm avi m4v ts mts mpg gif apng mp3 m4a aac wav flac ogg opus ac3 png jpg jpeg webp bmp tif tiff srt ass vtt "
              "txt json csv log trf".split())
MEDIA_EXT = set("mp4 mkv mov webm avi m4v ts mts mpg gif mp3 m4a aac wav flac ogg opus ac3 png jpg jpeg webp bmp tif tiff".split())

_NET = re.compile(r"(?<![a-z0-9.])(https?|httpproxy|rtmp\w*|rtsps?|rtp|srtp|tcp|udp|udplite|tls|dtls|ftp|sftp|srt|rist|gophers?|mms[ht]?|ipfs|ipns|unix|"
                  r"icecast|zmq|amqps?|sctp|smb|whip|wss?|prompeg|pipe|fd|async)\\*:", re.I)
_DEVICES = set("dshow gdigrab vfwcap avfoundation x11grab kmsgrab v4l2 video4linux2 alsa pulse openal oss sndio jack decklink fbdev sdl sdl2 opengl caca xv "
               "audiotoolbox iec61883 libcdio libdc1394 android_camera tee fifo rtp rtp_mpegts rtsp rtmp whip vapoursynth avisynth".split())
_FILTERS = re.compile(r"(?:^|[\],;\[\s=])(ddagrab|gfxcapture|frei0r(?:_src)?|ladspa|lv2|a?zmq|program_opencl|openclsrc)\b", re.I)
_SCRIPTS = re.compile(r"\.(vpy|avsi?)\b", re.I)
_WRITERS = re.compile(r"\b(a?metadata|ssim|psnr|xpsnr|libvmaf|vidstabdetect|signature|deshake)\b", re.I)
_ABS_IN = re.compile(r"=\s*['\"]?(?:[A-Za-z]\\*:|[\\/]|file\\*:|\.\.)|\.\.[\\/]")
_ABS = re.compile(r"^\s*['\"]?(?:[A-Za-z]:|[\\/]|~|file:)|(?:^|[\\/=:'\"])\.\.(?:[\\/]|$)", re.I)
_FORBIDDEN = {"filter_complex_script", "filter_script", "report", "progress", "vstats", "vstats_file", "sdp_file", "dump_attachment", "protocol_whitelist", "protocol_blacklist", "stdin", "listen",
              "plugin", "plugin_path"}
# opções sem valor: necessárias para achar um arquivo de saída esquecido no meio dos argumentos
_FLAGS = set("y n an vn sn dn shortest nostdin hide_banner stats nostats copyts start_at_zero re autorotate noautorotate autoscale noautoscale "
             "accurate_seek noaccurate_seek bitexact xerror ignore_unknown copy_unknown benchmark benchmark_all psnr qphist fix_sub_duration "
             "filter_complex_threads_auto seek_timestamp noseek_timestamp isync debug_ts recast_media intra find_stream_info nofind_stream_info "
             "show_format show_streams show_frames show_packets show_chapters show_programs show_error show_entries_none show_data count_frames "
             "count_packets unit prefix byte_binary_prefix sexagesimal pretty show_versions show_program_version show_library_versions show_private_data "
             "private bitexact show_stream_groups "
             "version buildconf formats muxers demuxers devices codecs decoders encoders bsfs protocols filters pix_fmts layouts sample_fmts "
             "dispositions colors hwaccels L license".split())


def installed_dir() -> Path:
    return paths.app_home() / "ffmpeg"


def find(name: str = "ffmpeg") -> Path | None:
    exe = name + (".exe" if sys.platform == "win32" else "")
    own = installed_dir() / exe
    if own.exists():
        return own
    w = shutil.which(name)
    return Path(w) if w else None


def version() -> str:
    p = find()
    if not p:
        return ""
    try:
        r = subprocess.run([str(p), "-version"], capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL, creationflags=_flags())
        m = re.search(r"version (\S+)", r.stdout)
        return m.group(1)[:24] if m else "?"
    except (OSError, subprocess.SubprocessError):
        return ""


def _flags() -> int:
    return subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else 0


def check(args: list[str], probe: bool = False) -> list[str]:
    """Confere os argumentos e devolve os que serão usados. Levanta EditorError explicando o que não pode."""
    out: list[str] = []
    args = [str(a) for a in args]
    if args and Path(args[0]).stem.lower() in ("ffmpeg", "ffprobe"):
        args = args[1:]
    i = 0
    while i < len(args):
        a = args[i]
        if "\0" in a:
            raise EditorError("Argumento inválido.")
        if not a.startswith("-") or a == "-":
            if probe and i == len(args) - 1 and a != "-":
                _input(a)
                out += ["-protocol_whitelist", "file,crypto,data,concat,subfile", "-i", a]
                break
            raise EditorError(f"'{a}' está solto nos argumentos. Entradas vão depois de -i; o arquivo de saída vai em output, não em args.")
        name = a.lstrip("-").split(":")[0]
        if name.startswith("/"):
            raise EditorError("Opções lidas de arquivo (-/opção) não são aceitas: passe o valor direto.")
        if name.lower() in _FORBIDDEN:
            raise EditorError(f"A opção -{name} não é permitida aqui.")
        i += 1
        if name in ("y", "n", "hide_banner", "nostdin", "stats", "nostats"):
            continue                                                    # o editor decide: nunca substitui arquivos
        if name in _FLAGS:
            out.append(a)
            continue
        if i >= len(args):
            raise EditorError(f"Falta o valor de {a}.")
        v = args[i]
        i += 1
        if name == "i":
            _input(v, "lavfi" if out[-2:] == ["-f", "lavfi"] else "")
            out += ["-protocol_whitelist", "file,crypto,data,concat,subfile", a, v]
            continue
        if _NET.search(v):
            raise EditorError(f"Endereços de rede não são permitidos ({v[:80]}). Para baixar, use download_youtube.")
        if name == "f" and any(x in _DEVICES for x in re.split(r"[,\s]", v.lower())):
            raise EditorError(f"O formato '{v}' não é permitido (grava tela, câmera ou microfone, transmite ou executa scripts).")
        _filters(v)
        if _ABS.search(v) and not _is_filter(name):
            raise EditorError(f"'{v[:120]}' aponta para fora da pasta de saída. Só entradas (-i) usam caminho completo.")
        out += [a, v]
    return out


def _is_filter(name: str) -> bool:
    return name in ("vf", "af", "filter", "filter_complex", "lavfi")


def _filters(v: str) -> None:
    m = _FILTERS.search(v)
    if m:
        raise EditorError(f"O filtro '{m.group(1)}' não é permitido (captura a tela, usa a rede ou carrega programas).")
    if _SCRIPTS.search(v) or any(x.lower() in _DEVICES for x in re.findall(r"\b(?:f|format_name)\s*=\s*'?(\w+)", v)):
        raise EditorError("Scripts e dispositivos (tela, câmera, microfone) não podem ser entrada.")
    if _WRITERS.search(v) and _ABS_IN.search(v):
        raise EditorError("Este filtro grava arquivos: use só um nome simples, sem pasta (ele fica junto da saída).")


def _input(v: str, fmt: str = "") -> None:
    if v.strip() == "-" or _NET.search(v):
        raise EditorError(f"Só arquivos do computador podem ser entrada ({v[:80]}).")
    if fmt == "lavfi":
        _filters(v)
        return
    if _SCRIPTS.search(v):
        raise EditorError("Scripts não podem ser entrada.")


def clean_output(name: str) -> str:
    n = name.strip().strip('"').replace("\\", "/")
    if "/" in n or n.startswith(".") or re.search(r'[<>:"|?*\0]', n) or not n:
        raise EditorError("output é só o nome do arquivo, sem pasta. Ex.: 'resultado.mp4' ou 'quadro_%03d.png'.")
    if n.rsplit(".", 1)[-1].lower() not in OUT_EXT or "." not in n:
        raise EditorError(f"Extensão de saída não aceita: '{n}'. Use uma destas: {', '.join(sorted(OUT_EXT))}.")
    return n


class FfmpegService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    @property
    def allowed(self) -> bool:
        return bool(self.ctx.settings.get(SETTING))

    def _exe(self, name: str) -> Path:
        if not self.allowed:
            raise EditorError(OFF)
        p = find(name)
        if not p:
            raise EditorError(f"O {name} não está instalado neste PC. O usuário pode baixar em Projeto > Configurações, no botão ao lado da opção do FFmpeg.")
        return p

    def expand(self, args: list[str]) -> list[str]:
        """{asset_xxx} vira o caminho do arquivo da biblioteca (dentro de filtros, já com os escapes certos)."""
        doc = self.ctx.editor.doc or {"assets": {}}
        out = []
        for a in map(str, args):
            alone = re.fullmatch(r"\{(asset_\w+)\}", a.strip())

            def put(m: re.Match) -> str:
                x = doc["assets"].get(m.group(1))
                if not x:
                    raise EditorError(f"Mídia '{m.group(1)}' não encontrada na biblioteca.")
                p = str(self.ctx.media.path(x))
                if alone:
                    return p
                e = p.replace("\\", "/").replace(":", "\\:").replace("'", r"\'\''")       # uma vez para a opção, outra para o grafo
                return e if m.string[:m.start()].endswith("'") else f"'{e}'"
            out.append(re.sub(r"\{(asset_\w+)\}", put, a))
        return out

    def probe(self, args: list[str], timeout: float = 45) -> dict[str, Any]:
        exe = self._exe("ffprobe")
        cmd = [str(exe), "-hide_banner", *check(self.expand(args), True)]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, creationflags=_flags(), cwd=paths.temp_dir())
        except subprocess.TimeoutExpired:
            raise EditorError(f"O ffprobe passou de {timeout:.0f} s. Limite a leitura com -read_intervals ou -select_streams.") from None
        o, e = r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")
        if r.returncode:
            raise EditorError(f"ffprobe falhou: {e.strip()[-800:] or r.returncode}")
        cut = len(o) > 30000
        return {"output": o[:30000], **({"note": f"Cortado em 30000 de {len(o)} caracteres; filtre com -show_entries."} if cut else {}),
                **({"messages": e.strip()[-3000:]} if e.strip() else {})}

    def run(self, args: list[str], output: str | None = None, save_to: str = "projeto", import_result: bool = True, name: str = "", *,
            client: str = "Editor", source: str = "sistema") -> Any:
        exe = self._exe("ffmpeg")
        doc = self.ctx.editor.require()
        clean = check(self.expand(args))
        out = clean_output(output) if output else None
        work = self.ctx.projects.folder / "assets" / "generated" / f"ffmpeg_{new_id('x')[2:]}"
        tail = [out] if out else ["-f", "null", "-"]
        cmd = [str(exe), "-hide_banner", "-nostdin", "-n", *clean, *tail]
        shown = subprocess.list2cmdline(["ffmpeg", *clean, *tail])
        folder, total = self.ctx.projects.folder, _duration(clean)

        def go(job: Any) -> dict[str, Any]:
            work.mkdir(parents=True)
            free = shutil.disk_usage(work).free
            if free < 500 * 1048576:
                raise RuntimeError("Menos de 500 MB livres no disco: libere espaço antes.")
            log: deque[str] = deque(maxlen=220)
            code = self._exec(job, cmd, work, log, total)
            if job.cancelled or code or not any(work.iterdir()):
                shutil.rmtree(work, ignore_errors=True)
            new = sorted(p for p in work.iterdir() if p.is_file()) if work.exists() else []
            if new and save_to == "downloads":
                new = [_deliver(p, self.ctx.settings.export_dir) for p in new]
                shutil.rmtree(work, ignore_errors=True)
            if job.cancelled:
                raise InterruptedError
            text = "\n".join(log)
            if code:
                raise RuntimeError(f"O FFmpeg falhou (código {code}): {_errors(log)}")
            r: dict[str, Any] = {"command": shown, "log": text[-6000:]}
            if out and not new:
                r["warning"] = "O comando terminou, mas não criou nenhum arquivo."
            if new:
                r["files"] = [{"path": str(p), "size_bytes": p.stat().st_size} for p in new[:50]]
                r["files_total"] = len(new)
            media = [p for p in new if p.suffix[1:].lower() in MEDIA_EXT][:20]
            if import_result and media and self.ctx.projects.folder == folder:
                r["assets"] = []
                for p in media:
                    try:
                        a = self.ctx.media.register_generated(p, name if name and len(media) == 1 else p.name)
                        r["assets"].append({"asset_id": a["id"], "name": a["name"], "kind": a["kind"], "duration": a.get("duration")})
                    except Exception as e:
                        r["warning"] = f"{p.name} foi criado, mas não deu para importar: {e}"
            return r
        assert doc
        return self.ctx.jobs.submit("ffmpeg", f"FFmpeg: {shown[7:127]}", go, heavy=bool(out), category="render", client=client, source=source,
                                    params={"comando": shown}, target=out or "")

    def _exec(self, job: Any, cmd: list[str], cwd: Path, log: deque[str], total: float) -> int:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, cwd=cwd, creationflags=_flags())
        job._proc = proc
        if job.cancelled:
            _kill(proc)
        stop = threading.Event()
        threading.Thread(target=_monitor, args=(proc.pid, job, stop), daemon=True).start()
        try:
            assert proc.stderr is not None
            buf, last = b"", 0.0
            while chunk := proc.stderr.read1(4096):                     # type: ignore[attr-defined]
                buf += chunk
                *lines, buf = re.split(rb"[\r\n]+", buf)
                for raw in lines:
                    s = raw.decode("utf-8", "replace").rstrip()
                    m = re.search(r"time=(\d+):(\d+):([\d.]+)", s)
                    if m and ("bitrate=" in s or "speed=" in s):
                        if time.time() - last > 0.4 and not job.cancelled:
                            last = time.time()
                            t = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
                            self.ctx.jobs.progress(job, min(0.99, t / total) if total else None, f"FFmpeg em {t:.1f} s")
                        continue
                    if s:
                        log.append(s[:600])
            if buf.strip():
                log.append(buf.decode("utf-8", "replace")[:600])
            return proc.wait()
        finally:
            stop.set()
            if proc.poll() is None:
                _kill(proc)
            job._proc = None

    # ------------------------------------------------------------ instalação (botão nas Configurações)
    def download(self, client: str = "Você", source: str = "usuario") -> Any:
        def go(job: Any) -> dict[str, Any]:
            d = installed_dir()
            tmp = paths.temp_dir() / "ffmpeg.zip"
            try:
                with urllib.request.urlopen(BUILDS + "checksums.sha256", timeout=30) as r:
                    sums = dict(reversed(x.split()) for x in r.read().decode().splitlines() if len(x.split()) == 2)
                names = [n for n in sums if re.fullmatch(r"ffmpeg-n[\d.]+-latest-win64-gpl-shared-[\d.]+\.zip", n)]
                if not names:
                    raise RuntimeError("não encontrei a versão para Windows")
                n = max(names, key=lambda x: [int(p) for p in re.search(r"-n([\d.]+)-", x)[1].split(".")])      # type: ignore[index]
                h, got = hashlib.sha256(), 0
                with urllib.request.urlopen(BUILDS + n, timeout=30) as r, open(tmp, "wb") as o:
                    size = int(r.headers.get("Content-Length") or 0)
                    while b := r.read(1 << 20):
                        o.write(b)
                        h.update(b)
                        got += len(b)
                        self.ctx.jobs.progress(job, 0.95 * got / size if size else None, f"Baixando o FFmpeg ({got / 1048576:.0f} de {size / 1048576:.0f} MB)")
                if h.hexdigest() != sums[n]:
                    raise RuntimeError("o arquivo veio diferente do esperado")
                d.mkdir(parents=True, exist_ok=True)
                with zipfile.ZipFile(tmp) as z:
                    for i in z.infolist():
                        f = Path(i.filename)
                        if f.parent.name == "bin" and f.suffix.lower() in (".exe", ".dll") and f.stem != "ffplay":
                            with z.open(i) as a, open(d / f.name, "wb") as b2:
                                shutil.copyfileobj(a, b2, 1 << 20)
                        elif f.name == "LICENSE.txt":
                            (d / "LICENSE.txt").write_bytes(z.read(i))
            except InterruptedError:
                raise
            except Exception as e:
                if job.cancelled:
                    raise
                raise RuntimeError(f"Não consegui baixar o FFmpeg. Verifique a internet e tente de novo. Detalhe: {e}") from e
            finally:
                tmp.unlink(missing_ok=True)
            return {"version": version(), "folder": str(d)}
        return self.ctx.jobs.submit("baixar_ffmpeg", "Baixando o FFmpeg", go, category="sistema", client=client, source=source)


def _deliver(p: Path, folder: Path) -> Path:
    d, k = folder / p.name, 2
    while d.exists():
        d, k = folder / f"{p.stem} ({k}){p.suffix}", k + 1
    return Path(shutil.move(str(p), str(d)))


def _duration(args: list[str]) -> float:
    for i, a in enumerate(args[:-1]):
        if a == "-t":
            m = re.fullmatch(r"(?:(\d+):)?(?:(\d+):)?([\d.]+)", args[i + 1])
            if m:
                p = [float(x) for x in args[i + 1].split(":")]
                return sum(x * 60 ** k for k, x in enumerate(reversed(p)))
    best = 0.0
    from .media.probe import probe
    for i, a in enumerate(args[:-1]):
        if a == "-i" and os.path.isfile(args[i + 1]):
            try:
                best = max(best, float(probe(Path(args[i + 1])).get("duration") or 0))
            except Exception:
                pass
    return best


def _errors(log: deque[str]) -> str:
    skip = re.compile(r"^\s*(Stream #|Metadata:|Duration:|Input #|Output #|encoder|major_brand|minor_version|compatible|creation_time|handler_name|vendor_id|\[lib)")
    return " | ".join([s.strip() for s in log if not skip.match(s)][-6:])[:1200]
