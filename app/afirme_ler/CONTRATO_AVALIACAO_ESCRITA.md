# Afirme Ler — Contrato de API: Avaliação Escrita

Base path: `/afirme-reading/written-tests`

Este contrato cobre a criação da avaliação escrita, a definição das questões dela, a publicação, a
aplicação às turmas (com data de início), o PDF da prova (caderno de questões) e a geração dos
cartões-resposta. Leitura/correção dos cartões, lançamento de respostas e notificações **não existem
ainda** e virão em etapas futuras.

A avaliação escrita é **outra coisa** que a avaliação de fluência (`/afirme-reading/evaluations`).
Ela fica em tabelas próprias do município (`reading_written_test`, `reading_written_test_question` e
`reading_written_test_class`) e **não aparece no Afirme Play**.

As questões vêm do banco de questões do Afirme Ler (`/afirme-reading/questions`, ver
`CONTRATO_QUESTOES.md`): `multipleChoice`, `dictation` (ditado) e `text_production` (produção escrita),
de qualquer origem (`afirme_ler` ou `afirme_play`).

---

## Requisitos comuns

| Requisito | Detalhe |
|---|---|
| Auth | Header `Authorization: Bearer <JWT>` |
| Feature | Município com a feature `afirme_reading` no plano |
| Município | **Obrigatório** em todas as rotas. Vem do token; admin envia `X-City-ID` ou `X-City-Slug` |
| Content-Type | `application/json` em `POST` e `PUT` |
| Formato | JSON em camelCase; erros `{ "error": "mensagem em português" }` |

### Perfis

| Ação | Perfis |
|---|---|
| Listar e ver (`GET`, inclusive turmas e alunos da aplicação e o PDF da prova) | `admin`, `tecadm`, `professor`, `coordenador`, `diretor`, `aplicador` |
| Gerar, listar e baixar cartões-resposta | `admin`, `tecadm`, `professor`, `coordenador`, `diretor`, `aplicador` |
| Criar, editar, definir questões, publicar, excluir, aplicar e retirar turma | `admin`, `tecadm`, `professor`, `coordenador`, `diretor` (**sem** `aplicador`) |

Quem pode editar, definir questões, publicar, excluir, aplicar e retirar turma de **uma** avaliação:
quem criou, `admin` e `tecadm` (do município do contexto). Outros perfis de escrita recebem `403`.

Na listagem e no detalhe, todos os perfis acima veem todas as avaliações escritas do município.

### Regras

1. **Criação**: `title`, uma ou mais séries (`gradeIds`), escolas (`schoolIds`) e turmas (`classIds`).
   Toda turma tem que ser de uma das escolas **e** de uma das séries escolhidas. Ids que não existem = `400`.
   `subjectId` é **opcional**: se omitido, a prova fica em **Português** (resolvido pelo nome em
   `public.subject`). Se enviado, só aceita **Português** ou **Matemática** (pelo nome, não por ID fixo).
2. **Questões**: o frontend envia a lista **completa e ordenada**; ela substitui a anterior. Cada questão:
   - precisa estar visível ao usuário (mesmo escopo do banco de questões: `GLOBAL`, `CITY` do município,
     `PRIVATE` de quem envia);
   - tem que ter `question.subject_id` **igual** ao `subjectId` da avaliação;
   - **Português**: `multipleChoice`, `dictation` ou `text_production`; no máximo **19**;
   - **Matemática**: só `multipleChoice`; no máximo **19**; `dictation` e `text_production` são
     proibidos;
   - não pode repetir; `order` contínuo de 1 a N (sem buracos).
   - A série da questão **não** precisa ser uma das séries da avaliação.
3. **Publicação**:
   - **Português**: exatamente **19** questões, nesta ordem: posições **1 a 16** de `multipleChoice`,
     **17 e 18** de `dictation` (ditado) e **19** de `text_production` (bilhete).
   - **Matemática**: entre **16 e 19** questões, todas `multipleChoice` de Matemática, posições 1..N.
   Muda `status` para `publicada` e grava `publishedAt`.
4. Avaliação **publicada** não pode ter dados nem questões alterados, nem ser excluída (`400`).
   Trocar `subjectId` só em rascunho **e** sem questões vinculadas; senão `400`.
5. **Pontuação**: a de cada questão (`value`; vazio = `1`). `totalScore` = soma.
6. `status` da avaliação: `rascunho` (padrão) ou `publicada`. A aplicação **não** muda esse status;
   o andamento é por turma (seção 8).
7. **ICA / correção escrita / Acertos e Níveis (fonte escrita)**: só Português. Em Matemática essas
   rotas respondem `400` com `Não se aplica a avaliações de Matemática`. A correção objetiva/OMR
   funciona com a quantidade real de questões (16–19).

### Erros barrados antes da rota

| Situação | Status | Corpo |
|---|---|---|
| Sem token / token inválido | 401 ou 422 | Formato do Flask-JWT-Extended (`{"msg": "..."}`) |
| Perfil fora da lista da rota (ex.: `aplicador` em escrita) | 403 | `{"erro": "Acesso negado. Permissões insuficientes.", "role_required": [...], "user_role": "..."}` |
| Município sem a feature `afirme_reading` | 403 | `{"erro": "Plano insuficiente", "mensagem": "..."}` |
| Sem município no contexto | 400 | `{"erro": "Contexto de município obrigatório", "mensagem": "..."}` |

### Erros comuns das rotas

| Status | `error` |
|---|---|
| 400 | `Corpo da requisição inválido.` |
| 401 | `Usuário não encontrado.` |
| 403 | `Seu perfil não pode criar ou alterar avaliações escritas.` |
| 403 | `Você não tem permissão para alterar esta avaliação.` |
| 404 | `Avaliação escrita não encontrada.` |
| 500 | `Erro interno ao processar a solicitação.` |

---

## Objetos de resposta

### Item da listagem (resumo, sem questões)

```json
{
  "id": "6f2c1d0a-7b3e-4f5a-9c8d-1e2f3a4b5c6d",
  "title": "Avaliação escrita — 1º bimestre",
  "description": "Prova impressa",
  "status": "rascunho",
  "subjectId": "4d29b4f1-7bd7-42c0-84d5-111dc7025b90",
  "subjectName": "Língua Portuguesa",
  "minQuestions": 19,
  "maxQuestions": 19,
  "gradeIds": ["5600f4b8-af7e-429d-b03c-f7886c046b39"],
  "schoolIds": ["0b3e6a1c-2d4f-4b8a-9c1e-3f5a7b9d1e2f"],
  "classIds": ["7c9e1a3b-5d7f-4a2c-8e0b-2d4f6a8c0e1b"],
  "createdBy": { "id": "u-123", "name": "Maria Professora" },
  "createdAt": "2026-10-26T11:00:00",
  "updatedAt": "2026-10-26T11:05:00",
  "publishedAt": null,
  "totalQuestions": 19,
  "totalScore": 22.0,
  "questionsByType": { "multipleChoice": 16, "dictation": 2, "text_production": 1 },
  "appliedClassesCount": 1,
  "nextApplicationStart": "2026-11-12T08:00:00"
}
```

- `subjectId` / `subjectName`: disciplina da prova (`public.subject`).
- `minQuestions` / `maxQuestions`: Português = 19/19; Matemática = 16/19.
- `questionsByType` sempre traz as três chaves (com `0` quando não há).
- `totalQuestions` conta todas as questões da avaliação.
- `appliedClassesCount`: quantas turmas têm aplicação (qualquer status).
- `nextApplicationStart`: o início mais próximo entre as turmas que ainda **não começaram**
  (`agendada`), em hora local do fuso daquela turma; `null` se não houver.

### Detalhe

Todos os campos do resumo, mais:

```json
{
  "grades": [{ "id": "5600f4b8-af7e-429d-b03c-f7886c046b39", "name": "1º ano" }],
  "schools": [{ "id": "0b3e6a1c-2d4f-4b8a-9c1e-3f5a7b9d1e2f", "name": "Escola Municipal A" }],
  "classes": [
    {
      "id": "7c9e1a3b-5d7f-4a2c-8e0b-2d4f6a8c0e1b",
      "name": "1º A",
      "schoolId": "0b3e6a1c-2d4f-4b8a-9c1e-3f5a7b9d1e2f",
      "gradeId": "5600f4b8-af7e-429d-b03c-f7886c046b39"
    }
  ],
  "questions": [
    {
      "order": 1,
      "id": "8b0e6c1a-2f7d-4f0e-9b1c-3d5a7e9f1a2b",
      "type": "dictation",
      "text": "Escreva a palavra que o aplicador vai ditar.",
      "dictatedWord": "borboleta",
      "value": 1.0,
      "origin": "afirme_ler",
      "scopeType": "PRIVATE",
      "...": "demais campos do Objeto Questão (CONTRATO_QUESTOES.md)"
    }
  ]
}
```

- `questions` vem na ordem da prova (`order` de 1 a N). Cada item é o **Objeto Questão** do banco de
  questões do Afirme Ler mais `order`.
- O detalhe mostra todas as questões da avaliação, mesmo as que o usuário que consulta não veria no
  banco de questões (ex.: questão `PRIVATE` de quem montou a prova).
- Se uma questão foi excluída do banco depois de entrar na avaliação, ela aparece como
  `{ "id": "...", "order": 3, "missing": true }` e a avaliação não pode ser publicada até ser trocada.

---

## 1. Criar avaliação

`POST /afirme-reading/written-tests`

Cria em `rascunho`. `createdBy` vem do token.

### Corpo

| Campo | Tipo | Obrigatório | Regra |
|---|---|---|---|
| `title` | string | Sim | Não pode ser vazio; até 255 caracteres |
| `description` | string | Não | Texto livre |
| `subjectId` | string | Não | Id de `public.subject`. Se omitido → Português. Se enviado: só Português ou Matemática (pelo nome) |
| `gradeIds` | array de UUID | Sim | Ao menos uma série. Precisam existir |
| `schoolIds` | array de UUID | Sim | Ao menos uma escola do município. Precisam existir |
| `classIds` | array de UUID | Sim | Ao menos uma turma. Cada turma é de uma das escolas e de uma das séries |
| `questions` | array de `{ id, order }` | Não | Mesmas regras de `PUT /<id>/questions` |

Ids repetidos em `gradeIds`, `schoolIds` ou `classIds` são gravados uma vez só.

### Exemplo

```json
{
  "title": "Avaliação escrita — 1º bimestre",
  "description": "Prova impressa",
  "subjectId": "4d29b4f1-7bd7-42c0-84d5-111dc7025b90",
  "gradeIds": ["5600f4b8-af7e-429d-b03c-f7886c046b39"],
  "schoolIds": ["0b3e6a1c-2d4f-4b8a-9c1e-3f5a7b9d1e2f"],
  "classIds": ["7c9e1a3b-5d7f-4a2c-8e0b-2d4f6a8c0e1b"],
  "questions": [
    { "id": "8b0e6c1a-2f7d-4f0e-9b1c-3d5a7e9f1a2b", "order": 1 },
    { "id": "3f1c2a7e-8d4b-4c1e-9a55-0b7e2d9c6f10", "order": 2 }
  ]
}
```

### Resposta `201`

Detalhe da avaliação, com `status: "rascunho"` e `publishedAt: null`.

### Erros (`400`)

| `error` |
|---|
| `title é obrigatório.` / `title deve ter no máximo 255 caracteres.` / `description deve ser um texto.` |
| `Disciplina (subjectId) não encontrada.` / `Disciplina não suportada na avaliação escrita. Use Português ou Matemática.` |
| `Não foi possível encontrar a disciplina 'Português' em public.subject pelo nome. ...` (default do POST sem `subjectId`) |
| `Informe ao menos uma série em gradeIds.` / `Informe ao menos uma escola em schoolIds.` / `Informe ao menos uma turma em classIds.` |
| `gradeIds deve ser uma lista.` (idem `schoolIds`, `classIds`) |
| `gradeIds contém ID inválido: <valor>` (idem `schoolIds`, `classIds`) |
| `Série não encontrada: <id>.` / `Escola não encontrada: <id>.` / `Turma não encontrada: <id>.` |
| `A turma <nome> não pertence às escolas escolhidas.` |
| `A turma <nome> não pertence às séries escolhidas.` |
| Erros de `questions` (seção 6) |

---

## 2. Listar avaliações

`GET /afirme-reading/written-tests`

Mais recentes primeiro.

### Query params

| Param | Tipo | Padrão | Regra |
|---|---|---|---|
| `page` | int | `1` | Maior que zero |
| `per_page` | int | `10` | Maior que zero; máximo `100` (acima disso vira 100) |
| `status` | string | — | `rascunho` ou `publicada` |
| `subject_id` | string | — | Filtra pela disciplina da avaliação (`subjectId`) |
| `grade_id` | UUID | — | Avaliações que incluem essa série |
| `school_id` | UUID | — | Avaliações que incluem essa escola |
| `q` | string | — | Busca no título, sem diferenciar maiúsculas |

### Resposta `200`

Mesmo envelope da listagem de questões do Afirme Ler:

```json
{
  "data": [ { "...": "Item da listagem" } ],
  "pagination": {
    "page": 1,
    "per_page": 10,
    "total": 1,
    "pages": 1,
    "has_next": false,
    "has_prev": false,
    "next_num": null,
    "prev_num": null
  }
}
```

### Erros (`400`)

| `error` |
|---|
| `page deve ser um número inteiro.` / `page deve ser maior que zero.` (idem `per_page`) |
| `status inválido. Valores permitidos: rascunho, publicada.` |
| `grade_id deve ser um UUID.` / `school_id deve ser um UUID.` |

---

## 3. Ver avaliação

`GET /afirme-reading/written-tests/<id>`

### Resposta `200`

Detalhe da avaliação. `404` se não existir no município.

---

## 4. Editar avaliação

`PUT /afirme-reading/written-tests/<id>`

- Só em `rascunho`.
- Atualização **parcial** de `title`, `description`, `subjectId`, `gradeIds`, `schoolIds` e `classIds`.
  Campos ausentes ficam como estão. Outros campos são ignorados (as questões têm rota própria).
- Se qualquer um de `gradeIds`, `schoolIds` ou `classIds` vier, o escopo inteiro é revalidado
  (os ausentes entram com o valor atual).
- Trocar `subjectId` só é permitido se a avaliação **não tiver questões** vinculadas.

### Exemplo

```json
{
  "title": "Avaliação escrita — 1º bimestre (revisada)",
  "schoolIds": ["0b3e6a1c-2d4f-4b8a-9c1e-3f5a7b9d1e2f"],
  "classIds": ["7c9e1a3b-5d7f-4a2c-8e0b-2d4f6a8c0e1b"]
}
```

### Resposta `200`

Detalhe atualizado.

### Erros

Os `400` de escopo, título e disciplina da criação, mais:

| Status | `error` |
|---|---|
| 400 | `Avaliação publicada não pode ser alterada.` |
| 400 | `Não é possível trocar a disciplina enquanto houver questões vinculadas. Remova as questões antes de alterar subjectId.` |

---

## 5. Excluir avaliação

`DELETE /afirme-reading/written-tests/<id>`

Só em `rascunho`. Apaga a avaliação e a lista de questões dela (as questões do banco continuam).

### Resposta `200`

```json
{ "message": "Avaliação excluída com sucesso." }
```

### Erros

| Status | `error` |
|---|---|
| 400 | `Avaliação publicada não pode ser excluída.` |

---

## 6. Definir as questões

`PUT /afirme-reading/written-tests/<id>/questions`

Substitui a lista inteira. Só em `rascunho`. `[]` limpa a lista.

### Corpo

```json
{
  "questions": [
    { "id": "3f1c2a7e-8d4b-4c1e-9a55-0b7e2d9c6f10", "order": 1 },
    { "id": "8b0e6c1a-2f7d-4f0e-9b1c-3d5a7e9f1a2b", "order": 2 },
    { "id": "c4d2a9e7-1b3f-4a6c-8e0d-5f7b9a1c3e5d", "order": 3 }
  ]
}
```

- `order` é a posição na prova. Se não vier, vale a posição do item na lista (1, 2, 3…).
- Os `order` têm que ser únicos e ir de 1 a N (N = quantidade de questões), sem buracos.

### Resposta `200`

Detalhe atualizado, com `questions` na nova ordem.

### Erros (`400`)

| `error` |
|---|
| `questions é obrigatório.` / `questions deve ser uma lista de {id, order}.` |
| `A avaliação aceita no máximo 19 questões.` (Português) |
| `A prova de Matemática precisa ter entre 16 e 19 questões de múltipla escolha.` |
| `A prova de Matemática aceita apenas questões de múltipla escolha. Ditado e produção escrita não são permitidos.` |
| `A questão <id> é de outra disciplina. Todas as questões devem ser da mesma disciplina da avaliação.` |
| `Cada questão deve ser um objeto {id, order}.` / `Cada questão precisa de id.` |
| `Questão repetida na avaliação.` |
| `order deve ser um número inteiro.` |
| `Os valores de order devem ser únicos e de 1 a <N>.` |
| `Questão não encontrada ou sem acesso: <id>.` |
| `A questão <id> é do tipo <tipo>, que não é aceito na avaliação escrita. Tipos permitidos: multipleChoice, dictation e text_production.` |
| `Avaliação publicada não pode ser alterada.` |

---

## 7. Publicar

`POST /afirme-reading/written-tests/<id>/publish`

Sem corpo. Exige o padrão da disciplina da avaliação e que todas as questões ainda existam no banco:

- **Português**: exatamente 19 (1–16 múltipla escolha, 17–18 ditado, 19 bilhete).
- **Matemática**: entre 16 e 19, todas múltipla escolha de Matemática.

### Resposta `200`

Detalhe com `status: "publicada"` e `publishedAt` preenchido.

### Erros (`400`)

| `error` |
|---|
| `A avaliação precisa ter exatamente 19 questões para ser publicada (hoje tem <N>).` |
| `A prova de Matemática precisa ter entre 16 e 19 questões de múltipla escolha (hoje tem <N>).` |
| `A posição <n> precisa ser <tipo>. A prova tem 16 questões de múltipla escolha (1 a 16), 2 ditados (17 e 18) e 1 bilhete (19).` |
| `A prova de Matemática aceita apenas questões de múltipla escolha. Ditado e produção escrita não são permitidos.` |
| `A questão <id> é de outra disciplina. ...` |
| `A questão <id> não existe mais no banco de questões. Troque-a antes de publicar.` |
| `A questão <id> é do tipo <tipo>, que não é aceito na avaliação escrita. ...` |
| `A avaliação já está publicada.` |

---

## 8. Aplicação às turmas — regras

1. Só avaliação **publicada** pode ser aplicada.
2. Só turmas que estão em `classIds` da avaliação (definidas na criação).
3. `applicationStart` é obrigatório. `applicationEnd` é opcional; se vier, tem que ser **depois** do início.
4. Aplicar é **upsert por turma**: turma sem aplicação é criada; turma com aplicação que **ainda não
   começou** tem as datas substituídas (incluindo `applicationEnd`: se não vier, fica sem fim).
   Se a aplicação daquela turma **já começou**, o pedido inteiro é recusado (`400`).
5. Retirar turma só antes do início.
6. O pedido é **tudo ou nada**: se uma turma falhar, nenhuma é gravada.
7. Alunos: todos os alunos cuja **turma atual** é a turma aplicada (inclui quem está em subturma
   ADAP dessa turma). Nada é gravado por aluno: se o aluno mudar de turma, passa a aparecer na nova.

### Datas e fuso

Mesmo padrão da avaliação de fluência: a data/hora é guardada **local** (sem fuso) junto com o
`timezone` da aplicação.

- `timezone` opcional; padrão `America/Sao_Paulo`. Precisa ser um nome IANA válido (ex.: `America/Manaus`).
- `applicationStart`/`applicationEnd` em ISO 8601:
  - **sem offset** (`2026-11-12T08:00:00`): é a hora local do `timezone`;
  - **com offset ou `Z`** (`2026-11-12T11:00:00Z`): é convertido para a hora local do `timezone`.
- Nas respostas as datas vêm **sem offset** (hora local) + `timezone`. Segundos fracionários são descartados.
- Datas no passado são aceitas (a turma já entra como `em_andamento`).

### Status da turma (calculado na leitura, não gravado)

| `status` | Quando |
|---|---|
| `agendada` | Agora (no fuso da turma) é antes de `applicationStart` |
| `em_andamento` | A partir de `applicationStart` e antes de `applicationEnd` (ou sem `applicationEnd`) |
| `encerrada` | A partir de `applicationEnd` |
| `null` | Turma da avaliação sem aplicação (`applied: false`) |

### Objeto Turma da aplicação

```json
{
  "classId": "7c9e1a3b-5d7f-4a2c-8e0b-2d4f6a8c0e1b",
  "className": "1º A",
  "school": { "id": "0b3e6a1c-2d4f-4b8a-9c1e-3f5a7b9d1e2f", "name": "Escola Municipal A" },
  "grade": { "id": "5600f4b8-af7e-429d-b03c-f7886c046b39", "name": "1º ano" },
  "applied": true,
  "applicationStart": "2026-11-12T08:00:00",
  "applicationEnd": "2026-11-12T11:30:00",
  "timezone": "America/Sao_Paulo",
  "status": "agendada",
  "studentCount": 25
}
```

Sem aplicação: `applied: false` e `applicationStart`, `applicationEnd`, `timezone`, `status` = `null`
(`studentCount` continua preenchido).

---

## 9. Aplicar às turmas

`POST /afirme-reading/written-tests/<id>/apply`

### Corpo

| Campo | Tipo | Obrigatório | Regra |
|---|---|---|---|
| `classIds` | array de UUID | Sim | Ao menos uma; todas em `classIds` da avaliação |
| `applicationStart` | string ISO 8601 | Sim | Início da aplicação |
| `applicationEnd` | string ISO 8601 | Não | Depois do início |
| `timezone` | string | Não | Padrão `America/Sao_Paulo` |

```json
{
  "classIds": ["7c9e1a3b-5d7f-4a2c-8e0b-2d4f6a8c0e1b", "1d3f5b7a-9c2e-4f6a-8b0d-3e5f7a9c1b2d"],
  "applicationStart": "2026-11-12T08:00:00",
  "applicationEnd": "2026-11-12T11:30:00"
}
```

### Resposta `200`

As turmas enviadas, já com as datas e o status:

```json
{
  "writtenTestId": "6f2c1d0a-7b3e-4f5a-9c8d-1e2f3a4b5c6d",
  "classes": [ { "...": "Objeto Turma da aplicação" } ]
}
```

### Erros (`400`)

| `error` |
|---|
| `Só avaliação publicada pode ser aplicada.` |
| `Informe ao menos uma turma em classIds.` / `classIds deve ser uma lista.` / `classIds contém ID inválido: <valor>` |
| `A turma <nome> não faz parte desta avaliação.` |
| `applicationStart é obrigatório.` |
| `applicationStart deve ser uma data/hora ISO 8601 (ex.: 2026-11-03T08:00:00).` (idem `applicationEnd`) |
| `applicationEnd deve ser depois de applicationStart.` |
| `timezone inválido: <valor>.` |
| `A aplicação da turma <nome> já começou e não pode ser alterada.` |

---

## 10. Turmas da avaliação

`GET /afirme-reading/written-tests/<id>/classes`

Todas as turmas de `classIds` da avaliação, aplicadas ou não, na ordem de `classIds`.

### Resposta `200`

```json
{
  "writtenTestId": "6f2c1d0a-7b3e-4f5a-9c8d-1e2f3a4b5c6d",
  "classes": [ { "...": "Objeto Turma da aplicação" } ]
}
```

---

## 11. Alunos de uma turma aplicada

`GET /afirme-reading/written-tests/<id>/classes/<classId>/students`

Só para turma **aplicada**. Alunos em ordem alfabética.

### Resposta `200`

Objeto Turma da aplicação, mais `writtenTestId` e `students`:

```json
{
  "writtenTestId": "6f2c1d0a-7b3e-4f5a-9c8d-1e2f3a4b5c6d",
  "classId": "7c9e1a3b-5d7f-4a2c-8e0b-2d4f6a8c0e1b",
  "className": "1º A",
  "applied": true,
  "status": "agendada",
  "studentCount": 2,
  "students": [
    { "id": "st-1", "name": "Ana Souza", "registration": "2026001", "subturma": null },
    { "id": "st-2", "name": "Caio Lima", "registration": null,
      "subturma": { "id": "9e8d7c6b-5a4f-4e3d-8c2b-1a0f9e8d7c6b", "name": "ADAP 1" } }
  ],
  "...": "demais campos do Objeto Turma da aplicação"
}
```

`registration` é a matrícula (pode ser `null`). `subturma` é a subturma ADAP da turma, se houver.

### Erros

| Status | `error` |
|---|---|
| 400 | `A avaliação ainda não foi aplicada a esta turma.` |
| 404 | `Turma não encontrada nesta avaliação.` (turma fora de `classIds` ou id inválido) |

---

## 12. Retirar turma da aplicação

`DELETE /afirme-reading/written-tests/<id>/classes/<classId>`

Só antes do início da aplicação daquela turma. A turma continua na avaliação (`classIds`), só deixa de
estar aplicada.

### Resposta `200`

```json
{ "message": "Aplicação da turma retirada com sucesso." }
```

### Erros

| Status | `error` |
|---|---|
| 400 | `A aplicação desta turma já começou e não pode ser retirada.` |
| 404 | `Turma não encontrada nesta avaliação.` |
| 404 | `A avaliação não está aplicada a esta turma.` |

---

## 13. PDF da prova (caderno de questões)

`GET /afirme-reading/written-tests/<id>/pdf?mode=student|applicator`

Gera o caderno de questões na hora (A4) e devolve o arquivo. Não grava nada (nem no banco nem no
armazenamento); chamar de novo gera de novo, já com as questões atuais do banco de questões.

- `mode=student` (padrão): prova limpa, sem megafones, sem o emoji 📢 e **sem** o
  estímulo do ditado (palavra ou figura).
- `mode=applicator`: inclui o megafone oficial (SVG) nos campos marcados em
  `dictationMarks` (override da avaliação, se houver; senão o da questão) e o
  **estímulo do ditado** (palavra a ditar ou figura). A marca opcional `text`
  coloca o ícone no primeiro parágrafo do enunciado que não é comando. Parágrafo
  que começava com 📢 também recebe o SVG. No máximo um ícone por parágrafo.

Perfis: todos os do Afirme Ler, **inclusive `aplicador`** (quem imprime/aplica).

### Resposta `200`

- `Content-Type: application/pdf`
- `Content-Disposition: attachment; filename=prova_<titulo>.pdf` (aluno) ou
  `prova_<titulo>_aplicador.pdf` (aplicador).

No frontend, baixar como blob (a rota exige o header `Authorization`):

```ts
const res = await api.get(`/afirme-reading/written-tests/${id}/pdf?mode=applicator`, { responseType: "blob" });
```

### Conteúdo do PDF

- **Capa**: mesma capa Afirme da prova física institucional (`nova_capa.jpeg`), com logo Afirme
  Educacional no círculo central, título, série e rótulo "AVALIAÇÃO ESCRITA". Escola/turma na capa
  ficam em branco neste PDF genérico. Sem cabeçalho extra no caderno (a capa já identifica a prova).
- **Instruções**: marcar múltipla escolha no cartão-resposta (PDF separado); escrever ditado e bilhete
  nas linhas deste caderno.
- **Questões** na ordem da avaliação, numeradas de 1 a 19 (1 a 16 múltipla escolha, 17 e 18 ditado,
  19 bilhete), no visual da prova institucional (faixa "Questão N", tipografia 12pt, alternativas `(A)`):
  - O **título** da questão (campo `title`, muitas vezes usado como código de habilidade) aparece
    **ao lado** de "Questão N" na faixa roxa — não como título centralizado abaixo.
  - `multipleChoice`: enunciado (`formattedText`, ou `text` se vazio), texto de apoio
    (`secondStatement`), imagens (até 16,5×10 cm, centralizadas) e alternativas `(A)`, `(B)`, `(C)`…
    com texto e/ou imagem;
  - `dictation`: enunciado e **linha para o aluno escrever**. No modo aluno, **não** saem a
    palavra ditada nem a figura do estímulo. No modo aplicador, a palavra (`dictatedWord`)
    aparece num bloco “Palavra a ditar” e a figura permanece no enunciado;
  - `text_production`: comando e **área pautada (15 linhas)** para o bilhete.
- **Nunca** são impressos: gabarito, `isCorrect`, `formattedSolution`, `imageDescription`,
  pontuação. `dictatedWord` e a figura do ditado saem **somente** em `mode=applicator`.
- O cartão-resposta **não** entra neste PDF (continua na geração separada de cartões).
- Questão de múltipla escolha evita quebra entre páginas quando cabe; rodapé com página e data.

### Erros

| Status | `error` |
|---|---|
| 400 | `Só avaliação publicada pode gerar a prova.` |
| 400 | `A questão <id> (posição <n>) não existe mais no banco de questões. Não é possível gerar a prova.` |
| 400 | `A questão <id> é do tipo <tipo>, que não é aceito na avaliação escrita. Tipos permitidos: multipleChoice, dictation e text_production.` |
| 404 | `Avaliação escrita não encontrada.` |
| 500 | `Erro interno ao processar a solicitação.` (ex.: falha do gerador de PDF) |

Erros vêm em JSON (`{"error": "..."}`), não em PDF: com `responseType: "blob"`, ler o blob como texto
para mostrar a mensagem.

---

## 14. Cartões-resposta

Um PDF por aluno, empacotados num ZIP gerado em segundo plano (Celery) e guardado no armazenamento.
O fluxo é assíncrono: `POST` dispara (202), `GET` acompanha, `.../download` baixa quando `concluido`.

### Regras

1. Só avaliação **publicada** e só turmas **aplicadas** (seção 9). Sem turma aplicada = `400`.
2. Alunos: todos os da **turma atual** de cada turma aplicada (inclui subturma ADAP), como na seção 11.
3. Se já houver geração `pendente` ou `processando` que cubra a mesma turma (a mesma turma, ou "todas as
   turmas" de um lado ou do outro), responde `409`. Geração presa há mais de 30 minutos não bloqueia.
4. Cada geração é um registro novo; as anteriores continuam na lista e podem ser baixadas.

### O cartão (A4)

- 4 quadrados de referência nos cantos e QR em cada folha (mesmo padrão do cartão do socioeconômico).
- QR: `{"v":1,"student_id":"<12 primeiros caracteres>","written_test_id":"<12 primeiros>","p":"<folha>/<total>"}`.
- Cabeçalho (por aluno): título da avaliação, aluno, escola, série/turma, linhas de assinatura e data,
  "FOLHA n DE N".
- Instruções curtas e as questões **com o mesmo número da prova**, na ordem da avaliação:
  - `multipleChoice`: número + bolhas com as letras da questão (A até a última alternativa, máximo H);
  - `dictation`: número + linha para escrever a palavra (sem bolhas);
  - `text_production`: número + área pautada de 15 linhas (vai para a folha seguinte se não couber).
- Nunca são impressos: gabarito, palavra ditada, figura do ditado, pontuação.
- No ZIP: `municipio_<m>/escola_<e>/serie_<s>/turma_<t>/<aluno>_<serie>_<turma>_<8 do id>.pdf`
  (sem acentos; o sufixo do id separa homônimos).

### Objeto Geração

```json
{
  "id": "1b2c3d4e-5f60-4a7b-8c9d-0e1f2a3b4c5d",
  "writtenTestId": "6f2c1d0a-7b3e-4f5a-9c8d-1e2f3a4b5c6d",
  "classId": null,
  "className": null,
  "allClasses": true,
  "status": "concluido",
  "taskId": "0d8f5e2a-...",
  "totalStudents": 25,
  "generatedCount": 25,
  "errorMessage": null,
  "createdBy": "u-123",
  "createdAt": "2026-10-26T15:10:00",
  "startedAt": "2026-10-26T15:10:02",
  "finishedAt": "2026-10-26T15:10:40",
  "hasAnswerSheetMap": true,
  "zipAvailable": true,
  "downloadUrl": "/afirme-reading/written-tests/6f2c.../answer-sheets/1b2c.../download"
}
```

- `status`: `pendente` (na fila) → `processando` → `concluido` ou `erro`.
- `errorMessage` pode vir preenchido também em `concluido` (ex.: alguns alunos não gerados, ou o mapa do
  cartão não pôde ser extraído — os cartões continuam válidos para impressão).
- Datas em UTC, sem fuso.
- `hasAnswerSheetMap`: o mapa de coordenadas (bolhas e áreas de escrita) para a correção futura foi
  guardado. O mapa não é exposto pela API nesta etapa.

### 14.1 Gerar

`POST /afirme-reading/written-tests/<id>/answer-sheets`

Corpo opcional:

```json
{ "classId": "7c9e1a3b-5d7f-4a2c-8e0b-2d4f6a8c0e1b" }
```

Sem `classId` (ou corpo vazio): todas as turmas aplicadas.

Resposta `202`: Objeto Geração (`status: "pendente"`). Acompanhe pelo `GET`.

Erros:

| Status | `error` |
|---|---|
| 400 | `Só avaliação publicada pode gerar os cartões-resposta.` |
| 400 | `A avaliação ainda não foi aplicada a nenhuma turma.` |
| 400 | `A turma <nome> não está aplicada nesta avaliação.` / `classId inválido: <valor>` |
| 400 | `Nenhum aluno nas turmas aplicadas.` |
| 400 | `A questão <id> (posição <n>) não existe mais no banco de questões. Não é possível gerar os cartões-resposta.` |
| 400 | `Município do contexto não identificado.` |
| 404 | `Avaliação escrita não encontrada.` |
| 409 | `Já existe uma geração de cartões em andamento para esta avaliação/turma.` (o corpo traz também `run`, a geração em andamento) |

### 14.2 Listar gerações

`GET /afirme-reading/written-tests/<id>/answer-sheets`

```json
{
  "writtenTestId": "6f2c1d0a-7b3e-4f5a-9c8d-1e2f3a4b5c6d",
  "runs": [ { "...": "Objeto Geração" } ]
}
```

Mais recentes primeiro. Para acompanhar uma geração, consulte a cada poucos segundos até `concluido`/`erro`.

### 14.3 Baixar o ZIP

`GET /afirme-reading/written-tests/<id>/answer-sheets/<runId>/download`

Resposta `200`: `application/zip`, `Content-Disposition: attachment; filename=cartoes_<titulo>[_<turma>].zip`.
Baixar como blob (`responseType: "blob"`), como no PDF da prova.

| Status | `error` |
|---|---|
| 400 | `A geração ainda não foi concluída (status: <status>).` |
| 404 | `Geração de cartões não encontrada.` / `ZIP dos cartões não encontrado.` |

---

## Fluxo sugerido no frontend

1. `POST /written-tests` com título e escopo (séries → escolas → turmas).
2. Montar a prova com `GET /afirme-reading/questions?type=multipleChoice` (ou `dictation`,
   `text_production`) e enviar a lista com `PUT /written-tests/<id>/questions` a cada alteração.
3. Habilitar "Publicar" quando a prova tiver 16 múltipla escolha, 2 ditados e 1 bilhete
   (`totalQuestions === 19`, posições 1–16, 17–18 e 19); chamar `POST /written-tests/<id>/publish`.
4. Depois de publicada, os dados e as questões ficam só leitura.
5. Tela de aplicação: `GET /written-tests/<id>/classes`, escolher turmas e data, `POST /written-tests/<id>/apply`.
   Turmas `agendada` podem ser reaplicadas (nova data) ou retiradas; `em_andamento`/`encerrada` não.
6. Lista de alunos de uma turma: `GET /written-tests/<id>/classes/<classId>/students`.
7. Botão "Baixar prova (PDF)" em avaliação publicada: `GET /written-tests/<id>/pdf`.
8. Cartões-resposta (avaliação aplicada): `POST /written-tests/<id>/answer-sheets` (todas as turmas ou
   `classId`), acompanhar com `GET /written-tests/<id>/answer-sheets` e baixar o ZIP pelo `downloadUrl`.
