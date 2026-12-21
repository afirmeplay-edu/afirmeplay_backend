# -*- coding: utf-8 -*-
"""Recorte regular/ADAP e nota válida, o mesmo contrato de Resultados.

A participação continua no censo, com o resultado cru. A nota usa o
pareamento: regular na prova regular, ADAP 1 ou 2 na prova pareada.
"""
from __future__ import annotations

from typing import Any, Iterable, List, Optional, Sequence

from app.services.alunos_resultado_filtro import (
    filtrar_alunos_resultado,
    filtro_restringe,
)


def resultados_para_notas(
    test_ids: Sequence[Any],
    students: Sequence[Any],
    results: Sequence[Any],
    alunos_filtro: Optional[str],
    *,
    parear: bool,
) -> List[Any]:
    """Notas do recorte. Sem pareamento, só corta quem entra."""
    from app.services.adap_resultado_pareado import apply_pareamento_to_universe

    roster = list(filtrar_alunos_resultado(students, alunos_filtro))
    allowed = {str(getattr(student, "id", "") or "") for student in roster}
    ids = [str(test_id) for test_id in test_ids if test_id]
    if not ids:
        return []
    if not parear:
        return [
            row
            for row in results or []
            if str(getattr(row, "student_id", "") or "") in allowed
            and str(getattr(row, "test_id", "") or "") in set(ids)
        ]

    kept: List[Any] = []
    seen = set()
    for test_id in ids:
        _, rows, _ = apply_pareamento_to_universe(test_id, roster, results or [])
        for row in rows:
            student_id = str(getattr(row, "student_id", "") or "")
            if student_id not in allowed:
                continue
            if str(getattr(row, "test_id", "") or "") != test_id:
                continue
            key = (student_id, test_id)
            if key in seen:
                continue
            seen.add(key)
            kept.append(row)
    return kept


def linhas_com_nota_valida(
    linhas: Sequence[Any],
    notas: Sequence[Any],
    students: Sequence[Any],
    alunos_filtro: Optional[str],
) -> List[dict]:
    """Linhas de níveis/ranking com a nota da modalidade certa."""
    roster = {
        str(getattr(student, "id", "") or ""): student
        for student in filtrar_alunos_resultado(students, alunos_filtro)
    }
    existentes = {
        str(row.get("id") or ""): row for row in (linhas or []) if isinstance(row, dict)
    }
    saida: List[dict] = []
    for row in notas or []:
        student_id = str(getattr(row, "student_id", "") or "")
        if filtro_restringe(alunos_filtro) and student_id not in roster:
            continue
        if not filtro_restringe(alunos_filtro) and student_id not in roster:
            continue
        base = dict(existentes.get(student_id) or {})
        student = roster.get(student_id)
        base["id"] = student_id
        if not base.get("nome") and student is not None:
            base["nome"] = getattr(student, "name", "") or ""
        base["nota_geral"] = getattr(row, "grade", None)
        base["proficiencia_geral"] = getattr(row, "proficiency", None)
        base["nivel_proficiencia_geral"] = getattr(row, "classification", None)
        base["status_geral"] = (
            "concluida" if getattr(row, "classification", None) else "pendente"
        )
        base["total_acertos_geral"] = getattr(row, "correct_answers", 0) or 0
        base["total_questoes_geral"] = getattr(row, "total_questions", 0) or 0
        saida.append(base)
    return saida


def _ids_unicos_ordenados(test_ids: Sequence[Any]) -> List[str]:
    ids: List[str] = []
    seen = set()
    for test_id in test_ids or []:
        value = str(test_id or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        ids.append(value)
    return ids


def carregar_universo_das_provas(
    test_ids: Sequence[Any],
    *,
    municipio_id: Any = None,
    alunos_filtro: Optional[str] = "todos",
    parear: bool = False,
    class_ids: Optional[Iterable[Any]] = None,
    school_ids: Optional[Iterable[Any]] = None,
    application_ids: Optional[Sequence[Any]] = None,
):
    """Matrícula, notas e censo para uma ou mais provas (união de turmas/alunos).

    O censo usa o resultado cru; as notas respeitam o recorte/pareamento.
    """
    from app.models.classTest import ClassTest
    from app.models.evaluationResult import EvaluationResult
    from app.models.student import Student
    from app.services.application_cycle_service import apply_cycle_filter
    from app.services.participation_census_shadow import montar_censo_carregado

    ids = _ids_unicos_ordenados(test_ids)
    if not ids:
        return [], [], None

    class_q = ClassTest.query.filter(ClassTest.test_id.in_(ids))
    class_q = apply_cycle_filter(
        class_q,
        ClassTest.application_id,
        application_ids,
        test_column=ClassTest.test_id,
        test_ids=ids,
    )
    class_tests = class_q.all()
    if class_ids is not None:
        permitidas = {str(item) for item in class_ids if item}
        class_tests = [
            item for item in class_tests if str(getattr(item, "class_id", "") or "") in permitidas
        ]
    turma_ids = [item.class_id for item in class_tests if getattr(item, "class_id", None)]
    if turma_ids:
        q = (
            Student.query_ativos()
            if hasattr(Student, "query_ativos")
            else Student.query
        )
        students = q.filter(Student.class_id.in_(turma_ids)).all()
    else:
        students = []
    if school_ids:
        escolas = {str(item) for item in school_ids if item}
        students = [
            student
            for student in students
            if str(getattr(student, "school_id", "") or "") in escolas
        ]
        turmas_restantes = {str(getattr(student, "class_id", "") or "") for student in students}
        class_tests = [
            item
            for item in class_tests
            if str(getattr(item, "class_id", "") or "") in turmas_restantes
        ]
    student_ids = [student.id for student in students]
    results_q = EvaluationResult.query.filter(
        EvaluationResult.test_id.in_(ids),
        EvaluationResult.student_id.in_(student_ids),
    )
    results_q = apply_cycle_filter(
        results_q,
        EvaluationResult.application_id,
        application_ids,
        test_column=EvaluationResult.test_id,
        test_ids=ids,
    )
    results = results_q.all() if student_ids else []
    notas = resultados_para_notas(
        ids, students, results, alunos_filtro, parear=parear
    )
    try:
        censo = montar_censo_carregado(
            municipio_id=municipio_id,
            universo=alunos_filtro or "todos",
            test_ids=ids,
            alunos=students,
            class_tests=class_tests,
            resultados=results,
        )
    except Exception:
        censo = None
    return students, notas, censo


def carregar_universo_da_prova(
    test_id: Any,
    *,
    municipio_id: Any = None,
    alunos_filtro: Optional[str] = "todos",
    parear: bool = False,
    class_ids: Optional[Iterable[Any]] = None,
    school_ids: Optional[Iterable[Any]] = None,
    application_ids: Optional[Sequence[Any]] = None,
):
    """Compat: uma prova. Preferir ``carregar_universo_das_provas`` para pacotes."""
    return carregar_universo_das_provas(
        [test_id],
        municipio_id=municipio_id,
        alunos_filtro=alunos_filtro,
        parear=parear,
        class_ids=class_ids,
        school_ids=school_ids,
        application_ids=application_ids,
    )
