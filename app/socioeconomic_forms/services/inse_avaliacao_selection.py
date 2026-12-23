# -*- coding: utf-8 -*-
"""
Seleção de avaliação por aluno para o relatório INSE x Avaliação (Etapa 2C).

- avaliacao=all → última prova com resultado no recorte (série + período)
- ADAP 1/2 → prova ADAP pareada; ADAP 3 fora da proficiência
- Período YYYY-MM (início/fim) filtra ClassTest.application
"""

from __future__ import annotations

import logging
import re
from calendar import monthrange
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import String, and_, cast, func, not_, or_

logger = logging.getLogger(__name__)

_YM_RE = re.compile(r"^(\d{4})-(\d{2})$")


def parse_periodo_ym(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() == "all":
        return None
    m = _YM_RE.match(text)
    if not m:
        raise ValueError("Use o formato YYYY-MM (ex.: 2026-04).")
    year, month = int(m.group(1)), int(m.group(2))
    if month < 1 or month > 12:
        raise ValueError("Mês deve estar entre 01 e 12.")
    return f"{year:04d}-{month:02d}"


def periodo_bounds(
    periodo_inicio: Optional[str],
    periodo_fim: Optional[str],
) -> Optional[Tuple[datetime, datetime]]:
    """
    Converte início/fim YYYY-MM em (primeiro dia do início, último dia do fim).
    Sem ambos → None (sem filtro). Só um preenchido → usa o mesmo mês nos dois lados.
    """
    ini = parse_periodo_ym(periodo_inicio)
    fim = parse_periodo_ym(periodo_fim)
    if not ini and not fim:
        return None
    if ini and not fim:
        fim = ini
    if fim and not ini:
        ini = fim
    assert ini and fim
    y0, m0 = int(ini[:4]), int(ini[5:7])
    y1, m1 = int(fim[:4]), int(fim[5:7])
    start = datetime(y0, m0, 1)
    end = datetime(y1, m1, monthrange(y1, m1)[1], 23, 59, 59, 999999)
    if start > end:
        raise ValueError("Período início não pode ser posterior ao período fim.")
    return start, end


def format_periodo_label(
    periodo_inicio: Optional[str],
    periodo_fim: Optional[str],
) -> Optional[str]:
    try:
        bounds = periodo_bounds(periodo_inicio, periodo_fim)
    except ValueError:
        return None
    if not bounds:
        return None
    d0, d1 = bounds
    return f"{d0.strftime('%d/%m/%Y')} - {d1.strftime('%d/%m/%Y')}"


def _strip_tz(dt: datetime) -> datetime:
    if getattr(dt, "tzinfo", None) is not None:
        try:
            return dt.replace(tzinfo=None)
        except Exception:
            return datetime.min
    return dt


def response_datetime(response: Any) -> Optional[datetime]:
    for attr in ("completed_at", "updated_at", "started_at"):
        val = getattr(response, attr, None)
        if isinstance(val, datetime):
            return _strip_tz(val)
    return None


def response_in_period(response: Any, bounds: Optional[Tuple[datetime, datetime]]) -> bool:
    if not bounds:
        return True
    dt = response_datetime(response)
    if dt is None:
        return False
    return bounds[0] <= dt <= bounds[1]


def parse_application_datetime(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return _strip_tz(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        if len(text) >= 10 and text[4] == "-" and text[7] == "-":
            return datetime.strptime(text[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        pass
    try:
        if len(text) >= 10 and text[4] == "-" and text[7] == "-":
            return datetime.strptime(text[:10], "%Y-%m-%d")
    except ValueError:
        pass
    try:
        return datetime.strptime(text[:10], "%d/%m/%Y")
    except ValueError:
        pass
    try:
        from dateutil import parser as dateutil_parser

        return _strip_tz(dateutil_parser.parse(text))
    except Exception:
        return None


def format_application_br(value: Any) -> Optional[str]:
    dt = parse_application_datetime(value)
    return dt.strftime("%d/%m/%Y") if dt else None


def class_test_application_in_period(
    application: Any,
    bounds: Optional[Tuple[datetime, datetime]],
) -> bool:
    if not bounds:
        return True
    dt = parse_application_datetime(application)
    if dt is None:
        # Fallback lexicográfico ISO (mesmo espírito de evaluation_results_routes)
        text = str(application or "").strip()
        if len(text) >= 10 and text[0:4].isdigit():
            d0 = bounds[0].strftime("%Y-%m-%d")
            d1 = bounds[1].strftime("%Y-%m-%d")
            prefix = text[:10]
            return d0 <= prefix <= d1
        return False
    return bounds[0] <= dt <= bounds[1]


def apply_class_test_period_filter(query, bounds: Optional[Tuple[datetime, datetime]]):
    """Aplica filtro de ClassTest.application no intervalo [início, fim]."""
    if bounds is None:
        return query
    from app.models.classTest import ClassTest

    dt_inicio, dt_fim = bounds
    d0 = dt_inicio.strftime("%Y-%m-%d")
    d1 = dt_fim.strftime("%Y-%m-%d")
    app_text = cast(ClassTest.application, String)
    iso_date_prefix = func.substring(app_text, 1, 10)
    matches_iso_date = iso_date_prefix.op("~")(r"^\d{4}-\d{2}-\d{2}$")
    cond_by_calendar_day = and_(
        matches_iso_date,
        iso_date_prefix >= d0,
        iso_date_prefix <= d1,
    )
    cond_lex_legacy = and_(
        not_(matches_iso_date),
        ClassTest.application >= d0,
        ClassTest.application <= d1 + "T23:59:59.999",
    )
    return query.filter(or_(cond_by_calendar_day, cond_lex_legacy))


def _split_ids(raw: Optional[Any]) -> List[str]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set)):
        return [str(x).strip() for x in raw if str(x).strip()]
    text = str(raw).strip()
    if not text or text.lower() == "all":
        return []
    return [p.strip() for p in text.split(",") if p.strip()]


def _load_tests_meta(test_ids: Sequence[str]) -> Dict[str, Any]:
    if not test_ids:
        return {}
    from app.models.test import Test
    from app.services.adap_resultado_pareado import (
        is_adap_test_title,
        parse_adap_level_from_title,
    )

    tests = Test.query.filter(Test.id.in_(list(test_ids))).all()
    meta: Dict[str, Any] = {}
    for t in tests:
        tid = str(t.id)
        title = getattr(t, "title", None) or ""
        level = parse_adap_level_from_title(title) if is_adap_test_title(title) else None
        paired = getattr(t, "paired_regular_test_id", None)
        meta[tid] = {
            "test": t,
            "title": title,
            "is_adap": bool(is_adap_test_title(title)),
            "adap_level": level,
            "paired_regular_test_id": str(paired) if paired else None,
        }
    return meta


def _applications_by_class(
    filters: Dict[str, Any],
    bounds: Optional[Tuple[datetime, datetime]],
    *,
    test_ids: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """Lista aplicações ClassTest no escopo territorial/série/turma (+ período)."""
    from app.models.classTest import ClassTest
    from app.models.studentClass import Class
    from app.models.school import School
    from app.models.city import City
    from app.models.grades import Grade
    from app.models.test import Test

    q = (
        ClassTest.query.with_entities(
            ClassTest.test_id,
            ClassTest.class_id,
            ClassTest.application,
            Test.title,
            Test.paired_regular_test_id,
            Class.school_id,
            Class.grade_id,
        )
        .join(Test, ClassTest.test_id == Test.id)
        .join(Class, ClassTest.class_id == Class.id)
        .join(School, School.id == cast(Class.school_id, String))
        .join(City, School.city_id == City.id)
    )

    municipio = filters.get("municipio")
    if municipio:
        q = q.filter(City.id == municipio)

    escolas = _split_ids(filters.get("escola"))
    if escolas:
        q = q.filter(School.id.in_(escolas))

    series = _split_ids(filters.get("serie"))
    if series:
        q = q.join(Grade, Class.grade_id == Grade.id).filter(
            cast(Grade.id, String).in_(series)
        )

    turmas = _split_ids(filters.get("turma"))
    if turmas:
        q = q.filter(cast(Class.id, String).in_(turmas))

    if test_ids:
        q = q.filter(ClassTest.test_id.in_(list(test_ids)))

    q = apply_class_test_period_filter(q, bounds)
    from app.services.application_cycle_service import apply_class_test_year_filter

    q = apply_class_test_year_filter(q)
    rows = q.all()

    from app.services.adap_resultado_pareado import (
        is_adap_test_title,
        parse_adap_level_from_title,
    )

    out: List[Dict[str, Any]] = []
    for test_id, class_id, application, title, paired, school_id, grade_id in rows:
        level = parse_adap_level_from_title(title) if is_adap_test_title(title) else None
        out.append({
            "test_id": str(test_id),
            "class_id": str(class_id),
            "application": application,
            "application_dt": parse_application_datetime(application),
            "title": title or "",
            "is_adap": bool(is_adap_test_title(title)),
            "adap_level": level,
            "paired_regular_test_id": str(paired) if paired else None,
            "school_id": str(school_id) if school_id else None,
            "grade_id": str(grade_id) if grade_id else None,
        })
    return out


def _students_with_answers(
    student_ids: Sequence[str],
    test_ids: Sequence[str],
) -> Dict[str, set]:
    """student_id -> set(test_id) com ao menos uma StudentAnswer."""
    result: Dict[str, set] = defaultdict(set)
    if not student_ids or not test_ids:
        return result
    from app.models.studentAnswer import StudentAnswer

    from app.services.application_cycle_service import scope_query_to_request_cycle

    rows = scope_query_to_request_cycle(
        StudentAnswer.query.with_entities(
            StudentAnswer.student_id,
            StudentAnswer.test_id,
        )
        .filter(
            StudentAnswer.student_id.in_(list(student_ids)),
            StudentAnswer.test_id.in_(list(test_ids)),
        ),
        StudentAnswer,
        list(test_ids),
    ).distinct().all()
    for sid, tid in rows:
        result[str(sid)].add(str(tid))
    return result


def _build_adap_pair_index(apps: Sequence[Dict[str, Any]]) -> Dict[str, List[str]]:
    """regular_test_id -> [adap_test_ids] presentes no recorte."""
    index: Dict[str, List[str]] = defaultdict(list)
    seen = set()
    for app in apps:
        if not app.get("is_adap"):
            continue
        paired = app.get("paired_regular_test_id")
        tid = app["test_id"]
        if paired and (paired, tid) not in seen:
            seen.add((paired, tid))
            index[paired].append(tid)
    # Completa via coluna paired_regular_test_id no banco (mesmo fora do ClassTest do recorte)
    regular_ids = {a["test_id"] for a in apps if not a.get("is_adap")}
    missing = [rid for rid in regular_ids if rid not in index]
    if missing:
        try:
            from app.services.adap_resultado_pareado import find_paired_adap_tests

            for rid in missing:
                for t in find_paired_adap_tests(rid):
                    tid = str(t.id)
                    if tid not in index[rid]:
                        index[rid].append(tid)
        except Exception as exc:
            logger.warning("INSE×Avaliação: falha ao indexar pares ADAP: %s", exc)

    # Fallback por título (quando paired_regular_test_id ainda é NULL no tenant).
    # Só aceita se a ADAP casa com exatamente UMA regular pela chave
    # (ano, disciplina, nº avaliação). Ambíguo → ignora e registra warning.
    try:
        from app.services.adap_resultado_pareado import extract_pairing_key

        regular_by_id = {}
        for a in apps:
            if a.get("is_adap"):
                continue
            rid = a["test_id"]
            if rid not in regular_by_id:
                regular_by_id[rid] = {
                    "title": a.get("title"),
                    "key": extract_pairing_key(a.get("title")),
                }

        adap_unique = {}
        for a in apps:
            if not a.get("is_adap"):
                continue
            # Já pareada pela coluna? não precisa de fallback
            if a.get("paired_regular_test_id"):
                continue
            tid = a["test_id"]
            if tid not in adap_unique:
                adap_unique[tid] = {
                    "title": a.get("title"),
                    "key": extract_pairing_key(a.get("title")),
                }

        for tid, ameta in adap_unique.items():
            akey = ameta.get("key")
            if not akey:
                continue
            matches = [
                rid
                for rid, rmeta in regular_by_id.items()
                if rmeta.get("key")
                and rmeta["key"][0] == akey[0]
                and rmeta["key"][1] == akey[1]
                and rmeta["key"][2] == akey[2]
            ]
            if len(matches) == 1:
                rid = matches[0]
                if tid not in index[rid]:
                    index[rid].append(tid)
            elif len(matches) > 1:
                logger.warning(
                    "INSE×Avaliação: fallback de título ambíguo para ADAP %s (%s) — "
                    "regulares candidatas=%s; fallback ignorado",
                    tid,
                    ameta.get("title"),
                    matches,
                )
    except Exception as exc:
        logger.warning("INSE×Avaliação: fallback de pareamento por título falhou: %s", exc)
    return index


def _discover_paired_adap_ids_for_regular(
    regular_test_id: str,
    filters: Dict[str, Any],
    bounds: Optional[Tuple[datetime, datetime]],
) -> List[str]:
    """
    Descobre IDs ADAP pareados a uma regular específica.
    1) coluna paired_regular_test_id
    2) fallback por título — só se a ADAP casar com exatamente esta regular
       (sem outras regulares no escopo com a mesma chave).
    """
    found: List[str] = []
    try:
        from app.services.adap_resultado_pareado import (
            extract_pairing_key,
            find_paired_adap_tests,
        )

        for t in find_paired_adap_tests(regular_test_id):
            tid = str(t.id)
            if tid not in found:
                found.append(tid)

        meta = _load_tests_meta([regular_test_id])
        regular_title = (meta.get(regular_test_id) or {}).get("title") or ""
        rkey = extract_pairing_key(regular_title)
        if not rkey:
            return found

        all_apps = _applications_by_class(filters, bounds, test_ids=None)
        # Regulares no escopo com a mesma chave (para detectar ambiguidade)
        regulars_same_key = set()
        for a in all_apps:
            if a.get("is_adap"):
                continue
            k = extract_pairing_key(a.get("title"))
            if (
                k
                and k[0] == rkey[0]
                and k[1] == rkey[1]
                and k[2] == rkey[2]
            ):
                regulars_same_key.add(a["test_id"])
        # Inclui a própria regular mesmo sem ClassTest no recorte
        regulars_same_key.add(str(regular_test_id))

        if len(regulars_same_key) > 1:
            logger.warning(
                "INSE×Avaliação: chave de título ambígua para regular %s (%s) — "
                "outras regulares=%s; fallback de título ignorado",
                regular_test_id,
                regular_title,
                sorted(regulars_same_key - {str(regular_test_id)}),
            )
            return found

        for a in all_apps:
            if not a.get("is_adap"):
                continue
            if a.get("paired_regular_test_id"):
                # Já coberto pela coluna (ou aponta para outra regular)
                continue
            akey = extract_pairing_key(a.get("title"))
            if not akey:
                continue
            if akey[0] == rkey[0] and akey[1] == rkey[1] and akey[2] == rkey[2]:
                tid = a["test_id"]
                if tid not in found:
                    found.append(tid)
    except Exception as exc:
        logger.warning(
            "INSE×Avaliação: descoberta de pares ADAP para %s falhou: %s",
            regular_test_id,
            exc,
        )
    return found


def resolve_avaliacao_por_aluno(
    students: Sequence[Any],
    filters: Dict[str, Any],
    *,
    avaliacao_id: Optional[str],
    bounds: Optional[Tuple[datetime, datetime]],
) -> Dict[str, Optional[Dict[str, Any]]]:
    """
    Resolve, por aluno, qual prova usar no comparativo.

    Retorno student_id -> None | {
      result_test_id, display_test_id, display_title, data_aplicacao, application_raw
    }

    - avaliacao específica (regular): regulares usam essa prova; ADAP 1/2 usam a
      prova ADAP pareada com ela (mesmo pareamento do modo Todas). ADAP 3 → None.
    - avaliacao all: última prova com resultado no recorte; ADAP 1/2 usa prova pareada.
    """
    from app.services.adap_objetivo import ADAP_OBJETIVO_EXCLUIDO, ADAP_OBJETIVO_NIVEIS
    from app.services.special_education import is_special_education_many

    student_list = [s for s in students if s is not None and getattr(s, "id", None)]
    if not student_list:
        return {}

    statuses = is_special_education_many(student_list)
    mode_all = not avaliacao_id or str(avaliacao_id).strip().lower() == "all"
    fixed_id = None if mode_all else str(avaliacao_id).strip()

    # No modo específico, carrega apps da regular + das ADAP pareadas (para data/turma).
    apps = _applications_by_class(
        filters,
        bounds,
        test_ids=[fixed_id] if fixed_id else None,
    )

    # No modo específico, se a prova não tiver ClassTest no período, ninguém tem prova.
    if fixed_id and bounds is not None and not apps:
        return {str(s.id): None for s in student_list}

    # Pareamento ADAP: sempre (Todas e avaliação específica).
    pair_index = _build_adap_pair_index(apps)
    if fixed_id:
        discovered = _discover_paired_adap_ids_for_regular(fixed_id, filters, bounds)
        for tid in discovered:
            if tid not in pair_index[fixed_id]:
                pair_index[fixed_id].append(tid)

    # Se há pares ADAP da regular fixa, inclui ClassTests dessas provas no escopo.
    if fixed_id and pair_index.get(fixed_id):
        adap_apps = _applications_by_class(
            filters,
            bounds,
            test_ids=pair_index[fixed_id],
        )
        seen_keys = {(a["test_id"], a["class_id"], str(a.get("application"))) for a in apps}
        for a in adap_apps:
            key = (a["test_id"], a["class_id"], str(a.get("application")))
            if key not in seen_keys:
                apps.append(a)
                seen_keys.add(key)

    candidate_test_ids = {a["test_id"] for a in apps}
    if mode_all:
        for adap_ids in pair_index.values():
            candidate_test_ids.update(adap_ids)
    elif fixed_id:
        candidate_test_ids.add(fixed_id)
        candidate_test_ids.update(pair_index.get(fixed_id) or [])

    student_ids = [str(s.id) for s in student_list]
    answers_map = _students_with_answers(student_ids, list(candidate_test_ids))

    apps_by_class: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for app in apps:
        apps_by_class[app["class_id"]].append(app)

    # Meta dos testes candidatos (para título / nível ADAP)
    meta = _load_tests_meta(list(candidate_test_ids))

    out: Dict[str, Optional[Dict[str, Any]]] = {}
    for student in student_list:
        sid = str(student.id)
        status = statuses.get(sid)
        level = getattr(status, "level", None) if status and status.is_special else None

        if level == ADAP_OBJETIVO_EXCLUIDO:
            out[sid] = None
            continue

        class_id = str(getattr(student, "class_id", "") or "")
        class_apps = apps_by_class.get(class_id, [])
        answered = answers_map.get(sid, set())

        def _app_for_test(test_id: str) -> Optional[Dict[str, Any]]:
            for app in class_apps:
                if app["test_id"] == test_id:
                    return app
            for app in apps:
                if app["test_id"] == test_id:
                    return app
            return None

        if not mode_all:
            # ---- avaliação específica ----
            if level in ADAP_OBJETIVO_NIVEIS:
                paired_ids = pair_index.get(fixed_id or "", []) or []
                matched = []
                for pid in paired_ids:
                    pmeta = meta.get(pid) or {}
                    if pmeta.get("adap_level") == level and pid in answered:
                        matched.append(pid)
                # Fallback: ClassTest da própria ADAP na turma, se nível bater
                if not matched:
                    for app in class_apps:
                        if (
                            app.get("is_adap")
                            and app.get("adap_level") == level
                            and app["test_id"] in answered
                            and (
                                app.get("paired_regular_test_id") == fixed_id
                                or app["test_id"] in paired_ids
                            )
                        ):
                            matched.append(app["test_id"])
                if not matched:
                    out[sid] = None
                    continue
                result_tid = sorted(set(matched))[0]
                # Data: preferir aplicação da ADAP; senão da regular
                chosen_app = _app_for_test(result_tid) or _app_for_test(fixed_id or "")
                display_title = (meta.get(result_tid) or {}).get("title") or result_tid
                out[sid] = {
                    "result_test_id": result_tid,
                    "display_test_id": result_tid,
                    "display_title": display_title,
                    "data_aplicacao": format_application_br(
                        chosen_app["application"] if chosen_app else None
                    ),
                    "application_raw": chosen_app["application"] if chosen_app else None,
                }
                continue

            # Regular: só a prova escolhida
            if fixed_id not in answered:
                out[sid] = None
                continue
            chosen_app = _app_for_test(fixed_id)
            title = (meta.get(fixed_id) or {}).get("title") or (
                chosen_app["title"] if chosen_app else fixed_id
            )
            out[sid] = {
                "result_test_id": fixed_id,
                "display_test_id": fixed_id,
                "display_title": title,
                "data_aplicacao": format_application_br(
                    chosen_app["application"] if chosen_app else None
                ),
                "application_raw": chosen_app["application"] if chosen_app else None,
            }
            continue

        # ---- modo Todas ----
        candidates: List[Tuple[datetime, str, str, str, Any]] = []
        # (sort_dt, result_test_id, display_test_id, display_title, application_raw)

        if level in ADAP_OBJETIVO_NIVEIS:
            # ADAP 1/2: percorre provas regulares da turma e usa ADAP pareada com resposta
            for app in class_apps:
                if app.get("is_adap"):
                    # Também aceita aplicação direta da prova ADAP na turma
                    if app.get("adap_level") == level and app["test_id"] in answered:
                        dt = app["application_dt"] or datetime.min
                        candidates.append((
                            dt,
                            app["test_id"],
                            app["test_id"],
                            app["title"] or app["test_id"],
                            app["application"],
                        ))
                    continue
                regular_id = app["test_id"]
                paired_ids = pair_index.get(regular_id) or []
                # Filtra pares do mesmo nível ADAP do aluno
                matched = []
                for pid in paired_ids:
                    pmeta = meta.get(pid) or {}
                    if pmeta.get("adap_level") == level and pid in answered:
                        matched.append(pid)
                if not matched:
                    continue
                # Se vários pares do mesmo nível, pega o primeiro estável
                result_tid = sorted(matched)[0]
                dt = app["application_dt"] or datetime.min
                display_title = (meta.get(result_tid) or {}).get("title") or result_tid
                candidates.append((
                    dt,
                    result_tid,
                    result_tid,
                    display_title,
                    app["application"],
                ))
        else:
            # Regular: última prova regular com resposta
            for app in class_apps:
                if app.get("is_adap"):
                    continue
                if app.get("adap_level") == ADAP_OBJETIVO_EXCLUIDO:
                    continue
                if app["test_id"] not in answered:
                    continue
                dt = app["application_dt"] or datetime.min
                candidates.append((
                    dt,
                    app["test_id"],
                    app["test_id"],
                    app["title"] or app["test_id"],
                    app["application"],
                ))

        if not candidates:
            out[sid] = None
            continue

        candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
        best = candidates[0]
        out[sid] = {
            "result_test_id": best[1],
            "display_test_id": best[2],
            "display_title": best[3],
            "data_aplicacao": format_application_br(best[4]),
            "application_raw": best[4],
        }

    return out


def avaliacao_titulo_relatorio(avaliacao_id: Optional[str], test_title: Optional[str] = None) -> str:
    if not avaliacao_id or str(avaliacao_id).strip().lower() == "all":
        return "Última prova do aluno"
    return test_title or str(avaliacao_id)
