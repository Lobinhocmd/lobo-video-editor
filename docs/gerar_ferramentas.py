"""Gera docs/FERRAMENTAS_MCP.md a partir do código, para a documentação nunca ficar desatualizada."""
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from mcp.server.mcpserver import MCPServer

from lobo.mcpserver.tools import REGISTRY

m = MCPServer("x")
for s in REGISTRY.values():
    s.register(m)
cat = {"sistema": "Consulta e sistema", "edicao": "Edição", "audio": "Áudio", "transcricao": "Transcrição e legendas", "render": "Capturas e exportação"}
out = ["# Ferramentas MCP", "", f"{len(REGISTRY)} ferramentas. Tempos em segundos (`12.5`) ou texto (`\"00:01:23.500\"`). Arquivo gerado por `docs/gerar_ferramentas.py`.", ""]


def typ(p):
    if "enum" in p:
        return " \\| ".join(map(str, p["enum"]))
    if "anyOf" in p:
        return " \\| ".join(typ(x) for x in p["anyOf"] if x.get("type") != "null")
    return {"string": "texto", "number": "número", "integer": "inteiro", "boolean": "sim/não", "array": "lista", "object": "objeto"}.get(p.get("type"), "")


tools = {t.name: t for t in asyncio.run(m.list_tools())}
for k, n in cat.items():
    out += [f"## {n}", ""]
    for s in REGISTRY.values():
        if s.category != k:
            continue
        t = tools[s.name]
        out += [f"### `{s.name}`", "", t.description, ""]
        ps, req = t.input_schema.get("properties", {}), t.input_schema.get("required", [])
        if ps:
            out += ["| Parâmetro | Tipo | Padrão | Descrição |", "|---|---|---|---|"]
            for pn, p in ps.items():
                d = "**obrigatório**" if pn in req else "" if p.get("default") in (None, "") else f"`{p['default']}`"
                out.append(f"| `{pn}` | {typ(p)} | {d} | {p.get('description', '').replace('|', chr(92) + '|')} |")
            out.append("")
(ROOT / "docs" / "FERRAMENTAS_MCP.md").write_text("\n".join(out), encoding="utf-8")
import json
(ROOT / "build_assets" / "lobo_tools.json").write_text(json.dumps(
    {"tools": [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools.values()]}, ensure_ascii=False), encoding="utf-8")
print(len(REGISTRY))
