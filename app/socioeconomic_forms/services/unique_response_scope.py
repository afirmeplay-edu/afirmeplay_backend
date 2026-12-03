# -*- coding: utf-8 -*-
"""
Seleção de uma resposta por aluno no escopo multi-formulário.

Regra (Etapa 1 / reaproveitada na Etapa 2):
- Considera apenas FormResponse com status='completed'
- Se o mesmo aluno (student.id) tiver mais de uma resposta no escopo,
  permanece a concluída mais recente (completed_at → updated_at → started_at).

Usado pelo Dashboard e por Resultados no modo "Todos (agregado)".
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


ScopeRow = Tuple[Any, Any, Any, Any, Any, Any, Any]


def normalize_option_text(value: Any) -> str:
    """Normaliza texto de opção (casefold + trim + espaços colapsados)."""
    if value is None:
        return ""
    return " ".join(str(value).strip().casefold().split())


def answer_equals(actual: Any, expected: Any) -> bool:
    return normalize_option_text(actual) == normalize_option_text(expected)


def answer_not_equals(actual: Any, expected: Any) -> bool:
    norm = normalize_option_text(actual)
    if not norm:
        return False
    return norm != normalize_option_text(expected)


def extract_index_answer(
    responses_data: Optional[dict],
    mapping: Dict[str, Any],
    *,
    use_legacy: bool = False,
) -> Any:
    """
    Lê a resposta do índice.
    Fallback legado só com use_legacy=True (formulário sem a chave SAEB no template).
    Vazio/nulo na chave aplicável NÃO redireciona para outra pergunta.
    """
    if not responses_data:
        return None
    primary = responses_data.get(mapping["key"])
    if primary is not None and str(primary).strip() != "":
        return primary
    if not use_legacy:
        return None
    for legacy in mapping.get("legacy_keys") or ():
        legacy_val = responses_data.get(legacy)
        if legacy_val is not None and str(legacy_val).strip() != "":
            return legacy_val
    return None


def matches_index_rule(answer: Any, mapping: Dict[str, Any]) -> bool:
    if answer is None or str(answer).strip() == "":
        return False
    if "equals" in mapping:
        return answer_equals(answer, mapping["equals"])
    if "positive_if_not" in mapping:
        return answer_not_equals(answer, mapping["positive_if_not"])
    return False


def form_has_answer_key(answer_keys: Optional[Iterable[str]], key: str) -> bool:
    if not answer_keys:
        return False
    return str(key) in {str(k) for k in answer_keys}


def _ts(value: Optional[datetime]) -> datetime:
    if value is None:
        return datetime.min
    if getattr(value, "tzinfo", None) is not None:
        try:
            return value.replace(tzinfo=None)
        except Exception:
            return datetime.min
    return value


def response_recency_key(response: Any) -> Tuple[datetime, datetime, datetime, str]:
    """Chave de ordenação: mais recente primeiro quando usada com max()."""
    return (
        _ts(getattr(response, "completed_at", None)),
        _ts(getattr(response, "updated_at", None)),
        _ts(getattr(response, "started_at", None)),
        str(getattr(response, "id", "") or ""),
    )


def student_key_from_row(row: ScopeRow) -> str:
    _response, user, student, *_rest = row
    if student is not None and getattr(student, "id", None):
        return str(student.id)
    return f"user:{getattr(user, 'id', '')}"


def pick_latest_unique_by_student(rows: Iterable[ScopeRow]) -> List[ScopeRow]:
    """
    Mantém uma linha por aluno: a FormResponse completed mais recente.
    """
    best: Dict[str, ScopeRow] = {}
    for row in rows:
        key = student_key_from_row(row)
        prev = best.get(key)
        if prev is None or response_recency_key(row[0]) > response_recency_key(prev[0]):
            best[key] = row
    return list(best.values())


def collect_scope_rows(forms: Sequence[Any], filters: Optional[dict] = None) -> Dict[str, Any]:
    """
    Coleta respostas completed dos formulários no escopo e deduplica por aluno.

    Returns:
        {
          rows_all, rows_unique,
          total_respostas, total_alunos,
          per_form_counts: {form_id: n}
        }
    """
    from app.socioeconomic_forms.services.results_service import ResultsService

    rows_all: List[ScopeRow] = []
    per_form_counts: Dict[str, int] = {}
    for form in forms:
        form_rows = ResultsService._build_base_query(form.id, filters).all()
        per_form_counts[str(form.id)] = len(form_rows)
        rows_all.extend(form_rows)

    rows_unique = pick_latest_unique_by_student(rows_all)
    return {
        "rows_all": rows_all,
        "rows_unique": rows_unique,
        "total_respostas": len(rows_all),
        "total_alunos": len(rows_unique),
        "per_form_counts": per_form_counts,
    }
