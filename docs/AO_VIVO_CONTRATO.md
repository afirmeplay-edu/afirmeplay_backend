# AfirmePlay Ao Vivo

Código em `app/ao_vivo/`.

| Modo | Seções | Resultado |
|---|---|---|
| Sala offline (programa do professor) | 1 a 3 | Gravado nas tabelas `ao_vivo_*` do município, separado das avaliações |
| Equipes e individual no aparelho do professor | 4 | Não é gravado |
| Individual do aluno | 5 | Não é gravado |
| Sala online | 6 | Não é gravado; relatório CSV para baixar |

## 1. Conferir e baixar (login do Afirme Play)

`POST /ao-vivo/pacotes/conferir` e `POST /ao-vivo/pacotes` recebem o mesmo corpo:

```json
{"class_id": "uuid", "question_ids": ["uuid"], "validade_dias": 14, "somente_dados": false}
```

- `conferir` devolve `turma`, `alunos`, `questoes`, `tamanho_bytes`, `recusadas[{question_id, motivo}]` e `avisos[{question_id, aviso}]`. Não grava nada.
- `pacotes` devolve o ZIP com o programa e o `sala.afirme`. Com `somente_dados: true`, devolve só o `sala.afirme`, para quem já tem o programa.
- Se houver questão recusada, `pacotes` responde 422 com `recusadas`. Tire essas questões e tente de novo.
- Limites: 100 alunos, 100 questões, validade de 1 a 30 dias (padrão 14).
- Quem pode: professor nas suas turmas; diretor e coordenador na sua escola; tecadm e admin no município.

O jogo aceita múltipla escolha de Matemática e Língua Portuguesa, do 1º ao 9º ano, com 2 a 5 alternativas.

O `sala.afirme` contém nomes de alunos e o gabarito. Não serve para prova sigilosa.

## 2. Enviar resultado (programa do professor)

`POST /ao-vivo/resultados`, com o cabeçalho `X-Ao-Vivo-Token`. O endereço e a credencial estão em `envio.url` e `envio.token`, dentro do `sala.afirme`. O corpo é o arquivo de resultado gravado pelo programa.

| Resposta | Significado | O que o programa faz |
|---|---|---|
| 201 `recebida` | Partida nova gravada | Marca como enviada |
| 200 `atualizada` | Partida avançou desde o último envio | Marca como enviada |
| 200 `ja_recebida` | Repetição ou versão mais antiga | Marca como enviada |
| 401 | Credencial inválida | Não tenta de novo |
| 409, 5xx ou sem internet | Conflito ou falha passageira | Tenta de novo |
| 410 | Passaram 30 dias do vencimento do pacote | Não tenta de novo |
| 413, 422 | Arquivo grande demais ou diferente do pacote | Não tenta de novo |

A credencial só envia resultados daquele pacote. O servidor confere alunos, questões e acertos com a cópia guardada no banco e recalcula o placar.

## 3. Leituras da tela Desafio ao Vivo (login do Afirme Play)

Todas são `GET`, em páginas de 20, e mostram só o que a pessoa pode ver.

- `/ao-vivo/turmas`: turmas com escola, ano e número de alunos. `disponivel` é falso sem alunos ou com mais de 100.
- `/ao-vivo/questoes?disciplina=&ano=&dificuldade=&busca=&minhas=1&pagina=`: questões de múltipla escolha. Quando o jogo não consegue usar uma questão, `motivo` explica e `previa` vem nula.
- `/ao-vivo/partidas?class_id=&pagina=`: partidas recebidas.
- `/ao-vivo/partidas/<id>`: placar, respostas por aluno, acertos por questão e ausentes. Alunos com nomes iguais aparecem com a matrícula. Sem permissão, responde 404.

## 4. Equipes e individual do professor (login do Afirme Play)

`POST /ao-vivo/equipe/questoes` com `{"question_ids": ["uuid"]}`, até 100. Mesmos papéis da seção 1. Aluno recebe 403.

Responde 200 com `questoes` (completas, com `gabarito`, `explicacao` e imagens em base64), `recusadas[{question_id, motivo}]` e `avisos[{question_id, aviso}]`. Questão recusada não impede as outras. Não pede turma e não grava nada. A escolha das questões usa `GET /ao-vivo/questoes`.

A resposta contém o gabarito: não mostre nem guarde em tela de aluno.

## 5. Individual do aluno (login do aluno)

A partida fica no Redis por 4 horas. O gabarito só sai depois da resposta.

- `GET /ao-vivo/individual`: `ano`, `maximo`, `bingo` e `disciplinas[{nome, questoes}]`. `bingo` conta as questões com quatro alternativas. O total é aproximado: questão que o jogo não consegue mostrar é pulada no sorteio.
- `POST /ao-vivo/individual` com `{"disciplina": "Matemática", "quantidade": 10}`: responde 201 com `partida_id`, `ano`, `disciplina`, `total` e `expira_em_segundos`. Sem `disciplina`, mistura as duas. `quantidade` vai de 1 a 40 (padrão 10). `total` pode ser menor que o pedido. Com `"jogo": 11` a `15`, a partida é Bingo, Quiz Relâmpago, Duelo, Rumo ao Milhão ou Expedição: o bingo usa 9 questões de quatro alternativas; `segundos` vai de 5 a 300. A resposta traz também `jogo` e `estado`, a visão do aluno sem gabarito.
- `GET /ao-vivo/individual/<partida_id>`: estado atual da partida das modalidades 11 a 15. Se o tempo acabou, o bingo marca `tempoEsgotado` e as outras fecham a questão.
- `GET /ao-vivo/individual/<partida_id>/questoes/<numero>`: a questão, a partir de 1, sem gabarito, explicação ou ID. Vale para os jogos originais.
- `POST /ao-vivo/individual/<partida_id>/respostas` com `{"numero": 1, "resposta": "B"}`: devolve `numero`, `resposta`, `correta`, `gabarito` e `explicacao`. Se o tempo acabar, envie `"resposta": null`. Vale a primeira resposta: repetir devolve a mesma correção. Nas modalidades 11 a 15 o corpo é `{"indice", "letra"}` e, na Expedição, `"rota": "segura"` ou `"ousada"`. A resposta é o estado atualizado; fora o bingo, a correção já vem nele.
- `POST /ao-vivo/individual/<partida_id>/ajuda` com `{"indice"}`: no Rumo ao Milhão, elimina duas alternativas erradas e devolve o estado.
- `POST /ao-vivo/individual/<partida_id>/avancar` com `{"indice", "fase"}`: passa à próxima questão, ao sorteio do bingo ou ao resultado. 409 se a tela estiver atrasada.
- `POST /ao-vivo/individual/<partida_id>/sortear` com `{"n"}`: revela a próxima bola do bingo. `n` é o total já sorteado.

O sorteio usa questões globais e do município, do ano do aluno, que não estejam em nenhuma avaliação do município. Uma questão já vista no jogo ainda pode ser posta em prova depois.

| Resposta | Significado |
|---|---|
| 400 | Pedido inválido. Não gasta a tentativa |
| 404 | Partida encerrada ou de outro aluno; ou aluno sem cadastro ativo |
| 422 | Sem questões para o ano; ou, ao abrir a questão, ela não pôde ser mostrada: siga para a próxima |
| 503 | Redis fora do ar |

## 6. Sala online

O professor conduz e cada aluno joga no próprio aparelho. Tudo roda no próprio backend Flask. A API confere login, turma e questões e entrega uma credencial que vale só para aquela sala. O estado da partida fica no Redis, compartilhado pelos workers.

### Abrir e entrar (API, com o login do Afirme Play)

- `POST /ao-vivo/salas` (mesmos papéis da seção 1): responde 201 com `codigo`, `token`, `url`, `titulo`, `fase`, `expira_em_segundos`, `turma`, `alunos`, `questoes` e `avisos`.

```json
{"class_id": "uuid", "question_ids": ["uuid"], "titulo": "Desafio do 5º A", "segundos": 30, "jogo": 0, "duracao_jogo": 25, "valor_estrela": 10}
```

  Só `class_id` e `question_ids` (1 a 40) são obrigatórios. `segundos`: 5 a 300. `jogo`: -1 (quiz clássico, padrão), 0 a 10 na ordem de `JOGOS` em `app/ao_vivo/rodadas.py`, ou 11 a 15 (Bingo dos Descritores, Quiz Relâmpago, Duelo de Saberes, Rumo ao Milhão, Expedição do Saber). `duracao_jogo`: 10 a 120. `valor_estrela`: 5, 10, 15 ou 20. O bingo exige exatamente 9 questões, cada uma com 4 alternativas. `por_pessoa` (1 a 40) vale só no Rumo ao Milhão; se o professor não informar, a sala usa o máximo possível na hora de começar.
- `GET /ao-vivo/salas`: `{"sala": null}` ou a sala aberta da pessoa, com `codigo`, `token` e `url`. Serve para voltar depois de atualizar a página.
- `POST /ao-vivo/salas/entrar` (aluno) com `{"codigo": "123456"}`: devolve `codigo`, `token`, `url`, `nome` e `titulo`. Entrar de novo devolve o mesmo lugar, com os mesmos pontos, mesmo com a partida em andamento.

| Resposta | Significado |
|---|---|
| 400 | Pedido inválido, ou a partida começou antes de o aluno entrar |
| 404 | Turma sem permissão; ou código errado ou de sala de outra turma |
| 409 | O professor já tem uma sala aberta (`codigo`). Use `GET /ao-vivo/salas` |
| 422 | Há questões em `recusadas`, turma sem alunos ou com mais de 100 |
| 503 | Redis fora do ar ou limite de salas atingido |

### Jogar (em `url`, que é `<API>/ao-vivo/sala`)

Cabeçalho `X-Painel: <token>` para o professor ou `X-Jogador: <token>` para o aluno. Não envie o login do Afirme Play. Os caminhos abaixo são relativos a `url`, e o estado é o mesmo de `docs/ao_vivo_frontend/web/app.js`.

- `GET /api/acompanhamento?sala=<codigo>`: fica aberto e envia um JSON por linha: o estado completo da sala; `{"contador": n}` (respostas recebidas, só para o professor); `{"pulso": ms}` a cada 7 s; ou `{"saiu": true}` (sala encerrada ou aluno removido). Sem nada por 19 s, reconecte. Leia com `fetch`, porque `EventSource` não envia cabeçalhos. 403 e 404 encerram o acesso; 429 e 503 pedem nova tentativa.
- `POST /api/responder` (aluno): `{"codigo", "indice", "letra"}`. Na Expedição, envie também `"rota": "segura"` ou `"ousada"`. Vale a primeira resposta.
- `POST /api/ajuda` (aluno, Rumo ao Milhão): `{"codigo", "indice"}`. Elimina duas alternativas erradas, uma vez por partida. Devolve `eliminadas`.
- `POST /api/jogar` (aluno que acertou, jogos 0 a 10): `{"codigo", "indice", "rev", "a", ...}`, com `rev` = `minhaVez.revisao`.
- `POST /api/controle` (professor): `{"codigo", "acao", "indice", "fase"}`, com `indice` e `fase` do estado atual. Ações: `avancar` (no Milhão, pode levar `porPessoa`), `fechar`, `jogo`, `encerrarJogo`, `finalizar`, `remover` (com o `token` do participante listado em `participantes`, só na espera), `maisTempo` (bingo, depois que o tempo acaba), `sortear` (bingo, com `n` igual às bolas já sorteadas) e `descartar`. 409 indica que a sala já mudou.
- `GET /api/relatorio?sala=<codigo>` (professor): CSV, a partir da primeira correção (no bingo, no fim do sorteio).
- `GET /api/imagem/<id>`: imagens das questões.

Fases dos jogos 0 a 10: `espera` → `pergunta` → `correcao` → `jogo` (se houver) → próxima `pergunta` ou `final`. Nas modalidades 11 a 15 não há fase `jogo`. O bingo vai de `pergunta` A a I, sem correção no meio; o tempo esgotado marca `tempoEsgotado` e mantém a questão. Depois da questão I vem `sorteio` e então `final`. As demais fecham em `correcao` a cada questão. `gabarito` e `explicacao` vêm nulos até a correção. No bingo, a cartela e o placar não revelam acertos antes do fim; o gabarito de cada bola sai em `correcaoBola`. As imagens das questões são endereços prontos para `<img src>`.

A sala fecha após 4 horas. Se houver partida em andamento, o prazo é estendido em até 1 hora. Também fecha após 1 hora sem o professor. Reiniciar o backend não apaga as salas: os aparelhos reconectam e continuam de onde estavam.

### Monitoramento

`GET /ao-vivo/metricas` (admin) devolve salas ativas, partidas em andamento, conexões, jogadores conectados, respostas, tempos médios, erros por categoria, recusas, reconexões e duração média das partidas.

Problemas de desempenho e falhas vão para o grupo do Telegram já configurado (`TELEGRAM_ALERT_ENABLED`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_GROUP_ID`), no máximo um alerta por tipo a cada 10 minutos. Os limites são as variáveis `AO_VIVO_ALERTA_*` de `.env.example`.

Testes: `python -m pytest tests/test_ao_vivo_motor.py tests/test_ao_vivo_salas.py` (precisam de `redis-server` ou de `AO_VIVO_TESTE_REDIS_URL`). Carga: `python tests/carga/carga_ao_vivo.py --jogadores 100 300 600 --espalhar 3`.

## 7. Para colocar no ar

1. Rodar a migração `20261228_ao_vivo` (só cria tabelas).
2. Enviar o programa ao MinIO: bucket `ao-vivo` (privado), objeto `programa/AfirmePlay-AoVivo.zip`, com um único `.exe` e nenhum `.afirme`.
3. O download do pacote monta `envio.url` com o Host do município: em homologação e produção, `https://<município>/api/ao-vivo/resultados`; no desenvolvimento local, `http://<host local>/ao-vivo/resultados`. Host que não seja o do município autenticado, ou Host local em homologação e produção, faz `pacotes` responder 503. A sala online continua usando `PUBLIC_API_BASE_URL`.

As seções 4 e 5 não dependem desses passos: usam só o banco, o MinIO e o Redis (`REDIS_URL`) já configurados.

### Sala online

Não há contêiner novo. O backend sobe com `gunicorn -c gunicorn.conf.py run:app` (4 workers gthread, 320 threads cada). Cada worker aceita até 264 conexões da sala, 16 ações da sala ao mesmo tempo e 3 pedidos REST ao mesmo tempo.

O Nginx atual precisa repassar a resposta contínua sem acumular. O backend envia `X-Accel-Buffering: no` e um pulso a cada 7 s. Se o Nginx ignorar esse cabeçalho ou tiver `proxy_read_timeout` menor que 10 s, ajuste o trecho da API:

```nginx
proxy_http_version 1.1;
proxy_buffering off;
proxy_read_timeout 60s;
```

## 8. Fontes para o frontend

`docs/ao_vivo_frontend/` guarda os fontes originais das telas, para levar ao repositório do frontend. O backend não usa nada dali, e a pasta não entra na imagem Docker.

| Caminho | Para que serve |
|---|---|
| `catalogo/fontes/`, `catalogo/gerar.mjs` | Página dos onze jogos (equipes e individual). `node gerar.mjs` cria `catalogo/dist/jogos.html`, sem questões |
| `web/app.js`, `web/estilo.css`, `web/index.html` | Telas da sala online, do professor e do aluno |
| `web/arena.js`, `web/efeitos.js` | Desenho das jogadas e sons da sala. Gerados por `node arena.mjs` a partir de `catalogo/fontes/` e `catalogo/projecao.js` |
| `catalogo/fontes/arte/`, `catalogo/fontes/sons/` | Capas, logo, fontes e sons. `app.js` pede `/capas.webp`, `/novos.webp` e `/torcida.wav` (`sons/cheer.wav`) |
| `qrcode/` | Gerador de QR Code (MIT) |

São os arquivos originais, ainda sem as adaptações para a API. As licenças estão em `qrcode/MIT-qrcode.txt` e `catalogo/fontes/arte/OFL.txt` (Nunito); mantenha-as junto ao copiar.
