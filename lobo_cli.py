"""Ponto de entrada dos processos auxiliares: exportação, transcrição e ponte MCP (stdio)."""
import sys


def main() -> int:
    args = sys.argv[1:]
    cmd = args[0] if args else ""
    if cmd == "mcp-bridge":
        from lobo.mcpserver.bridge import main as run          # só biblioteca padrão: começa rápido e leve
        return run()
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    from lobo.workers.common import emit
    try:
        if cmd == "export":
            from lobo.workers.export import main as run
        elif cmd == "encoders":
            from lobo.workers.export import encoders as run
        elif cmd == "transcribe":
            from lobo.workers.transcribe import main as run
        elif cmd == "youtube":
            from lobo.workers.youtube import main as run
        elif cmd == "cutout":
            from lobo.workers.cutout import main as run
        else:
            print("Uso: lobo-cli mcp-bridge | export <arquivo> | transcribe <arquivo> | encoders <arquivo>")
            return 2
        return run(args[1])
    except MemoryError:
        emit("error", error="Faltou memória RAM. Feche outros programas e tente de novo.")
    except Exception as e:
        import traceback
        traceback.print_exc()
        emit("error", error=str(e) or type(e).__name__)
    return 1


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    import os
    os._exit(code)                                            # evita travas de threads de decodificação ao sair
