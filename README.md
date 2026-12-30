# Lobo Video Editor

Editor de vídeo não linear para Windows com servidor MCP local: você e a IA editam o mesmo projeto, ao vivo.

![Janela do editor com um projeto só de áudio e texto](docs/imagens/editor.png)

- **Edição completa:** timeline com várias faixas, cortes, transições, efeitos, keyframes, textos animados e mixagem.
- **99 ferramentas para a IA:** o que dá para fazer na janela, o Claude (ou outro cliente MCP) também faz, e você vê acontecer.
- **Legendas:** transcrição no próprio PC com Whisper, correção e estilos prontos.
- **Vídeo pronto vira edição:** a IA assiste a um vídeo por partes (quadros e falas com os minutos), escolhe os trechos e monta.
- **Tirar o fundo** de imagens ou do quadro de um vídeo, no próprio PC.
- **Exportação** em segundo plano, com aceleração da placa de vídeo quando existe.
- **YouTube:** ouvir e baixar música, efeito ou vídeo, com a licença à vista.
- **Edição não destrutiva:** seus arquivos originais nunca são alterados.

*English: a non-linear video editor for Windows with a built-in local MCP server, so you and an AI assistant can edit the same project live. The interface and docs are in Brazilian Portuguese. Licensed under GPL-3.0.*

## Instalar

Baixe o `.zip` da [página de versões](https://github.com/Lobinhocmd/lobo-video-editor/releases/latest), extraia em qualquer pasta e abra `LoboVideoEditor.exe`. Não precisa instalar Python nem FFmpeg. O programa não é assinado, então o Windows pode mostrar um aviso na primeira vez.

Testado no Windows 11, 64 bits.

## Usar

1. **Crie um projeto** na tela inicial (paisagem, vertical ou quadrado).
2. **Importe mídias** pelo botão ou arrastando arquivos.
3. **Dois cliques** em uma mídia colocam-na na timeline.
4. **Exportar** salva o vídeo em Downloads.

### Conectar o Claude Desktop

1. Clique em **Conectar IA** e depois em **Conectar ao Claude Desktop**.
2. Feche o Claude por completo (ícone perto do relógio → Sair) e abra de novo.

O Claude passa a abrir o editor sozinho quando precisar dele. Se a pasta do programa mudar de lugar, repita o passo 1.

### Outro cliente MCP

A mesma janela mostra o endereço completo, como `http://127.0.0.1:PORTA/mcp?token=…` (Streamable HTTP). O ChatGPT não aceita endereços `localhost`.

### Baixar do YouTube

Na aba Mídias, o botão **YouTube** procura (ou recebe um link) e baixa música, efeito sonoro ou vídeo para a biblioteca do projeto, usando o yt-dlp. O ▶ de cada linha (ou dois cliques, ou espaço) toca o som antes de baixar; o arquivo ouvido fica fora do projeto, é reaproveitado se você baixar o som e some ao fechar o editor. A IA tem as ferramentas `search_youtube`, `download_youtube` e `get_media_credits`.

Em Projeto > Configurações, "Downloads do YouTube" decide o que pode entrar: *Só conteúdo livre*, *Livres; protegidos só se eu deixar* (padrão) ou *Qualquer conteúdo, sem perguntar*. A IA não consegue mudar essa opção. A licença exibida é a que o autor informou; os termos do YouTube restringem downloads, e publicar conteúdo protegido pode gerar bloqueio ou reivindicação.

O YouTube exige um interpretador de JavaScript: o editor usa o Node 22+ ou o Deno, se existirem, ou baixa o Deno na primeira vez. Quando o YouTube muda e um pedido falha, a versão nova do yt-dlp é baixada do PyPI para `%APPDATA%\Lobo\VideoEditor\tools`.

### Editar a partir de um vídeo pronto

Vale para um vídeo do YouTube ou um que já está no computador. Peça à IA, por exemplo: "assiste esse vídeo e monta um corte de 30 segundos com as melhores partes". Ela usa:

- `list_media_files` para achar vídeos em Downloads, Vídeos, Área de Trabalho e outros projetos;
- `watch_media` para ver quadros e ler as falas do vídeo inteiro ou de um trecho. As falas vêm das legendas do YouTube, quando existem, ou do reconhecimento local, que ouve só o trecho pedido. `moments` aponta impactos e trocas de cena;
- `add_video_parts` para colocar vários trechos em sequência de uma vez.

### Tirar o fundo

Clique com o botão direito em uma imagem, na aba Mídias ou na timeline, e escolha **Tirar o fundo**. A original não muda. O modelo de recorte (170 MB) é baixado na primeira vez; com pouca memória livre, o editor usa um modelo menor, menos preciso.

### Fundo automático

Projeto novo só com som ou texto ganha um fundo animado com barras que seguem o som. Troque as cores ou desligue nas propriedades do projeto (clique fora dos elementos) ou com `set_background`.

## Onde ficam os dados

`%APPDATA%\Lobo\VideoEditor\`

| Pasta | Conteúdo |
|---|---|
| `Projects\` | um diretório por projeto, com `project.json` legível e `assets`, `thumbnails`, `cache`, `exports` |
| `config\` | configurações |
| `mcp\` | porta atual, chave de autorização e lista de ferramentas |
| `models\` | modelos de transcrição baixados |
| `logs\` | atividades de cada dia e erros |
| `cache\` | arquivos temporários |

## Segurança

O servidor MCP só aceita conexões do próprio computador e exige uma chave aleatória, guardada em `%APPDATA%\Lobo\VideoEditor\mcp`. Não compartilhe o endereço com `?token=`: quem tem a chave controla o editor neste PC.

## Código

| Parte | Pasta |
|---|---|
| Motor de edição, keyframes, projetos, eventos | `lobo/core` |
| Decodificação, miniaturas, som em cache | `lobo/media` |
| Compositor, efeitos, textos, mixagem, codificação | `lobo/render` |
| Processos separados de exportação e transcrição | `lobo/workers` |
| Fila de tarefas, reprodução, exportação, transcrição | `lobo/jobs.py`, `player.py`, `exporting.py`, `transcription.py` |
| Servidor MCP, ferramentas, ponte, configuração do Claude | `lobo/mcpserver` |
| CPU, RAM, GPU | `lobo/system` |
| Interface | `lobo/ui` |

A visualização, as capturas e a exportação usam o mesmo compositor (`lobo/render/compositor.py`). O documento do projeto nunca é alterado no lugar: cada operação publica uma versão nova, o que dá desfazer/refazer e leitura sem travas.

Lista completa de ferramentas: [docs/FERRAMENTAS_MCP.md](docs/FERRAMENTAS_MCP.md).

## Desenvolver

Precisa de Windows e Python 3.14.

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1             # dependências, testes e .exe
.venv\Scripts\python lobo_gui.py                               # rodar pelo código
.venv\Scripts\python -m pytest tests                           # testes
```

Mudou alguma ferramenta MCP? Rode `docs\gerar_ferramentas.py`; um teste confere se a documentação está em dia. Relatos de erro e sugestões são bem-vindos na aba *Issues*.

## Limites conhecidos

- Vídeos 4K podem engasgar na visualização em PCs modestos; use a qualidade "Metade". A exportação não é afetada.
- Rodam uma exportação ou transcrição por vez, para caber na memória.
- Keyframes não valem para parâmetros de efeitos de som (o volume pode ser animado).

## Licença

[GPL-3.0-or-later](LICENSE). Pode usar, estudar, modificar e redistribuir; versões modificadas que forem distribuídas precisam continuar com o código aberto. Os componentes de terceiros e suas licenças estão em [THIRD_PARTY.md](THIRD_PARTY.md).
