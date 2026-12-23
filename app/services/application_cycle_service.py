# -*- coding: utf-8 -*-
"""Resolução e persistência de ciclos anuais de prova e cartão-resposta.

O ano pertence à aplicação, nunca a Test.created_at. Relatórios e operações
administrativas exigem ciclo explícito quando há mais de uma aplicação.
Clientes antigos que enviam só test_id resolvem a aplicação vigente; se houver
mais de uma possibilidade válida, a resolução é ambígua e falha.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy import or_
from sqlalchemy.exc import SQLAlchemyError

from app import db

logger = logging.getLogger(__name__)

COMPLETED_SESSION_STATUSES = ("finalizada", "expirada", "corrigida", "revisada")
MIN_YEAR = 2000
MAX_YEAR = 2100


class CycleResolutionError(Exception):
    """Falha explícita ao resolver o ciclo. ``status`` é o HTTP sugerido."""

    def __init__(self, message: str, status: int = 400, payload: Optional[dict] = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.payload = payload or {"error": message}


def suggested_year(now: Optional[datetime] = None) -> int:
    """Ano letivo sugerido no momento da aplicação (fuso America/Sao_Paulo)."""
    if now is not None:
        return int(now.year)
    try:
        import pytz

        return int(datetime.now(pytz.timezone("America/Sao_Paulo")).year)
    except Exception:
        return int(datetime.now().year)


def parse_year(raw: Any) -> Optional[int]:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text.lower() in {"all", "todos", "null", "none"}:
        return None
    try:
        year = int(text)
    except (TypeError, ValueError):
        raise CycleResolutionError(
            "Ano inválido. Informe um ano letivo com 4 dígitos.",
            status=400,
        )
    if year < MIN_YEAR or year > MAX_YEAR:
        raise CycleResolutionError(
            f"Ano inválido: {year}.",
            status=400,
        )
    return year


def year_from_iso(value: Any) -> Optional[int]:
    """Extrai o ano de ClassTest.application / datas ISO. None se inválido."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        import dateutil.parser

        parsed = dateutil.parser.parse(text)
        return int(parsed.year)
    except Exception:
        if len(text) >= 4 and text[:4].isdigit():
            year = int(text[:4])
            if MIN_YEAR <= year <= MAX_YEAR:
                return year
        return None


def _tables_ready() -> bool:
    try:
        from app.models.testApplication import TestApplication

        TestApplication.query.limit(1).all()
        return True
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass
        return False


def get_test_application(application_id: str):
    from app.models.testApplication import TestApplication

    if not application_id:
        return None
    return TestApplication.query.get(str(application_id))


def get_application_by_test_year(test_id: str, year: int):
    from app.models.testApplication import TestApplication

    return TestApplication.query.filter_by(test_id=str(test_id), year=int(year)).first()


def list_test_applications(test_id: str):
    from app.models.testApplication import TestApplication

    return (
        TestApplication.query.filter_by(test_id=str(test_id))
        .order_by(TestApplication.year.asc())
        .all()
    )


def get_or_create_test_application(test_id: str, year: int):
    """Obtém ou cria o ciclo (test_id, year). O ano existente não é alterado."""
    from app.models.testApplication import TestApplication

    test_id = str(test_id)
    year = int(year)
    existing = get_application_by_test_year(test_id, year)
    if existing:
        return existing, False
    row = TestApplication(test_id=test_id, year=year)
    db.session.add(row)
    try:
        db.session.flush()
    except SQLAlchemyError:
        db.session.rollback()
        existing = get_application_by_test_year(test_id, year)
        if existing:
            return existing, False
        raise
    return row, True


def resolve_apply_year(payload: Optional[dict], now: Optional[datetime] = None) -> int:
    """Ano da aplicação: escolha explícita do administrador ou ano corrente."""
    payload = payload or {}
    raw = payload.get("year", payload.get("ano"))
    parsed = parse_year(raw) if raw is not None and str(raw).strip() != "" else None
    return parsed if parsed is not None else suggested_year(now)


def application_ids_for_year(year: int, test_ids: Optional[Sequence[str]] = None) -> List[str]:
    from app.models.testApplication import TestApplication

    q = TestApplication.query.filter_by(year=int(year))
    if test_ids:
        q = q.filter(TestApplication.test_id.in_([str(t) for t in test_ids]))
    return [row.id for row in q.all()]


def applications_for_tests(test_ids: Sequence[str], year: Optional[int] = None):
    from app.models.testApplication import TestApplication

    ids = [str(t) for t in (test_ids or []) if t]
    if not ids:
        return []
    q = TestApplication.query.filter(TestApplication.test_id.in_(ids))
    if year is not None:
        q = q.filter(TestApplication.year == int(year))
    return q.all()


def _ano_is_reading_year() -> bool:
    """No relatório unificado, ``ano`` é o ano da leitura. O ano letivo é ``ano_letivo``."""
    try:
        from flask import has_request_context, request

        if not has_request_context():
            return False
        if getattr(request, "blueprint", None) == "unified_report":
            return True
        path = request.path or ""
        return path.startswith("/unified-report") or "/unified-report/" in path
    except Exception:
        return False


def _request_cycle_args() -> Tuple[Optional[str], Optional[int]]:
    try:
        from flask import has_request_context, request

        if not has_request_context():
            return None, None
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            body = {}
        application_id = request.args.get("application_id") or body.get("application_id")
        year_raw = (
            request.args.get("ano_letivo")
            or request.args.get("anoLetivo")
            or body.get("ano_letivo")
            or body.get("anoLetivo")
        )
        if year_raw in (None, "") and not _ano_is_reading_year():
            year_raw = request.args.get("ano") or request.args.get("year")
            if year_raw is None:
                year_raw = body.get("ano", body.get("year"))
        year = parse_year(year_raw) if year_raw not in (None, "") else None
        application_id = str(application_id).strip() if application_id else None
        return application_id, year
    except CycleResolutionError:
        raise
    except Exception:
        return None, None


def _pinned_report_cycle(test_ids: Sequence[str]) -> Optional[List[str]]:
    """Ciclo fixado por um ponto do comparativo. Vale só para o instrumento desse ponto."""
    try:
        from flask import g, has_app_context

        if not has_app_context():
            return None
        pinned = getattr(g, "_pinned_report_cycle", None)
        if not pinned:
            return None
        pinned_test, pinned_application = pinned
        ids = [str(t) for t in (test_ids or []) if t]
        if ids and any(item != str(pinned_test) for item in ids):
            return None
        return [str(pinned_application)]
    except Exception:
        return None


class pinned_report_cycle:
    """Fixa o ciclo de um ponto do comparativo durante o cálculo desse ponto."""

    def __init__(self, test_id: Optional[str], application_id: Optional[str]):
        self.test_id = str(test_id) if test_id else None
        self.application_id = str(application_id) if application_id else None
        self._previous = None
        self._active = False

    def __enter__(self):
        if not self.test_id or not self.application_id:
            return self
        try:
            from flask import g, has_app_context

            if not has_app_context():
                return self
            self._previous = getattr(g, "_pinned_report_cycle", None)
            g._pinned_report_cycle = (self.test_id, self.application_id)
            self._active = True
        except Exception:
            self._active = False
        return self

    def __exit__(self, exc_type, exc, tb):
        if not self._active:
            return False
        from flask import g

        g._pinned_report_cycle = self._previous
        return False


def resolve_report_application_ids(
    test_ids: Sequence[str],
    *,
    application_id: Optional[str] = None,
    year: Optional[int] = None,
    require_explicit: bool = False,
) -> Optional[List[str]]:
    """
    IDs de ciclo para relatórios.

    None significa legado: tabelas de ciclo ainda indisponíveis.
    Lista vazia significa ciclo pedido sem aplicação correspondente.
    """
    if not _tables_ready():
        return None

    ids = [str(t) for t in (test_ids or []) if t and str(t).lower() != "all"]
    if application_id is None and year is None:
        pinned = _pinned_report_cycle(ids)
        if pinned is not None:
            return pinned
    req_app, req_year = (None, None)
    if application_id is None and year is None:
        req_app, req_year = _request_cycle_args()
    application_id = application_id or req_app
    year = year if year is not None else req_year

    if application_id:
        row = get_test_application(application_id)
        if not row:
            raise CycleResolutionError("Aplicação não encontrada.", status=404)
        if ids and str(row.test_id) not in set(ids):
            raise CycleResolutionError(
                "application_id não pertence à avaliação informada.",
                status=400,
            )
        return [row.id]

    apps = applications_for_tests(ids, year=year) if ids else []
    if year is not None:
        return [a.id for a in apps]

    # Sem ano explícito.
    if not ids:
        # avaliacao=all: não misturar anos. Sem ano, só segue se o município
        # tiver um único ano de aplicação; senão exige ano.
        from app.models.testApplication import TestApplication

        years = [r[0] for r in db.session.query(TestApplication.year).distinct().all()]
        if len(years) == 1:
            return application_ids_for_year(years[0])
        if len(years) == 0:
            return []
        if require_explicit or len(years) > 1:
            raise CycleResolutionError(
                "Informe o ano da aplicação (ano) para consultar os resultados.",
                status=400,
                payload={
                    "error": "Informe o ano da aplicação (ano) para consultar os resultados.",
                    "anos_disponiveis": sorted(years),
                },
            )
        return application_ids_for_year(max(years))

    by_test: Dict[str, List[Any]] = {}
    for app in applications_for_tests(ids):
        by_test.setdefault(str(app.test_id), []).append(app)

    resolved: List[str] = []
    ambiguous = []
    missing = []
    for test_id in ids:
        rows = by_test.get(test_id) or []
        if len(rows) == 1:
            resolved.append(rows[0].id)
        elif len(rows) == 0:
            missing.append(test_id)
        else:
            ambiguous.append(
                {
                    "test_id": test_id,
                    "applications": [r.to_dict() for r in rows],
                }
            )
    if ambiguous:
        raise CycleResolutionError(
            "Há mais de uma aplicação para a avaliação. Informe ano ou application_id.",
            status=400,
            payload={
                "error": "Há mais de uma aplicação para a avaliação. Informe ano ou application_id.",
                "ambiguous": ambiguous,
            },
        )
    return resolved


def bind_cycle_ids_into_escopo(escopo: Optional[dict], test_ids: Sequence[str]) -> dict:
    escopo = dict(escopo or {})
    if escopo.get("application_ids") or escopo.get("application_id"):
        if escopo.get("application_id") and not escopo.get("application_ids"):
            escopo["application_ids"] = [str(escopo["application_id"])]
        return escopo
    year = None
    if escopo.get("ano") is not None or escopo.get("year") is not None:
        year = parse_year(escopo.get("ano", escopo.get("year")))
    ids = resolve_report_application_ids(
        test_ids,
        application_id=escopo.get("application_id"),
        year=year,
    )
    if ids is not None:
        escopo["application_ids"] = ids
    return escopo


def apply_cycle_filter(query, column, application_ids: Optional[Sequence[str]], *, test_column=None, test_ids=None):
    """Restringe a query ao ciclo. NULL legado só entra se o instrumento tiver um único ciclo."""
    if application_ids is None:
        return query
    ids = [str(i) for i in application_ids if i]
    if not ids:
        return query.filter(False)
    condition = column.in_(ids)
    if test_column is not None and test_ids:
        singles = _single_cycle_test_ids(test_ids)
        if singles:
            condition = or_(
                condition,
                db.and_(column.is_(None), test_column.in_(list(singles))),
            )
    return query.filter(condition)


def _single_cycle_test_ids(test_ids: Sequence[str]) -> Set[str]:
    from app.models.testApplication import TestApplication

    ids = [str(t) for t in test_ids if t]
    if not ids or not _tables_ready():
        return set()
    rows = (
        db.session.query(TestApplication.test_id, db.func.count(TestApplication.id))
        .filter(TestApplication.test_id.in_(ids))
        .group_by(TestApplication.test_id)
        .all()
    )
    return {str(test_id) for test_id, count in rows if int(count) == 1}


def cycle_filter_from_request(query, model, test_ids: Sequence[str], application_attr: str = "application_id"):
    application_ids = resolve_report_application_ids(test_ids)
    column = getattr(model, application_attr)
    test_column = getattr(model, "test_id", None)
    return apply_cycle_filter(
        query,
        column,
        application_ids,
        test_column=test_column,
        test_ids=test_ids,
    )


def report_class_tests(test_id: str):
    """ClassTest do ciclo pedido. Não mistura anos do mesmo instrumento."""
    from app.models.classTest import ClassTest

    query = ClassTest.query.filter_by(test_id=str(test_id))
    return cycle_filter_from_request(query, ClassTest, [str(test_id)]).all()


def report_class_tests_for_ids(test_ids: Sequence[str]):
    from app.models.classTest import ClassTest

    ids = [str(item) for item in (test_ids or []) if item]
    if not ids:
        return []
    query = ClassTest.query.filter(ClassTest.test_id.in_(ids))
    return cycle_filter_from_request(query, ClassTest, ids).all()


def _answer_sheet_tables_ready() -> bool:
    try:
        from app.models.answerSheetApplication import AnswerSheetApplication

        AnswerSheetApplication.query.limit(1).all()
        return True
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass
        return False


def request_filter_year() -> Optional[int]:
    """Ano letivo enviado em ``ano`` ou ``year``. None quando o filtro não veio."""
    _, year = _request_cycle_args()
    return year


def gabarito_belongs_to_year(
    application_years: Iterable[int],
    result_years: Iterable[int],
    created_year: Optional[int],
    year: int,
) -> bool:
    """Ano do cartão: ciclo gravado, senão ano das correções, senão ano de criação."""
    apps = {int(item) for item in application_years if item is not None}
    if apps:
        return int(year) in apps
    results = {int(item) for item in result_years if item is not None}
    if results:
        return int(year) in results
    return created_year is not None and int(created_year) == int(year)


def gabarito_ids_matching_year(year: int) -> Set[str]:
    """Gabaritos do ano pedido no schema atual. Resultado fica em cache da requisição."""
    year = int(year)
    cache_key = f"_gabarito_ids_year_{year}"
    try:
        from flask import g, has_request_context

        if has_request_context() and hasattr(g, cache_key):
            return set(getattr(g, cache_key))
    except Exception:
        has_request_context = None  # type: ignore

    from app.models.answerSheetGabarito import AnswerSheetGabarito
    from app.models.answerSheetResult import AnswerSheetResult

    application_years: Dict[str, Set[int]] = {}
    if _answer_sheet_tables_ready():
        from app.models.answerSheetApplication import AnswerSheetApplication

        for gabarito_id, app_year in db.session.query(
            AnswerSheetApplication.gabarito_id, AnswerSheetApplication.year
        ).all():
            application_years.setdefault(str(gabarito_id), set()).add(int(app_year))

    result_years: Dict[str, Set[int]] = {}
    for gabarito_id, corrected_at in db.session.query(
        AnswerSheetResult.gabarito_id, AnswerSheetResult.corrected_at
    ).all():
        if corrected_at is None:
            continue
        result_years.setdefault(str(gabarito_id), set()).add(int(corrected_at.year))

    matched: Set[str] = set()
    for gabarito_id, created_at in db.session.query(
        AnswerSheetGabarito.id, AnswerSheetGabarito.created_at
    ).all():
        gid = str(gabarito_id)
        created_year = int(created_at.year) if created_at is not None else None
        if gabarito_belongs_to_year(
            application_years.get(gid, ()),
            result_years.get(gid, ()),
            created_year,
            year,
        ):
            matched.add(gid)

    try:
        from flask import g, has_request_context

        if has_request_context():
            setattr(g, cache_key, set(matched))
    except Exception:
        pass
    return matched


def apply_gabarito_year_filter(query, gabarito_column=None):
    """Restringe uma query de gabarito ao ano letivo da requisição."""
    year = request_filter_year()
    if year is None:
        return query
    from app.models.answerSheetGabarito import AnswerSheetGabarito

    column = gabarito_column if gabarito_column is not None else AnswerSheetGabarito.id
    ids = gabarito_ids_matching_year(year)
    if not ids:
        return query.filter(False)
    return query.filter(column.in_(list(ids)))


def gabarito_matches_request_year(gabarito_id: str) -> bool:
    year = request_filter_year()
    if year is None:
        return True
    return str(gabarito_id) in gabarito_ids_matching_year(year)


def scope_query_to_request_cycle(query, model, test_ids: Optional[Sequence[str]] = None):
    """Recorta uma consulta de cálculo pelo ciclo pedido.

    Sem ano nem application_id, mantém a regra de relatório: um único ciclo
    segue, e mais de um ciclo exige o ano.
    """
    if not hasattr(model, "application_id"):
        return query
    ids = [str(t) for t in (test_ids or []) if t and str(t).lower() != "all"]
    if not ids:
        application_id, year = _request_cycle_args()
        if application_id is None and year is None:
            return query
        if application_id:
            return query.filter(model.application_id == str(application_id))
        application_ids = application_ids_for_year(int(year)) if _tables_ready() else []
        if not _tables_ready():
            return query
        condition = model.application_id.in_(application_ids or ["__none__"])
        test_column = getattr(model, "test_id", None)
        if test_column is not None:
            from app.models.testApplication import TestApplication

            single_tests = (
                db.session.query(TestApplication.test_id)
                .group_by(TestApplication.test_id)
                .having(db.func.count(TestApplication.id) == 1)
                .subquery()
            )
            year_tests = db.session.query(TestApplication.test_id).filter(
                TestApplication.year == int(year)
            )
            condition = or_(
                condition,
                db.and_(
                    model.application_id.is_(None),
                    test_column.in_(db.session.query(single_tests.c.test_id)),
                    test_column.in_(year_tests),
                ),
            )
        return query.filter(condition)
    return cycle_filter_from_request(query, model, ids)


def apply_class_test_year_filter(query, year: Optional[int] = None):
    """
    Restringe ClassTest ao ano letivo.

    Usa TestApplication.year quando o ciclo já está gravado. Enquanto o backfill
    não preenche application_id, o ano sai de ClassTest.application.
    """
    if year is None:
        year = request_filter_year()
    if year is None:
        return query
    from sqlalchemy import String, and_, cast, func

    from app.models.classTest import ClassTest

    legacy_year = func.substr(cast(ClassTest.application, String), 1, 4) == str(int(year))
    if not _tables_ready():
        return query.filter(legacy_year)

    from app.models.testApplication import TestApplication

    year_ids = db.session.query(TestApplication.id).filter(TestApplication.year == int(year))
    return query.filter(
        or_(
            ClassTest.application_id.in_(year_ids),
            and_(ClassTest.application_id.is_(None), legacy_year),
        )
    )


def class_test_matches_year(class_test, year: int) -> bool:
    application_id = getattr(class_test, "application_id", None)
    if application_id and _tables_ready():
        from app.models.testApplication import TestApplication

        row = TestApplication.query.get(str(application_id))
        if row is not None:
            return int(row.year) == int(year)
    return year_from_iso(getattr(class_test, "application", None)) == int(year)


def _legacy_answer_sheet_year_clause(model, year: int):
    from sqlalchemy import extract

    from app.models.answerSheetApplication import AnswerSheetApplication

    gabaritos_with_cycle = db.session.query(AnswerSheetApplication.gabarito_id)
    clauses = [
        model.application_id.is_(None),
        ~model.gabarito_id.in_(gabaritos_with_cycle),
    ]
    if hasattr(model, "corrected_at"):
        clauses.append(extract("year", model.corrected_at) == int(year))
    else:
        clauses.append(model.gabarito_id.in_(list(gabarito_ids_matching_year(year)) or ["__none__"]))
    from sqlalchemy import and_

    return and_(*clauses)


def scope_answer_sheet_results_for_request(query, model=None):
    """Filtra resultados de cartão pelo ano/ciclo da requisição, sem misturar anos."""
    if not _answer_sheet_tables_ready():
        year = request_filter_year()
        if year is None:
            return query
        from sqlalchemy import extract
        from app.models.answerSheetResult import AnswerSheetResult

        model = model or AnswerSheetResult
        if hasattr(model, "corrected_at"):
            return query.filter(extract("year", model.corrected_at) == int(year))
        return query
    from app.models.answerSheetApplication import AnswerSheetApplication
    from app.models.answerSheetResult import AnswerSheetResult

    model = model or AnswerSheetResult
    application_id, year = _request_cycle_args()
    if application_id:
        row = AnswerSheetApplication.query.get(str(application_id))
        if not row:
            raise CycleResolutionError("Aplicação de cartão não encontrada.", status=404)
        return query.filter(model.application_id == row.id)
    q = AnswerSheetApplication.query
    if year is not None:
        ids = [row.id for row in q.filter_by(year=int(year)).all()]
        legacy = _legacy_answer_sheet_year_clause(model, int(year))
        if not ids:
            return query.filter(legacy)
        return query.filter(or_(model.application_id.in_(ids), legacy))
    years = [row[0] for row in db.session.query(AnswerSheetApplication.year).distinct().all()]
    if len(years) > 1:
        raise CycleResolutionError(
            "Informe o ano da aplicação (ano) para consultar os cartões.",
            status=400,
            payload={
                "error": "Informe o ano da aplicação (ano) para consultar os cartões.",
                "anos_disponiveis": sorted(years),
            },
        )
    if len(years) == 1:
        ids = [row.id for row in q.filter_by(year=years[0]).all()]
        singles_null = or_(model.application_id.in_(ids), model.application_id.is_(None))
        return query.filter(singles_null)
    return query


def scope_answer_sheet_query(query, model, gabarito_id: str, application_id: Optional[str] = None):
    """Restringe resultados/cache de cartão ao ciclo. NULL legado só com um único ciclo."""
    if not gabarito_id or not hasattr(model, "application_id"):
        return query
    if not _answer_sheet_tables_ready():
        _, year = _request_cycle_args()
        if year is not None and hasattr(model, "corrected_at"):
            from sqlalchemy import extract

            return query.filter(extract("year", model.corrected_at) == int(year))
        return query
    application = resolve_answer_sheet_application(
        str(gabarito_id),
        application_id=application_id,
    )
    if application is None:
        _, year = _request_cycle_args()
        if year is None:
            return query
        if not gabarito_matches_request_year(str(gabarito_id)):
            return query.filter(False)
        return query.filter(_legacy_answer_sheet_year_clause(model, int(year)))
    from app.models.answerSheetApplication import AnswerSheetApplication

    count = AnswerSheetApplication.query.filter_by(gabarito_id=str(gabarito_id)).count()
    condition = model.application_id == application.id
    if count <= 1:
        condition = or_(condition, model.application_id.is_(None))
    return query.filter(condition)


def find_class_test(class_id, test_id: str, application_id: Optional[str] = None):
    from app.models.classTest import ClassTest

    if application_id and hasattr(ClassTest, "application_id"):
        row = ClassTest.query.filter_by(
            class_id=class_id, application_id=str(application_id)
        ).first()
        if row:
            return row
    # Compatibilidade: vínculo legado ainda sem application_id.
    q = ClassTest.query.filter_by(class_id=class_id, test_id=str(test_id))
    if application_id and hasattr(ClassTest, "application_id"):
        q = q.filter(
            or_(
                ClassTest.application_id == str(application_id),
                ClassTest.application_id.is_(None),
            )
        )
    rows = q.all()
    if len(rows) == 1:
        return rows[0]
    if len(rows) > 1 and application_id:
        matched = [r for r in rows if str(getattr(r, "application_id", "") or "") == str(application_id)]
        if len(matched) == 1:
            return matched[0]
    if len(rows) > 1:
        return None
    return rows[0] if rows else None


def _class_test_window_open(class_test, now: Optional[datetime] = None) -> bool:
    if class_test is None:
        return False
    try:
        import dateutil.parser
        import pytz

        tz_name = getattr(class_test, "timezone", None) or "America/Sao_Paulo"
        try:
            tz = pytz.timezone(tz_name)
        except Exception:
            tz = pytz.timezone("America/Sao_Paulo")
        current = now or datetime.now(tz)
        if current.tzinfo is None:
            current = tz.localize(current)
        application = getattr(class_test, "application", None)
        expiration = getattr(class_test, "expiration", None)
        if application:
            start = dateutil.parser.parse(application)
            if start.tzinfo is None:
                start = tz.localize(start)
            if current < start:
                return False
        if expiration:
            end = dateutil.parser.parse(expiration)
            if end.tzinfo is None:
                end = tz.localize(end)
            if current > end:
                return False
        return True
    except Exception:
        return True


def resolve_student_application(
    student,
    test_id: str,
    *,
    application_id: Optional[str] = None,
    log_legacy: bool = False,
):
    """
    Resolve o ciclo vigente do aluno para a prova.

    Retorna (application, class_test, olympics).
    """
    from app.models.classTest import ClassTest
    from app.models.studentTestOlimpics import StudentTestOlimpics
    from app.models.testApplication import TestApplication

    test_id = str(test_id)
    student_id = str(getattr(student, "id", student))

    if application_id:
        application = get_test_application(application_id)
        if not application or str(application.test_id) != test_id:
            raise CycleResolutionError(
                "application_id inválido para esta avaliação.",
                status=400,
            )
        class_test = None
        if getattr(student, "class_id", None):
            class_test = find_class_test(student.class_id, test_id, application.id)
        olympics = None
        if hasattr(StudentTestOlimpics, "application_id"):
            olympics = StudentTestOlimpics.query.filter_by(
                student_id=student_id, application_id=application.id
            ).first()
        if olympics is None:
            olympics = StudentTestOlimpics.query.filter_by(
                student_id=student_id, test_id=test_id
            ).first()
            if olympics and getattr(olympics, "application_id", None) not in (None, application.id):
                olympics = None
        return application, class_test, olympics

    if log_legacy:
        logger.info(
            "Cliente legado sem application_id: student_id=%s test_id=%s",
            student_id,
            test_id,
        )

    if not _tables_ready():
        class_test = None
        if getattr(student, "class_id", None):
            class_test = ClassTest.query.filter_by(
                class_id=student.class_id, test_id=test_id
            ).first()
        olympics = StudentTestOlimpics.query.filter_by(
            student_id=student_id, test_id=test_id
        ).first()
        return None, class_test, olympics

    candidates = []
    class_rows = []
    if getattr(student, "class_id", None):
        class_rows = ClassTest.query.filter_by(
            class_id=student.class_id, test_id=test_id
        ).all()
    olympic_rows = StudentTestOlimpics.query.filter_by(
        student_id=student_id, test_id=test_id
    ).all()

    open_class = [ct for ct in class_rows if _class_test_window_open(ct)]
    open_olympics = [ol for ol in olympic_rows if _class_test_window_open(ol)]

    chosen_class = None
    chosen_olympics = None
    if len(open_olympics) == 1:
        chosen_olympics = open_olympics[0]
    elif len(open_olympics) > 1:
        raise CycleResolutionError(
            "Há mais de uma aplicação vigente desta prova. Informe application_id.",
            status=409,
        )

    if len(open_class) == 1:
        chosen_class = open_class[0]
    elif len(open_class) > 1:
        raise CycleResolutionError(
            "Há mais de uma aplicação vigente desta prova. Informe application_id.",
            status=409,
        )

    if chosen_olympics is None and chosen_class is None:
        # Nenhuma janela aberta: se existir um único vínculo, devolve-o para
        # as mensagens atuais de "ainda não disponível" / "expirada".
        if len(olympic_rows) == 1 and len(class_rows) <= 1:
            chosen_olympics = olympic_rows[0]
            chosen_class = class_rows[0] if class_rows else None
        elif len(class_rows) == 1 and not olympic_rows:
            chosen_class = class_rows[0]
        elif len(class_rows) > 1 or len(olympic_rows) > 1:
            raise CycleResolutionError(
                "Há mais de uma aplicação desta prova. Informe application_id.",
                status=409,
            )

    application = None
    app_id = None
    if chosen_olympics is not None:
        app_id = getattr(chosen_olympics, "application_id", None)
    if not app_id and chosen_class is not None:
        app_id = getattr(chosen_class, "application_id", None)
    if app_id:
        application = get_test_application(app_id)
    elif chosen_class is not None or chosen_olympics is not None:
        apps = list_test_applications(test_id)
        if len(apps) == 1:
            application = apps[0]
        elif len(apps) > 1:
            raise CycleResolutionError(
                "Há mais de uma aplicação desta prova. Informe application_id.",
                status=409,
            )
    return application, chosen_class, chosen_olympics


def session_query_for_cycle(student_id: str, test_id: str, application_id: Optional[str]):
    from app.models.testSession import TestSession

    q = TestSession.query.filter_by(student_id=str(student_id), test_id=str(test_id))
    if application_id and hasattr(TestSession, "application_id"):
        singles = _single_cycle_test_ids([test_id])
        if str(test_id) in singles:
            q = q.filter(
                or_(
                    TestSession.application_id == str(application_id),
                    TestSession.application_id.is_(None),
                )
            )
        else:
            q = q.filter(TestSession.application_id == str(application_id))
    return q


def completed_session_for_cycle(student_id: str, test_id: str, application_id: Optional[str]):
    from app.models.testSession import TestSession

    return (
        session_query_for_cycle(student_id, test_id, application_id)
        .filter(TestSession.status.in_(COMPLETED_SESSION_STATUSES))
        .order_by(TestSession.submitted_at.desc())
        .first()
    )


def in_progress_session_for_cycle(student_id: str, test_id: str, application_id: Optional[str]):
    from app.models.testSession import TestSession

    return (
        session_query_for_cycle(student_id, test_id, application_id)
        .filter(TestSession.status == "em_andamento")
        .first()
    )


def answers_query(student_id: str, test_id: str, application_id: Optional[str]):
    from app.models.studentAnswer import StudentAnswer

    q = StudentAnswer.query.filter_by(student_id=str(student_id), test_id=str(test_id))
    if application_id and hasattr(StudentAnswer, "application_id"):
        singles = _single_cycle_test_ids([test_id])
        if str(test_id) in singles:
            q = q.filter(
                or_(
                    StudentAnswer.application_id == str(application_id),
                    StudentAnswer.application_id.is_(None),
                )
            )
        else:
            q = q.filter(StudentAnswer.application_id == str(application_id))
    return q


def find_answer(student_id: str, test_id: str, question_id: str, application_id: Optional[str]):
    from app.models.studentAnswer import StudentAnswer

    q = answers_query(student_id, test_id, application_id).filter(
        StudentAnswer.question_id == str(question_id)
    )
    if application_id and hasattr(StudentAnswer, "application_id"):
        linked = q.filter(StudentAnswer.application_id == str(application_id)).first()
        if linked is not None:
            return linked
    return q.first()


def bind_answer_cycle(answer, application_id: Optional[str]):
    """Liga uma resposta legada ao ciclo, sem violar a unicidade do ciclo."""
    from app.models.studentAnswer import StudentAnswer

    if answer is None or not application_id or getattr(answer, "application_id", None):
        return answer
    conflict = StudentAnswer.query.filter(
        StudentAnswer.student_id == str(answer.student_id),
        StudentAnswer.question_id == str(answer.question_id),
        StudentAnswer.application_id == str(application_id),
        StudentAnswer.id != str(answer.id),
    ).first()
    if conflict is None:
        answer.application_id = str(application_id)
    return answer


def find_evaluation_result(student_id: str, test_id: str, application_id: Optional[str]):
    from app.models.evaluationResult import EvaluationResult

    q = EvaluationResult.query.filter_by(student_id=str(student_id), test_id=str(test_id))
    if application_id and hasattr(EvaluationResult, "application_id"):
        singles = _single_cycle_test_ids([test_id])
        if str(test_id) in singles:
            q = q.filter(
                or_(
                    EvaluationResult.application_id == str(application_id),
                    EvaluationResult.application_id.is_(None),
                )
            )
        else:
            q = q.filter(EvaluationResult.application_id == str(application_id))
    return q.first()


def application_id_from_session(session) -> Optional[str]:
    if session is None:
        return None
    app_id = getattr(session, "application_id", None)
    if app_id:
        return str(app_id)
    return None


def _test_exists(test_id: str) -> bool:
    from app.models.test import Test

    try:
        with db.session.begin_nested():
            return Test.query.get(str(test_id)) is not None
    except Exception:
        return False


def _cycle_for_dated_row(test_id: str, row, *, create_if_missing: bool):
    app_id = getattr(row, "application_id", None)
    if app_id:
        cycle = get_test_application(app_id)
        if cycle is not None:
            return cycle
    year = year_from_iso(getattr(row, "application", None))
    if year is None:
        return None
    cycle = get_application_by_test_year(test_id, year)
    if cycle is not None:
        return cycle
    if create_if_missing and _test_exists(test_id):
        cycle, _ = get_or_create_test_application(test_id, year)
        return cycle
    return None


def _choose_write_cycle(candidates):
    """Escolhe um ciclo entre candidatos do próprio aluno.

    candidates: (ciclo, janela_aberta, carimbo)
    """
    by_id = {}
    for cycle, is_open, stamp in candidates:
        if cycle is None:
            continue
        key = str(cycle.id)
        current = by_id.get(key)
        if current is None:
            by_id[key] = [cycle, bool(is_open), stamp]
            continue
        current[1] = current[1] or bool(is_open)
        if stamp is not None and (current[2] is None or str(stamp) > str(current[2])):
            current[2] = stamp
    items = list(by_id.values())
    if not items:
        return None
    if len(items) == 1:
        return items[0][0]

    opened = [item for item in items if item[1]]
    if len(opened) == 1:
        return opened[0][0]

    pool = opened if len(opened) > 1 else items
    current_year = suggested_year()
    current_items = [item for item in pool if int(item[0].year) == current_year]
    if len(current_items) == 1:
        return current_items[0][0]

        stamped = [item for item in pool if item[2] is not None]
    if stamped:
        stamped.sort(key=lambda item: str(item[2]))
        latest = stamped[-1]
        same_latest = [item for item in stamped if str(item[2]) == str(latest[2])]
        if len(same_latest) == 1:
            return latest[0]

    pool.sort(key=lambda item: int(item[0].year))
    return pool[-1][0]


def resolve_write_application(
    test_id: str,
    student_id: Optional[str] = None,
    *,
    application_id: Optional[str] = None,
    year: Optional[int] = None,
    reference_date=None,
    create_if_missing: bool = True,
):
    """Ciclo em que uma nova sessão, resposta ou resultado deve ser gravado.

    Prioridade: ciclo explícito, formulário físico do aluno, turma do aluno,
    olimpíada do aluno e, por fim, o único ciclo da prova.
    """
    from app.models.classTest import ClassTest
    from app.models.physicalTestForm import PhysicalTestForm
    from app.models.student import Student
    from app.models.studentTestOlimpics import StudentTestOlimpics

    test_id = str(test_id)
    if not _tables_ready():
        return None

    if application_id is None and year is None:
        try:
            application_id, year = _request_cycle_args()
        except CycleResolutionError:
            application_id, year = None, None
        except Exception:
            application_id, year = None, None

    if application_id:
        cycle = get_test_application(str(application_id))
        if cycle is None or str(cycle.test_id) != test_id:
            raise CycleResolutionError(
                "application_id inválido para esta avaliação.",
                status=400,
            )
        return cycle

    if year is not None:
        cycle = get_application_by_test_year(test_id, int(year))
        if cycle is not None:
            return cycle
        if create_if_missing and _test_exists(test_id):
            cycle, _ = get_or_create_test_application(test_id, int(year))
            return cycle
        return None

    form_candidates = []
    class_candidates = []
    olympic_candidates = []

    if student_id:
        forms = PhysicalTestForm.query.filter_by(
            test_id=test_id, student_id=str(student_id)
        ).all()
        for form in forms:
            class_test = getattr(form, "class_test", None)
            cycle = _cycle_for_dated_row(test_id, form, create_if_missing=False)
            if cycle is None and class_test is not None:
                cycle = _cycle_for_dated_row(test_id, class_test, create_if_missing=create_if_missing)
            if cycle is None and getattr(form, "application_id", None) is None and create_if_missing:
                inferred = year_from_iso(getattr(class_test, "application", None)) if class_test is not None else None
                if inferred is not None and _test_exists(test_id):
                    cycle, _ = get_or_create_test_application(test_id, inferred)
            if cycle is None:
                continue
            source = class_test if class_test is not None else form
            form_candidates.append(
                (cycle, _class_test_window_open(source), getattr(form, "generated_at", None))
            )
        chosen = _choose_write_cycle(form_candidates)
        if chosen is not None:
            return chosen

        student = Student.query.get(str(student_id))
        class_id = getattr(student, "class_id", None) if student is not None else None
        if class_id:
            for class_test in ClassTest.query.filter_by(class_id=class_id, test_id=test_id).all():
                cycle = _cycle_for_dated_row(test_id, class_test, create_if_missing=create_if_missing)
                if cycle is None:
                    continue
                class_candidates.append(
                    (cycle, _class_test_window_open(class_test), getattr(class_test, "application", None))
                )
        chosen = _choose_write_cycle(class_candidates)
        if chosen is not None:
            return chosen

        for olympic in StudentTestOlimpics.query.filter_by(
            student_id=str(student_id), test_id=test_id
        ).all():
            cycle = _cycle_for_dated_row(test_id, olympic, create_if_missing=create_if_missing)
            if cycle is None:
                continue
            olympic_candidates.append(
                (cycle, _class_test_window_open(olympic), getattr(olympic, "application", None))
            )
        chosen = _choose_write_cycle(olympic_candidates)
        if chosen is not None:
            return chosen

    apps = list_test_applications(test_id)
    if len(apps) == 1:
        return apps[0]
    if len(apps) > 1:
        inferred = year_from_iso(reference_date) if reference_date is not None else None
        if inferred is not None:
            for cycle in apps:
                if int(cycle.year) == int(inferred):
                    return cycle
        current_year = suggested_year()
        current = [cycle for cycle in apps if int(cycle.year) == current_year]
        if len(current) == 1:
            return current[0]
        return apps[-1]

    if not create_if_missing or not _test_exists(test_id):
        return None

    inferred_years = set()
    for class_test in ClassTest.query.filter_by(test_id=test_id).all():
        inferred = year_from_iso(getattr(class_test, "application", None))
        if inferred is not None:
            inferred_years.add(inferred)
    if reference_date is not None:
        inferred = year_from_iso(reference_date)
        if inferred is not None:
            inferred_years.add(inferred)
    if len(inferred_years) == 1:
        cycle_year = next(iter(inferred_years))
    elif len(inferred_years) > 1:
        current_year = suggested_year()
        cycle_year = current_year if current_year in inferred_years else max(inferred_years)
    else:
        cycle_year = suggested_year()
    cycle, _ = _get_or_create_if_possible(test_id, cycle_year)
    return cycle


def _get_or_create_if_possible(test_id: str, year: int):
    if not _test_exists(test_id):
        return None, False
    return get_or_create_test_application(test_id, year)


def resolve_write_application_id(test_id: str, student_id: Optional[str] = None, **kwargs) -> Optional[str]:
    cycle = resolve_write_application(test_id, student_id, **kwargs)
    return str(cycle.id) if cycle is not None else None


def physical_form_for_cycle(test_id: str, student_id: str, application_id: Optional[str]):
    from app.models.physicalTestForm import PhysicalTestForm

    form_query = PhysicalTestForm.query.filter_by(test_id=str(test_id), student_id=str(student_id))
    if application_id and hasattr(PhysicalTestForm, "application_id"):
        form = form_query.filter(PhysicalTestForm.application_id == str(application_id)).first()
        if form is not None:
            return form
        form = form_query.filter(PhysicalTestForm.application_id.is_(None)).first()
        return bind_row_cycle(form, application_id)
    return form_query.first()


def bind_row_cycle(row, application_id: Optional[str]):
    """Preenche application_id legado sem trocar um ciclo já gravado."""
    if row is None or not application_id or not hasattr(row, "application_id"):
        return row
    if not getattr(row, "application_id", None):
        row.application_id = str(application_id)
    return row


def get_or_create_answer_sheet_application(gabarito_id: str, year: int):
    from app.models.answerSheetApplication import AnswerSheetApplication

    gabarito_id = str(gabarito_id)
    year = int(year)
    existing = AnswerSheetApplication.query.filter_by(
        gabarito_id=gabarito_id, year=year
    ).first()
    if existing:
        return existing, False
    row = AnswerSheetApplication(gabarito_id=gabarito_id, year=year)
    db.session.add(row)
    try:
        db.session.flush()
    except SQLAlchemyError:
        db.session.rollback()
        existing = AnswerSheetApplication.query.filter_by(
            gabarito_id=gabarito_id, year=year
        ).first()
        if existing:
            return existing, False
        raise
    return row, True


def resolve_answer_sheet_application(
    gabarito_id: str,
    *,
    application_id: Optional[str] = None,
    year: Optional[int] = None,
    create_if_missing: bool = False,
):
    from app.models.answerSheetApplication import AnswerSheetApplication

    gabarito_id = str(gabarito_id)
    if not _answer_sheet_tables_ready():
        return None
    if application_id:
        row = AnswerSheetApplication.query.get(str(application_id))
        if not row or str(row.gabarito_id) != gabarito_id:
            raise CycleResolutionError(
                "application_id inválido para este gabarito.",
                status=400,
            )
        return row

    if year is None:
        _, req_year = _request_cycle_args()
        year = req_year

    if year is not None:
        row = AnswerSheetApplication.query.filter_by(
            gabarito_id=gabarito_id, year=int(year)
        ).first()
        if row:
            return row
        if create_if_missing:
            row, _ = get_or_create_answer_sheet_application(gabarito_id, int(year))
            return row
        return None

    rows = (
        AnswerSheetApplication.query.filter_by(gabarito_id=gabarito_id)
        .order_by(AnswerSheetApplication.year.asc())
        .all()
    )
    if len(rows) == 1:
        return rows[0]
    if len(rows) == 0:
        if create_if_missing:
            row, _ = get_or_create_answer_sheet_application(gabarito_id, suggested_year())
            return row
        return None
    raise CycleResolutionError(
        "Há mais de uma aplicação deste gabarito. Informe ano ou application_id.",
        status=400,
        payload={
            "error": "Há mais de uma aplicação deste gabarito. Informe ano ou application_id.",
            "applications": [r.to_dict() for r in rows],
        },
    )


def find_answer_sheet_result(gabarito_id: str, student_id: str, application_id: Optional[str]):
    from app.models.answerSheetResult import AnswerSheetResult

    q = AnswerSheetResult.query.filter_by(
        gabarito_id=str(gabarito_id), student_id=str(student_id)
    )
    if application_id and hasattr(AnswerSheetResult, "application_id"):
        from app.models.answerSheetApplication import AnswerSheetApplication

        count = AnswerSheetApplication.query.filter_by(gabarito_id=str(gabarito_id)).count()
        if count <= 1:
            q = q.filter(
                or_(
                    AnswerSheetResult.application_id == str(application_id),
                    AnswerSheetResult.application_id.is_(None),
                )
            )
        else:
            q = q.filter(AnswerSheetResult.application_id == str(application_id))
    return q.first()


def paired_adap_application_id(regular_application_id: str, adap_test_id: str) -> Optional[str]:
    """Pareia a aplicação ADAP com a aplicação regular do mesmo ano."""
    regular = get_test_application(regular_application_id)
    if not regular:
        return None
    adap_app = get_application_by_test_year(str(adap_test_id), int(regular.year))
    return adap_app.id if adap_app else None


def delete_test_application(application_id: str) -> Dict[str, Any]:
    """Exclui somente um ciclo. Preserva o instrumento e os demais ciclos."""
    from app.models.answerSheetIdentityCode import AnswerSheetIdentityCode
    from app.models.classTest import ClassTest
    from app.models.evaluationResult import EvaluationResult
    from app.models.physicalTestForm import PhysicalTestForm
    from app.models.physicalTestAnswer import PhysicalTestAnswer
    from app.models.reportAggregate import ReportAggregate
    from app.models.studentAnswer import StudentAnswer
    from app.models.studentTestOlimpics import StudentTestOlimpics
    from app.models.testApplication import TestApplication
    from app.models.testSession import TestSession

    application = TestApplication.query.get(str(application_id))
    if not application:
        raise CycleResolutionError("Aplicação não encontrada.", status=404)

    app_id = application.id
    test_id = application.test_id
    counts: Dict[str, int] = {}

    forms = PhysicalTestForm.query.filter_by(application_id=app_id).all()
    form_ids = [f.id for f in forms]
    if form_ids:
        counts["physical_answers"] = PhysicalTestAnswer.query.filter(
            PhysicalTestAnswer.physical_form_id.in_(form_ids)
        ).delete(synchronize_session=False)
    counts["physical_forms"] = PhysicalTestForm.query.filter_by(application_id=app_id).delete(
        synchronize_session=False
    )
    counts["evaluation_results"] = EvaluationResult.query.filter_by(
        application_id=app_id
    ).delete(synchronize_session=False)
    counts["student_answers"] = StudentAnswer.query.filter_by(application_id=app_id).delete(
        synchronize_session=False
    )
    counts["sessions"] = TestSession.query.filter_by(application_id=app_id).delete(
        synchronize_session=False
    )
    counts["olympics"] = StudentTestOlimpics.query.filter_by(application_id=app_id).delete(
        synchronize_session=False
    )
    counts["class_tests"] = ClassTest.query.filter_by(application_id=app_id).delete(
        synchronize_session=False
    )
    counts["report_aggregates"] = ReportAggregate.query.filter_by(
        application_id=app_id
    ).delete(synchronize_session=False)
    if hasattr(AnswerSheetIdentityCode, "application_id"):
        counts["identity_codes"] = AnswerSheetIdentityCode.query.filter_by(
            application_id=app_id
        ).delete(synchronize_session=False)

    try:
        from app.certification.models.certificate import Certificate

        if hasattr(Certificate, "application_id"):
            counts["certificates"] = Certificate.query.filter_by(
                application_id=app_id
            ).delete(synchronize_session=False)
    except Exception:
        db.session.rollback()
        raise

    year = application.year
    db.session.delete(application)
    db.session.flush()
    counts["test_id"] = test_id
    counts["application_id"] = app_id
    counts["year"] = year
    return counts
