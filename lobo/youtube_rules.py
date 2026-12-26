"""Regras de licença do YouTube: o que pode ser usado sem perguntar e o que precisa da autorização do usuário."""
from __future__ import annotations

import re
import unicodedata
from typing import Any
from urllib.parse import parse_qs, urlparse

HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be"}
LIMITED = "O YouTube limitou os pedidos deste computador e está pedindo confirmação de que não é um robô."
COOLDOWN = 600                              # segundos sem novos downloads depois de um limite do YouTube
POLICIES = {"perguntar": "Livres; protegidos só se eu deixar", "livre": "Só conteúdo livre",
            "liberado": "Qualquer conteúdo, sem perguntar"}
LABELS = {"creative_commons": "Creative Commons", "declarada_livre": "Autor diz que é livre", "protegido": "Direitos autorais"}

_FREE = re.compile(r"no[- ]?copyright|copyright[- ]?free|royalty[- ]?free|non[- ]?copyrighted|sem (?:direitos autorais|copyright|direitos)|"
                   r"livres? de (?:direitos|copyright|royalt)|free to use|uso livre|public domain|dominio publico|creative commons|"
                   r"\bcc[- ]?(?:by|0)\b|\bncs\b|nocopyrightsounds|audio library")
_BODY = re.compile(r"(?:this|esta|este|essa|esse) (?:song|track|music|sound|audio|musica|som|efeito)[^.\n]{0,60}(?:no copyright|copyright[- ]?free|royalty[- ]?free|"
                   r"free to use|creative commons|public domain|livre|dominio publico)|(?<!feel )free to use (?:this|in your|for)|"
                   r"(?:use|usar) (?:this|esta|este|a) (?:song|track|music|sound|musica|som)[^.\n]{0,40}(?:free|gratis|sem copyright)|"
                   r"royalty[- ]?free (?:music|sound|track|song)|no copyright (?:music|sound|track|song)|livre de (?:direitos|royalt)")
# frases que parecem "livre" mas costumam dizer o contrário
_FAKE = re.compile(r"no copyright (?:infringement|violation|intended|claim)[^.\n]*|(?:i|we) (?:do not|don'?t) own[^.\n]*|"
                   r"nao (?:possuo|sou dono|tenho)[^.\n]*direitos[^.\n]*|sem (?:a )?intencao de[^.\n]*|not (?:copyright|royalty)[- ]free[^.\n]*|"
                   r"(?:nao e|isn'?t) (?:livre|free)[^.\n]*")


def _plain(s: str) -> str:
    s = unicodedata.normalize("NFD", (s or "").lower().replace("’", "'"))
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def video_url(url: str) -> str:
    """Valida e normaliza um link do YouTube para o endereço de um único vídeo."""
    u = urlparse(url.strip() if "://" in url else "https://" + url.strip())
    if u.scheme not in ("http", "https") or (u.hostname or "").lower() not in HOSTS:
        raise ValueError("Informe o link de um vídeo do YouTube (youtube.com ou youtu.be).")
    parts = [p for p in u.path.split("/") if p]
    vid = ""
    if "youtu.be" in (u.hostname or ""):
        vid = parts[0] if parts else ""
    elif parts[:1] in (["shorts"], ["live"], ["embed"]) and len(parts) > 1:
        vid = parts[1]
    else:
        vid = parse_qs(u.query).get("v", [""])[0]
    if not re.fullmatch(r"[\w-]{11}", vid):
        raise ValueError("Esse link não é de um vídeo. Listas e canais não são aceitos; escolha um vídeo de cada vez.")
    return f"https://www.youtube.com/watch?v={vid}"


def classify(info: dict[str, Any], audio: bool = True) -> str:
    """creative_commons (marcado no YouTube), declarada_livre (o autor afirma) ou protegido.

    A descrição só conta para sons: em vídeos ela costuma falar da licença da música de fundo, não da imagem.
    """
    if "creative commons" in _plain(info.get("license") or ""):
        return "creative_commons"
    head = _FAKE.sub(" ", _plain(f"{info.get('title') or ''} \n {info.get('channel') or info.get('uploader') or ''}"))
    body = _FAKE.sub(" ", _plain(info.get("description") or ""))
    return "declarada_livre" if _FREE.search(head) or (audio and _BODY.search(body)) else "protegido"


# sinais de que a obra é de outra pessoa, mesmo com selo Creative Commons (muita gente marca o que não é dela)
_OTHERS = re.compile(r"\b(?:soundtrack|ost|trilha sonora|official (?:music )?(?:video|audio)|cover|remix|karaoke|playback|theme song|main theme|"
                     r"lyrics?|legendado|live (?:at|in|from)|ao vivo|last video|scene|cena|guitar tab|8[- ]?bits?|solo|reprise|mashup|nightcore|slowed|sped up)\b")
DOUBT = "O título sugere obra de outra pessoa (trilha, cover, artista). O selo pode estar errado: confira ou escolha outro."


def doubtful(title: str) -> bool:
    t = _plain(title)
    return bool(_OTHERS.search(t)) and not re.search(r"cc[- ]by|original (?:music|song|composition)", t)


def allowed(license_: str, policy: str, authorized: bool) -> bool:
    if license_ != "protegido" or policy == "liberado":
        return True
    return policy == "perguntar" and authorized


def credit(src: dict[str, Any]) -> str:
    t = f"\"{src['title']}\" — {src['channel']} — {src['url']}"
    if src["license"] == "creative_commons":
        return t + " — Creative Commons Atribuição (CC BY): https://creativecommons.org/licenses/by/3.0/"
    return t + (" — uso livre segundo o autor" if src["license"] == "declarada_livre" else "")
