# Afirme Ler — Contrato de API: Banco de Questões

Base path: `/afirme-reading`

Este contrato cobre **somente** o cadastro de questões: criar, listar, ver e editar.
Avaliação/prova, adição de questões em avaliação, PDF, cartão-resposta e exclusão
de questão **não existem ainda** e virão em etapas futuras.

As questões ficam na mesma tabela do Afirme Play (`public.question`), com a coluna
`origin` indicando quem criou:

| `origin` | Quem criou | Visível no Afirme Ler | Visível no Afirme Play | Editável no Afirme Ler |
|---|---|---|---|---|
| `afirme_play` | Afirme Play | Sim (respeitando o escopo) | Sim | **Não** (somente leitura) |
| `afirme_ler` | Afirme Ler | Sim (respeitando o escopo) | **Não** | Sim (respeitando o escopo) |

---

## Requisitos comuns

| Requisito | Detalhe |
|---|---|
| Auth | Header `Authorization: Bearer <JWT>` |
| Feature | Município com a feature `afirme_reading` no plano |
| Município | Igual às demais rotas do Afirme Ler: vem do token; admin pode enviar `X-City-ID` ou `X-City-Slug` |
| Content-Type | `application/json` em `POST` e `PUT` |

### Perfis

| Ação | Perfis |
|---|---|
| Listar e ver (`GET`) | `admin`, `tecadm`, `professor`, `coordenador`, `diretor`, `aplicador` |
| Criar e editar (`POST`, `PUT`) | `admin`, `tecadm`, `professor`, `coordenador`, `diretor` (**sem** `aplicador`) |

### Escopo (visibilidade e edição)

Definido pelo perfil de quem cria, igual ao Afirme Play. O frontend **não** envia o escopo.

| Perfil de quem cria | `scopeType` gravado | Quem vê | Quem edita (se `origin = afirme_ler`) |
|---|---|---|---|
| `admin` | `GLOBAL` | Todos os municípios | Só `admin` |
| `tecadm` | `CITY` (município do token) | Usuários daquele município | `admin` e `tecadm` do mesmo município |
| `professor`, `coordenador`, `diretor` | `PRIVATE` | Só quem criou | `admin` e quem criou |

O município usado para `CITY` é o do contexto da requisição (token, ou header do admin). Admin sem
município no contexto vê `GLOBAL` e as próprias `PRIVATE`.

### Tipos de questão do Afirme Ler

A prova será aplicada no papel. O cartão-resposta é gerado em PDF separado (não junto ao caderno).
Nas questões de múltipla escolha o aluno marca no cartão; no ditado e na produção escrita (bilhete)
há linhas de escrita no próprio caderno da prova.

| `type` (canônico) | Aliases aceitos na entrada | Alternativas (`options`) | Gabarito (`correct_answer`) |
|---|---|---|---|
| `multipleChoice` (múltipla escolha) | `multiple_choice` | Obrigatórias: 2 a 8 | Letra da alternativa correta |
| `dictation` (ditado) | `ditado` | **Não pode** enviar | A palavra ditada (`dictatedWord`) |
| `text_production` (produção escrita, ex.: bilhete) | `producao_textual`, `produção textual`, `bilhete` | **Não pode** enviar | Nenhum (`null` no banco) |

Os aliases não diferenciam maiúsculas (`Ditado`, `Bilhete`…). O backend grava sempre o nome canônico.
Qualquer outro tipo (ex.: `essay`, `ligar_colunas`) é recusado.

### Regras por tipo

**`multipleChoice`**

1. De 2 a 8 alternativas (letras A a H), cada uma com texto ou imagem.
2. **Exatamente uma** alternativa com `isCorrect: true`.
3. O gabarito (`correct_answer` / `solution`) é calculado pelo backend e gravado como a **letra** da
   alternativa correta (`A`, `B`, `C`…), pela posição dela na lista. Vale na criação e na edição.
   O campo `solution` enviado pelo frontend é ignorado. `dictatedWord`, se vier, é ignorado.

**`dictation` (ditado)**

1. `text` é a instrução (ex.: "Escreva a palavra que o aplicador vai ditar").
2. `dictatedWord` é obrigatório: a palavra que o aplicador dita. É gravada em `correct_answer`, sem os
   espaços das pontas e sem mudar maiúsculas/minúsculas.
3. `dictatedWord` tem que ser **uma** palavra (sem espaços no meio) com no máximo 40 caracteres.
4. Sem alternativas: `options` ausente, `null` ou `[]`. Qualquer outro valor é erro.

**`text_production` (produção escrita)**

1. `text` é o comando da produção (ex.: "Escreva um bilhete…").
2. Sem alternativas (mesma regra do ditado) e sem gabarito: `correct_answer` fica `null` no banco.
3. `formattedSolution` (opcional) guarda os critérios de correção para o professor.

**Todos os tipos**

- Pontuação: `value`. Se não vier, grava `1`. Se vier, tem que ser número maior que zero.
- `subjectId`, `grade` e `educationStageId` seguem as mesmas regras (ver tabela do corpo).

### Formato de erro

Erros das rotas de questões:

```json
{ "error": "mensagem em português" }
```

Erros barrados **antes** da rota, pelos decorators compartilhados do backend, vêm em outro formato:

| Situação | Status | Corpo |
|---|---|---|
| Sem token / token inválido | 401 ou 422 | Formato do Flask-JWT-Extended (`{"msg": "..."}`) |
| Perfil fora da lista da rota | 403 | `{"erro": "Acesso negado. Permissões insuficientes.", "role_required": [...], "user_role": "..."}` |
| Município sem a feature `afirme_reading` | 403 | `{"erro": "Plano insuficiente", "mensagem": "..."}` |
| Sem município no contexto (não-admin) | 400 | `{"erro": "Contexto de município obrigatório", "mensagem": "..."}` |

---

## Objeto Questão (resposta)

Todas as rotas devolvem a questão neste formato (o mesmo do Afirme Play, mais `origin` e `scopeType`):

```json
{
  "id": "3f1c2a7e-8d4b-4c1e-9a55-0b7e2d9c6f10",
  "number": 1,
  "title": "",
  "description": "",
  "text": "Qual palavra começa com a mesma letra de BOLA?",
  "formattedText": "<p>Qual palavra começa com a mesma letra de BOLA?</p>",
  "secondStatement": "",
  "type": "multipleChoice",
  "alternatives": [
    { "id": "A", "text": "Dado", "isCorrect": false },
    { "id": "B", "text": "Casa", "isCorrect": false },
    { "id": "C", "text": "Bota", "isCorrect": true },
    { "id": "D", "text": "Pato", "isCorrect": false }
  ],
  "options": [
    { "id": "A", "text": "Dado", "isCorrect": false },
    { "id": "B", "text": "Casa", "isCorrect": false },
    { "id": "C", "text": "Bota", "isCorrect": true },
    { "id": "D", "text": "Pato", "isCorrect": false }
  ],
  "solution": "C",
  "correct_answer": "C",
  "formattedSolution": "",
  "skills": ["5a4946d7-0b4f-4e38-ab54-ecc349817fd5"],
  "difficulty": "Básico",
  "value": 1.0,
  "topics": [],
  "version": 1,
  "subject": { "id": "4d29b4f1-7bd7-42c0-84d5-111dc7025b90", "name": "Língua Portuguesa" },
  "grade": { "id": "5600f4b8-af7e-429d-b03c-f7886c046b39", "name": "1º ano" },
  "educationStage": null,
  "createdAt": "2026-10-23T11:00:00",
  "createdBy": { "id": "u-123", "name": "Maria Professora" },
  "updatedAt": "2026-10-23T11:00:00",
  "lastModifiedBy": null,
  "origin": "afirme_ler",
  "scopeType": "PRIVATE",
  "dictatedWord": null
}
```

Observações:

- `dictatedWord` é a palavra ditada (igual a `correct_answer`) quando `type = "dictation"`; nos outros
  tipos vem `null`.
- Em `dictation` e `text_production`, `alternatives` e `options` vêm `[]`. Em `text_production`,
  `correct_answer` e `solution` vêm `""` (o banco guarda `null`; o formatter do Play troca por `""`).
- `alternatives` e `options` são o mesmo array. Cada alternativa volta só com `id`, `text`, `isCorrect`
  e, se houver, `image` (`{ "id", "type", "width", "height", "minio_bucket", "minio_object_name", "imageUrl" }`,
  com `imageUrl = "/questions/<questionId>/images/<imageId>"`).
- Defaults do formatter do Play quando o campo está vazio no banco: `number` = `1`, `difficulty` = `"Médio"`,
  `type` = `"multipleChoice"`, `value` = `1`, textos = `""`.
- Imagens do enunciado e da solução ficam no HTML como `src="/questions/<questionId>/images/<imageId>"`.
  Essa rota do Play continua servindo a imagem também para questões do Afirme Ler.
- `skills` é um array, mas o backend guarda só **uma** habilidade (UUID de `public.skills`).

---

## 1. Criar questão

`POST /afirme-reading/questions`

Perfis: `admin`, `tecadm`, `professor`, `coordenador`, `diretor`.

### Corpo

Mesmo corpo do `POST /questions` do Afirme Play. `createdBy` **não** é enviado; vem do token.

| Campo | Tipo | Obrigatório | Regra |
|---|---|---|---|
| `text` | string | Sim | Enunciado simples. Não pode ser vazio |
| `formattedText` | string (HTML) | Não | Imagens em base64 (`data:image/...`) são enviadas ao MinIO |
| `secondStatement` | string | Não | Texto de apoio |
| `type` | string | Sim | `multipleChoice`, `dictation` ou `text_production` (ou os aliases da tabela de tipos; grava o nome canônico) |
| `subjectId` | string | Sim | Id de `public.subject`. Precisa existir |
| `grade` | string (UUID) ou `{ "id": "<uuid>" }` | Sim | Id de `public.grade`. Precisa existir |
| `educationStageId` | string (UUID) | Não | Id de `public.education_stage`. Se enviado, precisa existir. `""` vira `null` |
| `difficulty` | string | Não | Valores usados no Play: `Abaixo do Básico`, `Básico`, `Adequado`, `Avançado` |
| `skills` | string (UUID) ou array | Não | Se vier array, só o primeiro é gravado |
| `value` | number | Não | Maior que zero. Se não vier: `1` |
| `topics` | array | Não | Livre |
| `options` | array | Só em `multipleChoice` | `multipleChoice`: 2 a 8 alternativas, exatamente uma com `isCorrect: true`. `dictation` e `text_production`: não enviar (ou `null`/`[]`) |
| `dictatedWord` | string | Só em `dictation` | Uma palavra, sem espaços no meio, até 40 caracteres. Gravada em `correct_answer`. Ignorada nos outros tipos |
| `formattedSolution` | string (HTML) | Não | Resolução comentada. Em `text_production`: critérios de correção para o professor |
| `number`, `title`, `description`, `command`, `subtitle` | — | Não | Mesmos campos opcionais do Play |

Cada alternativa em `options`:

| Campo | Tipo | Regra |
|---|---|---|
| `id` | string | Opcional. Recomendado: a letra (`"A"`, `"B"`…) |
| `text` | string | Texto. Obrigatório se não houver `image` |
| `image` | string (data-URL/base64) ou objeto | Opcional. É enviada ao MinIO |
| `isCorrect` | boolean | `true` em exatamente uma. Precisa ser booleano (`true`/`false`, não `"true"`) |

### Exemplo (múltipla escolha)

```http
POST /afirme-reading/questions
Authorization: Bearer <JWT>
Content-Type: application/json
```

```json
{
  "text": "Qual palavra começa com a mesma letra de BOLA?",
  "formattedText": "<p>Qual palavra começa com a mesma letra de BOLA?</p>",
  "type": "multipleChoice",
  "subjectId": "4d29b4f1-7bd7-42c0-84d5-111dc7025b90",
  "grade": "5600f4b8-af7e-429d-b03c-f7886c046b39",
  "difficulty": "Básico",
  "skills": "5a4946d7-0b4f-4e38-ab54-ecc349817fd5",
  "options": [
    { "id": "A", "text": "Dado", "isCorrect": false },
    { "id": "B", "text": "Casa", "isCorrect": false },
    { "id": "C", "text": "Bota", "isCorrect": true },
    { "id": "D", "text": "Pato", "isCorrect": false }
  ]
}
```

Resposta `201`: Objeto Questão (seção acima), com `origin: "afirme_ler"`, `version: 1`,
`correct_answer: "C"`, `value: 1.0`.

### Exemplo (ditado)

```json
{
  "text": "Escreva a palavra que o aplicador vai ditar.",
  "type": "dictation",
  "subjectId": "4d29b4f1-7bd7-42c0-84d5-111dc7025b90",
  "grade": "5600f4b8-af7e-429d-b03c-f7886c046b39",
  "dictatedWord": "borboleta",
  "value": 1
}
```

Resposta `201` (trecho; os demais campos seguem o Objeto Questão):

```json
{
  "id": "8b0e6c1a-2f7d-4f0e-9b1c-3d5a7e9f1a2b",
  "text": "Escreva a palavra que o aplicador vai ditar.",
  "type": "dictation",
  "alternatives": [],
  "options": [],
  "solution": "borboleta",
  "correct_answer": "borboleta",
  "dictatedWord": "borboleta",
  "value": 1.0,
  "version": 1,
  "origin": "afirme_ler",
  "scopeType": "PRIVATE"
}
```

### Exemplo (produção escrita / bilhete)

```json
{
  "text": "Escreva um bilhete para a sua professora convidando-a para a festa da turma.",
  "type": "text_production",
  "subjectId": "4d29b4f1-7bd7-42c0-84d5-111dc7025b90",
  "grade": "5600f4b8-af7e-429d-b03c-f7886c046b39",
  "formattedSolution": "<p>Tem destinatário, mensagem, despedida e assinatura.</p>"
}
```

Resposta `201` (trecho):

```json
{
  "id": "c4d2a9e7-1b3f-4a6c-8e0d-5f7b9a1c3e5d",
  "text": "Escreva um bilhete para a sua professora convidando-a para a festa da turma.",
  "type": "text_production",
  "alternatives": [],
  "options": [],
  "solution": "",
  "correct_answer": "",
  "formattedSolution": "<p>Tem destinatário, mensagem, despedida e assinatura.</p>",
  "dictatedWord": null,
  "value": 1.0,
  "version": 1,
  "origin": "afirme_ler",
  "scopeType": "PRIVATE"
}
```

### Erros

| Status | `error` |
|---|---|
| 400 | `Corpo da requisição inválido.` |
| 400 | `text é obrigatório.` / `type é obrigatório.` / `subjectId é obrigatório.` / `grade é obrigatório.` |
| 400 | `grade deve ser o UUID de uma série.` / `educationStageId deve ser um UUID.` |
| 400 | `Tipo de questão inválido no Afirme Ler. Tipos permitidos: multipleChoice (múltipla escolha), dictation (ditado) e text_production (produção escrita).` |
| 400 | `dictatedWord é obrigatório para questões de ditado (dictation).` |
| 400 | `dictatedWord deve ser um texto.` |
| 400 | `dictatedWord deve ser uma única palavra, sem espaços.` |
| 400 | `dictatedWord deve ter no máximo 40 caracteres.` |
| 400 | `Questão de ditado (dictation) não tem alternativas. Não envie options.` |
| 400 | `Questão de produção escrita (text_production) não tem alternativas. Não envie options.` |
| 400 | `options é obrigatório e deve ser uma lista de alternativas.` (só `multipleChoice`) |
| 400 | `Informe pelo menos 2 alternativas.` / `Informe no máximo 8 alternativas (letras A a H).` |
| 400 | `A alternativa B deve ser um objeto.` / `A alternativa B precisa de texto ou imagem.` |
| 400 | `isCorrect da alternativa B deve ser true ou false.` |
| 400 | `Marque exatamente uma alternativa correta (isCorrect: true).` |
| 400 | `value deve ser um número maior que zero.` |
| 400 | `Disciplina (subjectId) não encontrada.` / `Série (grade) não encontrada.` / `Etapa de ensino (educationStageId) não encontrada.` |
| 400 | `Não foi possível identificar o município para criar conteúdo municipal.` (tecadm sem município) |
| 401 | `Usuário não encontrado.` |
| 403 | `Seu perfil não pode cadastrar ou editar questões.` (ex.: `aplicador`) |
| 500 | `Erro interno ao processar a solicitação.` |

---

## 2. Listar questões

`GET /afirme-reading/questions`

Perfis: `admin`, `tecadm`, `professor`, `coordenador`, `diretor`, `aplicador`.

Lista as questões **visíveis ao usuário** (escopo), das duas origens, mais recentes primeiro.

### Query params

| Param | Tipo | Padrão | Regra |
|---|---|---|---|
| `page` | int | `1` | Maior que zero |
| `per_page` | int | `10` | Maior que zero; máximo `100` (acima disso vira 100) |
| `type` | string | — | `multipleChoice` (ou `multiple_choice`) traz as duas grafias gravadas no banco. `dictation`/`ditado` e `text_production`/`producao_textual`/`produção textual`/`bilhete` filtram pelo nome canônico. Outros valores filtram exato |
| `subject_id` | string | — | Id da disciplina |
| `grade_id` | string (UUID) | — | Id da série |
| `difficulty` | string | — | Igualdade exata (ex.: `Básico`) |
| `origin` | string | — | `afirme_play` ou `afirme_ler` |
| `q` | string | — | Busca no enunciado (`text` e `formattedText`), sem diferenciar maiúsculas |

Observação: questões do Play de outros tipos (ex.: `ligar_colunas`) também aparecem se não houver filtro
de `type`. Para montar a prova do Afirme Ler, filtre por `type=multipleChoice`, `type=dictation` ou
`type=text_production`.

### Exemplo

```http
GET /afirme-reading/questions?page=1&per_page=10&type=multipleChoice&subject_id=4d29b4f1-7bd7-42c0-84d5-111dc7025b90&q=bola
Authorization: Bearer <JWT>
```

### Resposta `200`

Mesmo envelope do `GET /test/` do Afirme Play:

```json
{
  "data": [
    { "id": "3f1c2a7e-8d4b-4c1e-9a55-0b7e2d9c6f10", "text": "Qual palavra começa com a mesma letra de BOLA?", "origin": "afirme_ler", "scopeType": "PRIVATE", "...": "demais campos do Objeto Questão" },
    { "id": "da91cd03-645c-4895-9798-5d0124d7ae7f", "text": "2. Qual palavra começa com a mesma letra de BOLA?", "origin": "afirme_play", "scopeType": "GLOBAL", "...": "demais campos do Objeto Questão" }
  ],
  "pagination": {
    "page": 1,
    "per_page": 10,
    "total": 2,
    "pages": 1,
    "has_next": false,
    "has_prev": false,
    "next_num": null,
    "prev_num": null
  }
}
```

### Erros

| Status | `error` |
|---|---|
| 400 | `page deve ser um número inteiro.` / `page deve ser maior que zero.` |
| 400 | `per_page deve ser um número inteiro.` / `per_page deve ser maior que zero.` |
| 400 | `grade_id deve ser um UUID.` |
| 400 | `origin inválido. Valores permitidos: afirme_play, afirme_ler.` |
| 401 | `Usuário não encontrado.` |
| 500 | `Erro interno ao processar a solicitação.` |

---

## 3. Ver questão

`GET /afirme-reading/questions/<id>`

Perfis: `admin`, `tecadm`, `professor`, `coordenador`, `diretor`, `aplicador`.

Aplica o **mesmo filtro de escopo** da listagem: se a questão existe mas não é visível ao usuário,
a resposta é `404`.

### Resposta `200`

Objeto Questão.

### Erros

| Status | `error` |
|---|---|
| 401 | `Usuário não encontrado.` |
| 404 | `Questão não encontrada.` |
| 500 | `Erro interno ao processar a solicitação.` |

---

## 4. Editar questão

`PUT /afirme-reading/questions/<id>`

Perfis: `admin`, `tecadm`, `professor`, `coordenador`, `diretor`.

- Só questões com `origin = "afirme_ler"`. Questões do Afirme Play são somente leitura.
- Só quem tem permissão pelo escopo (tabela "Escopo" acima).
- Atualização **parcial**: envie só os campos que mudam (mesmos campos e regras da criação).
  Campos ausentes ficam como estão.
- Se `options` vier, substitui a lista inteira de alternativas.
- Tipo, alternativas e gabarito são **revalidados** no estado final, pelas regras do tipo final
  (mesmo sem enviar `options` ou `dictatedWord`):
  - final `multipleChoice`: usa `options` enviado ou as alternativas atuais; `correct_answer` é
    recalculado como letra. Vindo de `dictation`/`text_production` (sem alternativas), `options` é obrigatório;
  - final `dictation`: usa `dictatedWord` enviado ou, se a questão já era ditado, a palavra atual.
    Vindo de outro tipo, `dictatedWord` é obrigatório. As alternativas são limpas (`[]`);
  - final `text_production`: alternativas limpas (`[]`) e `correct_answer` = `null`.
- Trocar o tipo é permitido.
- `version` sobe 1 a cada edição. `lastModifiedBy` passa a ser o usuário do token.
- `scopeType`, `origin` e `createdBy` não mudam.

### Exemplo

```json
{
  "value": 2,
  "options": [
    { "id": "A", "text": "Dado", "isCorrect": false },
    { "id": "B", "text": "Bola", "isCorrect": true },
    { "id": "C", "text": "Bota", "isCorrect": false }
  ]
}
```

Trocar uma múltipla escolha por ditado:

```json
{ "type": "dictation", "dictatedWord": "sapato" }
```

### Resposta `200`

Objeto Questão atualizado (no primeiro exemplo `correct_answer: "B"`; no segundo `type: "dictation"`,
`options: []`, `correct_answer` e `dictatedWord` = `"sapato"`), com `version` incrementada.

### Erros

Todos os `400` da criação, mais:

| Status | `error` |
|---|---|
| 401 | `Usuário não encontrado.` |
| 403 | `Seu perfil não pode cadastrar ou editar questões.` |
| 403 | `Questões do Afirme Play são somente leitura no Afirme Ler.` |
| 403 | `Você não tem permissão para editar esta questão.` |
| 404 | `Questão não encontrada.` (não existe ou não é visível ao usuário) |
| 500 | `Erro interno ao processar a solicitação.` |

---

## 5. Megafones (`dictationMarks`)

Campo opcional na criação/edição e na resposta:

```json
{
  "dictationMarks": {
    "title": true,
    "statement": true,
    "support": false,
    "text": true,
    "images": [0],
    "options": ["A", "C"]
  }
}
```

- `title` / `statement` / `support` / `text`: booleanos (só `true` é persistido).
  `text` é opcional: o aplicador lê em voz alta o texto de leitura dentro do
  enunciado (versos, poema, palavra ou lista). Questões sem a chave continuam válidas.
- `images`: índices 0-based das imagens da questão.
- `options`: letras A–H das alternativas a destacar (só `multipleChoice`).
- Na avaliação escrita, `PUT /written-tests/<id>/questions` aceita override por item
  (`dictationMarks`) e a resposta traz `dictationMarksSource`: `question` | `assessment` | `none`.

## 6. Modelo e importação DOCX

### 6.1 Baixar modelo

`GET /afirme-reading/questions/import/template`

Query:

- `grade` / `gradeId` (obrigatório): UUID da série
- `subjectIds` (recomendado): `id1,id2,...` disciplinas do arquivo
- `subjectId` (opcional): atalho para 1 disciplina (também entra na lista; compat legado)
- `counts` (obrigatório no fluxo novo): `subjectId:qtd,subjectId:qtd` — qtd ≥ 1, soma ≤ 100
- `count` (opcional, legado): usado com `subjectId` único → convertido para `counts=subjectId:count`

Resposta: arquivo `.docx` com instruções, lista de disciplinas **por nome** (sem UUIDs),
3 exemplos (múltipla escolha, ditado, produção escrita) com marcadores `=== EXEMPLO ===` /
`=== FIM EXEMPLO ===` (**não são importados**) e blocos vazios `=== QUESTÃO ===` por disciplina
conforme `counts`. Metadados visíveis usam só nomes (Série, Disciplina) — sem `GradeId`/`SubjectId`.

### 6.2 Importar arquivo

`POST /afirme-reading/questions/import/docx` (multipart)

- `file`: `.docx`
- `commit`: `false` (prévia) ou `true` (grava)
- `grade` / `gradeId`: série obrigatória (prioridade sobre o DOCX)
- `subjectId`: default para blocos sem disciplina (útil com 1 disciplina)
- `subjectIds`: whitelist opcional das disciplinas permitidas neste arquivo
- `indexes`: lista opcional `1,2,3` (no commit; omitido = todas as válidas)
- `confirmation`: JSON `{ "questions": [{ "index": 1, "dictationMarks": {...} }] }`

Resolução de disciplina por bloco: `SubjectId` interno (se existir no arquivo) → nome
`Disciplina` → `subjectId` do formulário. O modelo gerado pelo sistema **não** inclui UUIDs
visíveis; a resolução padrão é pelo nome da disciplina + whitelist do formulário.
Se `subjectIds` for enviado, disciplina fora da lista vira erro **do item**
(a prévia/commit do request não cai).

Resposta de prévia: `{ mode: "preview", form?, summary, questions }`.
Resposta de commit: `{ mode: "commit", summary, questions, created, failed }`.

---

## Efeito no Afirme Play

Questões com `origin = "afirme_ler"`:

- não aparecem em `GET /questions/`, `GET /questions/batch`, `GET /questions/recent`, contadores de
  questões dos dashboards/estatísticas, nem no sorteio de questões de competições;
- respondem `404` em `GET /questions/<id>`, `PUT /questions/<id>`, `DELETE /questions/<id>` e
  `GET /questions/<id>/quantidade-respostas`, e são ignoradas em `DELETE /questions` (em massa);
- são recusadas em `POST /test`, `PUT /test/<id>` e `POST /competitions/<id>/questions`:

```json
{
  "error": "Questões do Afirme Ler não podem ser usadas no Afirme Play.",
  "question_ids": ["3f1c2a7e-8d4b-4c1e-9a55-0b7e2d9c6f10"]
}
```

(`question_ids` só nas rotas de `/test`.)

A rota de imagem `GET /questions/<id>/images/<imageId>` continua funcionando para as duas origens.
