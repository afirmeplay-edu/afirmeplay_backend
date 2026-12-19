# -*- coding: utf-8 -*-
"""Nomes de matriz, inferência pelo código e leitura dos filtros."""

import re

ALLOWED_MATRIZES = ("BNCC", "SAEB", "CAED", "SAEB/BNCC", "SAVEAL")

_CANONICAL = {item.upper(): item for item in ALLOWED_MATRIZES}

# Filtro que não restringe por matriz: entram habilidades com e sem matriz.
_FILTER_ALL = {"todos", "todas", "all"}

_CAED_CODE = re.compile(r"^\d+EF", re.IGNORECASE)
_SAEB_BNCC_CODE = re.compile(r"^\d+[A-Za-z]\d+\.\d+$")
_DX_CODE = re.compile(r"^D\d+$", re.IGNORECASE)

# Enquanto D* não tiver nenhum vínculo, SAEB e SAVEAL mostram as mesmas.
MATRIZES_COM_DX_PROVISORIO = frozenset({"SAEB", "SAVEAL"})

NAME_MAX = 100


def is_dx_code(code):
    """True para códigos tipo D1, D2."""
    if code is None:
        return False
    return bool(_DX_CODE.match(str(code).strip()))


def infer_matriz_from_code(code):
    """Infere o nome da matriz pelo código. None se não houver regra segura."""
    if code is None:
        return None
    text = str(code).strip()
    if not text:
        return None
    if text.upper().startswith("EF"):
        return "BNCC"
    if _CAED_CODE.match(text):
        return "CAED"
    if _SAEB_BNCC_CODE.match(text):
        return "SAEB/BNCC"
    return None


def canonical_matriz(value):
    """Devolve o nome padrão das matrizes iniciais, ou None."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return _CANONICAL.get(text.upper())


def normalize_matriz_name(value):
    """
    Nome de matriz para cadastro.
    Retorna (nome, erro). Nomes das matrizes iniciais são gravados no formato padrão.
    """
    if value is None:
        return None, "name é obrigatório"
    text = str(value).strip()
    if not text:
        return None, "name é obrigatório"
    if len(text) > NAME_MAX:
        return None, f"name deve ter no máximo {NAME_MAX} caracteres"
    return canonical_matriz(text) or text, None


def parse_matriz_filter(raw):
    """
    Lê o filtro de matriz da query.

    Retorna (valor, erro). valor None significa não filtrar por matriz
    (ausente, vazio, todos ou todas). O valor pode ser nome ou id.
    """
    if raw is None:
        return None, None
    text = str(raw).strip()
    if not text or text.lower() in _FILTER_ALL:
        return None, None
    return canonical_matriz(text) or text, None
