# -*- coding: utf-8 -*-
"""
Médias de proficiência/nota do relatório online (/reports/dados-json).

Usa EvaluationResult + subject_results e Regra B
(``hierarchical_mean_grade_and_proficiency``). Não remonta nota a partir de
StudentAnswer.
"""
from __future__ import annotations

from collections import OrderedDict
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import joinedload

from app.models.classTest import ClassTest
from app.models.evaluationResult import EvaluationResult
from app.models.student import Student
from app.models.studentClass import Class
from app.models.test import Test
from app.services.cartao_resposta.proficiency_by_subject import is_subject_entry_absent
from app.utils.decimal_helpers import round_to_two_decimals
from app.utils.school_equal_weight_means import hierarchical_mean_grade_and_proficiency


def _report_scope_to_hierarchical_target(scope_type: Optional[str]) -> str:
    s = (scope_type or "").strip().lower()
    if s in {"city", "all", "municipio"}:
        return "municipio"
    if s in {"school", "escola"}:
        return "escola"
    return "turma"


def _subject_rows_from_results(
    results: Sequence[Any],
    subject_name: str,
) -> List[SimpleNamespace]:
    rows: List[SimpleNamespace] = []
    for result in results or []:
        if subject_name == "GERAL":
            try:
                g = float(getattr(result, "grade", None) or 0)
                p = float(getattr(result, "proficiency")) if getattr(result, "proficiency", None) is not None else None
            except (TypeError, ValueError):
                continue
            if p is None:
                continue
            rows.append(
                SimpleNamespace(
                    student_id=getattr(result, "student_id", None),
                    grade=g,
                    proficiency=p,
                    subject_results=getattr(result, "subject_results", None),
                    school_id_snapshot=getattr(result, "school_id_snapshot", None),
                    class_id_snapshot=getattr(result, "class_id_snapshot", None),
                    grade_id_snapshot=getattr(result, "grade_id_snapshot", None),
                )
            )
            continue

        raw = getattr(result, "subject_results", None) or {}
        if not isinstance(raw, dict):
            continue
        for data in raw.values():
            if not isinstance(data, dict) or is_subject_entry_absent(data):
                continue
            name = str(data.get("subject_name") or "").strip()
            if name != subject_name:
                continue
            if data.get("proficiency") is None:
                continue
            try:
                p = float(data.get("proficiency") or 0)
                g = float(data.get("grade") or 0)
            except (TypeError, ValueError):
                continue
            rows.append(
                SimpleNamespace(
                    student_id=getattr(result, "student_id", None),
                    grade=g,
                    proficiency=p,
                    school_id_snapshot=getattr(result, "school_id_snapshot", None),
                    class_id_snapshot=getattr(result, "class_id_snapshot", None),
                    grade_id_snapshot=getattr(result, "grade_id_snapshot", None),
                )
            )
    return rows


def _placement_class_id(result: Any, students_by_id: Dict[str, Any]) -> Optional[str]:
    snap = getattr(result, "class_id_snapshot", None)
    if snap is not None:
        return str(snap)
    sid = getattr(result, "student_id", None)
    st = students_by_id.get(str(sid)) if sid is not None else None
    if st is not None and getattr(st, "class_id", None) is not None:
        return str(st.class_id)
    return None


def _placement_school_id(
    result: Any,
    students_by_id: Dict[str, Any],
    classes_by_id: Dict[str, Any],
) -> Optional[str]:
    snap = getattr(result, "school_id_snapshot", None)
    if snap:
        return str(snap)
    cid = _placement_class_id(result, students_by_id)
    if not cid:
        return None
    co = classes_by_id.get(cid)
    if co is not None and getattr(co, "school_id", None):
        return str(co.school_id)
    return None


def build_online_proficiencia_nota(
    evaluation_id: str,
    class_tests: List[ClassTest],
    *,
    scope_type: str = "school",
    course_name: Optional[str] = None,
    disciplina_order: Optional[Sequence[str]] = None,
    include_municipal_by_subject: bool = False,
    media_municipal_fn=None,
    media_municipal_nota_fn=None,
    alunos: str = "todos",
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Retorna (proficiencia_payload, nota_payload) no shape do relatório online.

    ``scope_type`` city/all → por_escola + media_geral municipal;
    school/teacher → por_turma + media_geral da escola.

    ``alunos`` usa o mesmo contrato de Resultados (``alunos_resultado_filtro``):
    ``todos`` | ``regular`` | ``regular_adap`` | ``adap``.
    """
    test = Test.query.get(evaluation_id)
    if not test:
        return {}, {}

    if course_name is None:
        course_name = "Anos Iniciais"
        try:
            from app.utils.response_formatters import _get_education_stage_safely

            if getattr(test, "course", None):
                course_obj = _get_education_stage_safely(test.course)
                if course_obj and getattr(course_obj, "name", None):
                    course_name = course_obj.name
        except Exception:
            pass

    from app.services.application_cycle_service import cycle_filter_from_request

    evaluation_results = cycle_filter_from_request(
        EvaluationResult.query.options(joinedload(EvaluationResult.student)).filter_by(
            test_id=str(evaluation_id)
        ),
        EvaluationResult,
        [str(evaluation_id)],
    ).all()

    # Universo ADAP/regular via serviço central (não reimplementar filtro aqui).
    from app.services.alunos_resultado_filtro import aplicar_universo_alunos

    students_for_filter = [
        r.student
        for r in evaluation_results
        if getattr(r, "student", None) is not None
    ]
    _students_f, evaluation_results = aplicar_universo_alunos(
        students_for_filter,
        alunos or "todos",
        evaluation_results,
    )
    evaluation_results = list(evaluation_results)

    class_ids = [ct.class_id for ct in (class_tests or []) if getattr(ct, "class_id", None)]
    classes = Class.query.filter(Class.id.in_(class_ids)).all() if class_ids else []
    classes_by_id = {str(c.id): c for c in classes}
    students_by_id = {
        str(r.student_id): r.student
        for r in evaluation_results
        if getattr(r, "student", None) is not None and getattr(r, "student_id", None)
    }

    # Filtrar resultados às turmas do escopo (snapshot ou matrícula).
    scoped: List[Any] = []
    allow = {str(c) for c in class_ids}
    for result in evaluation_results:
        cid = _placement_class_id(result, students_by_id)
        if allow and cid not in allow:
            continue
        if getattr(result, "proficiency", None) is None:
            continue
        scoped.append(result)

    names: List[str] = []
    seen = set()
    for name in disciplina_order or []:
        if name and name not in seen and name != "GERAL":
            seen.add(name)
            names.append(name)
    for result in scoped:
        raw = getattr(result, "subject_results", None) or {}
        if not isinstance(raw, dict):
            continue
        for data in raw.values():
            if not isinstance(data, dict) or is_subject_entry_absent(data):
                continue
            name = str(data.get("subject_name") or "").strip()
            if name and name not in seen:
                seen.add(name)
                names.append(name)
    if not names and getattr(test, "subject_rel", None) and test.subject_rel.name:
        names = [test.subject_rel.name]
    names_with_geral = list(names) + (["GERAL"] if scoped else [])

    has_matematica = any("matem" in n.lower() for n in names) or None
    level_root = _report_scope_to_hierarchical_target(scope_type)
    by_school = level_root == "municipio"

    school_ids = sorted(
        {
            sid
            for sid in (
                _placement_school_id(r, students_by_id, classes_by_id) for r in scoped
            )
            if sid
        }
    )
    school_names: Dict[str, str] = {}
    if school_ids:
        from app.models.school import School

        for school in School.query.filter(School.id.in_(school_ids)).all():
            school_names[str(school.id)] = school.name or "Escola"

    turmas_sorted = sorted(classes, key=lambda c: (c.name or "").upper())

    prof_out: Dict[str, Any] = OrderedDict()
    nota_out: Dict[str, Any] = OrderedDict()

    for name in names_with_geral:
        full_rows = _subject_rows_from_results(scoped, name)
        mg, mp = hierarchical_mean_grade_and_proficiency(
            full_rows,
            level_root,
            course_name=course_name or "Anos Iniciais",
            subject_name=name,
            has_matematica=has_matematica if name == "GERAL" else None,
        )

        if by_school:
            por_escola_p: List[Dict[str, Any]] = []
            por_escola_n: List[Dict[str, Any]] = []
            for sid in school_ids:
                sub = [
                    r
                    for r in scoped
                    if _placement_school_id(r, students_by_id, classes_by_id) == sid
                ]
                rows_s = _subject_rows_from_results(sub, name)
                sg, sp = hierarchical_mean_grade_and_proficiency(
                    rows_s,
                    "escola",
                    course_name=course_name or "Anos Iniciais",
                    subject_name=name,
                    has_matematica=has_matematica if name == "GERAL" else None,
                )
                label = school_names.get(sid) or "Escola"
                n_alunos = len({str(getattr(r, "student_id", "")) for r in sub})
                por_escola_p.append(
                    {
                        "escola": label,
                        "proficiencia": round_to_two_decimals(sp),
                        "total_alunos": n_alunos,
                    }
                )
                por_escola_n.append(
                    {
                        "escola": label,
                        "nota": round_to_two_decimals(sg),
                        "total_alunos": n_alunos,
                    }
                )
            prof_out[name] = {
                "por_escola": por_escola_p,
                "media_geral": round_to_two_decimals(mp),
            }
            nota_out[name] = {
                "por_escola": por_escola_n,
                "media_geral": round_to_two_decimals(mg),
            }
        else:
            por_turma_p: List[Dict[str, Any]] = []
            por_turma_n: List[Dict[str, Any]] = []
            for turma in turmas_sorted:
                cid = str(turma.id)
                sub = [
                    r
                    for r in scoped
                    if _placement_class_id(r, students_by_id) == cid
                ]
                rows_t = _subject_rows_from_results(sub, name)
                tg, tp = hierarchical_mean_grade_and_proficiency(
                    rows_t,
                    "turma",
                    course_name=course_name or "Anos Iniciais",
                    subject_name=name,
                    has_matematica=has_matematica if name == "GERAL" else None,
                )
                label = turma.name or "Turma"
                por_turma_p.append(
                    {
                        "turma": label,
                        "turma_id": cid,
                        "proficiencia": round_to_two_decimals(tp),
                    }
                )
                por_turma_n.append(
                    {
                        "turma": label,
                        "turma_id": cid,
                        "nota": round_to_two_decimals(tg),
                    }
                )
            prof_out[name] = {
                "por_turma": por_turma_p,
                "media_geral": round_to_two_decimals(mp),
            }
            nota_out[name] = {
                "por_turma": por_turma_n,
                "media_geral": round_to_two_decimals(mg),
            }

    # Mover GERAL para o final
    for bag in (prof_out, nota_out):
        if "GERAL" in bag:
            geral = bag.pop("GERAL")
            bag["GERAL"] = geral

    prof_payload: Dict[str, Any] = {"por_disciplina": prof_out}
    nota_payload: Dict[str, Any] = {"por_disciplina": nota_out}

    if include_municipal_by_subject and not by_school:
        # Compat: escola ainda anexa média municipal por disciplina (legado).
        question_disciplines = {n: n for n in names}
        if callable(media_municipal_fn):
            prof_payload["media_municipal_por_disciplina"] = media_municipal_fn(
                evaluation_id, question_disciplines
            )
        if callable(media_municipal_nota_fn):
            nota_payload["media_municipal_por_disciplina"] = media_municipal_nota_fn(
                evaluation_id, question_disciplines
            )

    return prof_payload, nota_payload
