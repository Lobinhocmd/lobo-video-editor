"""Legendas: SRT/VTT, busca e quebra de falas em blocos legíveis."""
from __future__ import annotations

import re
import unicodedata
from typing import Any


def ts(t: float, sep: str = ",") -> str:
    ms = int(round(max(0.0, t) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}{sep}{ms % 1000:03d}"


def to_srt(items: list[dict[str, Any]]) -> str:
    return "\n".join(f"{i}\n{ts(s['start'])} --> {ts(s['end'])}\n{s['text']}\n" for i, s in enumerate(items, 1))


def to_vtt(items: list[dict[str, Any]]) -> str:
    return "WEBVTT\n\n" + "\n".join(f"{ts(s['start'], '.')} --> {ts(s['end'], '.')}\n{s['text']}\n" for s in items)


_T = re.compile(r"(?:(\d+):)?(\d+):(\d+)[.,](\d{1,3})")


def parse(text: str) -> list[dict[str, Any]]:
    """Lê SRT ou VTT."""
    out = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "").lstrip("\ufeff")):
        lines = [l for l in block.split("\n") if l.strip()]
        k = next((i for i, l in enumerate(lines) if "-->" in l), None)
        if k is None:
            continue
        m = _T.findall(lines[k])
        if len(m) < 2:
            continue
        a, b = (int(h or 0) * 3600 + int(mi) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000 for h, mi, s, ms in m[:2])
        body = re.sub(r"<[^>]+>|\{\\[^}]*\}", "", "\n".join(lines[k + 1:])).strip()
        if body and b > a:
            out.append({"i": len(out), "start": a, "end": b, "text": body})
    return out


def norm(s: str) -> str:
    s = unicodedata.normalize("NFD", s.lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s)).strip()


def search(segments: list[dict[str, Any]], query: str, limit: int = 20) -> list[dict[str, Any]]:
    """Busca sem diferenciar acentos/maiúsculas, inclusive frases que atravessam dois segmentos."""
    q = norm(query)
    if not q:
        return []
    out = []
    for i, s in enumerate(segments):
        cur = norm(s["text"])
        hit = q in cur
        cross = not hit and i + 1 < len(segments) and q in (cur + " " + norm(segments[i + 1]["text"])) \
            and q not in norm(segments[i + 1]["text"])
        if not (hit or cross):
            continue
        t = s["start"]
        words = s.get("words") or []
        first = q.split(" ")[0]
        toks = q.split(" ")
        for k in range(len(words)):
            seq = [norm(w[2]) for w in words[k:k + len(toks)]]
            if seq and seq[0].startswith(first) and all(a.startswith(b) for a, b in zip(seq, toks)):
                t = words[k][0]
                break
        out.append({"segment": s["i"], "time": round(t, 3), "start": s["start"], "end": s["end"],
                    "text": s["text"] + (" " + segments[i + 1]["text"] if cross else "")})
        if len(out) >= limit:
            break
    return out


def _wrap(text: str, width: int) -> str:
    """Divide em até duas linhas equilibradas."""
    if len(text) <= width:
        return text
    words, best = text.split(" "), None
    for i in range(1, len(words)):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        sc = max(len(a), len(b))
        if best is None or sc < best[0]:
            best = (sc, a + "\n" + b)
    return best[1] if best else text


def layout(settings: dict[str, Any], size: float | None = None) -> tuple[int, int]:
    """(tamanho da letra, caracteres por linha) que cabem na tela, inclusive em vídeo vertical."""
    w, h = settings["width"], settings["height"]
    sz = size or min(h * 0.05, w * 0.062)
    return round(sz), max(8, min(38, int(w * 0.9 / (sz * 0.58))))


def tokens(words: list[list[Any]]) -> list[list[Any]]:
    """[início, fim, palavra, confiança]; junta pedaços sem espaço ("270" + "%") para bater com text.split()."""
    out: list[list[Any]] = []
    if not any(str(w[2])[:1].isspace() for w in words):         # já é uma lista de palavras inteiras
        return [[w[0], w[1], str(w[2]), float(w[3]) if len(w) > 3 else 1.0] for w in words]
    for w in words:
        txt, conf = str(w[2]), float(w[3]) if len(w) > 3 else 1.0
        for i, part in enumerate(txt.split()):
            if out and i == 0 and not txt[:1].isspace():
                out[-1] = [out[-1][0], w[1], out[-1][2] + part, min(out[-1][3], conf)]
            else:
                out.append([w[0], w[1], part, conf])
    return out


def spread(text: str, start: float, end: float, conf: float = 1.0) -> list[list[Any]]:
    """Distribui as palavras no intervalo, proporcionalmente ao tamanho."""
    ws = text.split()
    total = sum(len(w) + 1 for w in ws) or 1
    out, t = [], start
    for w in ws:
        d = (end - start) * (len(w) + 1) / total
        out.append([round(t, 3), round(t + d, 3), w, conf])
        t += d
    return out


def realign(words: list[list[Any]], text: str) -> list[list[Any]]:
    """Novo texto com os tempos antigos: palavras iguais ficam como estão; as trocadas ocupam o tempo das que saíram."""
    import difflib
    old, new = tokens(words), text.split()
    if not old:
        return []
    out: list[list[Any]] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, [norm(w[2]) for w in old], [norm(w) for w in new], autojunk=False).get_opcodes():
        if op == "equal":
            out += [[old[i][0], old[i][1], new[j], 1.0 if new[j] != old[i][2] else old[i][3]] for i, j in zip(range(i1, i2), range(j1, j2))]
        elif j2 > j1:
            if i2 > i1:
                a, b = old[i1][0], old[i2 - 1][1]
            else:                                       # palavra acrescentada: usa a pausa, ou divide o tempo da vizinha
                a = out[-1][1] if out else old[0][0]
                b = old[i1][0] if i1 < len(old) else old[-1][1]
                if b - a < 0.08 * (j2 - j1) and out:
                    a = (out[-1][0] + out[-1][1]) / 2
                    out[-1][1] = round(a, 3)
                    b = max(b, a + 0.05)
            out += spread(" ".join(new[j1:j2]), a, b)
    return out


def replace_terms(text: str, pairs: list[tuple[str, str]], whole_word: bool = True) -> tuple[str, int]:
    """Troca termos ignorando maiúsculas; mantém a caixa quando a palavra original está toda em maiúsculas."""
    n = 0
    for find, repl in pairs:
        pat = re.escape(find.strip()).replace(r"\ ", r"\s+")
        if whole_word:
            pat = rf"(?<!\w){pat}(?!\w)"

        def one(m: re.Match[str], repl: str = repl) -> str:
            g = m.group(0)
            return repl.upper() if len(g) > 2 and g.isupper() else repl
        text, k = re.subn(pat, one, text, flags=re.IGNORECASE)
        n += k
    return text, n


def doubtful(words: list[list[Any]] | None, limit: float = 0.55) -> list[str]:
    return [w[2].strip(" ,.!?;:") for w in (words or []) if len(w) > 3 and w[3] < limit and w[2].strip(" ,.!?;:")]


def _join_orphans(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """O reconhecimento às vezes solta o fim da frase em outro segmento ("sobre você."): junta com o anterior."""
    out: list[dict[str, Any]] = []
    for s in segments:
        p = out[-1] if out else None
        if p and len(s["text"]) <= 24 and s["start"] - p["end"] < 0.35 and not p["text"].rstrip().endswith((".", "!", "?", "…")) \
                and bool(p.get("words")) == bool(s.get("words")):
            j = {**p, "end": s["end"], "text": p["text"].rstrip() + " " + s["text"].lstrip()}
            if p.get("words"):
                j["words"] = [*p["words"], *s["words"]]
            out[-1] = j
        else:
            out.append(s)
    return out


def to_captions(segments: list[dict[str, Any]], max_line: int = 38, max_lines: int = 2,
                max_duration: float = 6.0) -> list[dict[str, Any]]:
    """Quebra as falas em blocos curtos, respeitando o tempo de cada palavra."""
    lim = max_line * max_lines
    out: list[dict[str, Any]] = []
    for s in _join_orphans(segments):
        toks = tokens(s["words"]) if s.get("words") else spread(s["text"], s["start"], s["end"])
        if not toks:
            continue
        cur: list[Any] = []

        def push(cur: list[Any]) -> None:
            out.append({"start": cur[0][0], "end": cur[-1][1], "text": " ".join(w[2] for w in cur), "words": cur})
        if len(s["text"]) <= lim and s["end"] - s["start"] <= max_duration:
            push(toks)
            out[-1].update(start=min(s["start"], toks[0][0]), end=max(s["end"], toks[-1][1]))
            continue
        for k, w in enumerate(toks):
            cur.append(w)
            size = len(" ".join(x[2] for x in cur))
            left = toks[k + 1:]
            if not left:
                push(cur)
                break
            rest = sum(len(x[2]) + 1 for x in left)
            full = size + 1 + len(left[0][2]) > lim or left[0][1] - cur[0][0] > max_duration
            stop = w[2].endswith((".", "!", "?")) and size > max_line * 0.6
            # o que falta cabe em dois blocos: divide no meio, em vez de encher um e deixar uma palavra sozinha no outro
            early = lim < size + rest <= lim * 1.9 and size >= (size + rest) * 0.5
            if full or stop or early:
                push(cur)
                cur = []
    for i, c in enumerate(out):
        c["text"] = _wrap(c["text"], max_line) if max_lines > 1 else c["text"]
        if i + 1 < len(out):
            c["end"] = min(c["end"], out[i + 1]["start"])
        c["start"], c["end"] = round(c["start"], 3), round(max(c["end"], c["start"] + 0.3), 3)
    return out
