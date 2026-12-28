# AfirmePlay Ao Vivo: jogar sem internet

Código em `app/ao_vivo/`. Os resultados ficam nas tabelas `ao_vivo_*` do município, separados das avaliações.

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

## 4. Para colocar no ar

1. Rodar a migração `20261228_ao_vivo` (só cria tabelas).
2. Enviar o programa ao MinIO: bucket `ao-vivo` (privado), objeto `programa/AfirmePlay-AoVivo.zip`, com um único `.exe` e nenhum `.afirme`.
3. Definir `AO_VIVO_API_URL` com o endereço público da API, em `https`. Sem isso, `pacotes` responde 503: o programa não envia dados de alunos por endereço inseguro.
