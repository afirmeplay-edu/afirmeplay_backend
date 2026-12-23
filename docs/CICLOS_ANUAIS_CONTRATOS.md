# Ciclos anuais — contratos de frontend e mobile

O frontend web não está neste repositório. Estes contratos precisam ser adotados pelo painel e pelo aplicativo.

## Aplicar prova

`POST /test/<test_id>/apply`

```json
{
  "year": 2027,
  "timezone": "America/Sao_Paulo",
  "sync_configured_classes": true,
  "classes": [{"class_id": "...", "application": "...", "expiration": "..."}]
}
```

- Sem `year`/`ano`, o backend usa o ano corrente no momento da aplicação, não `Test.created_at`.
- A resposta inclui `application_id`, `year` e `application_created`.
- Reaplicar no mesmo ano reutiliza o ciclo. Outro ano cria ciclo novo.

`GET /test/<test_id>/applications` devolve `suggested_year`, aplicações existentes e se o ano sugerido já possui ciclo.

## Exclusão

- `DELETE /test/<test_id>/applications/<application_id>` exclui só o ciclo.
- `DELETE /test/<test_id>?confirm=true` exclui o instrumento e todos os ciclos. Sem confirmação, a API responde 400.

## Relatórios

Enviar `ano=2027` ou `application_id`. Com mais de um ciclo e sem ano, a API responde 400.

As rotas de opções de filtro também leem `ano`. Com o ano informado, a lista de avaliações, gabaritos, escolas, séries e turmas fica restrita às aplicações daquele ano letivo.

`avaliacao=all` agrega somente as aplicações do ano informado.

Na evolução, cada ponto traz `application_id`, `test_id` e `year`. O `id` do ponto passa a ser o `application_id`.

Mapa de questões, boletim do aluno, tempo de prova, evolução por aluno e INSE x avaliação também recortam o cálculo pelo `ano`.

O comparativo (`POST /test/compare`, `/test/compare-groups`, exportação e `/test/student/<student_id>/compare`) aceita em `test_ids` o `id` do ciclo devolvido por `/evaluation-results/evolucao/avaliacoes` ou o `test_id` da prova. Quando o ponto é um ciclo, esse ciclo prevalece sobre o `ano` da requisição.

No relatório unificado, `ano` continua sendo o ano da leitura. O ano letivo vai em `ano_letivo`.

Formulários socioeconômicos e PNEERQ usam o ano do primeiro envio do formulário (`form_recipients.sent_at`) e, sem envio, o ano de criação. `print_cover_year` não é usado.

## Mobile

Incluir `application_id` em:

- `student_test_links`
- start-session
- envio e sincronização de respostas

Cliente antigo só com `test_id`: o backend resolve a aplicação vigente pela janela do `ClassTest` da turma. Se houver mais de uma janela válida, responde 409 e registra log. Consultas históricas e administrativas exigem ciclo ou ano.

Descontinuação: depois que os aplicativos em campo enviarem `application_id`, o fallback por `test_id` deixa de ser aceito. Até lá o fallback permanece apenas quando a resolução não for ambígua.

## Cartão-resposta

- `GET /answer-sheets/gabaritos/<gabarito_id>/applications` ainda não é obrigatório; o ciclo é resolvido por `ano` ou `application_id`.
- `DELETE /answer-sheets/gabaritos/<gabarito_id>/applications/<application_id>` exclui só o ciclo do cartão.
- `DELETE` do gabarito completo exige `confirm=true`.
- ZIP, QR e ID-Grid passam a ficar no caminho do ciclo: `gabaritos/<gabarito_id>/<application_id>/cartoes.zip`.

## Afirme Ler

Não usa `TestApplication`. O ciclo continua sendo `reading_evaluation.id`.
