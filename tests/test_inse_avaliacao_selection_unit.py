# -*- coding: utf-8 -*-
"""Testes unitários (sem banco) da seleção de período / título — Etapa 2C.

Carrega o módulo via importlib para evitar o ciclo
socioeconomic_forms.services ↔ models (weasyprint/cffi no Windows).
"""

import importlib.util
from datetime import datetime
from pathlib import Path

import pytest

_MOD_PATH = (
    Path(__file__).resolve().parents[1]
    / "app"
    / "socioeconomic_forms"
    / "services"
    / "inse_avaliacao_selection.py"
)
_SPEC = importlib.util.spec_from_file_location("inse_avaliacao_selection_isolated", _MOD_PATH)
assert _SPEC and _SPEC.loader
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)

periodo_bounds = _MOD.periodo_bounds
format_periodo_label = _MOD.format_periodo_label
avaliacao_titulo_relatorio = _MOD.avaliacao_titulo_relatorio
class_test_application_in_period = _MOD.class_test_application_in_period


def test_periodo_bounds_inicio_fim():
    bounds = periodo_bounds("2026-03", "2026-05")
    assert bounds is not None
    start, end = bounds
    assert start.year == 2026 and start.month == 3 and start.day == 1
    assert end.year == 2026 and end.month == 5 and end.day == 31


def test_periodo_bounds_somente_inicio():
    bounds = periodo_bounds("2026-04", None)
    assert bounds is not None
    assert bounds[0].month == 4 and bounds[1].month == 4


def test_periodo_bounds_invertido_raises():
    with pytest.raises(ValueError):
        periodo_bounds("2026-06", "2026-01")


def test_periodo_bounds_vazio():
    assert periodo_bounds(None, None) is None
    assert periodo_bounds("all", "all") is None


def test_format_periodo_label():
    label = format_periodo_label("2026-04", "2026-04")
    assert label == "01/04/2026 - 30/04/2026"


def test_avaliacao_titulo_all():
    assert avaliacao_titulo_relatorio("all") == "Última prova do aluno"
    assert avaliacao_titulo_relatorio("abc", "2º Avalia") == "2º Avalia"


def test_periodo_filtra_somente_aplicacao_da_prova():
    """
    Contrato 2C: o período restringe ClassTest.application.
    O questionário NÃO é filtrado por data de resposta no gerar_relatorio.
    """
    bounds_jun = periodo_bounds("2026-06", "2026-06")
    bounds_set = periodo_bounds("2026-09", "2026-09")
    assert class_test_application_in_period("2026-06-06T13:07:00-03:00", bounds_jun) is True
    assert class_test_application_in_period("2026-06-06T13:07:00-03:00", bounds_set) is False
    assert class_test_application_in_period("2026-09-17T22:44:00-03:00", bounds_set) is True
    assert class_test_application_in_period("2026-09-17T22:44:00-03:00", None) is True
