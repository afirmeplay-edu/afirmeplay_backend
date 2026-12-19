# -*- coding: utf-8 -*-
"""Matriz de habilidade: nome, filtro e inferência pelo código."""

from app.utils.skill_matriz import (
    MATRIZES_COM_DX_PROVISORIO,
    infer_matriz_from_code,
    is_dx_code,
    normalize_matriz_name,
    parse_matriz_filter,
)


def test_filtro_todos_nao_restringe():
    assert parse_matriz_filter(None) == (None, None)
    assert parse_matriz_filter("") == (None, None)
    assert parse_matriz_filter("todos") == (None, None)
    assert parse_matriz_filter("TODAS") == (None, None)


def test_filtro_aceita_nome_cadastrado_ou_inicial():
    value, err = parse_matriz_filter("caed")
    assert value == "CAED"
    assert err is None
    value, err = parse_matriz_filter("SPAECE")
    assert value == "SPAECE"
    assert err is None


def test_nome_de_matriz():
    name, err = normalize_matriz_name("  spaece ")
    assert name == "spaece"
    assert err is None
    name, err = normalize_matriz_name("saeb")
    assert name == "SAEB"
    assert err is None
    name, err = normalize_matriz_name("  ")
    assert name is None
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
