"""Ferramentas MCP do editor, agrupadas por categoria.

Cada ferramenta chama o mesmo motor usado pela interface. As descrições vão para a IA; o texto de 'say' vai para o
painel de atividades do usuário.
"""
import dataclasses
import json
import time
from pathlib import Path
from typing import Annotated, Any, Callable, Literal, Optional, Union

import numpy as np
from mcp.server.mcpserver import Image
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from ..core import catalog
from ..core.anim import EASINGS, source_span, value_at
from ..core.editor import EditorError
from ..core.model import (ANIMATABLE, ANIMATIONS, BACKDROP_STYLES, BLEND_MODES, FIT_MODES, HIGHLIGHTS, TEXT_DEFAULTS, TEXT_PRESETS, TRANSITIONS, doc_duration,
                          fmt_time, iter_clips, parse_time, preset_style)

ctx: Any = None
service: Any = None


def bind(c: Any, s: Any) -> None:
    global ctx, service
    ctx, service = c, s


Time = Union[float, str]
TimeA = Annotated[Time, Field(description='Tempo na timeline: segundos (12.5) ou "HH:MM:SS.mmm"/"MM:SS"')]
ClipId = Annotated[str, Field(description="ID do elemento (veja get_timeline)")]
OptTrack = Annotated[Optional[str], Field(description="ID da faixa, ex.: V1, V2, A1. Omitido = escolha automática")]
Overlap = Annotated[Optional[Literal["error", "new_track", "overwrite", "ripple"]], Field(
    description="Se o lugar estiver ocupado: error (padrão), new_track (outra faixa), overwrite (substitui o trecho) ou ripple (empurra os próximos)")]
Ease = Annotated[str, Field(description="Interpolação: " + ", ".join(EASINGS))]
Anchor = Annotated[Literal["center", "top_left"], Field(description="O que x,y representam: centro ou canto superior esquerdo do elemento")]
Color = Annotated[Optional[str], Field(description="#RRGGBB")]


@dataclasses.dataclass
class Spec:
    fn: Callable
    name: str
    category: str
    say: Callable[[dict], str]
    read_only: bool
    web: bool = False

    def describe(self, c: Any, args: dict) -> tuple[str, str]:
        target = ""
        try:
            for k in ("clip_id", "from_clip_id", "asset_id", "path", "track_id", "output"):
                if args.get(k):
                    target = _nm(args[k])
                    break
            return self.say(_A(args)), target
        except Exception:
            return f"Executando {self.name}", target

    def register(self, mcp: Any) -> None:
        from mcp.types import ToolAnnotations
        mcp.add_tool(self.fn, name=self.name, annotations=ToolAnnotations(read_only_hint=self.read_only,
                     destructive_hint=False, open_world_hint=self.web), structured_output=False)


class _A(dict):
    """Argumentos para montar a frase do painel: ausentes viram texto vazio."""
    def __missing__(self, k: str) -> str:
        return ""


REGISTRY: dict[str, Spec] = {}

PresetA = Annotated[Optional[str], Field(description="Modelo pronto: " + "; ".join(f"{k} ({v['label']})" for k, v in TEXT_PRESETS.items()))]
StyleA = Annotated[Optional[dict[str, Any]], Field(description="Campos: " + ", ".join(k for k in TEXT_DEFAULTS if k != "content")
                                                   + ". highlight_mode: " + ", ".join(HIGHLIGHTS) + ". Cores em #RRGGBB, medidas em pixels do projeto")]
AnimA = Annotated[Optional[str], Field(description=", ".join(ANIMATIONS))]


def tool(category: str, say: Callable[[dict], str], read_only: bool = False, web: bool = False) -> Callable:
    def deco(fn: Callable) -> Callable:
        import functools

        @functools.wraps(fn)
        def wrapped(*a: Any, **k: Any) -> Any:
            try:
                r = fn(*a, **k)
            except (EditorError, ValueError) as e:
                raise ToolError(str(e)) from e
            except KeyError as e:
                raise ToolError(f"Valor não encontrado: {e}") from e
            except (OSError, RuntimeError) as e:
                raise ToolError(f"{type(e).__name__}: {e}") from e
            return r
        REGISTRY[fn.__name__] = Spec(wrapped, fn.__name__, category, say, read_only, web)
        return fn
    return deco


def _nm(ref: Any) -> str:
    """Nome amigável de um clipe/mídia a partir do ID."""
    d = ctx.editor.doc
    if d:
        for _, c in iter_clips(d):
            if c["id"] == ref:
                return c["name"]
        if ref in d["assets"]:
            return d["assets"][ref]["name"]
    s = str(ref)
    return s.replace("\\", "/").rsplit("/", 1)[-1] if ("/" in s or "\\" in s) else s


def _tm(v: Any) -> str:
    try:
        return fmt_time(parse_time(v))
    except Exception:
        return str(v)


def _pt(v: Any) -> Optional[float]:
    return None if v is None else parse_time(v)


def _caller() -> dict:
    from .server import caller
    return caller()


def _r(v: Any, n: int = 4) -> Any:
    return round(v, n) if isinstance(v, float) else v


# ==================================================================== estado
@tool("sistema", lambda a: "Consultando o estado do editor", True)
def get_editor_status() -> dict:
    """Estado geral: projeto aberto, posição do cursor, seleção, tarefas em andamento e conexões. Chame primeiro."""
    d = ctx.editor.doc
    out: dict = {"project": ctx.projects.info() if d else None,
                 "playhead": _r(ctx.player.clock()), "playing": ctx.player.playing, "selected": list(ctx.selection),
                 "can_undo": bool(ctx.editor.undo_stack), "can_redo": bool(ctx.editor.redo_stack),
                 "active_jobs": [j.to_dict() for j in ctx.jobs.active()],
                 "mcp": {"url": service.url, "clients": [c.name for c in service.active_clients()]},
                 "export_folder": str(ctx.settings.export_dir)}
    if d:
        out["revision"] = ctx.editor.revision
        rv = d.get("reviews", [])
        if rv:
            out["reviews"] = {"waiting_for_user": sum(r["status"] == "pendente" for r in rv), "changes_requested": [_rv(r) for r in rv if r["status"] == "mudar"]}
    else:
        out["hint"] = "Nenhum projeto aberto. Use list_projects, open_project ou create_project."
    return out


def _rv(r: dict) -> dict:
    return {"review_id": r["id"], "start": r["start"], "end": r["end"], "message": r["message"], "status": r["status"],
            **({"user_answer": r["answer"]} if r["answer"] else {})}


class ReviewPart(BaseModel):
    start: Time = Field(description="Começo da parte, na timeline")
    end: Time = Field(description="Fim da parte")
    message: str = Field(min_length=1, max_length=400, description="O que o usuário deve olhar e por quê, em uma frase simples. Ex.: 'O corte ficou bom aqui ou prefere mais lento?'")
    review_id: Optional[str] = Field(default=None, description="Para pedir de novo a mesma parte depois de corrigir")


@tool("sistema", lambda a: f"Pedindo para você verificar {len(a['parts'])} parte(s) do vídeo")
def request_review(parts: Annotated[list[ReviewPart], Field(min_length=1, max_length=20)]) -> dict:
    """PEDE PARA O USUÁRIO VERIFICAR UMA PARTE: marca o trecho na timeline com o seu nome e a mensagem; ele assiste com um clique e responde 'Está bom' ou 'Pedir mudança'. Use quando a decisão é de gosto ou você não consegue conferir sozinho (som, ritmo, movimento). Poucas partes, curtas e com pergunta clara. Leia as respostas com get_reviews."""
    r = ctx.editor.request_reviews([{"start": parse_time(p.start), "end": parse_time(p.end), "message": p.message, "id": p.review_id} for p in parts], _caller()["client"])
    return {"reviews": [_rv(x) for x in r], "next": "Avise o usuário na conversa que há partes marcadas para ele olhar. Depois da resposta dele, chame get_reviews."}


@tool("sistema", lambda a: "Lendo o que você respondeu nas partes marcadas", True)
def get_reviews(wait_seconds: Annotated[float, Field(ge=0, le=25, description="Espera até este tempo por uma resposta antes de voltar")] = 0) -> dict:
    """Respostas do usuário às partes marcadas com request_review: pendente, aprovado ou mudar (com o que ele escreveu)."""
    end, rs = time.time() + wait_seconds, ctx.editor.require().get("reviews", [])
    seen = [r["status"] for r in rs]
    while time.time() < end and any(s == "pendente" for s in seen) and [r["status"] for r in ctx.editor.require().get("reviews", [])] == seen:
        time.sleep(0.25)
    rs = ctx.editor.require().get("reviews", [])
    return {"reviews": [_rv(r) for r in rs], "waiting_for_user": sum(r["status"] == "pendente" for r in rs)}


@tool("sistema", lambda a: "Tirando marcas de verificação")
def remove_reviews(review_ids: Annotated[Optional[list[str]], Field(description="Omitido = todas")] = None) -> dict:
    """Tira da timeline as partes marcadas para verificar (quando já foram resolvidas)."""
    return ctx.editor.remove_reviews(review_ids)


@tool("render", lambda a: f"FFmpeg: {' '.join(map(str, a['args']))[:110]}")
def run_ffmpeg(args: Annotated[list[str], Field(min_length=1, max_length=400, description=(
                   "Argumentos do ffmpeg, um por item, SEM 'ffmpeg' e SEM o arquivo de saída. Use {asset_id} (com chaves) no lugar do caminho de uma mídia da biblioteca. "
                   "Ex.: ['-i','{asset_1a2b}','-vf','minterpolate=fps=60','-c:a','copy']"))],
               output: Annotated[Optional[str], Field(description="Só o nome do arquivo, ex.: 'suave.mp4' ou 'quadro_%03d.png'. Omitido = só analisa (volumedetect, silencedetect...) e devolve o log")] = None,
               save_to: Annotated[Literal["projeto", "downloads"], Field(description="Onde fica o arquivo")] = "projeto",
               import_result: Annotated[bool, Field(description="Colocar o resultado na biblioteca")] = True,
               name: Annotated[str, Field(description="Nome na biblioteca")] = "") -> dict:
    """COMANDO DIRETO DO FFMPEG, só se o usuário liberou nas Configurações. Use apenas para o que as outras ferramentas não fazem: o resultado é um arquivo novo, não uma edição que ele possa ajustar. Sem shell, rede, captura de tela/câmera nem substituição de arquivos."""
    r = _wait(ctx.ffmpeg.run(args, output, save_to, import_result, name, **_caller()), 45)
    return r


@tool("sistema", lambda a: f"FFprobe: {' '.join(map(str, a['args']))[:110]}", True)
def run_ffprobe(args: Annotated[list[str], Field(min_length=1, max_length=100, description=(
                    "Argumentos do ffprobe, um por item, terminando no arquivo ou em {asset_id}. Ex.: ['-v','error','-show_streams','-of','json','{asset_1a2b}']"))]) -> dict:
    """COMANDO DIRETO DO FFPROBE (só lê), se o usuário liberou o FFmpeg nas Configurações. Para dados comuns de uma mídia, list_project_assets já basta."""
    return ctx.ffmpeg.probe(args)


@tool("sistema", lambda a: "Lendo a posição do cursor", True)
def get_playhead_position() -> dict:
    """Posição atual do cursor de reprodução (playhead)."""
    t = ctx.player.clock()
    return {"time": _r(t), "timecode": fmt_time(t), "playing": ctx.player.playing}


@tool("edicao", lambda a: f"Movendo o cursor para {_tm(a['time'])}")
def set_playhead_position(time: TimeA) -> dict:
    """Move o cursor de reprodução; o usuário vê o quadro desse instante no visualizador."""
    ctx.editor.require()
    ctx.player.seek(parse_time(time))
    return {"time": _r(ctx.player.pos), "timecode": fmt_time(ctx.player.pos)}


@tool("edicao", lambda a: "Reproduzindo" if a["action"] == "play" else "Pausando")
def playback(action: Literal["play", "pause"],
             speed: Annotated[Optional[float], Field(ge=0.1, le=2, description="Velocidade só para assistir: 0.25 ajuda a conferir cortes contra as batidas. Não altera o vídeo")] = None) -> dict:
    """Reproduz ou pausa o visualizador para o usuário assistir, em velocidade normal ou lenta."""
    ctx.editor.require()
    if speed:
        ctx.player.set_rate(speed)
    ctx.player.play() if action == "play" else ctx.player.pause()
    return {"playing": ctx.player.playing, "speed": ctx.player.rate}


@tool("sistema", lambda a: "Vendo o que está selecionado", True)
def get_selected_element() -> dict:
    """Elemento(s) que o usuário selecionou na interface, com todos os detalhes."""
    if not ctx.selection:
        return {"selected": [], "hint": "O usuário não selecionou nada."}
    return {"selected": [_clip_info(i) for i in ctx.selection]}


@tool("sistema", lambda a: "Verificando CPU, RAM, GPU e disco", True)
def get_system_resources() -> dict:
    """CPU, RAM, GPU (uso e memória), disco livre e codificadores de vídeo que funcionam neste PC, com recomendações práticas. Use antes de exportar ou transcrever."""
    disks = [str(ctx.projects.folder or ctx.settings.projects_dir), str(ctx.settings.export_dir)]
    r = ctx.resources.full(disks, ctx.exports.detect())
    r["whisper_models"] = ctx.transcripts.models()
    return r


@tool("sistema", lambda a: "Lendo o histórico de atividades", True)
def get_logs(limit: Annotated[int, Field(ge=1, le=200)] = 30,
             only: Optional[Literal["errors", "warnings", "running", "mcp", "user"]] = None) -> dict:
    """Últimas atividades do painel de logs (suas, do usuário e do sistema)."""
    it = ctx.hub.snapshot()
    f = {"errors": lambda a: a.status == "error", "warnings": lambda a: a.status == "warning",
         "running": lambda a: a.status == "running", "mcp": lambda a: a.source == "ia",
         "user": lambda a: a.source == "usuario"}.get(only or "", lambda a: True)
    return {"activities": [a.to_dict(full=False) for a in [x for x in it if f(x)][-limit:]]}


# ==================================================================== projetos
@tool("edicao", lambda a: f"Criando projeto \"{a['name']}\"")
def create_project(name: str,
                   width: Annotated[int, Field(description="1920x1080 paisagem, 1080x1920 vertical (Shorts/Reels/TikTok), 1080x1080 quadrado")] = 1920,
                   height: int = 1080, fps: float = 30, background: Annotated[str, Field(description="Cor de fundo #RRGGBB")] = "#000000") -> dict:
    """Cria um projeto com pasta própria e o abre no editor. O projeto que estava aberto é salvo antes."""
    return ctx.projects.create(name, width, height, fps, background)


@tool("edicao", lambda a: f"Abrindo projeto {_nm(a['project'])}")
def open_project(project: Annotated[str, Field(description="Nome, ID ou pasta do projeto")],
                 recover: Annotated[bool, Field(description="Recuperar alterações não salvas, se houver")] = True) -> dict:
    """Abre um projeto existente. O que estava aberto é salvo antes."""
    return ctx.projects.open(project, None if recover else False)


@tool("edicao", lambda a: "Salvando o projeto")
def save_project() -> dict:
    """SALVA o projeto no computador do usuário. Chame sempre que terminar um pedido de edição, para nada se perder. (Há também uma cópia automática de recuperação a cada poucos segundos.)"""
    return ctx.projects.save()


@tool("sistema", lambda a: "Listando projetos", True)
def list_projects() -> dict:
    """Projetos existentes neste computador."""
    return {"projects_folder": str(ctx.settings.projects_dir), "projects": ctx.projects.list_projects()[:50]}


@tool("sistema", lambda a: "Lendo informações do projeto", True)
def get_project_info() -> dict:
    """Nome, pasta, resolução, fps, duração e exportações do projeto aberto."""
    return ctx.projects.info()


@tool("edicao", lambda a: "Alterando as configurações do projeto")
def set_project_settings(width: Optional[int] = None, height: Optional[int] = None, fps: Optional[float] = None,
                         background: Color = None) -> dict:
    """Muda resolução, fps ou cor de fundo lisa (desliga o fundo animado). Elementos já posicionados não são movidos."""
    return ctx.editor.set_project_settings(width=width, height=height, fps=fps, background=background)


@tool("edicao", lambda a: "Mudando o fundo animado")
def set_background(mode: Annotated[Optional[Literal["auto", "always", "off"]], Field(
                       description="auto (padrão) = aparece sozinho quando o projeto não tem vídeo nem imagem cobrindo a tela; always = sempre atrás de tudo; off = cor lisa")] = None,
                   style: Annotated[Optional[str], Field(description="; ".join(f"{k} ({v[0]})" for k, v in BACKDROP_STYLES.items()))] = None,
                   visualizer: Annotated[Optional[Literal["bars", "center", "none"]], Field(
                       description="Barras que se mexem com o som: embaixo, no centro (atrapalha textos no meio) ou nenhuma")] = None) -> dict:
    """Fundo animado (degradê em movimento + barras de som) para projetos sem vídeo gravado: só música, narração ou texto. Em projetos novos ele já aparece sozinho; use para trocar as cores conforme o clima do som, forçar ou desligar."""
    from ..core.model import backdrop_active
    r = ctx.editor.set_backdrop(mode, style, visualizer)
    return {**r, "showing_now": backdrop_active(ctx.editor.require())}


@tool("edicao", lambda a: f"Importando {_nm(a['path'])}")
def import_media(path: Annotated[str, Field(description=r"Caminho completo no PC, ex.: C:\Users\voce\Videos\video01.mp4")],
                 name: str = "") -> dict:
    """Importa vídeo, imagem ou áudio para a biblioteca do projeto. O original nunca é alterado."""
    return _asset(ctx.media.import_file(path, name))


def _asset(a: dict) -> dict:
    d = ctx.editor.require()
    out = {"asset_id": a["id"], "name": a["name"], "kind": a["kind"]}
    for k in ("duration", "width", "height", "fps", "codec", "has_audio"):
        if a.get(k) not in (None, 0.0) or k == "has_audio":
            out[k] = a.get(k)
    out["path"] = ctx.media.path(a)
    out["storage"] = a.get("storage", "")
    out["used_by"] = [c["id"] for _, c in iter_clips(d) if c.get("asset_id") == a["id"]]
    if a.get("source"):
        out["source"] = {k: a["source"].get(k) for k in ("url", "channel", "license")}
    if a.get("missing"):
        out["missing"] = True
    if a.get("already_imported"):
        out["already_imported"] = True
    return out


# ==================================================================== YouTube
def _wait(j: Any, seconds: float) -> dict:
    end = time.time() + seconds
    while not j.ended and time.time() < end:
        time.sleep(0.1)
    if j.status == "done":
        return j.result
    if j.ended:
        raise EditorError(j.error or "O usuário cancelou.")
    return {"job_id": j.id, "status": j.status, "progress_percent": round(j.progress * 100, 1), "note": "Ainda em andamento; consulte com get_job_status."}


@tool("sistema", lambda a: f"Procurando \"{a['query']}\" no YouTube", True, True)
def search_youtube(query: Annotated[str, Field(description="O que procurar. Em inglês costuma haver mais opções livres, ex.: 'whoosh transition', 'lofi chill beat'")],
                   kind: Annotated[Literal["music", "sfx", "video"], Field(description="music = música de fundo; sfx = efeito sonoro curto; video = imagens de vídeo")] = "music",
                   include_copyrighted: Annotated[bool, Field(description="true só se o usuário pediu algo específico que tem dono ou disse que pode usar conteúdo com copyright")] = False,
                   max_duration: Annotated[Optional[float], Field(gt=0, description="Duração máxima em segundos")] = None,
                   limit: Annotated[int, Field(ge=1, le=20)] = 8) -> dict:
    """PROCURA NO YOUTUBE música, efeito sonoro ou vídeo para usar no projeto. Por padrão só traz opções SEM COPYRIGHT (licença Creative Commons ou que o autor diz serem livres): prefira sempre essas. Depois baixe com download_youtube."""
    y = ctx.youtube
    r = _wait(y.search(query, kind, limit, include_copyrighted or y.policy == "liberado", max_duration, **_caller()), 45)
    if "results" not in r:
        return r
    rule = {"livre": "O usuário só permite conteúdo livre.", "liberado": "O usuário liberou qualquer conteúdo; ainda assim, prefira os livres quando servirem.",
            "perguntar": "Itens 'protegido' só com autorização do usuário. Pedir um vídeo, canal ou música específica já é autorização para aquele item; na dúvida, pergunte em vez de desistir."}[y.policy]
    out: dict[str, Any] = {**r, "rule": rule, "license_meaning": {"creative_commons": "marcado como Creative Commons por quem postou; dê o crédito (get_media_credits). Muita gente marca música que não é dela: desconfie de nome de artista, filme ou jogo famoso e pule itens com 'warning'",
           "declarada_livre": "o autor diz que é livre; a condição exata fica na página do vídeo", "protegido": "tem direitos autorais"}}
    if not r["results"]:
        out["note"] = "Nada encontrado. Tente palavras mais simples, em inglês, ou max_duration maior."
    return out


@tool("sistema", lambda a: f"Baixando {'o vídeo' if a['media'] == 'video' else 'o som'} do YouTube", False, True)
def download_youtube(url: Annotated[str, Field(description="Link de um vídeo do YouTube (de search_youtube ou enviado pelo usuário)")],
                     media: Annotated[Literal["audio", "video"], Field(description="audio = só o som (música, efeito sonoro); video = imagem e som")] = "audio",
                     user_allowed_copyright: Annotated[bool, Field(
                         description="Deixe false. Use true SOMENTE se o usuário pediu esta música/vídeo ou disse, nesta conversa, que pode usar conteúdo com copyright. Nunca decida isso sozinho")] = False,
                     max_height: Annotated[int, Field(ge=144, le=2160, description="Resolução máxima do vídeo. Em vídeos longos (mais de 30 min) use 720")] = 1080,
                     name: Annotated[str, Field(description="Nome na biblioteca; omitido = título do vídeo")] = "") -> dict:
    """BAIXA DO YOUTUBE o áudio (música, efeito sonoro) ou o vídeo INTEIRO e coloca na biblioteca do projeto. Prefira conteúdo sem copyright. A licença é conferida antes: se tiver direitos autorais e o usuário não tiver autorizado, nada é baixado. Depois: vídeo → watch_media (ver e ler as falas) e add_video_parts (cortar); som → add_audio."""
    return _wait(ctx.youtube.download(url, media, user_allowed_copyright, max_height, name, **_caller()), 50)


@tool("sistema", lambda a: "Consultando os créditos das mídias", True)
def get_media_credits(only_used: Annotated[bool, Field(description="Só o que está na timeline")] = True) -> dict:
    """Créditos prontos para a descrição do vídeo: o que veio do YouTube, com autor, link e licença. Creative Commons exige dar o crédito."""
    c = ctx.youtube.credits(only_used)
    return {"items": c, "text": "\n".join(x["credit"] for x in c)}


@tool("sistema", lambda a: "Listando as mídias do projeto", True)
def list_project_assets(kind: Optional[Literal["video", "image", "audio"]] = None) -> dict:
    """Mídias da biblioteca do projeto e onde são usadas."""
    d = ctx.editor.require()
    return {"assets": [_asset(a) for a in d["assets"].values() if not kind or a["kind"] == kind],
            "transcriptions": d["transcriptions"]}


@tool("sistema", lambda a: f"Procurando mídias em {_nm(a['folder']) or 'pastas de vídeo do PC'}", True)
def list_media_files(folder: Annotated[Optional[str], Field(description="Pasta do PC. Omitido = Downloads, Vídeos, Área de Trabalho e o que já foi baixado em outros projetos")] = None,
                     contains: Annotated[str, Field(description="Parte do nome")] = "",
                     kind: Annotated[Optional[Literal["video", "image", "audio"]], Field(description="Só este tipo")] = None) -> dict:
    """Acha vídeos, imagens e áudios que o usuário já tem no computador, do mais novo para o mais antigo. Use o path em import_media, watch_media ou add_video_parts."""
    from ..media.probe import AUDIO_EXT, IMAGE_EXT, MEDIA_EXT
    from ..paths import downloads_dir, user_dir
    if folder:
        roots = [Path(folder.strip('" '))]
        if not roots[0].is_dir():
            raise EditorError(f"Pasta não encontrada: {roots[0]}")
    else:
        mine = ctx.projects.folder
        roots = [downloads_dir(), user_dir("Videos"), user_dir("Desktop")]
        for p in ctx.projects.list_projects():
            if not mine or Path(p["folder"]) != mine:
                roots += [Path(p["folder"]) / "assets" / k for k in ("videos", "audio", "images")]
    out, dirs, seen = [], [], set()
    for root in roots:
        try:
            items = list(root.iterdir())
        except OSError:
            continue
        if folder or root == roots[0]:
            dirs += sorted(x.name for x in items if x.is_dir() and not x.name.startswith("."))[:40]
        for f in items:
            e = f.suffix.lower()
            if e not in MEDIA_EXT or contains.lower() not in f.name.lower():
                continue
            k = "image" if e in IMAGE_EXT else "audio" if e in AUDIO_EXT else "video"
            if kind and k != kind:
                continue
            try:
                st = f.stat()
            except OSError:
                continue
            if st.st_ino and (st.st_dev, st.st_ino) in seen:            # o mesmo arquivo, ligado a um projeto
                continue
            seen.add((st.st_dev, st.st_ino))
            out.append((st.st_mtime, {"path": str(f), "kind": k, "size_mb": round(st.st_size / 1048576, 2)}))
    out.sort(key=lambda x: -x[0])
    return {"folders": [str(r) for r in roots[:3]] if not folder else str(roots[0]), "files": [x for _, x in out[:80]], "total": len(out), "subfolders": dirs}


@tool("edicao", lambda a: f"Removendo {_nm(a['asset_id'])} da biblioteca")
def remove_asset(asset_id: str, force: Annotated[bool, Field(description="Remove também os elementos que a usam")] = False) -> dict:
    """Tira uma mídia da biblioteca do projeto. O arquivo original continua no PC."""
    return ctx.editor.remove_asset(asset_id, force)


@tool("edicao", lambda a: "Desfazendo")
def undo(steps: Annotated[int, Field(ge=1, le=50)] = 1) -> dict:
    """Desfaz as últimas edições (suas ou do usuário)."""
    r = ctx.editor.undo(steps)
    return {"undone": r, "hint": "" if r else "Não há o que desfazer."}


@tool("edicao", lambda a: "Refazendo")
def redo(steps: Annotated[int, Field(ge=1, le=50)] = 1) -> dict:
    """Refaz edições desfeitas."""
    r = ctx.editor.redo(steps)
    return {"redone": r, "hint": "" if r else "Não há o que refazer."}


@tool("sistema", lambda a: "Lendo o histórico de edições", True)
def get_history(limit: Annotated[int, Field(ge=1, le=100)] = 20) -> dict:
    """Edições que podem ser desfeitas, da mais recente para a mais antiga."""
    return {"undo": [{"operation": h.label, "by": h.source, "ago_s": round(time.time() - h.time)}
                     for h in ctx.editor.undo_stack[-limit:][::-1]],
            "redo": [h.label for h in ctx.editor.redo_stack[::-1][:limit]]}


# ==================================================================== timeline
def _brief(tr: dict, c: dict) -> dict:
    out = {"clip_id": c["id"], "kind": c["kind"], "name": c["name"], "start": _r(c["start"]),
           "end": _r(c["start"] + c["duration"]), "duration": _r(c["duration"])}
    if c["kind"] in ("video", "audio"):
        a, b = source_span(c)
        out["source"] = [_r(a, 3), _r(b, 3)]
        if c["speed"] != 1:
            out["speed"] = c["speed"]
        if c["props"]["volume"] != 1:
            out["volume"] = c["props"]["volume"]
        for k in ("muted", "reverse"):
            if c.get(k):
                out[k] = True
    if c["kind"] != "audio":
        p = c["props"]
        out["position"] = [_r(p["x"], 1), _r(p["y"], 1)]
        if p["scale"] != 1:
            out["scale"] = _r(p["scale"])
        if p["opacity"] != 1:
            out["opacity"] = _r(p["opacity"])
    if c["kind"] == "text":
        out["text"] = c["text"]["content"]
        if c.get("subtitle"):
            out["subtitle"] = True
    if c["keyframes"]:
        out["animated"] = list(c["keyframes"])
    if c["effects"]:
        out["effects"] = [f["type"] for f in c["effects"]]
    fades = {k: c[k] for k in ("fade_in", "fade_out", "audio_fade_in", "audio_fade_out") if c.get(k)}
    if fades:
        out["fades"] = fades
    return out


@tool("sistema", lambda a: "Consultando a timeline", True)
def get_timeline(start: Annotated[Optional[Time], Field(description="Só elementos a partir deste tempo")] = None,
                 end: Optional[Time] = None, track_id: Optional[str] = None,
                 limit: Annotated[int, Field(ge=1, le=500)] = 150) -> dict:
    """Timeline completa: faixas (a primeira de vídeo fica na frente), elementos com início/fim, transições e marcadores."""
    d = ctx.editor.require()
    a, b = _pt(start) or 0.0, _pt(end)
    tid = ctx.editor.track(track_id)["id"] if track_id else None
    n, tracks, cut = 0, [], 0
    for tr in d["tracks"]:
        if tid and tr["id"] != tid:
            continue
        cl = []
        for c in tr["clips"]:
            if c["start"] + c["duration"] <= a or (b is not None and c["start"] >= b):
                continue
            if n >= limit:
                cut += 1
                continue
            n += 1
            cl.append(_brief(tr, c))
        t = {"track_id": tr["id"], "type": tr["type"], "name": tr["name"], "clips": cl}
        t.update({k: True for k in ("muted", "solo", "hidden", "locked") if tr[k]})
        if tr["volume"] != 1:
            t["volume"] = tr["volume"]
        tracks.append(t)
    s = d["settings"]
    out = {"project": d["name"], "duration": _r(doc_duration(d)), "resolution": [s["width"], s["height"]], "fps": s["fps"],
           "playhead": _r(ctx.player.clock()), "tracks": tracks,
           "transitions": [{"transition_id": t["id"], **{k: t[k] for k in ("track_id", "from_clip", "to_clip", "type", "duration")}}
                           for t in d["transitions"]], "markers": d["markers"]}
    if cut:
        out["note"] = f"{cut} elemento(s) omitido(s); filtre por start/end/track_id."
    return out


@tool("sistema", lambda a: "Consultando as faixas", True)
def get_timeline_tracks() -> dict:
    """Só as faixas, da frente para o fundo, com estado e ocupação."""
    d = ctx.editor.require()
    return {"tracks": [{**{k: t[k] for k in ("id", "type", "name", "muted", "solo", "hidden", "locked", "volume")},
                        "clips": len(t["clips"]),
                        "end": _r(max((c["start"] + c["duration"] for c in t["clips"]), default=0.0))} for t in d["tracks"]]}


def _clip_info(clip_id: str) -> dict:
    tr, c = ctx.editor.clip(clip_id)
    d = ctx.editor.require()
    out = json.loads(json.dumps(c))
    out["clip_id"] = out.pop("id")
    out["track_id"], out["end"] = tr["id"], _r(c["start"] + c["duration"])
    for kfs in out["keyframes"].values():
        for k in kfs:
            k["keyframe_id"] = k.pop("id")
            k["time"] = _r(c["start"] + k.pop("t"))
    for f in out["effects"]:
        f["effect_id"] = f.pop("id")
    if c.get("asset_id"):
        a = d["assets"].get(c["asset_id"])
        out["asset"] = {k: a.get(k) for k in ("name", "duration", "width", "height", "has_audio")} if a else None
        if c["kind"] != "image":
            out["source_used"] = [_r(x, 3) for x in source_span(c)]
    if c["kind"] != "audio":
        w, h = _size(c)
        out["size_px"] = [round(w, 1), round(h, 1)]
        if c["keyframes"]:
            t = max(0.0, min(c["duration"], ctx.player.clock() - c["start"]))
            out["values_at_playhead"] = {p: _r(value_at(c, p, t)) for p in c["keyframes"] if "." not in p}
    out["transitions"] = [t for t in d["transitions"] if clip_id in (t["from_clip"], t["to_clip"])]
    return out


def _size(c: dict) -> tuple[float, float]:
    """Tamanho visível atual em pixels do projeto."""
    from ..render.compositor import base_size
    d = ctx.editor.require()
    if c["kind"] == "text":
        w, h = ctx.player.comp.texts.measure(c["text"]) if ctx.player.comp else (0, 0)
    elif c["kind"] == "shape":
        w, h = c["shape"]["width"], c["shape"]["height"]
    else:
        w, h = base_size(c, d["assets"].get(c["asset_id"] or ""), d["settings"]["width"], d["settings"]["height"])
    p = c["props"]
    return w * p["scale"] * abs(p["scale_x"]), h * p["scale"] * abs(p["scale_y"])


@tool("sistema", lambda a: f"Vendo detalhes de \"{_nm(a['clip_id'])}\"", True)
def get_clip_info(clip_id: ClipId) -> dict:
    """Todos os detalhes de um elemento: propriedades, keyframes, efeitos (com IDs), tamanho em pixels e transições."""
    return _clip_info(clip_id)


def _asset_ref(asset_id: Optional[str], path: Optional[str]) -> str:
    if asset_id:
        return ctx.editor.asset(asset_id)["id"]
    if path:
        return ctx.media.import_file(path)["id"]
    raise EditorError("Informe asset_id (mídia já importada) ou path (arquivo no PC).")


@tool("edicao", lambda a: f"Adicionando {_nm(a['asset_id'] or a['path'])} {'na faixa ' + a['track_id'] if a['track_id'] else 'na timeline'}"
                          + (f" em {_tm(a['start'])}" if a["start"] != "" else ""))
def add_video_clip(asset_id: Optional[str] = None,
                   path: Annotated[Optional[str], Field(description="Alternativa a asset_id: importa este arquivo")] = None,
                   start: Annotated[Optional[Time], Field(description="Omitido = depois do último elemento da faixa")] = None,
                   track_id: OptTrack = None,
                   source_in: Annotated[Time, Field(description="Início do trecho dentro do vídeo original")] = 0.0,
                   source_out: Annotated[Optional[Time], Field(description="Fim do trecho dentro do vídeo original")] = None,
                   fit: Optional[Literal["contain", "cover", "stretch", "none"]] = None,
                   on_overlap: Overlap = None) -> dict:
    """Coloca um vídeo (ou um trecho dele) na timeline. Sem track_id e start, encaixa no fim da V1."""
    return ctx.editor.add_media_clip(_asset_ref(asset_id, path), _pt(start), track_id, parse_time(source_in), _pt(source_out),
                                     on_overlap=on_overlap, fit=fit)


def _beat_row(h: list) -> dict:
    return {"time": round(h[0], 3), "band": h[1], "strength": h[2]}


@tool("audio", lambda a: f"Procurando as batidas de {_nm(a['clip_id'] or a['asset_id'] or a['path'])}")
def detect_beats(clip_id: Annotated[Optional[str], Field(description="Música na timeline (os tempos voltam no tempo da timeline)")] = None,
                 asset_id: Annotated[Optional[str], Field(description="Ou uma música da biblioteca (tempos dentro do arquivo)")] = None,
                 path: Annotated[Optional[str], Field(description="Ou um arquivo do PC")] = None,
                 start: Annotated[Optional[Time], Field(description="Só batidas a partir daqui")] = None,
                 end: Optional[Time] = None,
                 count: Annotated[Optional[int], Field(ge=1, le=300, description="Quantos pontos de corte quer; fica com os mais fortes, espalhados")] = None,
                 min_gap: Annotated[float, Field(ge=0.05, le=20, description="Distância mínima entre as batidas escolhidas, em segundos")] = 0.28,
                 sensitivity: Annotated[float, Field(ge=0, le=1, description="Maior = acha pancadas mais fracas")] = 0.5) -> dict:
    """ACHA AS BATIDAS da música para cortar no ritmo: separa grave, médio e agudo, mede o volume a cada 10 ms e marca as subidas bruscas. Devolve as mais fortes (quase sempre graves; onde o grave some, as agudas) e as desenha na timeline para o usuário. Corte nesses tempos e confira com check_beat_sync."""
    from ..core import sync
    from ..media.beats import choose
    clip = ctx.editor.clip(clip_id)[1] if clip_id else None
    aid = clip["asset_id"] if clip else _asset_ref(asset_id, path)
    if not aid:
        raise EditorError("Este elemento não tem som.")
    a = ctx.editor.asset(aid)
    if not a.get("beats") or abs(a["beats"].get("sensitivity", 0.5) - sensitivity) > 1e-6:
        r = _wait(ctx.media.detect_beats(aid, sensitivity, **_caller()), 50)
        if "job_id" in r:
            return r
        a = ctx.editor.asset(aid)
    if not clip:                                    # usada uma vez só: responde já no tempo da timeline
        used = [c for _, c in iter_clips(ctx.editor.require()) if c.get("asset_id") == aid]
        clip = used[0] if len(used) == 1 else None
    hits = sync.clip_hits(clip, a) if clip else a["beats"]["hits"]
    t0, t1 = _pt(start) or 0.0, _pt(end) if end is not None else 1e9
    got = choose(hits, t0, t1, min_gap, count)
    sp = clip["speed"] if clip else 1
    return {"asset_id": aid, "clip_id": clip["id"] if clip else None, "times_are": "timeline" if clip else "dentro do arquivo",
            "bpm_estimate": round(a["beats"]["bpm"] * sp, 1) if a["beats"].get("bpm") else None, "all_hits": len(hits),
            "beats": [_beat_row(h) for h in got[:300]], **({"note": "Lista cortada em 300; peça por partes com start/end."} if len(got) > 300 else {})}


@tool("edicao", lambda a: "Encaixando os cortes nas batidas" if a["fix"] else "Conferindo os cortes contra as batidas")
def check_beat_sync(fix: Annotated[bool, Field(description="Mover cada corte fora do ritmo para a batida mais próxima (só o corte anda; o resto fica no lugar)")] = False,
                    track_id: Annotated[Optional[str], Field(description="Faixa dos cortes. Omitido = a que tem mais trechos")] = None,
                    reach: Annotated[float, Field(ge=0.02, le=2, description="Com fix: distância máxima, em segundos, para mover um corte")] = 0.25) -> dict:
    """CONFERE O RITMO: diz, corte por corte, quantos milésimos ele está adiantado ou atrasado em relação à batida mais próxima. Cortes onde a música não bate por perto ficam fora da conta. Exige detect_beats antes."""
    from ..core import sync
    out: dict[str, Any] = {}
    if fix:
        out.update(ctx.editor.snap_cuts(track_id, reach))
    r = sync.check(ctx.editor.require(), track_id)
    if not r:
        raise EditorError("Preciso de uma música com batidas detectadas (detect_beats) e de cortes na timeline.")
    near = [c for c in r if c["ok"] is not None]
    out.update(on_beat=sum(c["ok"] for c in near), total=len(near), cuts_without_beat_nearby=[round(c["time"], 3) for c in r if c["ok"] is None][:100],
               cuts=[{"time": round(c["time"], 3), "clip_id": c["clip_id"], "beat": c["beat"], "offset_ms": round(c["offset"] * 1000), "ok": c["ok"]} for c in near[:200]])
    return out


BeatKind = Literal[tuple(k[5:] for k in catalog.BEAT_EFFECTS)]                  # type: ignore[valid-type]


def _ensure_beats() -> dict | None:
    """Garante batidas na música da timeline. Devolve o andamento da tarefa se ela ainda não acabou."""
    from ..core import sync
    if sync.beat_clips(ctx.editor.require()):
        return None
    m = sync.music(ctx.editor.require())
    if not m:
        raise EditorError("Não há música na timeline. Coloque uma com add_audio antes: o efeito segue as batidas dela.")
    r = _wait(ctx.media.detect_beats(m["asset_id"], 0.5, **_caller()), 50)
    return r if "job_id" in r else None


@tool("edicao", lambda a: f"Fazendo a imagem reagir às batidas: {', '.join(a['effects'])}")
def add_beat_effect(effects: Annotated[list[BeatKind], Field(min_length=1, max_length=4, description=(
                        "zoom = pulsa; jump = pula para cima; shake = treme; tilt = balança para os lados; stretch = estica como gelatina; "
                        "warp = distorce em ondas; bulge = incha como lente; glitch = cores separadas e faixas deslocadas; flash = clarão"))],
                    clip_ids: Annotated[Optional[list[str]], Field(description="Vídeos, imagens, textos ou formas. Omitido = todos os vídeos e imagens da faixa principal (no trecho)")] = None,
                    start: Annotated[Optional[Time], Field(description="Só nesta parte da timeline: começo")] = None,
                    end: Annotated[Optional[Time], Field(description="Fim da parte")] = None,
                    intensity: Annotated[float, Field(ge=0.1, le=4, description="1 = força padrão; 0.5 = discreto; 2 = exagerado")] = 1.0,
                    band: Annotated[Literal["principais", "grave", "medio", "agudo", "todas"], Field(description="A que pancadas reage")] = "principais",
                    every: Annotated[int, Field(ge=1, le=16, description="2 = batida sim, batida não")] = 1,
                    duration: Annotated[Optional[float], Field(ge=0.05, le=2, description="Segundos até voltar ao normal. Omitido = o melhor de cada efeito")] = None) -> dict:
    """FAZ A IMAGEM PULAR, TREMER OU DISTORCER NO RITMO DA MÚSICA, em tudo ou só em uma parte. Detecta as batidas sozinho se preciso e acompanha a música se ela mudar de lugar. Chame uma vez por parte para variar: por exemplo zoom fraco no verso, shake + glitch no refrão. Repetir o mesmo efeito no mesmo trecho substitui o anterior. Confira com capture_frame nos tempos de look_at."""
    from ..core import sync
    from ..render.beatfx import FLASH_GAP, pulses
    wait = _ensure_beats()
    fx = []
    for e in dict.fromkeys(effects):
        d, lo, hi, _ = catalog.BEAT_EFFECTS[f"beat_{e}"]["params"]["amount"]
        fx.append({"type": f"beat_{e}", "params": {"amount": min(hi, d * intensity), "band": band, "every": every, **({"duration": duration} if duration else {})}})
    r = ctx.editor.add_beat_effects(fx, clip_ids, _pt(start), _pt(end))
    if wait:
        return {**r, "beats_job": wait, "note": "As batidas ainda estão sendo detectadas; a imagem começa a reagir quando terminar."}
    doc = ctx.editor.require()
    a, b = min(x["from"] for x in r["applied"]), max(x["to"] for x in r["applied"])
    ts, fs = pulses(doc, band, every)
    hit = [(float(t), float(f)) for t, f in zip(ts, fs) if any(x["from"] - 1e-3 <= t < x["to"] for x in r["applied"])]
    r.update(beats_in_part=len(hit), look_at=sorted(round(t + 1 / doc["settings"]["fps"], 3) for t, _ in sorted(hit, key=lambda h: -h[1])[:4]))
    if not hit:
        r["note"] = f"Nenhuma batida '{band}' entre {a:.2f}s e {b:.2f}s: a imagem não vai se mexer aí. Tente band='todas' ou outro trecho."
    elif "flash" in effects:
        r["note"] = f"O clarão respeita um intervalo mínimo de {FLASH_GAP} s, por segurança de quem tem fotossensibilidade."
    return r


@tool("edicao", lambda a: "Tirando os efeitos no ritmo")
def remove_beat_effects(clip_ids: Annotated[Optional[list[str]], Field(description="Omitido = de todos os elementos")] = None,
                        effects: Annotated[Optional[list[BeatKind]], Field(description="Omitido = todos os tipos")] = None) -> dict:
    """Tira os efeitos que reagem às batidas (os outros efeitos ficam)."""
    return ctx.editor.remove_beat_effects(clip_ids, [f"beat_{e}" for e in effects] if effects else None)


class Part(BaseModel):
    start: Time = Field(description="Início dentro do vídeo original (segundos ou MM:SS)")
    end: Time = Field(description="Fim dentro do vídeo original")
    speed: float = Field(default=1.0, ge=0.1, le=16, description="0.5 = câmera lenta")
    name: str = Field(default="", description="Nome curto do trecho")


@tool("edicao", lambda a: f"Montando {len(a['parts'])} trechos de {_nm(a['asset_id'] or a['path'])}")
def add_video_parts(parts: Annotated[list[Part], Field(min_length=1, max_length=100, description="Trechos na ordem em que devem aparecer")],
                    asset_id: Annotated[Optional[str], Field(description="Vídeo (ou áudio) da biblioteca")] = None,
                    path: Annotated[Optional[str], Field(description="Ou um arquivo do PC")] = None,
                    start: Annotated[Optional[Time], Field(description="Onde começa na timeline. Omitido = depois do último elemento da faixa")] = None,
                    track_id: OptTrack = None,
                    fit: Annotated[Optional[Literal["contain", "cover", "stretch", "none"]], Field(
                        description="cover = preenche a tela cortando as sobras (bom para vídeo deitado em projeto vertical)")] = None,
                    gap: Annotated[float, Field(ge=0, description="Espaço entre os trechos, em segundos")] = 0.0,
                    muted: Annotated[bool, Field(description="Sem o som original")] = False, on_overlap: Overlap = None) -> dict:
    """CORTA E MONTA: coloca vários trechos de um mesmo vídeo em sequência na timeline, de uma vez (um único passo de desfazer). Escolha os tempos com watch_media."""
    ps = [{"start": parse_time(p.start), "end": parse_time(p.end), "speed": p.speed, "name": p.name} for p in parts]
    c = ctx.editor.add_media_parts(_asset_ref(asset_id, path), ps, _pt(start), track_id, gap, fit, muted, on_overlap)
    return {"clips": c, "track_id": c[0]["track_id"], "start": c[0]["start"], "end": c[-1]["end"]}


@tool("edicao", lambda a: f"Removendo {len(a['clip_ids']) if a['clip_ids'] else 1} elemento(s): {', '.join(_nm(i) for i in (a['clip_ids'] or [a['clip_id']])[:4])}")
def remove_clip(clip_id: Optional[str] = None, clip_ids: Optional[list[str]] = None,
                ripple: Annotated[bool, Field(description="Fecha o espaço puxando os próximos")] = False) -> dict:
    """Remove um ou vários elementos da timeline (os arquivos originais continuam intactos)."""
    ids = list(clip_ids or []) + ([clip_id] if clip_id else [])
    if not ids:
        raise EditorError("Informe clip_id ou clip_ids.")
    return ctx.editor.remove_clips(ids, ripple)


@tool("edicao", lambda a: f"Dividindo \"{_nm(a['clip_id'])}\" em {_tm(a['time'])}")
def split_clip(clip_id: ClipId, time: TimeA) -> dict:
    """Divide um elemento em dois no tempo da timeline. O ID original fica com a parte esquerda."""
    return ctx.editor.split_clip(clip_id, parse_time(time))


@tool("edicao", lambda a: f"Ajustando as bordas de \"{_nm(a['clip_id'])}\"")
def trim_clip(clip_id: ClipId, new_start: Annotated[Optional[Time], Field(description="Nova borda inicial na timeline")] = None,
              new_end: Annotated[Optional[Time], Field(description="Nova borda final na timeline")] = None,
              ripple: Annotated[bool, Field(description="Mantém o início no lugar e fecha/abre espaço nos próximos")] = False) -> dict:
    """Recorta ou estende as bordas de um elemento, sem mudar o que aparece em cada instante restante."""
    if new_start is None and new_end is None:
        raise EditorError("Informe new_start e/ou new_end.")
    return ctx.editor.trim_clip(clip_id, _pt(new_start), _pt(new_end), ripple)


@tool("edicao", lambda a: f"Movendo \"{_nm(a['clip_id'])}\"" + (f" para {_tm(a['start'])}" if a["start"] != "" else "") + (f" na faixa {a['track_id']}" if a["track_id"] else ""))
def move_clip(clip_id: ClipId, start: Optional[Time] = None, track_id: OptTrack = None, on_overlap: Overlap = None) -> dict:
    """Move um elemento no tempo e/ou para outra faixa."""
    return ctx.editor.move_clip(clip_id, _pt(start), track_id, on_overlap)


@tool("edicao", lambda a: f"Mudando a duração de \"{_nm(a['clip_id'])}\" para {a['duration']}s")
def change_clip_duration(clip_id: ClipId, duration: Annotated[float, Field(gt=0, description="Segundos")],
                         mode: Annotated[Literal["trim", "speed"], Field(description="trim corta/estende o fim; speed acelera ou desacelera para caber")] = "trim",
                         ripple: bool = False) -> dict:
    """Define a duração de um elemento."""
    return ctx.editor.change_duration(clip_id, duration, mode, ripple)


@tool("edicao", lambda a: f"Velocidade {a['speed']}x em \"{_nm(a['clip_id'])}\"")
def set_clip_speed(clip_id: ClipId, speed: Annotated[float, Field(ge=0.05, le=16, description="1 = normal, 2 = dobro, 0.5 = câmera lenta")],
                   preserve_pitch: Annotated[Optional[bool], Field(description="Manter o tom da voz (padrão: sim)")] = None,
                   reverse: Annotated[Optional[bool], Field(description="Tocar de trás para frente")] = None,
                   ripple: bool = False) -> dict:
    """Altera a velocidade de reprodução de vídeo ou áudio; a duração muda junto. Para rampas use add_keyframe com property='speed'."""
    return ctx.editor.set_speed(clip_id, speed, preserve_pitch, reverse, ripple)


@tool("edicao", lambda a: f"Duplicando \"{_nm(a['clip_id'])}\"")
def duplicate_clip(clip_id: ClipId, start: Optional[Time] = None, track_id: OptTrack = None) -> dict:
    """Duplica um elemento com todas as propriedades. Sem start, fica logo depois do original."""
    return ctx.editor.duplicate_clip(clip_id, _pt(start), track_id)


@tool("edicao", lambda a: f"Removendo {len(a['ranges'])} trecho(s) da timeline")
def delete_time_ranges(ranges: Annotated[list[list[Time]], Field(description="Lista de [início, fim], com os tempos atuais da timeline")],
                       track_ids: Annotated[Optional[list[str]], Field(description="Omitido = todas as faixas desbloqueadas")] = None,
                       ripple: Annotated[bool, Field(description="Fecha os espaços")] = True) -> dict:
    """Corta fora trechos inteiros (silêncios, erros) de todas as faixas de uma vez. Não é preciso recalcular os tempos entre um trecho e outro."""
    rs = []
    for r in ranges:
        if len(r) != 2:
            raise EditorError("Cada trecho precisa de [início, fim].")
        rs.append((parse_time(r[0]), parse_time(r[1])))
    if not rs:
        raise EditorError("Informe ao menos um trecho.")
    return ctx.editor.delete_ranges(rs, track_ids, ripple)


@tool("edicao", lambda a: f"Criando faixa de {'áudio' if a['type'] == 'audio' else 'vídeo'}")
def add_track(type: Literal["video", "audio"] = "video", name: str = "",
              position: Annotated[Optional[int], Field(description="0 = topo do tipo. Vídeo sem position vai para a frente")] = None) -> dict:
    """Cria uma faixa."""
    t = ctx.editor.add_track(type, name, position)
    t.pop("clips", None)
    return t


@tool("edicao", lambda a: f"Alterando a faixa {a['track_id']}")
def update_track(track_id: str, name: Optional[str] = None, muted: Optional[bool] = None, solo: Optional[bool] = None,
                 hidden: Optional[bool] = None, locked: Optional[bool] = None,
                 volume: Annotated[Optional[float], Field(ge=0, le=10)] = None) -> dict:
    """Renomeia, silencia, isola (solo), oculta, bloqueia ou ajusta o volume de uma faixa inteira."""
    return ctx.editor.update_track(track_id, name=name, muted=muted, solo=solo, hidden=hidden, locked=locked, volume=volume)


@tool("edicao", lambda a: f"Removendo a faixa {a['track_id']}")
def remove_track(track_id: str, force: Annotated[bool, Field(description="Necessário se a faixa tiver elementos")] = False) -> dict:
    """Remove uma faixa."""
    return ctx.editor.remove_track(track_id, force)


@tool("edicao", lambda a: "Reordenando as faixas: " + " > ".join(a["order"]))
def set_track_order(order: Annotated[list[str], Field(description="Todas as faixas do tipo, da FRENTE para o FUNDO, ex.: ['V3','V2','V1']")]) -> dict:
    """Define a ordem das faixas, ou seja, o que fica na frente de quê."""
    return {"tracks": ctx.editor.set_track_order(order)}


@tool("edicao", lambda a: f"Marcador em {_tm(a['time'])}")
def add_marker(time: TimeA, label: str = "", color: str = "#f2a93b") -> dict:
    """Coloca um marcador visível na régua da timeline."""
    return ctx.editor.add_marker(parse_time(time), label, color)


@tool("edicao", lambda a: "Removendo marcador")
def remove_marker(marker_id: str) -> dict:
    """Remove um marcador."""
    return ctx.editor.remove_marker(marker_id)


# ==================================================================== composição
def _anchor(clip_id: str, x: Optional[float], y: Optional[float], anchor: str, merge: str = "") -> None:
    """Converte x,y do canto para o centro e aplica."""
    if x is None and y is None:
        return
    _, c = ctx.editor.clip(clip_id)
    if anchor == "top_left":
        w, h = _size(c)
        x = None if x is None else x + w / 2
        y = None if y is None else y + h / 2
    ctx.editor.set_properties(clip_id, {"x": x, "y": y})


def _finish_overlay(r: dict, x: Any, y: Any, anchor: str, width: Any = None, height: Any = None) -> dict:
    _, c = ctx.editor.clip(r["clip_id"])
    if width or height:
        w, h = _size(c)
        k = min(v for v in (width / w if width else None, height / h if height else None) if v)
        ctx.editor.set_properties(r["clip_id"], {"scale": c["props"]["scale"] * k})
    _anchor(r["clip_id"], x, y, anchor)
    _, c = ctx.editor.clip(r["clip_id"])
    w, h = _size(c)
    return {**r, "position": [_r(c["props"]["x"], 1), _r(c["props"]["y"], 1)], "size_px": [round(w, 1), round(h, 1)]}


@tool("edicao", lambda a: f"Inserindo imagem {_nm(a['asset_id'] or a['path'])} em {_tm(a['start'])}")
def add_image_overlay(start: TimeA, duration: Annotated[float, Field(gt=0)] = 5.0, asset_id: Optional[str] = None,
                      path: Annotated[Optional[str], Field(description="Alternativa a asset_id: importa este arquivo")] = None,
                      x: Optional[float] = None, y: Optional[float] = None, anchor: Anchor = "center",
                      width: Annotated[Optional[float], Field(description="Largura desejada em pixels (mantém a proporção)")] = None,
                      height: Annotated[Optional[float], Field(description="Altura desejada em pixels (mantém a proporção)")] = None,
                      scale: Optional[float] = None, rotation: Optional[float] = None, opacity: Optional[float] = None,
                      fade_in: float = 0, fade_out: float = 0, track_id: OptTrack = None, on_overlap: Overlap = None) -> dict:
    """Insere uma imagem sobre o vídeo. Sem posição, fica no centro. Para mover, use animate_position depois."""
    aid = _asset_ref(asset_id, path)
    with ctx.editor.transaction(f"Inserir imagem {_nm(aid)}"):
        r = ctx.editor.add_media_clip(aid, parse_time(start), track_id, duration=duration, on_overlap=on_overlap,
                                      props={"scale": scale, "rotation": rotation, "opacity": opacity})
        if fade_in or fade_out:
            ctx.editor.set_fade(r["clip_id"], fade_in, fade_out, "video")
        return _finish_overlay(r, x, y, anchor, width, height)


@tool("edicao", lambda a: f"Inserindo texto \"{str(a['text'])[:40]}\" em {_tm(a['start'])}")
def add_text_overlay(text: Annotated[str, Field(description="Use \\n para quebrar linha")], start: TimeA,
                     duration: Annotated[float, Field(gt=0)] = 4.0, x: Optional[float] = None, y: Optional[float] = None,
                     anchor: Anchor = "center", font: Optional[str] = None, size: Annotated[Optional[float], Field(description="Altura da letra em pixels do projeto")] = None,
                     color: Color = None, align: Optional[Literal["left", "center", "right"]] = None,
                     bold: Optional[bool] = None, italic: Optional[bool] = None,
                     outline_color: Color = None, outline_width: Optional[float] = None,
                     shadow_opacity: Optional[float] = None, background_color: Color = None,
                     background_opacity: Annotated[Optional[float], Field(description="0 a 1; maior que 0 mostra a caixa de fundo")] = None,
                     max_width: Annotated[Optional[float], Field(description="Quebra de linha automática nesta largura (px)")] = None,
                     animation_in: Annotated[Optional[str], Field(description=", ".join(ANIMATIONS))] = None,
                     animation_out: Optional[str] = None, animation_duration: float = 0.5,
                     rotation: Optional[float] = None, opacity: Optional[float] = None, preset: PresetA = None,
                     style: StyleA = None, track_id: OptTrack = None, on_overlap: Overlap = None) -> dict:
    """Insere um texto sobre o vídeo, com modelo pronto e/ou estilo, contorno, sombra, fundo, palavra em destaque e animações de entrada/saída."""
    if background_color and background_opacity is None:
        background_opacity = 0.75
    given = {"font": font, "size": size, "color": color, "align": align, "bold": bold, "italic": italic,
             "outline_color": outline_color, "outline_width": outline_width, "shadow_opacity": shadow_opacity,
             "bg_color": background_color, "bg_opacity": background_opacity, "max_width": max_width}
    style = {**(style or {}), **{k: v for k, v in given.items() if v is not None}}
    if preset:
        style = {**preset_style(preset, float(style.get("size") or ctx.editor.require()["settings"]["height"] * 0.067)), **style}
        pre = TEXT_PRESETS[preset].get("anim_in")
        if pre and not animation_in:
            animation_in, animation_duration = pre["type"], pre["duration"]
    with ctx.editor.transaction(f'Inserir texto "{text.strip()[:30]}"'):
        r = ctx.editor.add_text(text, parse_time(start), duration, track_id, on_overlap=on_overlap, style=style,
                                props={"rotation": rotation, "opacity": opacity},
                                anim_in={"type": animation_in, "duration": animation_duration} if animation_in else None,
                                anim_out={"type": animation_out, "duration": animation_duration} if animation_out else None)
        return _finish_overlay(r, x, y, anchor)


@tool("edicao", lambda a: f"Editando o texto \"{_nm(a['clip_id'])}\"")
def update_text(clip_id: ClipId, text: Optional[str] = None,
                style: Annotated[Optional[dict[str, Any]], Field(description="Campos: " + ", ".join(k for k in TEXT_DEFAULTS if k != "content"))] = None) -> dict:
    """Altera o conteúdo e/ou o estilo de um texto."""
    s = dict(style or {})
    if text is not None:
        s["content"] = text
    if not s:
        raise EditorError("Informe text e/ou style.")
    return ctx.editor.set_text(clip_id, s)


@tool("edicao", lambda a: f"Inserindo forma em {_tm(a['start'])}")
def add_shape_overlay(start: TimeA, duration: Annotated[float, Field(gt=0)] = 5.0, shape: Literal["rect", "ellipse"] = "rect",
                      width: float = 400, height: float = 200, color: str = "#f2a93b", radius: float = 0,
                      stroke_color: Color = None, stroke_width: float = 0, x: Optional[float] = None, y: Optional[float] = None,
                      anchor: Anchor = "center", opacity: Optional[float] = None, track_id: OptTrack = None,
                      on_overlap: Overlap = None) -> dict:
    """Insere um retângulo ou elipse (fundos, barras, destaques, tela de cor sólida)."""
    sh = {"shape": shape, "width": width, "height": height, "color": color, "radius": radius, "stroke_color": stroke_color,
          "stroke_width": stroke_width}
    with ctx.editor.transaction("Inserir forma"):
        r = ctx.editor.add_shape(parse_time(start), duration, track_id, sh, {"opacity": opacity}, on_overlap)
        return _finish_overlay(r, x, y, anchor)


@tool("edicao", lambda a: f"Mudando a camada de \"{_nm(a['clip_id'])}\"")
def set_layer_order(clip_id: ClipId, action: Annotated[Literal["front", "back", "forward", "backward", "above", "below"], Field(
                        description="front/back = frente/fundo de tudo; forward/backward = um passo; above/below = acima/abaixo de reference_clip_id")],
                    reference_clip_id: Optional[str] = None) -> dict:
    """Define o que fica na frente ou atrás, movendo o elemento entre faixas de vídeo."""
    return ctx.editor.set_layer_order(clip_id, action, reference_clip_id)


@tool("edicao", lambda a: f"Posicionando \"{_nm(a['clip_id'])}\" em X={a['x']} Y={a['y']}")
def set_element_position(clip_id: ClipId, x: Optional[float] = None, y: Optional[float] = None, anchor: Anchor = "center") -> dict:
    """Posição fixa em pixels do projeto."""
    _anchor(clip_id, x, y, anchor)
    return _finish_overlay({"clip_id": clip_id}, None, None, "center")


@tool("edicao", lambda a: f"Redimensionando \"{_nm(a['clip_id'])}\"")
def set_element_scale(clip_id: ClipId, scale: Annotated[Optional[float], Field(ge=0, le=100, description="1 = tamanho base")] = None,
                      width: Annotated[Optional[float], Field(description="Ou a largura final em pixels")] = None,
                      height: Annotated[Optional[float], Field(description="Ou a altura final em pixels")] = None,
                      scale_x: Optional[float] = None, scale_y: Optional[float] = None) -> dict:
    """Tamanho do elemento, por fator ou em pixels (proporcional). scale_x/scale_y distorcem."""
    if scale is None and width is None and height is None and scale_x is None and scale_y is None:
        raise EditorError("Informe scale, width, height, scale_x ou scale_y.")
    with ctx.editor.transaction(f"Redimensionar {_nm(clip_id)}"):
        ctx.editor.set_properties(clip_id, {"scale": scale, "scale_x": scale_x, "scale_y": scale_y})
        return _finish_overlay({"clip_id": clip_id}, None, None, "center", width, height)


@tool("edicao", lambda a: f"Opacidade de \"{_nm(a['clip_id'])}\" em {a['opacity']}")
def set_element_opacity(clip_id: ClipId, opacity: Annotated[float, Field(ge=0, le=1)]) -> dict:
    """Opacidade fixa, de 0 (invisível) a 1."""
    ctx.editor.set_properties(clip_id, {"opacity": opacity})
    return {"clip_id": clip_id, "opacity": opacity}


@tool("edicao", lambda a: f"Alterando propriedades de \"{_nm(a['clip_id'])}\"")
def set_clip_properties(clip_id: ClipId, rotation: Annotated[Optional[float], Field(description="Graus, sentido horário")] = None,
                        crop_left: Annotated[Optional[float], Field(ge=0, le=1, description="Fração cortada, 0 a 1")] = None,
                        crop_right: Annotated[Optional[float], Field(ge=0, le=1)] = None,
                        crop_top: Annotated[Optional[float], Field(ge=0, le=1)] = None,
                        crop_bottom: Annotated[Optional[float], Field(ge=0, le=1)] = None,
                        blend: Annotated[Optional[str], Field(description=", ".join(BLEND_MODES))] = None,
                        fit: Annotated[Optional[str], Field(description=", ".join(FIT_MODES))] = None,
                        animation_in: Annotated[Optional[str], Field(description=", ".join(ANIMATIONS))] = None,
                        animation_out: Optional[str] = None, animation_duration: float = 0.5,
                        name: Optional[str] = None, muted: Optional[bool] = None,
                        pan: Annotated[Optional[float], Field(ge=-1, le=1, description="Balanço: -1 esquerda, 1 direita")] = None) -> dict:
    """Rotação, corte de bordas, modo de mesclagem, ajuste à tela, animações de entrada/saída, nome, silenciar e balanço."""
    ai = {"type": animation_in, "duration": animation_duration} if animation_in else None
    ao = {"type": animation_out, "duration": animation_duration} if animation_out else None
    return ctx.editor.set_properties(clip_id, {"rotation": rotation, "crop_left": crop_left, "crop_right": crop_right,
                                               "crop_top": crop_top, "crop_bottom": crop_bottom, "pan": pan},
                                     blend=blend, fit=fit, anim_in=ai, anim_out=ao, name=name, muted=muted)


@tool("edicao", lambda a: f"Removendo \"{_nm(a['clip_id'])}\"")
def remove_overlay(clip_id: ClipId) -> dict:
    """Remove uma imagem, texto ou forma."""
    return ctx.editor.remove_clips([clip_id])


@tool("sistema", lambda a: "Listando fontes instaladas", True)
def list_fonts(contains: str = "") -> dict:
    """Fontes instaladas no PC que podem ser usadas nos textos."""
    from PySide6.QtGui import QFontDatabase
    f = [x for x in QFontDatabase.families() if contains.lower() in x.lower() and not x.startswith("@")]
    return {"fonts": f[:300], "total": len(f)}


# ==================================================================== animação
PropA = Annotated[str, Field(description="Propriedade: " + ", ".join(ANIMATABLE) + " ou 'EFFECT_ID.parametro'")]


@tool("edicao", lambda a: f"Keyframe de {a['property']}={a['value']} em \"{_nm(a['clip_id'])}\" ({_tm(a['time'])})")
def add_keyframe(clip_id: ClipId, property: PropA, time: TimeA, value: float, ease: Ease = "linear") -> dict:
    """Cria (ou substitui) um keyframe. A interpolação vale deste keyframe até o próximo."""
    return ctx.editor.add_keyframe(clip_id, property, parse_time(time), value, ease)


@tool("edicao", lambda a: f"Alterando keyframe de \"{_nm(a['clip_id'])}\"")
def update_keyframe(clip_id: ClipId, keyframe_id: str, time: Optional[Time] = None, value: Optional[float] = None,
                    ease: Optional[str] = None) -> dict:
    """Altera tempo, valor ou interpolação de um keyframe (IDs em get_clip_info)."""
    return ctx.editor.update_keyframe(clip_id, keyframe_id, _pt(time), value, ease)


@tool("edicao", lambda a: f"Removendo keyframes de \"{_nm(a['clip_id'])}\"")
def remove_keyframe(clip_id: ClipId, keyframe_id: Optional[str] = None,
                    property: Annotated[Optional[str], Field(description="Ou remova todos os keyframes desta propriedade")] = None) -> dict:
    """Remove um keyframe ou toda a animação de uma propriedade."""
    return ctx.editor.remove_keyframes(clip_id, keyframe_id, property)


@tool("edicao", lambda a: f"Animando a posição de \"{_nm(a['clip_id'])}\" até X={a['to_x']} Y={a['to_y']} em {a['duration']}s")
def animate_position(clip_id: ClipId, start: TimeA, duration: Annotated[Optional[float], Field(description="Segundos. Ou informe speed")] = None,
                     to_x: Optional[float] = None, to_y: Optional[float] = None,
                     from_x: Annotated[Optional[float], Field(description="Omitido = posição atual")] = None, from_y: Optional[float] = None,
                     speed: Annotated[Optional[float], Field(gt=0, description="Pixels por segundo, em vez de duration")] = None,
                     ease: Ease = "linear", anchor: Anchor = "center") -> dict:
    """Move o elemento de um ponto a outro. Ex.: de X=100,Y=200 até X=800,Y=200 em 3 s a partir do segundo 5."""
    if to_x is None and to_y is None:
        raise EditorError("Informe to_x e/ou to_y.")
    _, c = ctx.editor.clip(clip_id)
    t = parse_time(start)
    if anchor == "top_left":
        w, h = _size(c)
        from_x, to_x = (None if v is None else v + w / 2 for v in (from_x, to_x))
        from_y, to_y = (None if v is None else v + h / 2 for v in (from_y, to_y))
    if speed:
        loc = t - c["start"]
        dx = 0 if to_x is None else to_x - (value_at(c, "x", loc) if from_x is None else from_x)
        dy = 0 if to_y is None else to_y - (value_at(c, "y", loc) if from_y is None else from_y)
        duration = (dx * dx + dy * dy) ** 0.5 / speed
    if not duration:
        raise EditorError("Informe duration (segundos) ou speed (pixels por segundo).")
    ch = {}
    if to_x is not None:
        ch["x"] = (from_x, to_x)
    if to_y is not None:
        ch["y"] = (from_y, to_y)
    return ctx.editor.animate(clip_id, ch, t, duration, ease)


@tool("edicao", lambda a: f"Animando a opacidade de \"{_nm(a['clip_id'])}\" até {a['to_opacity']}")
def animate_opacity(clip_id: ClipId, start: TimeA, duration: Annotated[float, Field(gt=0)], to_opacity: Annotated[float, Field(ge=0, le=1)],
                    from_opacity: Annotated[Optional[float], Field(ge=0, le=1)] = None, ease: Ease = "linear") -> dict:
    """Anima a opacidade."""
    return ctx.editor.animate(clip_id, {"opacity": (from_opacity, to_opacity)}, parse_time(start), duration, ease)


@tool("edicao", lambda a: f"Animando a escala de \"{_nm(a['clip_id'])}\" até {a['to_scale']}")
def animate_scale(clip_id: ClipId, start: TimeA, duration: Annotated[float, Field(gt=0)], to_scale: Annotated[float, Field(ge=0, le=100)],
                  from_scale: Optional[float] = None, ease: Ease = "ease_in_out") -> dict:
    """Anima o tamanho (zoom)."""
    return ctx.editor.animate(clip_id, {"scale": (from_scale, to_scale)}, parse_time(start), duration, ease)


@tool("edicao", lambda a: f"Animando {a['property']} de \"{_nm(a['clip_id'])}\" até {a['to_value']}")
def animate_property(clip_id: ClipId, property: PropA, start: TimeA, duration: Annotated[float, Field(gt=0)], to_value: float,
                     from_value: Optional[float] = None, ease: Ease = "linear") -> dict:
    """Anima qualquer propriedade: rotação, volume, velocidade, corte ou parâmetro de efeito."""
    return ctx.editor.animate(clip_id, {property: (from_value, to_value)}, parse_time(start), duration, ease)


# ==================================================================== efeitos
@tool("sistema", lambda a: "Listando efeitos, transições e animações", True)
def list_effects() -> dict:
    """Catálogo de efeitos de vídeo e áudio (com parâmetros e limites), transições, animações, interpolações e modos de mesclagem."""
    return {"effects": catalog.describe(), "transitions": TRANSITIONS, "animations": ANIMATIONS, "easings": list(EASINGS),
            "blend_modes": BLEND_MODES, "text_presets": {k: v["label"] for k, v in TEXT_PRESETS.items()}, "text_highlights": HIGHLIGHTS}


@tool("edicao", lambda a: f"Aplicando transição {TRANSITIONS.get(a['type'] or 'crossfade', a['type'])} de {a['duration'] or 1.0}s")
def add_transition(from_clip_id: ClipId, to_clip_id: Annotated[Optional[str], Field(description="Omitido = o próximo da faixa")] = None,
                   type: Annotated[str, Field(description=", ".join(TRANSITIONS))] = "crossfade",
                   duration: Annotated[float, Field(ge=0.05, le=10)] = 1.0) -> dict:
    """Transição entre dois elementos encostados na mesma faixa, centrada no corte. Não muda a duração da timeline; o som também é cruzado."""
    return ctx.editor.add_transition(from_clip_id, to_clip_id, type, duration)


@tool("edicao", lambda a: "Alterando transição")
def update_transition(transition_id: str, type: Optional[str] = None, duration: Optional[float] = None) -> dict:
    """Muda o tipo ou a duração de uma transição."""
    return ctx.editor.update_transition(transition_id, type, duration)


@tool("edicao", lambda a: "Removendo transição")
def remove_transition(transition_id: str) -> dict:
    """Remove uma transição."""
    return ctx.editor.remove_transition(transition_id)


@tool("edicao", lambda a: f"Fade em \"{_nm(a['clip_id'])}\": entrada {a['fade_in'] or 0}s, saída {a['fade_out'] or 0}s")
def set_fade(clip_id: ClipId, fade_in: Annotated[Optional[float], Field(ge=0, description="Segundos")] = None,
             fade_out: Annotated[Optional[float], Field(ge=0, description="Segundos")] = None,
             target: Annotated[Literal["both", "video", "audio"], Field(description="Imagem, som ou os dois")] = "both") -> dict:
    """Fade-in e fade-out de imagem e/ou som. Use 0 para remover."""
    return ctx.editor.set_fade(clip_id, fade_in, fade_out, target)


@tool("edicao", lambda a: f"Aplicando efeito {a['effect']} em \"{_nm(a['clip_id'])}\"")
def add_video_effect(clip_id: ClipId, effect: Annotated[str, Field(description=", ".join(catalog.VIDEO_EFFECTS))],
                     params: Annotated[Optional[dict[str, Any]], Field(description="Veja list_effects")] = None) -> dict:
    """Aplica um efeito visual. Os parâmetros podem ser animados com 'EFFECT_ID.parametro'."""
    if effect not in catalog.VIDEO_EFFECTS:
        raise EditorError(f"Efeito de vídeo desconhecido: '{effect}'. Disponíveis: {', '.join(catalog.VIDEO_EFFECTS)}.")
    return ctx.editor.add_effect(clip_id, effect, params)


@tool("audio", lambda a: f"Aplicando efeito de som {a['effect']} em \"{_nm(a['clip_id'])}\"")
def add_audio_effect(clip_id: ClipId, effect: Annotated[str, Field(description=", ".join(catalog.AUDIO_EFFECTS))],
                     params: Optional[dict[str, Any]] = None) -> dict:
    """Aplica um efeito de áudio (graves, eco, compressor, redução de ruído, normalizar...)."""
    if effect not in catalog.AUDIO_EFFECTS:
        raise EditorError(f"Efeito de áudio desconhecido: '{effect}'. Disponíveis: {', '.join(catalog.AUDIO_EFFECTS)}.")
    return ctx.editor.add_effect(clip_id, effect, params)


@tool("edicao", lambda a: f"Ajustando efeito em \"{_nm(a['clip_id'])}\"")
def update_effect(clip_id: ClipId, effect_id: str, params: Optional[dict[str, Any]] = None, enabled: Optional[bool] = None) -> dict:
    """Altera os parâmetros de um efeito ou liga/desliga."""
    return ctx.editor.update_effect(clip_id, effect_id, params, enabled)


@tool("edicao", lambda a: f"Removendo efeito de \"{_nm(a['clip_id'])}\"")
def remove_effect(clip_id: ClipId, effect_id: str) -> dict:
    """Remove um efeito."""
    return ctx.editor.remove_effect(clip_id, effect_id)


# ==================================================================== áudio
@tool("audio", lambda a: f"Adicionando som {_nm(a['asset_id'] or a['path'])}" + (f" em {_tm(a['start'])}" if a["start"] != "" else ""))
def add_audio(asset_id: Annotated[Optional[str], Field(description="Áudio importado, ou um vídeo para usar só o som")] = None,
              path: Optional[str] = None, start: Annotated[Optional[Time], Field(description="Omitido = fim da faixa")] = None,
              track_id: OptTrack = None, source_in: Time = 0.0, source_out: Optional[Time] = None,
              volume: Annotated[Optional[float], Field(ge=0, le=10, description="1 = 100%")] = None,
              fade_in: float = 0, fade_out: float = 0, on_overlap: Overlap = None) -> dict:
    """Insere um áudio (música, narração, efeito) em uma faixa de áudio."""
    aid = _asset_ref(asset_id, path)
    with ctx.editor.transaction(f"Adicionar som {_nm(aid)}"):
        r = ctx.editor.add_media_clip(aid, _pt(start), track_id, parse_time(source_in), _pt(source_out),
                                      on_overlap=on_overlap, props={"volume": volume}, as_audio=True)
        if fade_in or fade_out:
            ctx.editor.set_fade(r["clip_id"], fade_in, fade_out, "audio")
        return r


@tool("audio", lambda a: f"Cortando as bordas do som \"{_nm(a['clip_id'])}\"")
def trim_audio(clip_id: ClipId, new_start: Optional[Time] = None, new_end: Optional[Time] = None, ripple: bool = False) -> dict:
    """Recorta ou estende um áudio pelas bordas na timeline."""
    return trim_clip(clip_id, new_start, new_end, ripple)


@tool("audio", lambda a: f"Volume de \"{_nm(a['clip_id'])}\" em {round(float(a['volume'] or 0) * 100)}%")
def set_audio_volume(clip_id: ClipId, volume: Annotated[float, Field(ge=0, le=10, description="1 = 100%, 0 = mudo, 0.2 = música de fundo")]) -> dict:
    """Volume de um áudio ou do som original de um vídeo."""
    ctx.editor.set_properties(clip_id, {"volume": volume})
    return {"clip_id": clip_id, "volume": volume}


@tool("audio", lambda a: f"Fade no som de \"{_nm(a['clip_id'])}\"")
def set_audio_fade(clip_id: ClipId, fade_in: Annotated[Optional[float], Field(ge=0)] = None,
                   fade_out: Annotated[Optional[float], Field(ge=0)] = None) -> dict:
    """Fade-in/out só do som."""
    return ctx.editor.set_fade(clip_id, fade_in, fade_out, "audio")


@tool("audio", lambda a: f"Separando o som de \"{_nm(a['clip_id'])}\"")
def extract_audio(clip_id: ClipId, mute_original: Annotated[bool, Field(description="Silencia o som original do vídeo")] = True,
                  track_id: OptTrack = None) -> dict:
    """Separa o som de um vídeo em um elemento de áudio próprio, sincronizado."""
    return ctx.editor.extract_audio(clip_id, mute_original, track_id)


@tool("audio", lambda a: f"Analisando o som de {_nm(a['asset_id'] or a['clip_id'])}", True)
def get_audio_waveform(asset_id: Optional[str] = None, clip_id: Annotated[Optional[str], Field(description="Usa o trecho do elemento; silêncios vêm no tempo da timeline")] = None,
                       points: Annotated[int, Field(ge=10, le=400)] = 100,
                       silence_db: Annotated[float, Field(description="Abaixo disto conta como silêncio")] = -40,
                       min_silence: Annotated[float, Field(ge=0.1, description="Silêncio mínimo em segundos")] = 0.6) -> dict:
    """Forma de onda resumida (nível em dB por trecho) e lista de silêncios, prontos para delete_time_ranges quando clip_id é usado."""
    ed = ctx.editor
    c = None
    if clip_id:
        _, c = ed.clip(clip_id)
        if c["kind"] not in ("video", "audio"):
            raise EditorError("Só vídeos e áudios têm som.")
        a = ed.asset(c["asset_id"])
    elif asset_id:
        a = ed.asset(asset_id)
    else:
        raise EditorError("Informe asset_id ou clip_id.")
    if not a.get("has_audio"):
        raise EditorError(f"'{a['name']}' não tem áudio.")
    pk = ctx.media.peaks.get(a["id"])
    if pk is None:
        ctx.media.store.ensure_raw(a["id"], ctx.media.path(a))
        pk = ctx.media.peaks[a["id"]] = ctx.media.store.ensure_peaks(a["id"])
    lv = np.maximum(np.abs(pk[:, 0]), np.abs(pk[:, 1]))
    if c:
        from ..core.anim import source_times
        g = np.arange(0, c["duration"], 0.01)
        ix = np.clip((source_times(c, g) * 100).astype(int), 0, len(lv) - 1)
        lv, t0 = lv[ix], c["start"]
    else:
        t0 = 0.0
    if not len(lv):
        raise EditorError("O áudio está vazio.")
    db = 20 * np.log10(np.maximum(lv, 1e-5))
    quiet = db < silence_db
    sil, i = [], 0
    while i < len(quiet):
        if quiet[i]:
            j = i
            while j < len(quiet) and quiet[j]:
                j += 1
            if (j - i) / 100 >= min_silence:
                sil.append([round(t0 + i / 100, 2), round(t0 + j / 100, 2)])
            i = j
        else:
            i += 1
    n = min(points, len(db))
    lev = [round(float(20 * np.log10(max(1e-5, x.max()))), 1) for x in np.array_split(lv, n)]
    return {"name": a["name"], "time_base": "timeline" if c else "mídia", "start": _r(t0), "duration": round(len(lv) / 100, 2),
            "seconds_per_point": round(len(lv) / 100 / n, 3), "levels_db": lev, "peak_db": round(float(db.max()), 1),
            "silences": sil[:200], "silence_total_s": round(sum(b - a_ for a_, b in sil), 2)}


# ==================================================================== transcrição
TrId = Annotated[Optional[str], Field(description="Omitido = a mais recente")]


@tool("transcricao", lambda a: f"Iniciando transcrição de {_nm(a['asset_id'] or a['clip_id'] or 'timeline')}")
def start_transcription(asset_id: Annotated[Optional[str], Field(description="Mídia a transcrever")] = None,
                        clip_id: Annotated[Optional[str], Field(description="Ou só o trecho usado por um elemento")] = None,
                        model: Annotated[Optional[Literal["tiny", "base", "small", "medium", "large-v3-turbo"]], Field(
                            description="tiny = mais rápido; base = padrão; small = melhor, usa ~1 GB de RAM")] = None,
                        language: Annotated[Optional[str], Field(description="Ex.: pt, en, es. Omitido = detectar")] = None,
                        start: Optional[Time] = None, end: Optional[Time] = None, translate_to_english: bool = False,
                        word_timestamps: bool = True,
                        vocabulary: Annotated[Optional[str], Field(description="Nomes próprios, marcas e gírias que aparecem no vídeo, separados por vírgula. Melhora muito a escrita deles")] = None) -> dict:
    """Transcreve fala em texto (Whisper, local) em segundo plano. Sem asset_id/clip_id, transcreve a timeline inteira. Responde na hora; acompanhe com get_transcription_status."""
    return ctx.transcripts.start(asset_id, clip_id, model, language, _pt(start), _pt(end), translate_to_english,
                                 word_timestamps, vocabulary, **_caller())


@tool("transcricao", lambda a: "Consultando o andamento da transcrição", True)
def get_transcription_status(transcription_id: TrId = None) -> dict:
    """Progresso, tempo decorrido, estimativa, uso de CPU/RAM, erros e as últimas falas reconhecidas."""
    return ctx.transcripts.status(transcription_id)


@tool("transcricao", lambda a: "Lendo um trecho da transcrição", True)
def get_transcription_segment(start: Annotated[Optional[Time], Field(description="Tempo na mídia transcrita")] = None, end: Optional[Time] = None,
                              transcription_id: TrId = None, first_segment: Annotated[Optional[int], Field(ge=0, description="Ou navegue pelo número do segmento")] = None,
                              limit: Annotated[int, Field(ge=1, le=80)] = 40, words: Annotated[bool, Field(description="Incluir o tempo de cada palavra")] = False) -> dict:
    """Falas em um intervalo de tempo (funciona também com a transcrição ainda em andamento). doubtful_words são palavras em que o reconhecimento ficou em dúvida: revise-as pelo contexto e corrija com correct_transcription."""
    d = ctx.transcripts.get(transcription_id)
    a, b = _pt(start) or 0.0, _pt(end)
    s = [x for x in list(d["segments"]) if x["end"] > a and (b is None or x["start"] < b) and x["i"] >= (first_segment or 0)]
    from ..subtitles import doubtful
    out = []
    for x in s[:limit]:
        o = {k: v for k, v in x.items() if k != "words" or words}
        q = doubtful(x.get("words"))
        if q:
            o["doubtful_words"] = q
        out.append(o)
    r = {"transcription_id": d["id"], "source": d["name"], "status": d["status"], "segments": out, "total_segments": len(d["segments"])}
    if len(s) > limit:
        r["next_segment"] = s[limit]["i"]
    return r


@tool("transcricao", lambda a: f"Procurando \"{a['query']}\" na transcrição", True)
def search_transcription(query: str, transcription_id: TrId = None, limit: Annotated[int, Field(ge=1, le=50)] = 20) -> dict:
    """Encontra uma palavra ou frase e devolve o tempo exato. Ignora acentos e maiúsculas."""
    from ..subtitles import search
    d = ctx.transcripts.get(transcription_id)
    m = search(list(d["segments"]), query, limit)
    if d["source"] == "asset":
        doc = ctx.editor.require()
        for x in m:                                    # onde essa fala está na timeline agora
            pos = []
            for _, c in iter_clips(doc):
                if c.get("asset_id") == d["asset_id"] and c["kind"] in ("video", "audio") and not c["reverse"]:
                    a, b = source_span(c)
                    if a <= x["time"] < b and not c["keyframes"].get("speed"):
                        pos.append({"clip_id": c["id"], "time": _r(c["start"] + (x["time"] - a) / c["speed"], 3)})
            x["timeline_positions"] = pos
    return {"transcription_id": d["id"], "query": query, "matches": m, "status": d["status"]}


@tool("transcricao", lambda a: f"Exportando legendas {str(a['format'] or 'srt').upper()}")
def export_subtitles(format: Literal["srt", "vtt"] = "srt", transcription_id: TrId = None,
                     output: Annotated[Optional[str], Field(description="Arquivo de destino. Omitido = Downloads")] = None,
                     source: Annotated[Literal["auto", "timeline", "transcription"], Field(description="auto = as legendas da timeline, já corrigidas, se existirem; senão a transcrição")] = "auto",
                     timeline_time: Annotated[bool, Field(description="Usar os tempos da timeline (para acompanhar o vídeo exportado) em vez dos da mídia original")] = True) -> dict:
    """Salva as legendas em arquivo SRT ou VTT."""
    from .. import subtitles
    from ..config import atomic_write
    from ..core.model import slug
    caps = ctx.transcripts.captions() if source == "timeline" or (source == "auto" and not transcription_id and timeline_time) else []
    if source == "timeline" and not caps:
        raise EditorError("Não há legendas na timeline. Use add_subtitles_to_timeline ou source='transcription'.")
    d = None if caps else ctx.transcripts.get(transcription_id)
    try:
        items = caps or ctx.transcripts.timeline_items(d) if timeline_time else subtitles.to_captions(d["segments"])
    except EditorError:
        items, timeline_time = subtitles.to_captions(d["segments"]), False
    if not items:
        raise EditorError("Não há falas para exportar.")
    p = Path(output.strip('" ')) if output else ctx.settings.export_dir / f"{slug(ctx.editor.require()['name'])}.{format}"
    if not p.is_absolute():
        p = ctx.settings.export_dir / p
    if p.suffix.lower() != "." + format:
        p = p.with_name(p.name + "." + format)
    base, n = p, 2
    while p.exists():
        p, n = base.with_name(f"{base.stem} ({n}){base.suffix}"), n + 1
    atomic_write(p, subtitles.to_srt(items) if format == "srt" else subtitles.to_vtt(items))
    return {"file": str(p), "captions": len(items), "times": "timeline" if timeline_time else "mídia original"}


@tool("transcricao", lambda a: "Inserindo legendas na timeline")
def add_subtitles_to_timeline(transcription_id: TrId = None, clip_id: Annotated[Optional[str], Field(description="Só para este elemento")] = None,
                              max_chars_per_line: Annotated[Optional[int], Field(ge=8, le=80, description="Omitido = o que couber na largura do vídeo")] = None, max_lines: Annotated[int, Field(ge=1, le=2)] = 2,
                              preset: PresetA = None, animation_in: AnimA = None, animation_out: AnimA = None,
                              animation_duration: float = 0.2,
                              x: Optional[float] = None, y: Annotated[Optional[float], Field(description="Padrão: perto da base")] = None,
                              style: Annotated[Optional[dict[str, Any]], Field(description="Mesmos campos de update_text, ex.: {\"color\":\"#ffff00\",\"outline_width\":4}")] = None) -> dict:
    """Cria legendas editáveis em uma faixa nova, sincronizadas mesmo com cortes e mudanças de velocidade. Revise a transcrição antes (get_transcription_segment + correct_transcription) ou depois (get_subtitles + correct_subtitles). preset='tiktok' destaca a palavra falada."""
    d = ctx.transcripts.get(transcription_id)
    if d["status"] == "running":
        raise EditorError("A transcrição ainda está em andamento. Acompanhe com get_transcription_status.")
    r = ctx.transcripts.add_to_timeline(d, clip_id, max_chars_per_line, max_lines, style, {"x": x, "y": y}, preset,
                                        {"type": animation_in, "duration": animation_duration} if animation_in else None,
                                        {"type": animation_out, "duration": animation_duration} if animation_out else None)
    r["clip_ids"] = r["clip_ids"][:20]
    return r


@tool("transcricao", lambda a: f"Importando legendas {_nm(a['path'])}")
def import_subtitles(path: str, asset_id: Annotated[Optional[str], Field(description="Mídia a que os tempos se referem. Omitido = tempos da timeline")] = None) -> dict:
    """Importa um arquivo SRT ou VTT como transcrição; depois use add_subtitles_to_timeline."""
    return ctx.transcripts.import_file(path, asset_id)


class SegmentEdit(BaseModel):
    segment: int = Field(description="Número do segmento (campo i)")
    text: str = Field(description="Texto correto do segmento inteiro")


class CaptionEdit(BaseModel):
    clip_id: str
    text: str = Field(description="Texto correto da legenda; use \\n para quebrar em duas linhas")


class Replace(BaseModel):
    find: str = Field(description="Como saiu escrito")
    replace_with: str = Field(description="Como deve ficar")


def _pairs(r: Any) -> list[tuple[str, str]]:
    p = [(x.find, x.replace_with) for x in r or []]
    if any(not a.strip() for a, _ in p):
        raise EditorError("'find' não pode ficar vazio.")
    return p


@tool("transcricao", lambda a: f"Corrigindo a transcrição ({len(a['edits'] or [])} trechos, {len(a['replacements'] or [])} substituições)")
def correct_transcription(edits: Optional[list[SegmentEdit]] = None,
                          replacements: Annotated[Optional[list[Replace]], Field(description="Troca o termo em toda a transcrição E nas legendas da timeline")] = None,
                          transcription_id: TrId = None, whole_word: bool = True) -> dict:
    """Corrige palavras reconhecidas errado, sem perder o tempo de cada palavra. Fluxo: leia com get_transcription_segment, use o contexto (e capture_frame, se houver texto na tela) para descobrir o certo, e envie tudo de uma vez. Corrija só erros de reconhecimento; não reescreva o que a pessoa disse."""
    pairs = _pairs(replacements)
    if not edits and not pairs:
        raise EditorError("Informe edits e/ou replacements.")
    r = ctx.transcripts.correct(transcription_id, [e.model_dump() for e in edits or []], pairs, whole_word)
    ids = ctx.editor.subtitle_ids()
    if ids and pairs:
        r["timeline_captions_changed"] = ctx.editor.correct_texts([], pairs, ids, whole_word)["changed"]
    if ids and edits:
        r["note"] = "As legendas que já estão na timeline não mudam com 'edits'; corrija-as com correct_subtitles."
    return r


@tool("transcricao", lambda a: "Lendo as legendas da timeline", True)
def get_subtitles(track_id: OptTrack = None, start: Optional[Time] = None, end: Optional[Time] = None,
                  limit: Annotated[int, Field(ge=1, le=300)] = 120) -> dict:
    """Legendas que estão na timeline, com ID, tempo, texto e as palavras duvidosas. Use para revisar e depois correct_subtitles."""
    a, b = _pt(start) or 0.0, _pt(end)
    c = [x for x in ctx.transcripts.captions(track_id) if x["end"] > a and (b is None or x["start"] < b)]
    r: dict = {"subtitles": c[:limit], "total": len(c)}
    if len(c) > limit:
        r["next_start"] = c[limit]["start"]
    if not c:
        r["hint"] = "Não há legendas na timeline. Use add_subtitles_to_timeline."
    return r


@tool("transcricao", lambda a: f"Corrigindo legendas ({len(a['edits'] or [])} textos, {len(a['replacements'] or [])} substituições)")
def correct_subtitles(edits: Optional[list[CaptionEdit]] = None,
                      replacements: Annotated[Optional[list[Replace]], Field(description="Troca o termo em todas as legendas")] = None,
                      track_id: OptTrack = None, whole_word: bool = True) -> dict:
    """Corrige o texto de várias legendas da timeline em um único passo (um 'desfazer'), mantendo tempo, estilo e a sincronia do destaque de palavras."""
    pairs = _pairs(replacements)
    if not edits and not pairs:
        raise EditorError("Informe edits e/ou replacements.")
    return ctx.editor.correct_texts([e.model_dump() for e in edits or []], pairs, ctx.editor.subtitle_ids(track_id), whole_word)


@tool("edicao", lambda a: f"Mudando o estilo {'de ' + str(len(a['clip_ids'])) + ' texto(s)' if a['clip_ids'] else 'das legendas'}"
                          + (f" para {TEXT_PRESETS[a['preset']]['label']}" if a["preset"] in TEXT_PRESETS else ""))
def set_text_style(clip_ids: Annotated[Optional[list[str]], Field(description="Textos a mudar. Omitido = TODAS as legendas da timeline")] = None,
                   track_id: Annotated[Optional[str], Field(description="Ou só as legendas desta faixa")] = None,
                   preset: PresetA = None, style: StyleA = None, animation_in: AnimA = None, animation_out: AnimA = None,
                   animation_duration: Annotated[float, Field(ge=0.05, le=10)] = 0.25,
                   x: Optional[float] = None, y: Optional[float] = None) -> dict:
    """Fonte, tamanho, cores, contorno, sombra, fundo, destaque da palavra falada, animação e posição de um ou vários textos/legendas de uma vez. O modelo é aplicado primeiro e o style ajusta por cima."""
    ids = clip_ids or ctx.editor.subtitle_ids(track_id)
    if not ids:
        raise EditorError("Não há legendas na timeline; informe clip_ids.")
    if not (preset or style or animation_in or animation_out or x is not None or y is not None):
        raise EditorError("Informe preset, style, animação ou posição.")
    return ctx.editor.style_texts(ids, style, preset, {"x": x, "y": y},
                                  {"type": animation_in, "duration": animation_duration} if animation_in else None,
                                  {"type": animation_out, "duration": animation_duration} if animation_out else None)


# ==================================================================== capturas
def _render(t: float, width: int, asset_id: Optional[str]) -> Any:
    from ..render.textdraw import array_qimage
    d = ctx.editor.require()
    if asset_id:
        a = ctx.editor.asset(asset_id)
        if a["kind"] == "audio":
            raise EditorError("Áudio não tem imagem.")
        w = min(width, a["width"])
        h = max(2, round(a["height"] * w / a["width"]))
        if a["kind"] == "image":
            return ctx.capture(lambda c: array_qimage(c._image(ctx.media.path(a), w, h).copy()))
        if t > a["duration"]:
            raise EditorError(f"O vídeo termina em {a['duration']:.3f}s.")

        def grab(c: Any) -> Any:
            img = c.pool.get("captura", ctx.media.path(a)).get(min(t, a["duration"] - 0.02), w, h)
            if img is None:
                raise EditorError("Não consegui ler esse quadro.")
            return array_qimage(img.copy())
        return ctx.capture(grab)
    pw, ph = d["settings"]["width"], d["settings"]["height"]
    w = min(width, pw) if width else pw
    return ctx.capture(lambda c: c.render(d, t + 1e-6, max(2, round(w)), max(2, round(ph * w / pw))))


@tool("render", lambda a: f"Capturando o quadro de {_nm(a['asset_id']) if a['asset_id'] else 'timeline'}" + (f" em {_tm(a['time'])}" if a["time"] != "" else ""))
def capture_frame(time: Annotated[Optional[Time], Field(description="Omitido = posição do cursor")] = None,
                  asset_id: Annotated[Optional[str], Field(description="Quadro de uma mídia original em vez da timeline montada")] = None,
                  width: Annotated[int, Field(ge=160, le=1920, description="Largura da imagem devolvida")] = 960,
                  save: Annotated[bool, Field(description="Salvar em tamanho cheio (PNG) no projeto")] = True,
                  add_to_library: Annotated[bool, Field(description="Também adicionar à biblioteca de mídias")] = False) -> list:
    """Captura um quadro (como o espectador verá, com textos e efeitos) e devolve a imagem para você analisar."""
    from ..render.compositor import encode_jpeg, save_image
    t = ctx.player.clock() if time is None else parse_time(time)
    d = ctx.editor.require()
    if not asset_id and t > doc_duration(d) + 0.001:
        raise EditorError(f"A timeline termina em {fmt_time(doc_duration(d))}.")
    if not asset_id and t >= doc_duration(d):
        t = max(0.0, doc_duration(d) - 0.5 / d["settings"]["fps"])
    img = _render(t, width, asset_id)
    info = {"time": _r(t), "timecode": fmt_time(t), "source": _nm(asset_id) if asset_id else "timeline",
            "width": img.width(), "height": img.height()}
    if save or add_to_library:
        full = _render(t, 99999, asset_id)
        p = ctx.projects.new_generated_path(f"captura {fmt_time(t).replace(':', '-')}", ".png")
        save_image(full, p)
        info["file"] = str(p)
        if add_to_library:
            info["asset_id"] = ctx.media.register_generated(p, p.name)["id"]
    return [info, Image(data=encode_jpeg(img), format="jpeg")]


def _sheet(a: float, b: float, count: int, asset_id: Optional[str]) -> tuple[list[float], Any]:
    """Quadros espaçados por igual em uma imagem só, cada um com o seu tempo."""
    import cv2
    from ..render.textdraw import qimage_array
    times = [a + (b - a) * (i + 0.5) / count for i in range(count)]
    cols = {1: 1, 2: 2, 3: 3, 4: 2}.get(count, 3 if count <= 9 else 4)
    tiles = []
    for t in times:
        im = qimage_array(_render(t, 420, asset_id))[:, :, :3].copy()
        cv2.rectangle(im, (0, 0), (118, 22), (0, 0, 0), -1)
        cv2.putText(im, fmt_time(t)[:-1] if t >= 3600 else fmt_time(t)[3:-1], (6, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
        tiles.append(cv2.copyMakeBorder(im, 2, 2, 2, 2, cv2.BORDER_CONSTANT, value=(30, 30, 30)))
    while len(tiles) % cols:
        tiles.append(np.zeros_like(tiles[0]))
    sheet = np.vstack([np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)])
    if sheet.shape[0] > 1600:
        k = 1600 / sheet.shape[0]
        sheet = cv2.resize(sheet, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    _, buf = cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return [round(t, 3) for t in times], Image(data=buf.tobytes(), format="jpeg")


@tool("render", lambda a: "Montando folha de quadros", True)
def get_contact_sheet(start: Time = 0.0, end: Optional[Time] = None, count: Annotated[int, Field(ge=2, le=24)] = 9,
                      asset_id: Annotated[Optional[str], Field(description="De uma mídia original em vez da timeline")] = None) -> list:
    """Vários quadros igualmente espaçados em uma só imagem, com o tempo escrito em cada um. Ótimo para entender um vídeo ou revisar a edição."""
    d = ctx.editor.require()
    total = ctx.editor.asset(asset_id)["duration"] if asset_id else doc_duration(d)
    a, b = parse_time(start), min(total, _pt(end) or total)
    if b <= a:
        raise EditorError("Intervalo vazio.")
    times, img = _sheet(a, b, count, asset_id)
    return [{"times": times, "order": "linha por linha, da esquerda para a direita"}, img]


def _clock(t: float) -> str:
    return fmt_time(t)[:-2] if t >= 3600 else fmt_time(t)[3:-2]


@tool("render", lambda a: f"Assistindo {_nm(a['asset_id'] or a['path'])}" + (f" de {_tm(a['start'] or 0)} a {_tm(a['end'])}" if a["end"] else ""))
def watch_media(asset_id: Annotated[Optional[str], Field(description="Vídeo ou áudio da biblioteca")] = None,
                path: Annotated[Optional[str], Field(description="Ou um arquivo do PC, que é importado (veja list_media_files)")] = None,
                start: Annotated[Time, Field(description="Tempo dentro do vídeo original")] = 0.0,
                end: Annotated[Optional[Time], Field(description="Omitido = até o fim")] = None,
                frames: Annotated[int, Field(ge=0, le=24, description="Quadros espalhados pelo trecho; 0 = só as falas")] = 12,
                speech: bool = True,
                moments: Annotated[bool, Field(description="Incluir trocas de cena e momentos de som forte (impactos, gritos, batidas), ótimos pontos de corte. Trecho de até 2 minutos")] = False,
                accurate: Annotated[bool, Field(description="Reouvir com o reconhecimento local em vez das legendas automáticas do YouTube")] = False,
                language: Annotated[Optional[str], Field(description="Idioma da fala, ex.: 'pt'. Omitido = detectar")] = None) -> list:
    """ASSISTE a um vídeo (do YouTube ou do PC), inteiro ou por partes: devolve os quadros com o tempo de cada um e as FALAS com os minutos. Comece pelo vídeo todo para entender; depois repita com start/end nos trechos interessantes; por fim corte com add_video_parts. Não altera a timeline."""
    a = ctx.editor.asset(_asset_ref(asset_id, path))
    if a["kind"] == "image":
        raise EditorError("Isso é uma imagem: use capture_frame com asset_id para vê-la.")
    t0, t1 = parse_time(start), min(a["duration"], _pt(end) or a["duration"])
    if t1 - t0 < 0.05:
        raise EditorError(f"Intervalo vazio: a mídia tem {_clock(a['duration'])}.")
    out: dict[str, Any] = {"asset_id": a["id"], "name": a["name"], "duration": round(a["duration"], 2), "from": _r(t0, 3), "to": _r(t1, 3)}
    if speech and a.get("has_audio"):
        d = ctx.transcripts.covering(a["id"], t0, t1, accurate)
        if not d and t1 - t0 <= 300:
            j = ctx.transcripts.transcribe_part(a, t0, t1, language, **_caller())
            limit = time.time() + 40
            while not j.ended and time.time() < limit:
                time.sleep(0.1)
            if j.status == "error":
                out["speech_note"] = f"Não consegui ouvir este trecho: {j.error}"
            d = ctx.transcripts.covering(a["id"], t0, t1, accurate) if j.ended else None
            if not j.ended:
                out["speech_note"] = f"Ainda ouvindo ({j.message}). Chame de novo daqui a pouco com o mesmo trecho; job_id {j.id}."
        elif not d:
            out["speech_note"] = ("Falas ainda não reconhecidas em um trecho tão longo. Peça até 5 minutos por vez, ou transcreva tudo com "
                                  f"start_transcription(asset_id='{a['id']}') (cerca de {max(1, round(a['duration'] / 300))} min).")
        if d:
            lines, size = [], 0
            for x in d["segments"]:
                if x["end"] <= t0 or x["start"] >= t1:
                    continue
                ln = f"[{_clock(x['start'])}–{_clock(x['end'])}] {x['text']}"
                size += len(ln)
                if size > 14000:
                    out["speech_continues_at"] = x["start"]
                    break
                lines.append(ln)
            out.update(speech=lines, speech_source=d["model"], language=d["language"], transcription_id=d["id"])
            if not lines:
                out["speech_note"] = "Ninguém fala neste trecho."
    elif speech:
        out["speech_note"] = "Esta mídia não tem som."
    if moments:
        if t1 - t0 > 120:
            out["moments_note"] = "moments vale para trechos de até 2 minutos."
        else:
            from ..media.inspect import describe
            out.update(describe(ctx, a, t0, t1))
    res: list = [out]
    if frames and a["kind"] == "video":
        out["frame_times"], img = _sheet(t0, t1, frames, a["id"])
        res.append(img)
    return res


@tool("render", lambda a: f"Tirando o fundo de {_nm(a['clip_id'] or a['asset_id'] or a['path'])}")
def remove_image_background(asset_id: Annotated[Optional[str], Field(description="Imagem da biblioteca, ou um vídeo junto com time")] = None,
                            path: Annotated[Optional[str], Field(description="Ou um arquivo de imagem do PC")] = None,
                            clip_id: Annotated[Optional[str], Field(description="Ou uma imagem que já está na timeline: é trocada no lugar")] = None,
                            time: Annotated[Optional[Time], Field(description="Só para vídeo: recorta o assunto do quadro nesse instante e cria uma imagem (figurinha)")] = None,
                            crop: Annotated[bool, Field(description="Cortar as sobras transparentes em volta")] = False,
                            quality: Annotated[Literal["auto", "melhor", "leve"], Field(description="auto escolhe pela memória livre")] = "auto") -> list:
    """TIRA O FUNDO de uma imagem (pessoa, bicho, objeto), no próprio computador. Cria uma mídia nova com transparência; a original não muda. Devolve o resultado sobre xadrez para você conferir. Depois use add_image_overlay com o asset_id."""
    from ..media.probe import read_image
    ref = None if clip_id else _asset_ref(asset_id, path)
    first = ctx.cutout.needs_download(quality)
    r = _wait(ctx.cutout.start(ref, clip_id, _pt(time), crop, quality, **_caller()), 50)
    if "asset_id" not in r:
        if first:
            r["note"] = "Baixando o modelo de recorte (só na primeira vez). " + r["note"]
        return [r]
    import cv2
    im = read_image(ctx.media.path(ctx.editor.asset(r["asset_id"])))
    k = min(1.0, 640 / max(im.shape[:2]))
    im = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    y, x = np.indices(im.shape[:2])
    board = np.where(((x // 16 + y // 16) % 2)[:, :, None], 205, 150).astype(np.float32)
    view = im[:, :, :3] + board * (1 - im[:, :, 3:].astype(np.float32) / 255)
    _, buf = cv2.imencode(".jpg", view.clip(0, 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 82])
    return [r, Image(data=buf.tobytes(), format="jpeg")]


@tool("render", lambda a: f"Consultando miniatura de {_nm(a['asset_id'])}", True)
def get_video_thumbnail(asset_id: str, time: Time = 0.0) -> list:
    """Miniatura pequena de uma mídia da biblioteca (mais rápida que capture_frame)."""
    import cv2
    a = ctx.editor.asset(asset_id)
    t = parse_time(time)
    s = ctx.media.strips.get(a["id"])
    if s:
        i = s.index(t) if a["kind"] == "video" else 0
        im = s.img[:, i * s.width:(i + 1) * s.width]
        ok, buf = cv2.imencode(".jpg", im)
        return [{"asset_id": a["id"], "time": round(i * s.step, 2)}, Image(data=buf.tobytes(), format="jpeg")]
    from ..render.compositor import encode_jpeg
    return [{"asset_id": a["id"], "time": t}, Image(data=encode_jpeg(_render(t, 320, a["id"])), format="jpeg")]


# ==================================================================== exportação e tarefas
Fmt = Annotated[Literal["mp4", "mov", "mkv", "webm", "mp3", "wav", "m4a"], Field(description="mp3/wav/m4a exportam só o som")]
Hw = Annotated[Literal["auto", "on", "off"], Field(description="Placa de vídeo: auto usa se funcionar; off = CPU (melhor compressão, mais lento)")]


@tool("render", lambda a: f"Exportando o vídeo{' para ' + _nm(a['output']) if a['output'] else ' para Downloads'}")
def export_video(output: Annotated[Optional[str], Field(description="Nome ou caminho completo. Omitido = pasta Downloads com o nome do projeto")] = None,
                 format: Fmt = "mp4", codec: Literal["h264", "h265"] = "h264", width: Optional[int] = None, height: Optional[int] = None,
                 fps: Optional[float] = None, quality: Literal["baixa", "media", "alta", "maxima"] = "alta",
                 preset: Annotated[Literal["rapido", "equilibrado", "melhor"], Field(description="Velocidade x compressão")] = "equilibrado",
                 hardware: Hw = "auto", crf: Annotated[Optional[int], Field(description="Qualidade exata, 0 a 51; substitui quality")] = None,
                 video_bitrate_kbps: Optional[float] = None, audio: bool = True, audio_bitrate_kbps: Optional[float] = None,
                 start: Optional[Time] = None, end: Optional[Time] = None, overwrite: bool = False) -> dict:
    """Exporta a timeline em segundo plano e responde na hora com o job_id. Resolução e fps padrão são os do projeto. A edição pode continuar durante a exportação."""
    job, out = ctx.exports.start(output, overwrite, **_caller(), format=format, codec=codec, width=width, height=height, fps=fps,
                                 quality=quality, preset=preset, hardware=hardware, crf=crf, video_bitrate_kbps=video_bitrate_kbps,
                                 audio=audio, audio_bitrate_kbps=audio_bitrate_kbps, start=_pt(start), end=_pt(end))
    return {"job_id": job.id, "status": job.status, "output": str(out), "next": "Acompanhe com get_export_status."}


@tool("render", lambda a: "Consultando o andamento da exportação", True)
def get_export_status(job_id: Annotated[Optional[str], Field(description="Omitido = a exportação mais recente")] = None,
                      wait_seconds: Annotated[float, Field(ge=0, le=25, description="Espera até este tempo pela conclusão antes de responder")] = 0) -> dict:
    """Progresso, quadros por segundo, tempo restante, uso de CPU/RAM e arquivo final da exportação."""
    j = _job(job_id, "export_video")
    end = time.time() + wait_seconds
    while not j.ended and time.time() < end:
        time.sleep(0.25)
    return j.to_dict()


def _job(job_id: Optional[str], kind: str) -> Any:
    if job_id:
        return ctx.jobs.get(job_id)
    js = [j for j in ctx.jobs.jobs.values() if j.kind == kind]
    if not js:
        raise EditorError("Nenhuma tarefa desse tipo foi iniciada nesta sessão.")
    return js[-1]


@tool("render", lambda a: "Cancelando a exportação")
def cancel_export(job_id: Optional[str] = None) -> dict:
    """Cancela a exportação em andamento e apaga o arquivo incompleto."""
    j = _job(job_id, "export_video")
    if j.ended:
        return {**j.to_dict(), "note": "Esta exportação já tinha terminado."}
    ctx.jobs.cancel(j.id)
    for _ in range(50):
        if j.ended:
            break
        time.sleep(0.1)
    return j.to_dict()


@tool("render", lambda a: "Estimando o tempo de exportação", True)
def estimate_export(format: Literal["mp4", "mov", "mkv", "webm"] = "mp4", codec: Literal["h264", "h265"] = "h264", width: Optional[int] = None,
                    height: Optional[int] = None, fps: Optional[float] = None, quality: Literal["baixa", "media", "alta", "maxima"] = "alta",
                    preset: Literal["rapido", "equilibrado", "melhor"] = "equilibrado", hardware: Hw = "auto") -> dict:
    """Renderiza amostras reais da sua timeline neste PC e prevê o tempo e o tamanho do arquivo. Leva alguns segundos."""
    j = ctx.exports.estimate(**_caller(), format=format, codec=codec, width=width, height=height, fps=fps, quality=quality,
                             preset=preset, hardware=hardware)
    end = time.time() + 100
    while not j.ended and time.time() < end:
        time.sleep(0.1)
    if j.status == "done":
        q = ctx.resources.quick()
        return {**j.result, "ram_free_gb": round(q["ram_free_gb"], 2), "cpu_percent_now": q["cpu"]}
    if j.ended:
        raise EditorError(j.error or "A medição foi cancelada.")
    return {"job_id": j.id, "status": j.status, "note": "Há outra tarefa pesada na fila; consulte com get_job_status."}


@tool("sistema", lambda a: "Listando tarefas", True)
def list_jobs() -> dict:
    """Tarefas em segundo plano (importações, transcrições, exportações), das mais recentes para as antigas."""
    return {"jobs": [j.to_dict() for j in list(ctx.jobs.jobs.values())[::-1][:30]]}


@tool("sistema", lambda a: "Consultando uma tarefa", True)
def get_job_status(job_id: str) -> dict:
    """Andamento de qualquer tarefa em segundo plano."""
    return ctx.jobs.get(job_id).to_dict()


@tool("sistema", lambda a: "Cancelando uma tarefa")
def cancel_job(job_id: str) -> dict:
    """Cancela uma tarefa em segundo plano (transcrição, exportação, importação)."""
    return ctx.jobs.cancel(job_id).to_dict()
