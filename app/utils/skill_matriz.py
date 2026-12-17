# -*- coding: utf-8 -*-
"""Valores de matriz de habilidade e leitura dos filtros."""

import re

ALLOWED_MATRIZES = ("BNCC", "SAEB", "CAED", "SAEB/BNCC", "SAVEAL")

_CANONICAL = {item.upper(): item for item in ALLOWED_MATRIZES}

# Filtro que não restringe por matriz: entram habilidades com e sem matriz.
_FILTER_ALL = {"todos", "todas", "all"}

_STORED_ERROR = "matriz inválida. Use BNCC, SAEB, CAED, SAEB/BNCC ou SAVEAL"
_FILTER_ERROR = (
    "matriz inválida. Use BNCC, SAEB, CAED, SAEB/BNCC, SAVEAL ou todos"
)

# BNCC: EF01MA01, EF15LP01. CAED: 2EF01_M, 1EF12_M. SAEB/BNCC: 9N1.1, 9A2.3.
# SAEB e SAVEAL (D1, D2...) não têm padrão seguro e ficam para edição manual.
_CAED_CODE = re.compile(r"^\d+EF", re.IGNORECASE)
_SAEB_BNCC_CODE = re.compile(r"^\d+[A-Za-z]\d+\.\d+$")
_DX_CODE = re.compile(r"^D\d+$", re.IGNORECASE)

# Enquanto D* não for classificado, SAEB e SAVEAL mostram as mesmas (matriz NULL + D*).
MATRIZES_COM_DX_PROVISORIO = frozenset({"SAEB", "SAVEAL"})


def is_dx_code(code):
    """True para códigos tipo D1, D2 (descritores SAEB/SAVEAL ainda sem matriz)."""
    if code is None:
        return False
    return bool(_DX_CODE.match(str(code).strip()))


def infer_matriz_from_code(code):
    """Infere matriz pelo código. None se não houver regra segura (ex.: D1, EI...)."""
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
    """Devolve o valor canônico ou None se não for uma matriz conhecida."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return _CANONICAL.get(text.upper())


def parse_stored_matriz(data):
    """
    Lê matriz de um body de criação ou edição.

    Retorna (informado, valor, erro).
    Sem a chave: (False, None, None).
    null ou string vazia limpa o campo: (True, None, None).
    """
    if not isinstance(data, dict) or "matriz" not in data:
        return False, None, None
    raw = data.get("matriz")
    if raw is None or (isinstance(raw, str) and not str(raw).strip()):
        return True, None, None
    canonical = canonical_matriz(raw)
    if canonical is None:
        return True, None, _STORED_ERROR
    return True, canonical, None


def parse_matriz_filter(raw):
    """
    Lê o filtro de matriz da query.

    Retorna (valor, erro). valor None significa não filtrar por matriz
    (ausente, vazio, todos ou todas).
    """
    if raw is None:
        return None, None
    text = str(raw).strip()
    if not text or text.lower() in _FILTER_ALL:
        return None, None
    canonical = canonical_matriz(text)
    if canonical is None:
        return None, _FILTER_ERROR
    return canonical, None
