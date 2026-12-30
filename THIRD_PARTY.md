# Componentes de terceiros

O Lobo Video Editor usa estes projetos. O executável distribuído leva cópias deles.

| Componente | Uso | Licença |
|---|---|---|
| [FFmpeg](https://ffmpeg.org) (via PyAV) | ler e gravar mídia | LGPL-3.0-or-later; as cópias do PyAV incluem x264 e x265 (GPL-2.0-or-later) |
| [PyAV](https://github.com/PyAV-Org/PyAV) | acesso ao FFmpeg | BSD-3-Clause |
| [Qt / PySide6](https://pyside.org) | interface e desenho de textos | LGPL-3.0-only |
| [OpenCV](https://opencv.org) (opencv-python-headless) | efeitos de imagem | Apache-2.0 |
| [NumPy](https://numpy.org) | som e imagem | BSD-3-Clause e outras |
| [sounddevice](https://github.com/spatialaudio/python-sounddevice) / PortAudio | saída de som | MIT |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [CTranslate2](https://github.com/OpenNMT/CTranslate2) | transcrição | MIT |
| [ONNX Runtime](https://onnxruntime.ai) | detecção de fala | MIT |
| [tokenizers](https://github.com/huggingface/tokenizers), [huggingface_hub](https://github.com/huggingface/huggingface_hub) | modelos de transcrição | Apache-2.0 |
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) | servidor MCP | MIT |
| [Uvicorn](https://uvicorn.dev), [Starlette](https://github.com/Kludex/starlette) | servidor HTTP local | BSD-3-Clause |
| [Pydantic](https://github.com/pydantic/pydantic) | validação | MIT |
| [psutil](https://github.com/giampaolo/psutil) | uso de CPU e RAM | BSD-3-Clause |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | busca e download do YouTube | Unlicense |
| [yt-dlp-ejs](https://github.com/yt-dlp/ejs) | parte do yt-dlp | Unlicense, MIT, ISC |
| [PyInstaller](https://pyinstaller.org) | gera o executável | GPL-2.0-or-later com exceção para os programas gerados |

Baixados só quando necessário, e não incluídos: modelos Whisper (MIT, OpenAI), modelos de recorte [IS-Net](https://github.com/xuebinqin/DIS) e [U²-Net](https://github.com/xuebinqin/U-2-Net) (Apache-2.0), nas versões ONNX publicadas pelo [rembg](https://github.com/danielgatis/rembg), e [Deno](https://deno.com) (MIT).

O código-fonte de cada componente está nos endereços acima, nas versões listadas na pasta `_internal` do programa (`*.dist-info`).
