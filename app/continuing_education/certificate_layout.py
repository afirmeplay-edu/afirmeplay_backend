# -*- coding: utf-8 -*-
"""Catálogo de campos, validação do posicionamento e prontidão dos certificados de Formação Continuada."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set, Tuple

from app.continuing_education.services import ValidationError
from app.services.cover_templates.constants import (
    ALLOWED_ALIGN,
    ALLOWED_FONTS,
    ALLOWED_OVERFLOW,
    ALLOWED_VALIGN,
    MAX_FONT_SIZE_PT,
    MIN_FONT_SIZE_PT,
)
from app.services.cover_templates.coordinates import canonicalize_field_box
from app.services.cover_templates.exceptions import CoverTemplateValidationError

MAX_FIELDS_PER_SIDE = 40
QR_FIELD_KEY = "validacao.qr"
SIDES = ("front", "back")
# Campos que precisam estar posicionados para o certificado poder ser emitido.
REQUIRED_FIELDS: Dict[str, Tuple[str, ...]] = {"front": ("participante.nome",)}
_COLOR_RE = re.compile(r"^#?[0-9a-fA-F]{6}$")

# Catálogo de campos dinâmicos. Os valores reais são resolvidos na emissão (certificate_render.build_values).
FIELD_CATALOG: List[Dict[str, Any]] = [
    {"key": "participante.nome", "label": "Nome do profissional", "group": "Participante", "kind": "text", "sample": "Maria da Silva Exemplo"},
    {"key": "formacao.titulo", "label": "Título da formação", "group": "Formação", "kind": "text", "sample": "Alfabetização na Idade Certa"},
    {"key": "formacao.tematicas", "label": "Temáticas dos encontros", "group": "Formação", "kind": "text", "sample": "Planejamento didático; Avaliação formativa"},
    {"key": "instituicao.nome", "label": "Instituição responsável", "group": "Formação", "kind": "text", "sample": "Secretaria Municipal de Educação"},
    {"key": "formador.nome", "label": "Formador(a) / equipe", "group": "Formação", "kind": "text", "sample": "Equipe Pedagógica"},
    {"key": "carga.cumprida", "label": "Carga horária cumprida", "group": "Carga horária", "kind": "text", "sample": "20h"},
    {"key": "carga.prevista", "label": "Carga horária prevista", "group": "Carga horária", "kind": "text", "sample": "30h"},
    {"key": "carga.cumprida_prevista", "label": "Carga horária cumprida de prevista", "group": "Carga horária", "kind": "text", "sample": "20h de 30h"},
    {"key": "frequencia.percentual", "label": "Percentual de frequência", "group": "Frequência", "kind": "text", "sample": "85,0%"},
    {"key": "data.emissao", "label": "Data de emissão", "group": "Emissão", "kind": "text", "sample": "09/12/2026"},
    {"key": "responsavel.nome", "label": "Nome do(a) responsável", "group": "Responsável", "kind": "text", "sample": "Ana Responsável"},
    {"key": "responsavel.cargo", "label": "Cargo do(a) responsável", "group": "Responsável", "kind": "text", "sample": "Secretária(o) de Educação"},
    {"key": "municipio.nome", "label": "Município", "group": "Município", "kind": "text", "sample": "Município Exemplo/UF"},
    {"key": "validacao.codigo", "label": "Código de validação", "group": "Validação", "kind": "text", "sample": "ABCD-EFGH-JKLM"},
    {"key": QR_FIELD_KEY, "label": "QR Code de validação", "group": "Validação", "kind": "qr", "sample": ""},
]
CATALOG_KEYS = frozenset(item["key"] for item in FIELD_CATALOG)
QR_KEYS = frozenset({QR_FIELD_KEY})


def catalog_payload() -> List[Dict[str, Any]]:
    return [dict(item) for item in FIELD_CATALOG]


def _sanitize_one(raw: Dict[str, Any], side: str, page_w: float, page_h: float, index: int) -> Dict[str, Any]:
    def fail(msg: str):
        raise ValidationError(f"{side} / campo {index + 1}: {msg}")

    if not isinstance(raw, dict):
        fail("formato inválido.")
    key = str(raw.get("key") or "").strip()
    if key not in CATALOG_KEYS:
        fail(f"campo '{key}' não existe no catálogo.")

    try:
        box = canonicalize_field_box(raw, page_w, page_h)
    except CoverTemplateValidationError as exc:
        fail(exc.message)

    clean: Dict[str, Any] = {
        "key": key,
        "x_norm": box["x_norm"],
        "y_norm_from_top": box["y_norm_from_top"],
        "w_norm": box["w_norm"],
        "h_norm": box["h_norm"],
    }
    if key in QR_KEYS:
        return clean

    font_name = str(raw.get("font_name") or "Helvetica")
    if font_name not in ALLOWED_FONTS:
        fail(f"fonte '{font_name}' não permitida.")
    try:
        font_size = float(raw.get("font_size_pt") or 12.0)
    except (TypeError, ValueError):
        fail("tamanho da fonte inválido.")
    if not (MIN_FONT_SIZE_PT <= font_size <= MAX_FONT_SIZE_PT):
        fail(f"tamanho da fonte deve estar entre {MIN_FONT_SIZE_PT:g} e {MAX_FONT_SIZE_PT:g}.")

    align = str(raw.get("align") or "left")
    valign = str(raw.get("valign") or "middle")
    overflow = str(raw.get("overflow") or "wrap")
    if align not in ALLOWED_ALIGN:
        fail("alinhamento inválido.")
    if valign not in ALLOWED_VALIGN:
        fail("alinhamento vertical inválido.")
    if overflow not in ALLOWED_OVERFLOW:
        fail("overflow inválido.")

    color = str(raw.get("color") or "#1a1a1a").strip()
    if not _COLOR_RE.match(color):
        fail("cor inválida (use #RRGGBB).")
    if not color.startswith("#"):
        color = f"#{color}"

    max_chars = raw.get("max_chars")
    if max_chars in (None, ""):
        max_chars = None
    else:
        try:
            max_chars = int(max_chars)
        except (TypeError, ValueError):
            fail("max_chars deve ser inteiro.")
        if max_chars <= 0 or max_chars > 1000:
            fail("max_chars deve estar entre 1 e 1000.")

    clean.update(
        {
            "font_name": font_name,
            "font_size_pt": round(font_size, 2),
            "align": align,
            "valign": valign,
            "overflow": overflow,
            "max_chars": max_chars,
            "color": color.upper(),
            "uppercase": bool(raw.get("uppercase")),
        }
    )
    return clean


def sanitize_layout(
    payload: Any,
    page_sizes: Dict[str, Optional[Tuple[float, float]]],
) -> Dict[str, List[Dict[str, Any]]]:
    """
    Valida o posicionamento enviado pelo frontend. Só devolve os lados presentes no payload,
    para permitir salvar a frente sem mexer no verso.

    page_sizes: {"front": (w_pt, h_pt) | None, "back": ...}. Lado sem arquivo não pode receber campos.
    """
    if not isinstance(payload, dict):
        raise ValidationError("Campos devem ser um objeto com 'front' e/ou 'back'.")

    result: Dict[str, List[Dict[str, Any]]] = {}
    for side in SIDES:
        if side not in payload:
            continue
        raw_list = payload.get(side) or []
        if not isinstance(raw_list, list):
            raise ValidationError(f"Campos de '{side}' devem ser uma lista.")
        if len(raw_list) > MAX_FIELDS_PER_SIDE:
            raise ValidationError(f"Máximo de {MAX_FIELDS_PER_SIDE} campos por lado.")
        if not raw_list:
            result[side] = []
            continue
        dims = page_sizes.get(side)
        if dims is None:
            label = "verso" if side == "back" else "frente"
            raise ValidationError(f"Envie o arquivo da {label} do certificado antes de posicionar campos nela.")
        page_w, page_h = dims
        result[side] = [_sanitize_one(raw, side, page_w, page_h, idx) for idx, raw in enumerate(raw_list)]
    return result


def readiness(files_present: Set[str], fields: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
    """Diz se o certificado pode ser emitido: arquivo da frente e campos obrigatórios posicionados."""
    missing_file = [side for side in ("front",) if side not in files_present]
    missing_fields: Dict[str, List[str]] = {}
    for side, required in REQUIRED_FIELDS.items():
        if side not in files_present:
            continue
        placed = {item.get("key") for item in (fields.get(side) or [])}
        missing = [key for key in required if key not in placed]
        if missing:
            missing_fields[side] = missing
    return {
        "ready": not missing_file and not missing_fields,
        "missingFile": missing_file,
        "missingFields": missing_fields,
    }
