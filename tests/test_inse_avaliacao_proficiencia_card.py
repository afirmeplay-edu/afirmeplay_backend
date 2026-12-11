# -*- coding: utf-8 -*-
"""Testes unitários do card Proficiência Média no relatório INSE x Avaliação."""
from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import app.models  # noqa: F401  # Evita import circular socioeconomic_forms.models <-> app.models
from app.socioeconomic_forms.services import inse_saeb_service as svc


def _fake_result(
    student_id: str,
    proficiency: float | None,
    class_id: str = "cls-1",
    school_id: str = "sch-1",
    grade_id: str = "ser-4",
):
    return SimpleNamespace(
        student_id=student_id,
        proficiency=proficiency,
        grade=0.0,
        school_id_snapshot=school_id,
        class_id_snapshot=class_id,
        grade_id_snapshot=grade_id,
        subject_results={},
    )


def test_card_avaliacao_especifica_delega_para_resultado_escopo():
    fake_payload = SimpleNamespace(
        indicadores=SimpleNamespace(
            proficiencia_media=216.19,
            classificacao="Adequado",
        )
    )
    fake_apps = [
        {"class_id": "cls-a", "test_id": "test-1"},
        {"class_id": "cls-b", "test_id": "test-1"},
        {"class_id": "cls-a", "test_id": "test-1"},
    ]

    with patch(
        "app.socioeconomic_forms.services.inse_avaliacao_selection._applications_by_class",
        return_value=fake_apps,
    ) as mock_apps, patch.object(
        svc, "carregar_resultado_escopo", return_value=fake_payload
    ) as mock_carregar:
        media, nivel = svc._calcular_proficiencia_e_classificacao_card(
            mode_all=False,
            avaliacao_key="test-1",
            filters={
                "municipio": "mun-1",
                "escola": "sch-1",
                "serie": "ser-4",
                "turma": "cls-a,cls-b",
            },
            alunos_filtro="regular",
            target_raca=None,
            target_raca_grupo=None,
            bounds=None,
            results_filtrados=[_fake_result("st-1", 212.48)],
            course_name_por_aluno={"st-1": "Anos Iniciais"},
            default_course="Anos Iniciais",
            has_mat=False,
            target_level="turma",
        )

    assert media == 216.19
    assert nivel == "Adequado"
    mock_apps.assert_called_once()
    mock_carregar.assert_called_once()
    call_args, call_kwargs = mock_carregar.call_args
    assert call_args == (["test-1"],)
    assert call_kwargs["alunos"] == "regular"
    assert call_kwargs["modalidade"] == "online"
    assert call_kwargs["target_level"] == "turma"
    assert call_kwargs["escopo"]["municipio_id"] == "mun-1"
    assert call_kwargs["escopo"]["school_ids"] == ["sch-1"]
    assert call_kwargs["escopo"]["school_id"] == "sch-1"
    assert call_kwargs["escopo"]["serie_id"] == "ser-4"
    assert call_kwargs["escopo"]["class_id"] is None
    assert call_kwargs["escopo"]["class_ids"] == ["cls-a", "cls-b"]


def test_card_fallback_com_filtro_raca_cor_classifica_media_dos_respondentes():
    results = [
        _fake_result("st-1", 190.0, class_id="cls-a"),
        _fake_result("st-2", 210.0, class_id="cls-a"),
    ]
    with patch.object(svc, "carregar_resultado_escopo") as mock_carregar:
        media, nivel = svc._calcular_proficiencia_e_classificacao_card(
            mode_all=False,
            avaliacao_key="test-1",
            filters={"escola": "sch-1"},
            alunos_filtro="regular",
            target_raca="Parda",
            target_raca_grupo=None,
            bounds=None,
            results_filtrados=results,
            course_name_por_aluno={"st-1": "Anos Iniciais", "st-2": "Anos Iniciais"},
            default_course="Anos Iniciais",
            has_mat=True,
            target_level="turma",
        )

    mock_carregar.assert_not_called()
    assert media == 200.0
    assert nivel == "Básico"


def test_card_fallback_com_periodo_preenchido_nao_usa_resultado_escopo():
    results = [
        _fake_result("st-1", 230.0, class_id="cls-a"),
        _fake_result("st-2", 240.0, class_id="cls-a"),
    ]
    bounds = (datetime(2026, 3, 1), datetime(2026, 5, 31))
    with patch.object(svc, "carregar_resultado_escopo") as mock_carregar:
        media, nivel = svc._calcular_proficiencia_e_classificacao_card(
            mode_all=False,
            avaliacao_key="test-1",
            filters={"escola": "sch-1"},
            alunos_filtro="regular",
            target_raca=None,
            target_raca_grupo=None,
            bounds=bounds,
            results_filtrados=results,
            course_name_por_aluno={"st-1": "Anos Iniciais", "st-2": "Anos Iniciais"},
            default_course="Anos Iniciais",
            has_mat=True,
            target_level="turma",
        )

    mock_carregar.assert_not_called()
    assert media == 235.0
    assert nivel == "Adequado"


def test_card_mode_all_com_cursos_misturados_devolve_nivel_none():
    results = [
        _fake_result("st-1", 210.0, class_id="cls-a"),
        _fake_result("st-2", 260.0, class_id="cls-b"),
    ]
    with patch.object(svc, "carregar_resultado_escopo") as mock_carregar:
        media, nivel = svc._calcular_proficiencia_e_classificacao_card(
            mode_all=True,
            avaliacao_key="all",
            filters={"escola": "sch-1"},
            alunos_filtro="regular",
            target_raca=None,
            target_raca_grupo=None,
            bounds=None,
            results_filtrados=results,
            course_name_por_aluno={"st-1": "Anos Iniciais", "st-2": "Anos Finais"},
            default_course="Anos Iniciais",
            has_mat=True,
            target_level="turma",
        )

    mock_carregar.assert_not_called()
    assert media == 235.0
    assert nivel is None


def test_card_mode_all_com_curso_unico_classifica_media():
    results = [
        _fake_result("st-1", 210.0, class_id="cls-a"),
        _fake_result("st-2", 220.0, class_id="cls-a"),
    ]
    media, nivel = svc._calcular_proficiencia_e_classificacao_card(
        mode_all=True,
        avaliacao_key="all",
        filters={"escola": "sch-1"},
        alunos_filtro="regular",
        target_raca=None,
        target_raca_grupo=None,
        bounds=None,
        results_filtrados=results,
        course_name_por_aluno={"st-1": "Anos Iniciais", "st-2": "Anos Iniciais"},
        default_course="Anos Iniciais",
        has_mat=False,
        target_level="turma",
    )

    assert media == 215.0
    assert nivel == "Adequado"


def test_card_fallback_sem_resultados_validos_devolve_zero_e_none():
    media, nivel = svc._calcular_proficiencia_e_classificacao_card(
        mode_all=False,
        avaliacao_key="test-1",
        filters={"escola": "sch-1"},
        alunos_filtro="regular",
        target_raca="Indígena",
        target_raca_grupo=None,
        bounds=None,
        results_filtrados=[],
        course_name_por_aluno={},
        default_course="Anos Iniciais",
        has_mat=True,
        target_level="turma",
    )

    assert media == 0.0
    assert nivel is None


def test_empty_report_inclui_nivel_classificacao_none():
    fake_form = SimpleNamespace(id="form-1", title="Form 1")
    fake_test = SimpleNamespace(
        id="test-1",
        title="Avaliação 1",
        subjects_info=[],
        subject=None,
        subject_rel=None,
    )

    empty = svc.InseAvaliacaoService._empty_report(
        fake_form,
        fake_test,
        "test-1",
        {"alunos": "regular"},
    )

    assert empty["resumo"]["media_proficiencia_escopo"] == 0.0
    assert empty["resumo"]["nivel_classificacao"] is None
