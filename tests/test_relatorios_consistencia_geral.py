# -*- coding: utf-8 -*-
"""Consistência do GERAL entre caminhos de relatório (Regra B)."""

from types import SimpleNamespace

from app.services.evaluation_calculator import EvaluationCalculator as EC
from app.services.evolution_groups_service import (
    _has_matematica_nos_resultados,
    _resultados_para_geral_do_relatorio,
)
from app.utils.decimal_helpers import round_to_two_decimals
from app.utils.school_equal_weight_means import hierarchical_mean_grade_and_proficiency
from app.report_analysis.online_report_means import _subject_rows_from_results


def _merged(student_id, pt, mat, completo=True):
    media = (pt + mat) / 2
    return SimpleNamespace(
        student_id=student_id,
        grade=0.0,
        proficiency=media,
        completo=completo,
        classification="Básico",
        school_id_snapshot="escola-1",
        class_id_snapshot="turma-a",
        grade_id_snapshot="serie-1",
        subject_results={
            "pt": {"subject_name": "Português", "proficiency": pt, "grade": 0.0},
            "mat": {"subject_name": "Matemática", "proficiency": mat, "grade": 0.0},
        },
    )


def test_avaliacoes_e_compare_groups_mesma_media_turma():
    """Mesmos resultados completos → mesma nota/prof no nível turma."""
    rows = [
        _merged("a1", 172.75, 235.63),
        _merged("a2", 200.0, 250.0),
    ]
    for path_label in ("avaliacoes", "compare-groups"):
        filtrados = _resultados_para_geral_do_relatorio(rows)
        assert len(filtrados) == 2, path_label
        has_mat = _has_matematica_nos_resultados(filtrados)
        nota, prof = hierarchical_mean_grade_and_proficiency(
            filtrados,
            "turma",
            course_name="Anos Iniciais",
            subject_name="GERAL",
            has_matematica=has_mat,
        )
        expected_prof = round_to_two_decimals(
            ((172.75 + 235.63) / 2 + (200.0 + 250.0) / 2) / 2
        )
        assert round(prof, 2) == expected_prof
        assert nota == EC.calculate_grade(
            expected_prof, "Anos Iniciais", "GERAL", has_matematica=True
        )


def test_parcial_excluido_do_geral_compare_groups():
    rows = [
        _merged("a1", 172.75, 235.63, completo=True),
        _merged("a2", 200.0, 250.0, completo=False),
    ]
    filtrados = _resultados_para_geral_do_relatorio(rows)
    assert [r.student_id for r in filtrados] == ["a1"]


def test_online_report_subject_rows_geral_usa_subject_results():
    result = SimpleNamespace(
        student_id="a1",
        grade=5.5,
        proficiency=204.19,
        subject_results={
            "pt": {"subject_name": "Português", "proficiency": 172.75, "grade": 4.5},
            "mat": {"subject_name": "Matemática", "proficiency": 235.63, "grade": 6.7},
        },
        school_id_snapshot="s1",
        class_id_snapshot="c1",
        grade_id_snapshot="g1",
    )
    rows = _subject_rows_from_results([result], "GERAL")
    assert len(rows) == 1
    nota, prof = hierarchical_mean_grade_and_proficiency(
        [
            SimpleNamespace(
                student_id="a1",
                grade=5.5,
                proficiency=204.19,
                subject_results=result.subject_results,
                school_id_snapshot="s1",
                class_id_snapshot="c1",
                grade_id_snapshot="g1",
            )
        ],
        "turma",
        course_name="Anos Iniciais",
        subject_name="GERAL",
        has_matematica=True,
    )
    media = round_to_two_decimals((172.75 + 235.63) / 2)
    assert round(prof, 2) == media
    assert nota == EC.calculate_grade(
        media, "Anos Iniciais", "GERAL", has_matematica=True
    )
    assert nota != round((4.5 + 6.7) / 2, 2)
