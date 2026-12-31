# Ferramentas MCP

108 ferramentas. Tempos em segundos (`12.5`) ou texto (`"00:01:23.500"`). Arquivo gerado por `docs/gerar_ferramentas.py`.

## Consulta e sistema

### `get_editor_status`

Estado geral: projeto aberto, posição do cursor, seleção, tarefas em andamento e conexões. Chame primeiro.

### `request_review`

PEDE PARA O USUÁRIO VERIFICAR UMA PARTE: marca o trecho na timeline com o seu nome e a mensagem; ele assiste com um clique e responde 'Está bom' ou 'Pedir mudança'. Use quando a decisão é de gosto ou você não consegue conferir sozinho (som, ritmo, movimento). Poucas partes, curtas e com pergunta clara. Leia as respostas com get_reviews.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `parts` | lista | **obrigatório** |  |

### `get_reviews`

Respostas do usuário às partes marcadas com request_review: pendente, aprovado ou mudar (com o que ele escreveu).

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `wait_seconds` | número | `0` | Espera até este tempo por uma resposta antes de voltar |

### `remove_reviews`

Tira da timeline as partes marcadas para verificar (quando já foram resolvidas).

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `review_ids` | lista |  | Omitido = todas |

### `run_ffprobe`

COMANDO DIRETO DO FFPROBE (só lê), se o usuário liberou o FFmpeg nas Configurações. Para dados comuns de uma mídia, list_project_assets já basta.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `args` | lista | **obrigatório** | Argumentos do ffprobe, um por item, terminando no arquivo ou em {asset_id}. Ex.: ['-v','error','-show_streams','-of','json','{asset_1a2b}'] |

### `get_playhead_position`

Posição atual do cursor de reprodução (playhead).

### `get_selected_element`

Elemento(s) que o usuário selecionou na interface, com todos os detalhes.

### `get_system_resources`

CPU, RAM, GPU (uso e memória), disco livre e codificadores de vídeo que funcionam neste PC, com recomendações práticas. Use antes de exportar ou transcrever.

### `get_logs`

Últimas atividades do painel de logs (suas, do usuário e do sistema).

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `limit` | inteiro | `30` |  |
| `only` | errors \| warnings \| running \| mcp \| user |  |  |

### `list_projects`

Projetos existentes neste computador.

### `get_project_info`

Nome, pasta, resolução, fps, duração e exportações do projeto aberto.

### `search_youtube`

PROCURA NO YOUTUBE música, efeito sonoro ou vídeo para usar no projeto. Por padrão só traz opções SEM COPYRIGHT (licença Creative Commons ou que o autor diz serem livres): prefira sempre essas. Depois baixe com download_youtube.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `query` | texto | **obrigatório** | O que procurar. Em inglês costuma haver mais opções livres, ex.: 'whoosh transition', 'lofi chill beat' |
| `kind` | music \| sfx \| video | `music` | music = música de fundo; sfx = efeito sonoro curto; video = imagens de vídeo |
| `include_copyrighted` | sim/não | `False` | true só se o usuário pediu algo específico que tem dono ou disse que pode usar conteúdo com copyright |
| `max_duration` | número |  | Duração máxima em segundos |
| `limit` | inteiro | `8` |  |

### `download_youtube`

BAIXA DO YOUTUBE o áudio (música, efeito sonoro) ou o vídeo INTEIRO e coloca na biblioteca do projeto. Prefira conteúdo sem copyright. A licença é conferida antes: se tiver direitos autorais e o usuário não tiver autorizado, nada é baixado. Depois: vídeo → watch_media (ver e ler as falas) e add_video_parts (cortar); som → add_audio.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `url` | texto | **obrigatório** | Link de um vídeo do YouTube (de search_youtube ou enviado pelo usuário) |
| `media` | audio \| video | `audio` | audio = só o som (música, efeito sonoro); video = imagem e som |
| `user_allowed_copyright` | sim/não | `False` | Deixe false. Use true SOMENTE se o usuário pediu esta música/vídeo ou disse, nesta conversa, que pode usar conteúdo com copyright. Nunca decida isso sozinho |
| `max_height` | inteiro | `1080` | Resolução máxima do vídeo. Em vídeos longos (mais de 30 min) use 720 |
| `name` | texto |  | Nome na biblioteca; omitido = título do vídeo |

### `get_media_credits`

Créditos prontos para a descrição do vídeo: o que veio do YouTube, com autor, link e licença. Creative Commons exige dar o crédito.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `only_used` | sim/não | `True` | Só o que está na timeline |

### `list_project_assets`

Mídias da biblioteca do projeto e onde são usadas.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `kind` | video \| image \| audio |  |  |

### `list_media_files`

Acha vídeos, imagens e áudios que o usuário já tem no computador, do mais novo para o mais antigo. Use o path em import_media, watch_media ou add_video_parts.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `folder` | texto |  | Pasta do PC. Omitido = Downloads, Vídeos, Área de Trabalho e o que já foi baixado em outros projetos |
| `contains` | texto |  | Parte do nome |
| `kind` | video \| image \| audio |  | Só este tipo |

### `get_history`

Edições que podem ser desfeitas, da mais recente para a mais antiga.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `limit` | inteiro | `20` |  |

### `get_timeline`

Timeline completa: faixas (a primeira de vídeo fica na frente), elementos com início/fim, transições e marcadores.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `start` | número \| texto |  | Só elementos a partir deste tempo |
| `end` | número \| texto |  |  |
| `track_id` | texto |  |  |
| `limit` | inteiro | `150` |  |

### `get_timeline_tracks`

Só as faixas, da frente para o fundo, com estado e ocupação.

### `get_clip_info`

Todos os detalhes de um elemento: propriedades, keyframes, efeitos (com IDs), tamanho em pixels e transições.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |

### `list_fonts`

Fontes instaladas no PC que podem ser usadas nos textos.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `contains` | texto |  |  |

### `list_effects`

Catálogo de efeitos de vídeo e áudio (com parâmetros e limites), transições, animações, interpolações e modos de mesclagem.

### `list_jobs`

Tarefas em segundo plano (importações, transcrições, exportações), das mais recentes para as antigas.

### `get_job_status`

Andamento de qualquer tarefa em segundo plano.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `job_id` | texto | **obrigatório** |  |

### `cancel_job`

Cancela uma tarefa em segundo plano (transcrição, exportação, importação).

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `job_id` | texto | **obrigatório** |  |

## Edição

### `set_playhead_position`

Move o cursor de reprodução; o usuário vê o quadro desse instante no visualizador.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `time` | número \| texto | **obrigatório** | Tempo na timeline: segundos (12.5) ou "HH:MM:SS.mmm"/"MM:SS" |

### `playback`

Reproduz ou pausa o visualizador para o usuário assistir, em velocidade normal ou lenta.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `action` | play \| pause | **obrigatório** |  |
| `speed` | número |  | Velocidade só para assistir: 0.25 ajuda a conferir cortes contra as batidas. Não altera o vídeo |

### `create_project`

Cria um projeto com pasta própria e o abre no editor. O projeto que estava aberto é salvo antes.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `name` | texto | **obrigatório** |  |
| `width` | inteiro | `1920` | 1920x1080 paisagem, 1080x1920 vertical (Shorts/Reels/TikTok), 1080x1080 quadrado |
| `height` | inteiro | `1080` |  |
| `fps` | número | `30` |  |
| `background` | texto | `#000000` | Cor de fundo #RRGGBB |

### `open_project`

Abre um projeto existente. O que estava aberto é salvo antes.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `project` | texto | **obrigatório** | Nome, ID ou pasta do projeto |
| `recover` | sim/não | `True` | Recuperar alterações não salvas, se houver |

### `save_project`

SALVA o projeto no computador do usuário. Chame sempre que terminar um pedido de edição, para nada se perder. (Há também uma cópia automática de recuperação a cada poucos segundos.)

### `set_project_settings`

Muda resolução, fps ou cor de fundo lisa (desliga o fundo animado). Elementos já posicionados não são movidos.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `width` | inteiro |  |  |
| `height` | inteiro |  |  |
| `fps` | número |  |  |
| `background` | texto |  | #RRGGBB |

### `set_background`

Fundo animado (degradê em movimento + barras de som) para projetos sem vídeo gravado: só música, narração ou texto. Em projetos novos ele já aparece sozinho; use para trocar as cores conforme o clima do som, forçar ou desligar.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `mode` | auto \| always \| off |  | auto (padrão) = aparece sozinho quando o projeto não tem vídeo nem imagem cobrindo a tela; always = sempre atrás de tudo; off = cor lisa |
| `style` | texto |  | aurora (Aurora); oceano (Oceano); por_do_sol (Pôr do sol); roxo (Roxo neon); floresta (Floresta); brasa (Brasa); grafite (Grafite); claro (Claro) |
| `visualizer` | bars \| center \| none |  | Barras que se mexem com o som: embaixo, no centro (atrapalha textos no meio) ou nenhuma |

### `import_media`

Importa vídeo, imagem ou áudio para a biblioteca do projeto. O original nunca é alterado.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `path` | texto | **obrigatório** | Caminho completo no PC, ex.: C:\Users\voce\Videos\video01.mp4 |
| `name` | texto |  |  |

### `remove_asset`

Tira uma mídia da biblioteca do projeto. O arquivo original continua no PC.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `asset_id` | texto | **obrigatório** |  |
| `force` | sim/não | `False` | Remove também os elementos que a usam |

### `undo`

Desfaz as últimas edições (suas ou do usuário).

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `steps` | inteiro | `1` |  |

### `redo`

Refaz edições desfeitas.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `steps` | inteiro | `1` |  |

### `add_video_clip`

Coloca um vídeo (ou um trecho dele) na timeline. Sem track_id e start, encaixa no fim da V1.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `asset_id` | texto |  |  |
| `path` | texto |  | Alternativa a asset_id: importa este arquivo |
| `start` | número \| texto |  | Omitido = depois do último elemento da faixa |
| `track_id` | texto |  | ID da faixa, ex.: V1, V2, A1. Omitido = escolha automática |
| `source_in` | número \| texto | `0.0` | Início do trecho dentro do vídeo original |
| `source_out` | número \| texto |  | Fim do trecho dentro do vídeo original |
| `fit` | contain \| cover \| stretch \| none |  |  |
| `on_overlap` | error \| new_track \| overwrite \| ripple |  | Se o lugar estiver ocupado: error (padrão), new_track (outra faixa), overwrite (substitui o trecho) ou ripple (empurra os próximos) |

### `check_beat_sync`

CONFERE O RITMO: diz, corte por corte, quantos milésimos ele está adiantado ou atrasado em relação à batida mais próxima. Cortes onde a música não bate por perto ficam fora da conta. Exige detect_beats antes.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `fix` | sim/não | `False` | Mover cada corte fora do ritmo para a batida mais próxima (só o corte anda; o resto fica no lugar) |
| `track_id` | texto |  | Faixa dos cortes. Omitido = a que tem mais trechos |
| `reach` | número | `0.25` | Com fix: distância máxima, em segundos, para mover um corte |

### `add_beat_effect`

FAZ A IMAGEM PULAR, TREMER OU DISTORCER NO RITMO DA MÚSICA, em tudo ou só em uma parte. Detecta as batidas sozinho se preciso e acompanha a música se ela mudar de lugar. Chame uma vez por parte para variar: por exemplo zoom fraco no verso, shake + glitch no refrão. Repetir o mesmo efeito no mesmo trecho substitui o anterior. Confira com capture_frame nos tempos de look_at.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `effects` | lista | **obrigatório** | zoom = pulsa; jump = pula para cima; shake = treme; tilt = balança para os lados; stretch = estica como gelatina; warp = distorce em ondas; bulge = incha como lente; glitch = cores separadas e faixas deslocadas; flash = clarão |
| `clip_ids` | lista |  | Vídeos, imagens, textos ou formas. Omitido = todos os vídeos e imagens da faixa principal (no trecho) |
| `start` | número \| texto |  | Só nesta parte da timeline: começo |
| `end` | número \| texto |  | Fim da parte |
| `intensity` | número | `1.0` | 1 = força padrão; 0.5 = discreto; 2 = exagerado |
| `band` | principais \| grave \| medio \| agudo \| todas | `principais` | A que pancadas reage |
| `every` | inteiro | `1` | 2 = batida sim, batida não |
| `duration` | número |  | Segundos até voltar ao normal. Omitido = o melhor de cada efeito |

### `remove_beat_effects`

Tira os efeitos que reagem às batidas (os outros efeitos ficam).

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_ids` | lista |  | Omitido = de todos os elementos |
| `effects` | lista |  | Omitido = todos os tipos |

### `add_video_parts`

CORTA E MONTA: coloca vários trechos de um mesmo vídeo em sequência na timeline, de uma vez (um único passo de desfazer). Escolha os tempos com watch_media.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `parts` | lista | **obrigatório** | Trechos na ordem em que devem aparecer |
| `asset_id` | texto |  | Vídeo (ou áudio) da biblioteca |
| `path` | texto |  | Ou um arquivo do PC |
| `start` | número \| texto |  | Onde começa na timeline. Omitido = depois do último elemento da faixa |
| `track_id` | texto |  | ID da faixa, ex.: V1, V2, A1. Omitido = escolha automática |
| `fit` | contain \| cover \| stretch \| none |  | cover = preenche a tela cortando as sobras (bom para vídeo deitado em projeto vertical) |
| `gap` | número | `0.0` | Espaço entre os trechos, em segundos |
| `muted` | sim/não | `False` | Sem o som original |
| `on_overlap` | error \| new_track \| overwrite \| ripple |  | Se o lugar estiver ocupado: error (padrão), new_track (outra faixa), overwrite (substitui o trecho) ou ripple (empurra os próximos) |

### `remove_clip`

Remove um ou vários elementos da timeline (os arquivos originais continuam intactos).

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto |  |  |
| `clip_ids` | lista |  |  |
| `ripple` | sim/não | `False` | Fecha o espaço puxando os próximos |

### `split_clip`

Divide um elemento em dois no tempo da timeline. O ID original fica com a parte esquerda.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `time` | número \| texto | **obrigatório** | Tempo na timeline: segundos (12.5) ou "HH:MM:SS.mmm"/"MM:SS" |

### `trim_clip`

Recorta ou estende as bordas de um elemento, sem mudar o que aparece em cada instante restante.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `new_start` | número \| texto |  | Nova borda inicial na timeline |
| `new_end` | número \| texto |  | Nova borda final na timeline |
| `ripple` | sim/não | `False` | Mantém o início no lugar e fecha/abre espaço nos próximos |

### `move_clip`

Move um elemento no tempo e/ou para outra faixa.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `start` | número \| texto |  |  |
| `track_id` | texto |  | ID da faixa, ex.: V1, V2, A1. Omitido = escolha automática |
| `on_overlap` | error \| new_track \| overwrite \| ripple |  | Se o lugar estiver ocupado: error (padrão), new_track (outra faixa), overwrite (substitui o trecho) ou ripple (empurra os próximos) |

### `change_clip_duration`

Define a duração de um elemento.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `duration` | número | **obrigatório** | Segundos |
| `mode` | trim \| speed | `trim` | trim corta/estende o fim; speed acelera ou desacelera para caber |
| `ripple` | sim/não | `False` |  |

### `set_clip_speed`

Altera a velocidade de reprodução de vídeo ou áudio; a duração muda junto. Para rampas use add_keyframe com property='speed'.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `speed` | número | **obrigatório** | 1 = normal, 2 = dobro, 0.5 = câmera lenta |
| `preserve_pitch` | sim/não |  | Manter o tom da voz (padrão: sim) |
| `reverse` | sim/não |  | Tocar de trás para frente |
| `ripple` | sim/não | `False` |  |

### `duplicate_clip`

Duplica um elemento com todas as propriedades. Sem start, fica logo depois do original.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `start` | número \| texto |  |  |
| `track_id` | texto |  | ID da faixa, ex.: V1, V2, A1. Omitido = escolha automática |

### `delete_time_ranges`

Corta fora trechos inteiros (silêncios, erros) de todas as faixas de uma vez. Não é preciso recalcular os tempos entre um trecho e outro.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `ranges` | lista | **obrigatório** | Lista de [início, fim], com os tempos atuais da timeline |
| `track_ids` | lista |  | Omitido = todas as faixas desbloqueadas |
| `ripple` | sim/não | `True` | Fecha os espaços |

### `add_track`

Cria uma faixa.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `type` | video \| audio | `video` |  |
| `name` | texto |  |  |
| `position` | inteiro |  | 0 = topo do tipo. Vídeo sem position vai para a frente |

### `update_track`

Renomeia, silencia, isola (solo), oculta, bloqueia ou ajusta o volume de uma faixa inteira.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `track_id` | texto | **obrigatório** |  |
| `name` | texto |  |  |
| `muted` | sim/não |  |  |
| `solo` | sim/não |  |  |
| `hidden` | sim/não |  |  |
| `locked` | sim/não |  |  |
| `volume` | número |  |  |

### `remove_track`

Remove uma faixa.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `track_id` | texto | **obrigatório** |  |
| `force` | sim/não | `False` | Necessário se a faixa tiver elementos |

### `set_track_order`

Define a ordem das faixas, ou seja, o que fica na frente de quê.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `order` | lista | **obrigatório** | Todas as faixas do tipo, da FRENTE para o FUNDO, ex.: ['V3','V2','V1'] |

### `add_marker`

Coloca um marcador visível na régua da timeline.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `time` | número \| texto | **obrigatório** | Tempo na timeline: segundos (12.5) ou "HH:MM:SS.mmm"/"MM:SS" |
| `label` | texto |  |  |
| `color` | texto | `#f2a93b` |  |

### `remove_marker`

Remove um marcador.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `marker_id` | texto | **obrigatório** |  |

### `add_image_overlay`

Insere uma imagem sobre o vídeo. Sem posição, fica no centro. Para mover, use animate_position depois.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `start` | número \| texto | **obrigatório** | Tempo na timeline: segundos (12.5) ou "HH:MM:SS.mmm"/"MM:SS" |
| `duration` | número | `5.0` |  |
| `asset_id` | texto |  |  |
| `path` | texto |  | Alternativa a asset_id: importa este arquivo |
| `x` | número |  |  |
| `y` | número |  |  |
| `anchor` | center \| top_left | `center` | O que x,y representam: centro ou canto superior esquerdo do elemento |
| `width` | número |  | Largura desejada em pixels (mantém a proporção) |
| `height` | número |  | Altura desejada em pixels (mantém a proporção) |
| `scale` | número |  |  |
| `rotation` | número |  |  |
| `opacity` | número |  |  |
| `fade_in` | número | `0` |  |
| `fade_out` | número | `0` |  |
| `track_id` | texto |  | ID da faixa, ex.: V1, V2, A1. Omitido = escolha automática |
| `on_overlap` | error \| new_track \| overwrite \| ripple |  | Se o lugar estiver ocupado: error (padrão), new_track (outra faixa), overwrite (substitui o trecho) ou ripple (empurra os próximos) |

### `add_text_overlay`

Insere um texto sobre o vídeo, com modelo pronto e/ou estilo, contorno, sombra, fundo, palavra em destaque e animações de entrada/saída.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `text` | texto | **obrigatório** | Use \n para quebrar linha |
| `start` | número \| texto | **obrigatório** | Tempo na timeline: segundos (12.5) ou "HH:MM:SS.mmm"/"MM:SS" |
| `duration` | número | `4.0` |  |
| `x` | número |  |  |
| `y` | número |  |  |
| `anchor` | center \| top_left | `center` | O que x,y representam: centro ou canto superior esquerdo do elemento |
| `font` | texto |  |  |
| `size` | número |  | Altura da letra em pixels do projeto |
| `color` | texto |  | #RRGGBB |
| `align` | left \| center \| right |  |  |
| `bold` | sim/não |  |  |
| `italic` | sim/não |  |  |
| `outline_color` | texto |  | #RRGGBB |
| `outline_width` | número |  |  |
| `shadow_opacity` | número |  |  |
| `background_color` | texto |  | #RRGGBB |
| `background_opacity` | número |  | 0 a 1; maior que 0 mostra a caixa de fundo |
| `max_width` | número |  | Quebra de linha automática nesta largura (px) |
| `animation_in` | texto |  | none, fade, slide_left, slide_right, slide_up, slide_down, zoom, pop, rotate, typewriter |
| `animation_out` | texto |  |  |
| `animation_duration` | número | `0.5` |  |
| `rotation` | número |  |  |
| `opacity` | número |  |  |
| `preset` | texto |  | Modelo pronto: classica (Clássica); tiktok (TikTok (palavra em destaque)); caixa_palavra (Caixa na palavra); karaoke (Karaokê); revelar (Palavra por palavra); amarela (Amarela de cinema); caixa (Fundo escuro); neon (Neon); minimalista (Minimalista); digitando (Máquina de escrever) |
| `style` | objeto |  | Campos: font, size, color, bold, italic, align, line_spacing, letter_spacing, max_width, outline_color, outline_width, shadow_color, shadow_opacity, shadow_x, shadow_y, shadow_blur, bg_color, bg_opacity, bg_padding, bg_radius, uppercase, highlight_mode, highlight_color. highlight_mode: none, word, box, progress, reveal. Cores em #RRGGBB, medidas em pixels do projeto |
| `track_id` | texto |  | ID da faixa, ex.: V1, V2, A1. Omitido = escolha automática |
| `on_overlap` | error \| new_track \| overwrite \| ripple |  | Se o lugar estiver ocupado: error (padrão), new_track (outra faixa), overwrite (substitui o trecho) ou ripple (empurra os próximos) |

### `update_text`

Altera o conteúdo e/ou o estilo de um texto.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `text` | texto |  |  |
| `style` | objeto |  | Campos: font, size, color, bold, italic, align, line_spacing, letter_spacing, max_width, outline_color, outline_width, shadow_color, shadow_opacity, shadow_x, shadow_y, shadow_blur, bg_color, bg_opacity, bg_padding, bg_radius, uppercase, highlight_mode, highlight_color |

### `add_shape_overlay`

Insere um retângulo ou elipse (fundos, barras, destaques, tela de cor sólida).

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `start` | número \| texto | **obrigatório** | Tempo na timeline: segundos (12.5) ou "HH:MM:SS.mmm"/"MM:SS" |
| `duration` | número | `5.0` |  |
| `shape` | rect \| ellipse | `rect` |  |
| `width` | número | `400` |  |
| `height` | número | `200` |  |
| `color` | texto | `#f2a93b` |  |
| `radius` | número | `0` |  |
| `stroke_color` | texto |  | #RRGGBB |
| `stroke_width` | número | `0` |  |
| `x` | número |  |  |
| `y` | número |  |  |
| `anchor` | center \| top_left | `center` | O que x,y representam: centro ou canto superior esquerdo do elemento |
| `opacity` | número |  |  |
| `track_id` | texto |  | ID da faixa, ex.: V1, V2, A1. Omitido = escolha automática |
| `on_overlap` | error \| new_track \| overwrite \| ripple |  | Se o lugar estiver ocupado: error (padrão), new_track (outra faixa), overwrite (substitui o trecho) ou ripple (empurra os próximos) |

### `set_layer_order`

Define o que fica na frente ou atrás, movendo o elemento entre faixas de vídeo.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `action` | front \| back \| forward \| backward \| above \| below | **obrigatório** | front/back = frente/fundo de tudo; forward/backward = um passo; above/below = acima/abaixo de reference_clip_id |
| `reference_clip_id` | texto |  |  |

### `set_element_position`

Posição fixa em pixels do projeto.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `x` | número |  |  |
| `y` | número |  |  |
| `anchor` | center \| top_left | `center` | O que x,y representam: centro ou canto superior esquerdo do elemento |

### `set_element_scale`

Tamanho do elemento, por fator ou em pixels (proporcional). scale_x/scale_y distorcem.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `scale` | número |  | 1 = tamanho base |
| `width` | número |  | Ou a largura final em pixels |
| `height` | número |  | Ou a altura final em pixels |
| `scale_x` | número |  |  |
| `scale_y` | número |  |  |

### `set_element_opacity`

Opacidade fixa, de 0 (invisível) a 1.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `opacity` | número | **obrigatório** |  |

### `set_clip_properties`

Rotação, corte de bordas, modo de mesclagem, ajuste à tela, animações de entrada/saída, nome, silenciar e balanço.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `rotation` | número |  | Graus, sentido horário |
| `crop_left` | número |  | Fração cortada, 0 a 1 |
| `crop_right` | número |  |  |
| `crop_top` | número |  |  |
| `crop_bottom` | número |  |  |
| `blend` | texto |  | normal, multiply, screen, overlay, darken, lighten, add, difference, soft_light, hard_light |
| `fit` | texto |  | contain, cover, stretch, none |
| `animation_in` | texto |  | none, fade, slide_left, slide_right, slide_up, slide_down, zoom, pop, rotate, typewriter |
| `animation_out` | texto |  |  |
| `animation_duration` | número | `0.5` |  |
| `name` | texto |  |  |
| `muted` | sim/não |  |  |
| `pan` | número |  | Balanço: -1 esquerda, 1 direita |

### `remove_overlay`

Remove uma imagem, texto ou forma.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |

### `add_keyframe`

Cria (ou substitui) um keyframe. A interpolação vale deste keyframe até o próximo.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `property` | texto | **obrigatório** | Propriedade: x, y, scale, scale_x, scale_y, rotation, opacity, crop_left, crop_right, crop_top, crop_bottom, volume, pan, speed ou 'EFFECT_ID.parametro' |
| `time` | número \| texto | **obrigatório** | Tempo na timeline: segundos (12.5) ou "HH:MM:SS.mmm"/"MM:SS" |
| `value` | número | **obrigatório** |  |
| `ease` | texto | `linear` | Interpolação: linear, smooth, ease_in, ease_out, ease_in_out, back, elastic, bounce, hold |

### `update_keyframe`

Altera tempo, valor ou interpolação de um keyframe (IDs em get_clip_info).

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `keyframe_id` | texto | **obrigatório** |  |
| `time` | número \| texto |  |  |
| `value` | número |  |  |
| `ease` | texto |  |  |

### `remove_keyframe`

Remove um keyframe ou toda a animação de uma propriedade.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `keyframe_id` | texto |  |  |
| `property` | texto |  | Ou remova todos os keyframes desta propriedade |

### `animate_position`

Move o elemento de um ponto a outro. Ex.: de X=100,Y=200 até X=800,Y=200 em 3 s a partir do segundo 5.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `start` | número \| texto | **obrigatório** | Tempo na timeline: segundos (12.5) ou "HH:MM:SS.mmm"/"MM:SS" |
| `duration` | número |  | Segundos. Ou informe speed |
| `to_x` | número |  |  |
| `to_y` | número |  |  |
| `from_x` | número |  | Omitido = posição atual |
| `from_y` | número |  |  |
| `speed` | número |  | Pixels por segundo, em vez de duration |
| `ease` | texto | `linear` | Interpolação: linear, smooth, ease_in, ease_out, ease_in_out, back, elastic, bounce, hold |
| `anchor` | center \| top_left | `center` | O que x,y representam: centro ou canto superior esquerdo do elemento |

### `animate_opacity`

Anima a opacidade.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `start` | número \| texto | **obrigatório** | Tempo na timeline: segundos (12.5) ou "HH:MM:SS.mmm"/"MM:SS" |
| `duration` | número | **obrigatório** |  |
| `to_opacity` | número | **obrigatório** |  |
| `from_opacity` | número |  |  |
| `ease` | texto | `linear` | Interpolação: linear, smooth, ease_in, ease_out, ease_in_out, back, elastic, bounce, hold |

### `animate_scale`

Anima o tamanho (zoom).

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `start` | número \| texto | **obrigatório** | Tempo na timeline: segundos (12.5) ou "HH:MM:SS.mmm"/"MM:SS" |
| `duration` | número | **obrigatório** |  |
| `to_scale` | número | **obrigatório** |  |
| `from_scale` | número |  |  |
| `ease` | texto | `ease_in_out` | Interpolação: linear, smooth, ease_in, ease_out, ease_in_out, back, elastic, bounce, hold |

### `animate_property`

Anima qualquer propriedade: rotação, volume, velocidade, corte ou parâmetro de efeito.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `property` | texto | **obrigatório** | Propriedade: x, y, scale, scale_x, scale_y, rotation, opacity, crop_left, crop_right, crop_top, crop_bottom, volume, pan, speed ou 'EFFECT_ID.parametro' |
| `start` | número \| texto | **obrigatório** | Tempo na timeline: segundos (12.5) ou "HH:MM:SS.mmm"/"MM:SS" |
| `duration` | número | **obrigatório** |  |
| `to_value` | número | **obrigatório** |  |
| `from_value` | número |  |  |
| `ease` | texto | `linear` | Interpolação: linear, smooth, ease_in, ease_out, ease_in_out, back, elastic, bounce, hold |

### `add_transition`

Transição entre dois elementos encostados na mesma faixa, centrada no corte. Não muda a duração da timeline; o som também é cruzado.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `from_clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `to_clip_id` | texto |  | Omitido = o próximo da faixa |
| `type` | texto | `crossfade` | crossfade, fade_black, fade_white, wipe_left, wipe_right, wipe_up, wipe_down, slide_left, slide_right, slide_up, slide_down, zoom, circle, blur |
| `duration` | número | `1.0` |  |

### `update_transition`

Muda o tipo ou a duração de uma transição.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `transition_id` | texto | **obrigatório** |  |
| `type` | texto |  |  |
| `duration` | número |  |  |

### `remove_transition`

Remove uma transição.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `transition_id` | texto | **obrigatório** |  |

### `set_fade`

Fade-in e fade-out de imagem e/ou som. Use 0 para remover.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `fade_in` | número |  | Segundos |
| `fade_out` | número |  | Segundos |
| `target` | both \| video \| audio | `both` | Imagem, som ou os dois |

### `add_video_effect`

Aplica um efeito visual. Os parâmetros podem ser animados com 'EFFECT_ID.parametro'.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `effect` | texto | **obrigatório** | brightness, contrast, saturation, hue, temperature, grayscale, sepia, invert, blur, sharpen, vignette, pixelate, grain, mirror_h, mirror_v, chroma_key, round_corners, beat_zoom, beat_jump, beat_shake, beat_tilt, beat_stretch, beat_warp, beat_bulge, beat_glitch, beat_flash |
| `params` | objeto |  | Veja list_effects |

### `update_effect`

Altera os parâmetros de um efeito ou liga/desliga.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `effect_id` | texto | **obrigatório** |  |
| `params` | objeto |  |  |
| `enabled` | sim/não |  |  |

### `remove_effect`

Remove um efeito.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `effect_id` | texto | **obrigatório** |  |

### `set_text_style`

Fonte, tamanho, cores, contorno, sombra, fundo, destaque da palavra falada, animação e posição de um ou vários textos/legendas de uma vez. O modelo é aplicado primeiro e o style ajusta por cima.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_ids` | lista |  | Textos a mudar. Omitido = TODAS as legendas da timeline |
| `track_id` | texto |  | Ou só as legendas desta faixa |
| `preset` | texto |  | Modelo pronto: classica (Clássica); tiktok (TikTok (palavra em destaque)); caixa_palavra (Caixa na palavra); karaoke (Karaokê); revelar (Palavra por palavra); amarela (Amarela de cinema); caixa (Fundo escuro); neon (Neon); minimalista (Minimalista); digitando (Máquina de escrever) |
| `style` | objeto |  | Campos: font, size, color, bold, italic, align, line_spacing, letter_spacing, max_width, outline_color, outline_width, shadow_color, shadow_opacity, shadow_x, shadow_y, shadow_blur, bg_color, bg_opacity, bg_padding, bg_radius, uppercase, highlight_mode, highlight_color. highlight_mode: none, word, box, progress, reveal. Cores em #RRGGBB, medidas em pixels do projeto |
| `animation_in` | texto |  | none, fade, slide_left, slide_right, slide_up, slide_down, zoom, pop, rotate, typewriter |
| `animation_out` | texto |  | none, fade, slide_left, slide_right, slide_up, slide_down, zoom, pop, rotate, typewriter |
| `animation_duration` | número | `0.25` |  |
| `x` | número |  |  |
| `y` | número |  |  |

## Áudio

### `detect_beats`

ACHA AS BATIDAS da música para cortar no ritmo: separa grave, médio e agudo, mede o volume a cada 10 ms e marca as subidas bruscas. Devolve as mais fortes (quase sempre graves; onde o grave some, as agudas) e as desenha na timeline para o usuário. Corte nesses tempos e confira com check_beat_sync.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto |  | Música na timeline (os tempos voltam no tempo da timeline) |
| `asset_id` | texto |  | Ou uma música da biblioteca (tempos dentro do arquivo) |
| `path` | texto |  | Ou um arquivo do PC |
| `start` | número \| texto |  | Só batidas a partir daqui |
| `end` | número \| texto |  |  |
| `count` | inteiro |  | Quantos pontos de corte quer; fica com os mais fortes, espalhados |
| `min_gap` | número | `0.28` | Distância mínima entre as batidas escolhidas, em segundos |
| `sensitivity` | número | `0.5` | Maior = acha pancadas mais fracas |

### `add_audio_effect`

Aplica um efeito de áudio (graves, eco, compressor, redução de ruído, normalizar...).

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `effect` | texto | **obrigatório** | lowpass, highpass, bass, treble, echo, compressor, denoise, normalize, telephone |
| `params` | objeto |  |  |

### `add_audio`

Insere um áudio (música, narração, efeito) em uma faixa de áudio.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `asset_id` | texto |  | Áudio importado, ou um vídeo para usar só o som |
| `path` | texto |  |  |
| `start` | número \| texto |  | Omitido = fim da faixa |
| `track_id` | texto |  | ID da faixa, ex.: V1, V2, A1. Omitido = escolha automática |
| `source_in` | número \| texto | `0.0` |  |
| `source_out` | número \| texto |  |  |
| `volume` | número |  | 1 = 100% |
| `fade_in` | número | `0` |  |
| `fade_out` | número | `0` |  |
| `on_overlap` | error \| new_track \| overwrite \| ripple |  | Se o lugar estiver ocupado: error (padrão), new_track (outra faixa), overwrite (substitui o trecho) ou ripple (empurra os próximos) |

### `trim_audio`

Recorta ou estende um áudio pelas bordas na timeline.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `new_start` | número \| texto |  |  |
| `new_end` | número \| texto |  |  |
| `ripple` | sim/não | `False` |  |

### `set_audio_volume`

Volume de um áudio ou do som original de um vídeo.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `volume` | número | **obrigatório** | 1 = 100%, 0 = mudo, 0.2 = música de fundo |

### `set_audio_fade`

Fade-in/out só do som.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `fade_in` | número |  |  |
| `fade_out` | número |  |  |

### `extract_audio`

Separa o som de um vídeo em um elemento de áudio próprio, sincronizado.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `clip_id` | texto | **obrigatório** | ID do elemento (veja get_timeline) |
| `mute_original` | sim/não | `True` | Silencia o som original do vídeo |
| `track_id` | texto |  | ID da faixa, ex.: V1, V2, A1. Omitido = escolha automática |

### `get_audio_waveform`

Forma de onda resumida (nível em dB por trecho) e lista de silêncios, prontos para delete_time_ranges quando clip_id é usado.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `asset_id` | texto |  |  |
| `clip_id` | texto |  | Usa o trecho do elemento; silêncios vêm no tempo da timeline |
| `points` | inteiro | `100` |  |
| `silence_db` | número | `-40` | Abaixo disto conta como silêncio |
| `min_silence` | número | `0.6` | Silêncio mínimo em segundos |

## Transcrição e legendas

### `start_transcription`

Transcreve fala em texto (Whisper, local) em segundo plano. Sem asset_id/clip_id, transcreve a timeline inteira. Responde na hora; acompanhe com get_transcription_status.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `asset_id` | texto |  | Mídia a transcrever |
| `clip_id` | texto |  | Ou só o trecho usado por um elemento |
| `model` | tiny \| base \| small \| medium \| large-v3-turbo |  | tiny = mais rápido; base = padrão; small = melhor, usa ~1 GB de RAM |
| `language` | texto |  | Ex.: pt, en, es. Omitido = detectar |
| `start` | número \| texto |  |  |
| `end` | número \| texto |  |  |
| `translate_to_english` | sim/não | `False` |  |
| `word_timestamps` | sim/não | `True` |  |
| `vocabulary` | texto |  | Nomes próprios, marcas e gírias que aparecem no vídeo, separados por vírgula. Melhora muito a escrita deles |

### `get_transcription_status`

Progresso, tempo decorrido, estimativa, uso de CPU/RAM, erros e as últimas falas reconhecidas.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `transcription_id` | texto |  | Omitido = a mais recente |

### `get_transcription_segment`

Falas em um intervalo de tempo (funciona também com a transcrição ainda em andamento). doubtful_words são palavras em que o reconhecimento ficou em dúvida: revise-as pelo contexto e corrija com correct_transcription.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `start` | número \| texto |  | Tempo na mídia transcrita |
| `end` | número \| texto |  |  |
| `transcription_id` | texto |  | Omitido = a mais recente |
| `first_segment` | inteiro |  | Ou navegue pelo número do segmento |
| `limit` | inteiro | `40` |  |
| `words` | sim/não | `False` | Incluir o tempo de cada palavra |

### `search_transcription`

Encontra uma palavra ou frase e devolve o tempo exato. Ignora acentos e maiúsculas.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `query` | texto | **obrigatório** |  |
| `transcription_id` | texto |  | Omitido = a mais recente |
| `limit` | inteiro | `20` |  |

### `export_subtitles`

Salva as legendas em arquivo SRT ou VTT.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `format` | srt \| vtt | `srt` |  |
| `transcription_id` | texto |  | Omitido = a mais recente |
| `output` | texto |  | Arquivo de destino. Omitido = Downloads |
| `source` | auto \| timeline \| transcription | `auto` | auto = as legendas da timeline, já corrigidas, se existirem; senão a transcrição |
| `timeline_time` | sim/não | `True` | Usar os tempos da timeline (para acompanhar o vídeo exportado) em vez dos da mídia original |

### `add_subtitles_to_timeline`

Cria legendas editáveis em uma faixa nova, sincronizadas mesmo com cortes e mudanças de velocidade. Revise a transcrição antes (get_transcription_segment + correct_transcription) ou depois (get_subtitles + correct_subtitles). preset='tiktok' destaca a palavra falada.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `transcription_id` | texto |  | Omitido = a mais recente |
| `clip_id` | texto |  | Só para este elemento |
| `max_chars_per_line` | inteiro |  | Omitido = o que couber na largura do vídeo |
| `max_lines` | inteiro | `2` |  |
| `preset` | texto |  | Modelo pronto: classica (Clássica); tiktok (TikTok (palavra em destaque)); caixa_palavra (Caixa na palavra); karaoke (Karaokê); revelar (Palavra por palavra); amarela (Amarela de cinema); caixa (Fundo escuro); neon (Neon); minimalista (Minimalista); digitando (Máquina de escrever) |
| `animation_in` | texto |  | none, fade, slide_left, slide_right, slide_up, slide_down, zoom, pop, rotate, typewriter |
| `animation_out` | texto |  | none, fade, slide_left, slide_right, slide_up, slide_down, zoom, pop, rotate, typewriter |
| `animation_duration` | número | `0.2` |  |
| `x` | número |  |  |
| `y` | número |  | Padrão: perto da base |
| `style` | objeto |  | Mesmos campos de update_text, ex.: {"color":"#ffff00","outline_width":4} |

### `import_subtitles`

Importa um arquivo SRT ou VTT como transcrição; depois use add_subtitles_to_timeline.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `path` | texto | **obrigatório** |  |
| `asset_id` | texto |  | Mídia a que os tempos se referem. Omitido = tempos da timeline |

### `correct_transcription`

Corrige palavras reconhecidas errado, sem perder o tempo de cada palavra. Fluxo: leia com get_transcription_segment, use o contexto (e capture_frame, se houver texto na tela) para descobrir o certo, e envie tudo de uma vez. Corrija só erros de reconhecimento; não reescreva o que a pessoa disse.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `edits` | lista |  |  |
| `replacements` | lista |  | Troca o termo em toda a transcrição E nas legendas da timeline |
| `transcription_id` | texto |  | Omitido = a mais recente |
| `whole_word` | sim/não | `True` |  |

### `get_subtitles`

Legendas que estão na timeline, com ID, tempo, texto e as palavras duvidosas. Use para revisar e depois correct_subtitles.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `track_id` | texto |  | ID da faixa, ex.: V1, V2, A1. Omitido = escolha automática |
| `start` | número \| texto |  |  |
| `end` | número \| texto |  |  |
| `limit` | inteiro | `120` |  |

### `correct_subtitles`

Corrige o texto de várias legendas da timeline em um único passo (um 'desfazer'), mantendo tempo, estilo e a sincronia do destaque de palavras.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `edits` | lista |  |  |
| `replacements` | lista |  | Troca o termo em todas as legendas |
| `track_id` | texto |  | ID da faixa, ex.: V1, V2, A1. Omitido = escolha automática |
| `whole_word` | sim/não | `True` |  |

## Capturas e exportação

### `run_ffmpeg`

COMANDO DIRETO DO FFMPEG, só se o usuário liberou nas Configurações. Use apenas para o que as outras ferramentas não fazem: o resultado é um arquivo novo, não uma edição que ele possa ajustar. Sem shell, rede, captura de tela/câmera nem substituição de arquivos.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `args` | lista | **obrigatório** | Argumentos do ffmpeg, um por item, SEM 'ffmpeg' e SEM o arquivo de saída. Use {asset_id} (com chaves) no lugar do caminho de uma mídia da biblioteca. Ex.: ['-i','{asset_1a2b}','-vf','minterpolate=fps=60','-c:a','copy'] |
| `output` | texto |  | Só o nome do arquivo, ex.: 'suave.mp4' ou 'quadro_%03d.png'. Omitido = só analisa (volumedetect, silencedetect...) e devolve o log |
| `save_to` | projeto \| downloads | `projeto` | Onde fica o arquivo |
| `import_result` | sim/não | `True` | Colocar o resultado na biblioteca |
| `name` | texto |  | Nome na biblioteca |

### `capture_frame`

Captura um quadro (como o espectador verá, com textos e efeitos) e devolve a imagem para você analisar.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `time` | número \| texto |  | Omitido = posição do cursor |
| `asset_id` | texto |  | Quadro de uma mídia original em vez da timeline montada |
| `width` | inteiro | `960` | Largura da imagem devolvida |
| `save` | sim/não | `True` | Salvar em tamanho cheio (PNG) no projeto |
| `add_to_library` | sim/não | `False` | Também adicionar à biblioteca de mídias |

### `get_contact_sheet`

Vários quadros igualmente espaçados em uma só imagem, com o tempo escrito em cada um. Ótimo para entender um vídeo ou revisar a edição.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `start` | número \| texto | `0.0` |  |
| `end` | número \| texto |  |  |
| `count` | inteiro | `9` |  |
| `asset_id` | texto |  | De uma mídia original em vez da timeline |

### `watch_media`

ASSISTE a um vídeo (do YouTube ou do PC), inteiro ou por partes: devolve os quadros com o tempo de cada um e as FALAS com os minutos. Comece pelo vídeo todo para entender; depois repita com start/end nos trechos interessantes; por fim corte com add_video_parts. Não altera a timeline.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `asset_id` | texto |  | Vídeo ou áudio da biblioteca |
| `path` | texto |  | Ou um arquivo do PC, que é importado (veja list_media_files) |
| `start` | número \| texto | `0.0` | Tempo dentro do vídeo original |
| `end` | número \| texto |  | Omitido = até o fim |
| `frames` | inteiro | `12` | Quadros espalhados pelo trecho; 0 = só as falas |
| `speech` | sim/não | `True` |  |
| `moments` | sim/não | `False` | Incluir trocas de cena e momentos de som forte (impactos, gritos, batidas), ótimos pontos de corte. Trecho de até 2 minutos |
| `accurate` | sim/não | `False` | Reouvir com o reconhecimento local em vez das legendas automáticas do YouTube |
| `language` | texto |  | Idioma da fala, ex.: 'pt'. Omitido = detectar |

### `remove_image_background`

TIRA O FUNDO de uma imagem (pessoa, bicho, objeto), no próprio computador. Cria uma mídia nova com transparência; a original não muda. Devolve o resultado sobre xadrez para você conferir. Depois use add_image_overlay com o asset_id.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `asset_id` | texto |  | Imagem da biblioteca, ou um vídeo junto com time |
| `path` | texto |  | Ou um arquivo de imagem do PC |
| `clip_id` | texto |  | Ou uma imagem que já está na timeline: é trocada no lugar |
| `time` | número \| texto |  | Só para vídeo: recorta o assunto do quadro nesse instante e cria uma imagem (figurinha) |
| `crop` | sim/não | `False` | Cortar as sobras transparentes em volta |
| `quality` | auto \| melhor \| leve | `auto` | auto escolhe pela memória livre |

### `get_video_thumbnail`

Miniatura pequena de uma mídia da biblioteca (mais rápida que capture_frame).

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `asset_id` | texto | **obrigatório** |  |
| `time` | número \| texto | `0.0` |  |

### `export_video`

Exporta a timeline em segundo plano e responde na hora com o job_id. Resolução e fps padrão são os do projeto. A edição pode continuar durante a exportação.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `output` | texto |  | Nome ou caminho completo. Omitido = pasta Downloads com o nome do projeto |
| `format` | mp4 \| mov \| mkv \| webm \| mp3 \| wav \| m4a | `mp4` | mp3/wav/m4a exportam só o som |
| `codec` | h264 \| h265 | `h264` |  |
| `width` | inteiro |  |  |
| `height` | inteiro |  |  |
| `fps` | número |  |  |
| `quality` | baixa \| media \| alta \| maxima | `alta` |  |
| `preset` | rapido \| equilibrado \| melhor | `equilibrado` | Velocidade x compressão |
| `hardware` | auto \| on \| off | `auto` | Placa de vídeo: auto usa se funcionar; off = CPU (melhor compressão, mais lento) |
| `crf` | inteiro |  | Qualidade exata, 0 a 51; substitui quality |
| `video_bitrate_kbps` | número |  |  |
| `audio` | sim/não | `True` |  |
| `audio_bitrate_kbps` | número |  |  |
| `start` | número \| texto |  |  |
| `end` | número \| texto |  |  |
| `overwrite` | sim/não | `False` |  |

### `get_export_status`

Progresso, quadros por segundo, tempo restante, uso de CPU/RAM e arquivo final da exportação.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `job_id` | texto |  | Omitido = a exportação mais recente |
| `wait_seconds` | número | `0` | Espera até este tempo pela conclusão antes de responder |

### `cancel_export`

Cancela a exportação em andamento e apaga o arquivo incompleto.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `job_id` | texto |  |  |

### `estimate_export`

Renderiza amostras reais da sua timeline neste PC e prevê o tempo e o tamanho do arquivo. Leva alguns segundos.

| Parâmetro | Tipo | Padrão | Descrição |
|---|---|---|---|
| `format` | mp4 \| mov \| mkv \| webm | `mp4` |  |
| `codec` | h264 \| h265 | `h264` |  |
| `width` | inteiro |  |  |
| `height` | inteiro |  |  |
| `fps` | número |  |  |
| `quality` | baixa \| media \| alta \| maxima | `alta` |  |
| `preset` | rapido \| equilibrado \| melhor | `equilibrado` |  |
| `hardware` | auto \| on \| off | `auto` | Placa de vídeo: auto usa se funcionar; off = CPU (melhor compressão, mais lento) |
