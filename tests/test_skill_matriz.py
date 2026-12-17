# -*- coding: utf-8 -*-
"""Matriz de habilidade: valor gravado e filtro todos/todas."""

from app.utils.skill_matriz import (
    MATRIZES_COM_DX_PROVISORIO,
    infer_matriz_from_code,
    is_dx_code,
    parse_matriz_filter,
    parse_stored_matriz,
)


def test_matriz_ausente_nao_grava():
    informed, value, err = parse_stored_matriz({"code": "EF01MA01"})
    assert informed is False
    assert value is None
    assert err is None


def test_matriz_vazia_limpa():
    informed, value, err = parse_stored_matriz({"matriz": ""})
    assert informed is True
    assert value is None
    assert err is None
    informed, value, err = parse_stored_matriz({"matriz": None})
    assert value is None
    assert err is None


def test_matriz_aceita_canonico_sem_case():
    informed, value, err = parse_stored_matriz({"matriz": "saeb/bncc"})
    assert informed is True
    assert value == "SAEB/BNCC"
    assert err is None
    _, value, err = parse_stored_matriz({"matriz": "BNCC"})
    assert value == "BNCC"
    assert err is None


def test_matriz_recusada():
    _, value, err = parse_stored_matriz({"matriz": "ENEM"})
    assert value is None
    assert err


def test_filtro_todos_nao_restringe():
    assert parse_matriz_filter(None) == (None, None)
    assert parse_matriz_filter("") == (None, None)
    assert parse_matriz_filter("todos") == (None, None)
    assert parse_matriz_filter("TODAS") == (None, None)


def test_filtro_matriz_especifica():
    value, err = parse_matriz_filter("caed")
    assert value == "CAED"
    assert err is None
    value, err = parse_matriz_filter("qualquer")
    assert value is None
    assert err


def test_infer_matriz_pelo_codigo():
    assert infer_matriz_from_code("EF01MA01") == "BNCC"
    assert infer_matriz_from_code("ef15lp01") == "BNCC"
    assert infer_matriz_from_code("2EF01_M") == "CAED"
    assert infer_matriz_from_code("1EF12_M") == "CAED"
    assert infer_matriz_from_code("9A2.3") == "SAEB/BNCC"
    assert infer_matriz_from_code("2E1.1") == "SAEB/BNCC"
    assert infer_matriz_from_code("D1") is None
    assert infer_matriz_from_code("EI01EO01") is None


def test_dx_provisorio_saeb_e_saveal():
    assert is_dx_code("D1")
    assert is_dx_code("d12")
    assert not is_dx_code("EF15_D1")
    assert MATRIZES_COM_DX_PROVISORIO == {"SAEB", "SAVEAL"}
