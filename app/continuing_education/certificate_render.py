# -*- coding: utf-8 -*-
"""Validação de arquivos, QR Code e renderização de certificados (PDF) de Formação Continuada."""
from __future__ import annotations

import io
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

import qrcode
from PIL import Image, UnidentifiedImageError
from pypdf import PdfReader, PdfWriter, Transformation
from pypdf.generic import RectangleObject
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from app.continuing_education.certificate_layout import QR_FIELD_KEY
from app.services.cover_templates.coordinates import canonicalize_field_box
from app.services.cover_templates.cover_composer import (
    CoverComposer,
    _baseline_y,
    _draw_lines,
    _fit_text,
    _parse_color,
)
from app.services.cover_templates.constants import ALLOWED_FONTS

MAX_CERTIFICATE_FILE_BYTES = 8 * 1024 * 1024
MAX_CERTIFICATE_PIXELS = 25_000_000
# Lado maior da página de imagens = comprimento do A4 paisagem (pt). Mantém a proporção da arte.
LONG_SIDE_PT = 841.8897637795276

_IMAGE_FORMATS = {
    "PNG": ("png", "image/png"),
    "JPEG": ("jpeg", "image/jpeg"),
    "WEBP": ("webp", "image/webp"),
}
_MIME_BY_KIND = {"png": "image/png", "jpeg": "image/jpeg", "webp": "image/webp", "pdf": "application/pdf"}


class CertificateFileError(ValueError):
    """Arquivo de certificado inválido."""


# ----------------------------------------------------------------------
# Upload: validação e metadados da página
# ----------------------------------------------------------------------


def inspect_upload(data: bytes) -> Dict[str, Any]:
    """Confere formato real (não só extensão), tamanho e dimensões. Retorna metadados do lado."""
    if not data:
        raise CertificateFileError("Arquivo vazio.")
    if len(data) > MAX_CERTIFICATE_FILE_BYTES:
        raise CertificateFileError("O arquivo excede o limite de 8 MB.")
    if data.startswith(b"%PDF"):
        return _inspect_pdf(data)
    return _inspect_image(data)


def _effective_page_dims(page) -> Tuple[float, float]:
    box = page.mediabox
    width, height = float(box.width), float(box.height)
    rotation = int(page.get("/Rotate", 0) or 0) % 360
    if rotation in (90, 270):
        width, height = height, width
    return width, height


def _inspect_pdf(data: bytes) -> Dict[str, Any]:
    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:
        raise CertificateFileError("PDF inválido ou corrompido.") from exc
    if reader.is_encrypted:
        raise CertificateFileError("PDF protegido por senha não é aceito.")
    if len(reader.pages) != 1:
        raise CertificateFileError("O PDF deve ter exatamente uma página (um arquivo por lado do certificado).")
    width, height = _effective_page_dims(reader.pages[0])
    if width <= 0 or height <= 0:
        raise CertificateFileError("PDF sem dimensões válidas.")
    return {
        "source_kind": "pdf",
        "mime_type": "application/pdf",
        "extension": "pdf",
        "image_width_px": None,
        "image_height_px": None,
        "page_width_pt": width,
        "page_height_pt": height,
    }


def _inspect_image(data: bytes) -> Dict[str, Any]:
    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt = (img.format or "").upper()
            width, height = img.size
    except (UnidentifiedImageError, OSError) as exc:
        raise CertificateFileError("Arquivo não é um PDF, PNG, JPG ou WebP válido.") from exc

    if fmt not in _IMAGE_FORMATS:
        raise CertificateFileError("Formato não suportado. Use PDF, PNG, JPG ou WebP.")
    if width <= 0 or height <= 0:
        raise CertificateFileError("Imagem sem dimensões válidas.")
    if width * height > MAX_CERTIFICATE_PIXELS:
        raise CertificateFileError("Resolução da imagem muito grande.")

    kind, mime = _IMAGE_FORMATS[fmt]
    page_w, page_h = image_page_size(width, height)
    return {
        "source_kind": kind,
        "mime_type": mime,
        "extension": "jpg" if kind == "jpeg" else kind,
        "image_width_px": width,
        "image_height_px": height,
        "page_width_pt": page_w,
        "page_height_pt": page_h,
    }


def image_page_size(width_px: int, height_px: int) -> Tuple[float, float]:
    if width_px >= height_px:
        return LONG_SIDE_PT, LONG_SIDE_PT * height_px / width_px
    return LONG_SIDE_PT * width_px / height_px, LONG_SIDE_PT


# ----------------------------------------------------------------------
# Fundo de cada lado (uma página PDF por lado)
# ----------------------------------------------------------------------


def normalize_pdf_page(data: bytes) -> bytes:
    """
    Deixa a página do PDF com rotação zero e origem em (0,0), para que a sobreposição
    dos campos caia exatamente nas coordenadas normalizadas salvas.
    """
    reader = PdfReader(io.BytesIO(data))
    page = reader.pages[0]
    page.transfer_rotation_to_content()
    box = page.mediabox
    left, bottom = float(box.left), float(box.bottom)
    width, height = float(box.width), float(box.height)
    if left or bottom:
        page.add_transformation(Transformation().translate(-left, -bottom))
    page.mediabox = RectangleObject([0, 0, width, height])
    page.cropbox = RectangleObject([0, 0, width, height])
    writer = PdfWriter()
    writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def load_drawable_image(data: bytes) -> Image.Image:
    """Imagem RGB pronta para desenhar (transparência vira fundo branco)."""
    with Image.open(io.BytesIO(data)) as img:
        img.load()
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.split()[-1])
            return background
        return img.convert("RGB")


def _image_background_pdf(data: bytes, page_w: float, page_h: float) -> bytes:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=(page_w, page_h))
    canvas.drawImage(ImageReader(load_drawable_image(data)), 0, 0, page_w, page_h)
    canvas.save()
    return buffer.getvalue()


def side_background_pdf(source_kind: str, data: bytes, page_w: float, page_h: float) -> bytes:
    """Fundo de um lado como PDF de uma página (PDF original normalizado ou imagem em página)."""
    if source_kind == "pdf":
        return normalize_pdf_page(data)
    return _image_background_pdf(data, page_w, page_h)


# ----------------------------------------------------------------------
# QR Code, valores e textos
# ----------------------------------------------------------------------


def build_qr_png(content: str) -> bytes:
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=1)
    qr.add_data(content)
    qr.make(fit=True)
    buffer = io.BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(buffer, format="PNG")
    return buffer.getvalue()


MONTHS_PT = [
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
]


def format_date_long_pt(value: date) -> str:
    return f"{value.day} de {MONTHS_PT[value.month - 1]} de {value.year}"


def format_percent_pt(value: float) -> str:
    return f"{value:.1f}%".replace(".", ",")


def build_values(ctx: Dict[str, Any]) -> Dict[str, str]:
    """Resolve os campos de texto do catálogo a partir do contexto do certificado."""
    from app.continuing_education.models import format_workload

    completed = int(ctx.get("completed_minutes") or 0)
    expected = int(ctx.get("expected_minutes") or 0)
    topics: List[str] = [t for t in (ctx.get("topics") or []) if t]
    issued_on: date = ctx["issued_on"]
    return {
        "participante.nome": str(ctx.get("participant_name") or ""),
        "formacao.titulo": str(ctx.get("formation_title") or ""),
        "formacao.tematicas": "; ".join(topics),
        "instituicao.nome": str(ctx.get("institution") or ""),
        "formador.nome": str(ctx.get("trainer") or ""),
        "carga.cumprida": format_workload(completed),
        "carga.prevista": format_workload(expected),
        "carga.cumprida_prevista": f"{format_workload(completed)} de {format_workload(expected)}",
        "frequencia.percentual": format_percent_pt(float(ctx.get("attendance_percent") or 0.0)),
        "data.emissao": format_date_long_pt(issued_on),
        "responsavel.nome": str(ctx.get("secretary_name") or ""),
        "responsavel.cargo": str(ctx.get("secretary_role") or ""),
        "municipio.nome": str(ctx.get("municipality_label") or ""),
        "validacao.codigo": str(ctx.get("code") or ""),
    }


# ----------------------------------------------------------------------
# Sobreposição dos campos e composição final
# ----------------------------------------------------------------------


def _draw_text_field(canvas: Canvas, field: Dict[str, Any], value: str, page_w: float, page_h: float) -> None:
    if not value:
        return
    box = canonicalize_field_box(field, page_w, page_h)
    if field.get("uppercase"):
        value = value.upper()

    font_name = field.get("font_name") or "Helvetica"
    if font_name not in ALLOWED_FONTS:
        font_name = "Helvetica"
    try:
        font_size = float(field.get("font_size_pt") or 12)
    except (TypeError, ValueError):
        font_size = 12.0
    align = field.get("align") or "left"
    valign = field.get("valign") or "middle"
    overflow = field.get("overflow") or "ellipsis"
    max_chars = field.get("max_chars")
    try:
        max_chars = int(max_chars) if max_chars is not None else None
    except (TypeError, ValueError):
        max_chars = None

    lines = _fit_text(value, font_name, font_size, box["width_pt"], overflow, max_chars)
    if not lines:
        return
    canvas.setFont(font_name, font_size)
    canvas.setFillColor(_parse_color(field.get("color")))
    baseline = _baseline_y(box["y_pt"], box["height_pt"], font_size, valign, len(lines))
    _draw_lines(canvas, lines, box["x_pt"], baseline, box["width_pt"], font_name, font_size, align)


def _draw_qr(canvas: Canvas, field: Dict[str, Any], qr_png: bytes, page_w: float, page_h: float) -> None:
    box = canonicalize_field_box(field, page_w, page_h)
    size = min(box["width_pt"], box["height_pt"])
    x = box["x_pt"] + (box["width_pt"] - size) / 2.0
    y = box["y_pt"] + (box["height_pt"] - size) / 2.0
    canvas.drawImage(ImageReader(io.BytesIO(qr_png)), x, y, size, size, mask="auto")


def render_overlay_pdf(
    page_w: float,
    page_h: float,
    fields: List[Dict[str, Any]],
    values: Dict[str, str],
    qr_png: Optional[bytes],
) -> Optional[bytes]:
    """PDF transparente de uma página só com os campos posicionados (None se não há campos)."""
    if not fields:
        return None
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=(page_w, page_h))
    for field in fields:
        key = field.get("key")
        if key == QR_FIELD_KEY:
            if qr_png:
                _draw_qr(canvas, field, qr_png, page_w, page_h)
            continue
        _draw_text_field(canvas, field, values.get(key, ""), page_w, page_h)
    canvas.save()
    return buffer.getvalue()


def render_certificate_pdf(
    sides: List[Dict[str, Any]],
    values: Dict[str, str],
    qr_png: Optional[bytes],
) -> bytes:
    """
    sides: [{"background": bytes (PDF de 1 página), "page_w": float, "page_h": float, "fields": [...]}]
    Para cada lado: fundo + campos por cima. Retorna um PDF com uma página por lado.
    """
    if not sides:
        raise ValueError("Certificado sem lados para renderizar.")
    writer = PdfWriter()
    for side in sides:
        overlay = render_overlay_pdf(side["page_w"], side["page_h"], side.get("fields") or [], values, qr_png)
        page_bytes = (
            CoverComposer.merge_overlay(side["background"], overlay) if overlay else side["background"]
        )
        writer.add_page(PdfReader(io.BytesIO(page_bytes)).pages[0])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
