# -*- coding: utf-8 -*-
"""
PDF da prova (caderno de questões) da avaliação escrita do Afirme Ler.

Layout visual alinhado à prova física institucional (capa Afirme, tipografia e
questões no padrão de institutional_test_hybrid.html). O cartão-resposta permanece
em PDF separado — não é embutido neste caderno.

mode=student: prova limpa (ditado sem palavra/figura).
mode=applicator: megafones (dictationMarks) e estímulo do ditado (palavra ou figura).
"""
from __future__ import annotations

import base64
import html as html_lib
import json
import logging
import os
import re
import uuid
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from markupsafe import Markup, escape

from app import db
from app.models.grades import Grade
from app.models.question import Question
from app.afirme_ler.models.reading_written_test import (
    WRITTEN_TEST_STATUS_PUBLISHED,
    ReadingWrittenTest,
)
from app.afirme_ler.services.question_bank_service import (
    LETTERS,
    MAX_ALTERNATIVES,
    QUESTION_TYPE_DICTATION,
    QUESTION_TYPE_MULTIPLE_CHOICE,
    QUESTION_TYPE_TEXT_PRODUCTION,
    STIMULUS_IMAGE,
    STIMULUS_WORD,
    _accepted_image_description,
    _assert_dictation_marks_fit,
    _assert_without_options,
    _optional_value,
    _statement_text,
    assert_can_write,
    normalize_ler_question_type,
    parse_dictated_word,
    parse_stimulus,
    validate_dictation_marks,
)
from app.afirme_ler.services.written_test_service import _assert_allowed_type, _type_key

logger = logging.getLogger(__name__)

TEMPLATE_NAME = "afirme_ler_written_test.html"
PREVIEW_TEMPLATE_NAME = "afirme_ler_question_preview.html"
PREVIEW_IMAGE_MAX_BYTES = 15 * 1024 * 1024
COVER_SUBJECT = "AVALIAÇÃO ESCRITA"
EDUCACIONAL_LOGO_FILENAME = "logo-afirme-alfa.png"
DICTATION_WRITING_LINES = 1
PRODUCTION_WRITING_LINES = 15
PDF_MODES = frozenset({"student", "applicator"})
MEGAPHONE_TOKEN = "__AFIRME_LER_MEGAPHONE__"
MEGAPHONE_EMOJI = "\U0001F4E2"
# Lista editável: parágrafo que começa por um destes verbos é comando.
COMMAND_VERBS = (
    "LEIA",
    "OBSERVE",
    "OUÇA",
    "ESCUTE",
    "MARQUE",
    "ESCREVA",
    "PINTE",
    "CIRCULE",
    "LIGUE",
    "COMPLETE",
    "RESPONDA",
)
DESTAQUE_MAX_CHARS = 30
DESTAQUE_MAX_WORDS = 4
VERSO_MAX_CHARS = 45
# "left": bloco centralizado com linhas alinhadas à esquerda.
# "center": cada linha do verso centralizada.
VERSO_LINE_ALIGN = "left"
MEGAPHONE_SVG = (
    '<span class="dictation-icon" aria-label="Ler em voz alta">'
    '<svg viewBox="0 0 24 24" aria-hidden="true">'
    '<path d="M3 10v4h4l5 4V6l-5 4H3zm12.5 2a3.5 3.5 0 0 0-2-3.16v6.32'
    "A3.5 3.5 0 0 0 15.5 12zm0-7.05v2.06a6 6 0 0 1 0 9.98v2.06a8 8 0 0 0 0-14.1z\"/>"
    "</svg></span>"
)
_EDUCACIONAL_LOGO_CACHE: Optional[str] = None


def _plain_to_html(text: Optional[str]) -> str:
    if not text or not str(text).strip():
        return ""
    lines = [str(escape(line)) for line in str(text).strip().splitlines()]
    return f"<p>{'<br>'.join(lines)}</p>"


def _statement_html(question: Question) -> str:
    formatted = question.formatted_text
    if formatted and str(formatted).strip():
        return str(formatted)
    return _plain_to_html(question.text)


_IMG_TAG_RE = re.compile(r"<img\b[^>]*>", flags=re.IGNORECASE)


def _strip_img_tags(html: str) -> str:
    """Remove figuras do HTML (prova do aluno no ditado por figura)."""
    if not html:
        return ""
    cleaned = _IMG_TAG_RE.sub("", html)
    # Evita parágrafos/vazios óbvios deixados só pela figura.
    cleaned = re.sub(r"(?:<p>\s*</p>\s*)+", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


def _dictation_stimulus(question: Question) -> Optional[str]:
    if _type_key(question.question_type) != QUESTION_TYPE_DICTATION:
        return None
    stimulus = getattr(question, "writing_stimulus", None)
    if stimulus == STIMULUS_IMAGE:
        return STIMULUS_IMAGE
    return STIMULUS_WORD


def _dictated_word_for_pdf(question: Question, mode: str) -> Optional[str]:
    """Palavra a ditar: só no PDF do aplicador e só no ditado falado."""
    if mode != "applicator":
        return None
    if _dictation_stimulus(question) != STIMULUS_WORD:
        return None
    word = str(getattr(question, "correct_answer", None) or "").strip()
    return word or None


def _parse_alternatives(raw: Any) -> List[Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    return raw if isinstance(raw, list) else []


def _collect_image_metas(question: Question) -> List[Dict[str, Any]]:
    """Metadados MinIO do enunciado + alternativas (para inline no PDF)."""
    by_id: Dict[str, Dict[str, Any]] = {}
    for image in question.images or [] if isinstance(question.images, list) else []:
        if isinstance(image, dict) and image.get("id"):
            by_id[str(image["id"])] = image
    for alternative in _parse_alternatives(question.alternatives):
        if not isinstance(alternative, dict):
            continue
        image = alternative.get("image")
        if isinstance(image, dict) and image.get("id"):
            image_id = str(image["id"])
            existing = by_id.get(image_id) or {}
            by_id[image_id] = {**existing, **image}
    return list(by_id.values())


def _alternative_image_tag(question_id: str, image: Any) -> str:
    if isinstance(image, str) and image.startswith("data:image"):
        return f'<img src="{escape(image)}" alt="" />'
    if not isinstance(image, dict):
        return ""
    image_id = image.get("id")
    if image_id:
        return f'<img src="/questions/{question_id}/images/{image_id}" alt="" />'
    image_url = image.get("imageUrl") or image.get("image_url") or image.get("url")
    if isinstance(image_url, str) and image_url.strip():
        return f'<img src="{escape(image_url.strip())}" alt="" />'
    raw = image.get("data") or image.get("base64")
    if isinstance(raw, str) and raw.strip():
        data = raw.strip()
        if not data.startswith("data:image"):
            mime = image.get("type") or "image/png"
            data = f"data:{mime};base64,{data}"
        return f'<img src="{escape(data)}" alt="" />'
    return ""


def _alternative_html(question_id: str, alternative: Any) -> str:
    """Texto e/ou imagem da alternativa. isCorrect e demais campos não saem daqui."""
    if not isinstance(alternative, dict):
        return str(alternative or "")
    content = (
        alternative.get("formattedText")
        or alternative.get("formatted_text")
        or alternative.get("text")
        or alternative.get("answer")
        or alternative.get("content")
        or ""
    )
    content = str(content)
    image_tag = _alternative_image_tag(question_id, alternative.get("image"))
    # Evita duplicar <img> se a figura já estiver no HTML da alternativa.
    if image_tag and image_tag in content:
        image_tag = ""
    elif image_tag and alternative.get("image") and isinstance(alternative.get("image"), dict):
        image_id = alternative["image"].get("id")
        if image_id and f"/images/{image_id}" in content:
            image_tag = ""
    return f"{content}{image_tag}" if content else image_tag


_P_BLOCK_RE = re.compile(r"<p(\s[^>]*)?>(.*?)</p>", flags=re.IGNORECASE | re.DOTALL)
_BR_RE = re.compile(r"<br\s*/?>", flags=re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_TEXT_ALIGN_RE = re.compile(r"text-align\s*:", flags=re.IGNORECASE)
_EDGE_FILL_RE = re.compile(
    r"^(?:&nbsp;|&#160;|&#x0*a0;|\u00a0|\s)+|(?:&nbsp;|&#160;|&#x0*a0;|\u00a0|\s)+$",
    flags=re.IGNORECASE,
)
_LEADING_EMOJI_RE = re.compile(
    r"^(?:&nbsp;|&#160;|&#x0*a0;|\u00a0|\s)*"
    + re.escape(MEGAPHONE_EMOJI)
    + r"(?:&nbsp;|&#160;|&#x0*a0;|\u00a0|\s)*"
)
_EMOJI_AND_SPACE_RE = re.compile(
    re.escape(MEGAPHONE_EMOJI) + r"(?:&nbsp;|&#160;|&#x0*a0;|\u00a0|[ \t])*"
)
_LIST_LINE_RE = re.compile(
    r"^(?:[—–\-•*]|\d+[\.\)]|[A-Za-z]\))"
)
_HTML_TAG_RE = re.compile(r"<[a-zA-Z!/]")


def _prepend_megaphone(html: str) -> str:
    """Coloca o megafone no início do primeiro parágrafo (inline), senão no começo."""
    if not html:
        return MEGAPHONE_TOKEN
    match = re.match(r"(<p\b[^>]*>)", html, flags=re.IGNORECASE)
    if match:
        return f"{html[:match.end()]}{MEGAPHONE_TOKEN}{html[match.end():]}"
    return f"{MEGAPHONE_TOKEN}{html}"


def _visible_text(fragment: str) -> str:
    text = _TAG_RE.sub("", fragment or "")
    text = html_lib.unescape(text).replace("\u00a0", " ")
    return re.sub(r"\s+", " ", text).strip()


def _strip_edge_fill(fragment: str) -> str:
    return _EDGE_FILL_RE.sub("", fragment or "")


def _strip_megaphone_emoji(html: str) -> str:
    if not html or MEGAPHONE_EMOJI not in html:
        return html or ""
    return _EMOJI_AND_SPACE_RE.sub("", html)


def _paragraph_started_with_emoji(inner: str) -> bool:
    return bool(_LEADING_EMOJI_RE.match(inner or ""))


def _starts_with_command_verb(visible: str) -> bool:
    folded = (visible or "").upper()
    for verb in COMMAND_VERBS:
        if folded == verb:
            return True
        if folded.startswith(verb):
            nxt = folded[len(verb):len(verb) + 1]
            if not nxt or not nxt.isalnum():
                return True
    return False


def _is_command_paragraph(
    visible: str,
    started_with_emoji: bool,
    *,
    question_mark_counts: bool = True,
) -> bool:
    if started_with_emoji:
        return True
    if question_mark_counts and visible.endswith("?"):
        return True
    return _starts_with_command_verb(visible)


def _line_looks_like_list(visible: str) -> bool:
    return bool(_LIST_LINE_RE.match(visible or ""))


def _classify_paragraph(
    inner: str,
    started_with_emoji: bool,
    *,
    question_mark_counts: bool = True,
    last_statement_paragraph: bool = False,
) -> str:
    lines_html = _BR_RE.split(inner or "")
    visibles = [_visible_text(_strip_edge_fill(line)) for line in lines_html]
    visibles = [line for line in visibles if line]
    joined = " ".join(visibles)
    if _is_command_paragraph(
        joined,
        started_with_emoji,
        question_mark_counts=question_mark_counts,
    ):
        return "COMANDO"
    has_break = bool(_BR_RE.search(inner or ""))
    if not has_break and len(visibles) == 1:
        text = visibles[0]
        words = text.split()
        if (
            len(text) <= DESTAQUE_MAX_CHARS
            and 1 <= len(words) <= DESTAQUE_MAX_WORDS
            and text[-1] not in ".!:;"
        ):
            kind = "DESTAQUE"
        elif has_break:
            kind = "LINHAS"
        else:
            kind = "CORRIDO"
    elif has_break and len(visibles) >= 2:
        if all(len(line) <= VERSO_MAX_CHARS and not _line_looks_like_list(line) for line in visibles):
            kind = "VERSO"
        else:
            kind = "LINHAS"
    elif has_break:
        kind = "LINHAS"
    else:
        kind = "CORRIDO"
    # Último parágrafo do enunciado: nunca destaque nem verso.
    if last_statement_paragraph and kind != "LINHAS":
        return "COMANDO"
    return kind


def _class_for_kind(kind: str) -> str:
    if kind == "DESTAQUE":
        return "afl-destaque"
    if kind == "VERSO":
        return "afl-verso-centro" if VERSO_LINE_ALIGN == "center" else "afl-verso"
    if kind == "LINHAS":
        return "afl-linhas"
    if kind == "COMANDO":
        return "afl-comando"
    return ""


def _with_class(attrs: str, class_name: str) -> str:
    if not class_name:
        return attrs or ""
    attrs = attrs or ""
    match = re.search(r"""\bclass\s*=\s*(['"])(.*?)\1""", attrs, flags=re.IGNORECASE)
    if match:
        merged = f"{match.group(2)} {class_name}".strip()
        return attrs[:match.start()] + f'class="{merged}"' + attrs[match.end():]
    return f'{attrs} class="{class_name}"'


def _attrs_have_text_align(attrs: str) -> bool:
    return bool(_TEXT_ALIGN_RE.search(attrs or ""))


_CLASS_ATTR_RE = re.compile(r"""\bclass\s*=\s*(['"])(.*?)\1""", flags=re.IGNORECASE)


def _attrs_have_verso_class(attrs: str) -> bool:
    match = _CLASS_ATTR_RE.search(attrs or "")
    if not match:
        return False
    return "verso" in match.group(2).split()


def _support_source_html(raw: str) -> str:
    """Apoio: HTML já gravado permanece; texto puro é escapado e ganha <br> só no PDF."""
    text = str(raw or "")
    if not text.strip():
        return ""
    if _HTML_TAG_RE.search(text):
        return text
    return _plain_to_html(text)


def prepare_statement_for_pdf(html: str, *, statement: bool = True) -> Dict[str, Any]:
    """Pré-processa enunciado ou apoio só para o PDF. Não altera o HTML gravado."""
    source = html or ""
    if not source.strip():
        return {"html": "", "paragraphs": []}
    if not _P_BLOCK_RE.search(source):
        source = f"<p>{source}</p>"

    paragraph_total = len(_P_BLOCK_RE.findall(source))
    paragraphs: List[Dict[str, Any]] = []

    def replace(match: re.Match) -> str:
        attrs = match.group(1) or ""
        inner = match.group(2) or ""
        started = _paragraph_started_with_emoji(inner)
        inner = _LEADING_EMOJI_RE.sub("", inner, count=1) if started else inner
        inner = _strip_megaphone_emoji(inner)
        fixed_align = _attrs_have_text_align(attrs)
        # text-align gravado manda. Sem ele, class="verso" vira VERSO sem reclassificar.
        forced_verso = (not fixed_align) and _attrs_have_verso_class(attrs)
        is_last_statement = statement and len(paragraphs) == paragraph_total - 1
        # No apoio, o "?" final continua valendo como antes.
        question_mark_counts = (not statement) or is_last_statement
        if fixed_align:
            kind = "ALINHADO"
        elif forced_verso:
            kind = "VERSO"
        else:
            kind = _classify_paragraph(
                inner,
                started,
                question_mark_counts=question_mark_counts,
                last_statement_paragraph=is_last_statement,
            )
        visible_joined = _visible_text(inner)
        if forced_verso:
            # Versos marcados pelo professor são texto de leitura, não comando.
            is_command = False
        else:
            is_command = _is_command_paragraph(
                visible_joined,
                started,
                question_mark_counts=question_mark_counts,
            )
            if is_last_statement and not fixed_align and kind == "COMANDO":
                is_command = True
        if not fixed_align and kind in ("DESTAQUE", "VERSO"):
            lines = [_strip_edge_fill(line) for line in _BR_RE.split(inner)]
            inner = "<br>".join(lines)
        class_name = "" if fixed_align else _class_for_kind(kind)
        paragraphs.append({
            "index": len(paragraphs),
            "kind": kind,
            "started_with_megaphone": started,
            "is_command": is_command,
            "preview": visible_joined[:80],
        })
        return f"<p{_with_class(attrs, class_name)}>{inner}</p>"

    prepared = _P_BLOCK_RE.sub(replace, source)
    prepared = _strip_megaphone_emoji(prepared)
    return {"html": prepared, "paragraphs": paragraphs}


def _insert_megaphone_in_paragraph(html: str, index: int) -> str:
    matches = list(_P_BLOCK_RE.finditer(html or ""))
    if index < 0 or index >= len(matches):
        return html
    match = matches[index]
    open_end = html.find(">", match.start()) + 1
    if html.startswith(MEGAPHONE_TOKEN, open_end):
        return html
    return f"{html[:open_end]}{MEGAPHONE_TOKEN}{html[open_end:]}"


def apply_statement_megaphones(
    prepared: Dict[str, Any],
    marks: Optional[Dict[str, Any]],
    *,
    statement_mark: bool,
) -> Tuple[str, List[Dict[str, Any]], bool]:
    """Um SVG no máximo por parágrafo. Devolve HTML, motivos e se a marca text ficou sem alvo."""
    html = prepared.get("html") or ""
    paragraphs = prepared.get("paragraphs") or []
    marks = marks if isinstance(marks, dict) else {}
    reasons: Dict[int, List[str]] = {}

    def mark(index: int, reason: str) -> None:
        reasons.setdefault(index, [])
        if reason not in reasons[index]:
            reasons[index].append(reason)

    if statement_mark and paragraphs:
        mark(0, "statement")
    for paragraph in paragraphs:
        if paragraph.get("started_with_megaphone"):
            mark(int(paragraph["index"]), "emoji")
    text_missing = False
    if marks.get("text"):
        target = next((item for item in paragraphs if not item.get("is_command")), None)
        if target is None:
            text_missing = True
        else:
            mark(int(target["index"]), "text")

    if statement_mark and not paragraphs and html:
        html = _prepend_megaphone(html)
    for index in sorted(reasons):
        html = _insert_megaphone_in_paragraph(html, index)
    report = [
        {"index": index, "reasons": reasons[index], "preview": paragraphs[index]["preview"] if index < len(paragraphs) else ""}
        for index in sorted(reasons)
    ]
    return html, report, text_missing


_prepare_statement_for_pdf = prepare_statement_for_pdf


def _wrap_marked_images(html: str, image_ids: List[str]) -> str:
    """Envolve a <img> marcada com megafone ao lado — sem quebrar a tag."""
    text = html
    for image_id in image_ids:
        if not image_id:
            continue
        pattern = (
            r"(<img\b[^>]*\bsrc=[\"'][^\"']*"
            + re.escape(str(image_id))
            + r"[^\"']*[\"'][^>]*>)"
        )
        text = re.sub(
            pattern,
            rf'<span class="dictation-media">{MEGAPHONE_TOKEN}\1</span>',
            text,
            count=1,
            flags=re.IGNORECASE,
        )
    return text


def normalize_pdf_mode(mode: Optional[str]) -> str:
    value = str(mode or "student").strip().lower() or "student"
    if value not in PDF_MODES:
        raise ValueError("mode inválido. Valores permitidos: student, applicator.")
    return value


def _effective_marks(link: Any, question: Question) -> Optional[Dict[str, Any]]:
    if getattr(link, "dictation_marks", None) is not None:
        return link.dictation_marks if isinstance(link.dictation_marks, dict) else None
    marks = question.dictation_marks
    return marks if isinstance(marks, dict) else None


def _writing_lines_for_type(question_type: str) -> int:
    if question_type == QUESTION_TYPE_DICTATION:
        return DICTATION_WRITING_LINES
    if question_type == QUESTION_TYPE_TEXT_PRODUCTION:
        return PRODUCTION_WRITING_LINES
    return 0


def _question_data(
    number: int,
    question: Question,
    dictation_marks: Optional[Dict[str, Any]] = None,
    mode: str = "student",
) -> Dict[str, Any]:
    question_type = _type_key(question.question_type)
    writing_lines = _writing_lines_for_type(question_type)
    statement_html = _statement_html(question)
    images = _collect_image_metas(question)
    dictated_word = _dictated_word_for_pdf(question, mode)
    stimulus = _dictation_stimulus(question)

    # Prova do aluno: estímulo do ditado (figura) não sai; a palavra só no aplicador.
    if question_type == QUESTION_TYPE_DICTATION and mode == "student" and stimulus == STIMULUS_IMAGE:
        statement_html = _strip_img_tags(statement_html)
        if not statement_html:
            # Enunciado só com figura: mantém o texto (ou instrução genérica), sem a imagem.
            text = str(getattr(question, "text", None) or "").strip()
            if text and text.lower() != "imagem":
                statement_html = _plain_to_html(text)
            else:
                statement_html = _plain_to_html("Escreva o nome da figura.")
        images = []

    data = {
        "number": number,
        "id": question.id,
        "type": question_type,
        "title_html": _plain_to_html(question.title),
        "statement_html": statement_html,
        "images": images,
        "dictation_marks": dictation_marks if isinstance(dictation_marks, dict) else None,
        "writing_lines": writing_lines,
        # Múltipla escolha: marca no cartão separado. Ditado/bilhete: escreve nas linhas do caderno.
        "answer_on_card": question_type == QUESTION_TYPE_MULTIPLE_CHOICE,
        "dictated_word": dictated_word,
    }
    if question_type == QUESTION_TYPE_MULTIPLE_CHOICE:
        data["support_html"] = question.secondstatement or ""
        data["alternatives"] = [
            {"letter": chr(65 + index), "content_html": _alternative_html(question.id, alt)}
            for index, alt in enumerate(_parse_alternatives(question.alternatives))
        ]
    else:
        data["support_html"] = ""
        data["alternatives"] = []
    return data


def build_pdf_data(
    written_test: ReadingWrittenTest,
    city: Any = None,
    mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Dados da prova, na ordem da avaliação. Levanta ValueError se não puder gerar."""
    if written_test.status != WRITTEN_TEST_STATUS_PUBLISHED:
        raise ValueError("Só avaliação publicada pode gerar a prova.")
    pdf_mode = normalize_pdf_mode(mode)

    links = sorted(written_test.questions or [], key=lambda link: link.order)
    ids = [link.question_id for link in links]
    found = {q.id: q for q in Question.query.filter(Question.id.in_(ids)).all()} if ids else {}

    questions = []
    for number, link in enumerate(links, start=1):
        question = found.get(link.question_id)
        if question is None:
            raise ValueError(
                f"A questão {link.question_id} (posição {link.order}) não existe mais no banco "
                "de questões. Não é possível gerar a prova."
            )
        _assert_allowed_type(question)
        marks = _effective_marks(link, question) if pdf_mode == "applicator" else None
        questions.append(_question_data(number, question, marks, mode=pdf_mode))

    grade_ids = [str(g) for g in (written_test.grade_ids or [])]
    grade_rows = (
        Grade.query.filter(Grade.id.in_([uuid.UUID(g) for g in grade_ids])).all()
        if grade_ids else []
    )
    grade_names = {str(row.id): row.name for row in grade_rows}
    grades = [grade_names[g] for g in grade_ids if grade_names.get(g)]

    return {
        "id": written_test.id,
        "title": written_test.title,
        "municipality": (getattr(city, "name", None) or "").strip(),
        "state": (getattr(city, "state", None) or "").strip(),
        "grades": grades,
        "grades_label": ", ".join(grades),
        "questions": questions,
        "total_questions": len(questions),
        "mode": pdf_mode,
    }


def resolve_context_city() -> Any:
    """Município do contexto da requisição (token ou header do admin)."""
    from app.models.city import City
    from app.utils.tenant_middleware import get_current_tenant_context

    context = get_current_tenant_context()
    city_id = getattr(context, "city_id", None) if context else None
    return db.session.get(City, str(city_id)) if city_id else None


def pdf_filename(title: Optional[str], mode: Optional[str] = None) -> str:
    from app.services.cartao_resposta.answer_sheet_generator import sanitize_filename

    text = str(title or "")
    safe = sanitize_filename(text, max_length=60) if any(ch.isalnum() for ch in text) else ""
    suffix = "_aplicador" if normalize_pdf_mode(mode) == "applicator" else ""
    return f"prova_{safe or 'avaliacao'}{suffix}.pdf"


class WrittenTestPdfService:
    def __init__(self, generator: Any = None):
        self._generator = generator

    @property
    def generator(self):
        if self._generator is None:
            from app.services.institutional_test_weasyprint_generator import (
                InstitutionalTestWeasyPrintGenerator,
            )

            self._generator = InstitutionalTestWeasyPrintGenerator()
        return self._generator

    def _html(
        self,
        raw: str,
        images: List[Any],
        marked_image_ids: Optional[List[str]] = None,
    ) -> Markup:
        if not raw:
            return Markup("")
        from app.utils.render_math import render_math_in_html, render_math_in_text

        text = _wrap_marked_images(str(raw), list(marked_image_ids or []))
        inlined = self.generator._inline_question_images_html(text, images)
        with_math = render_math_in_html(inlined) if "<" in inlined else render_math_in_text(inlined)
        processed = self.generator._process_html_content(with_math)
        return Markup(str(processed).replace(MEGAPHONE_TOKEN, MEGAPHONE_SVG))

    def _municipality_logo(self, city: Any) -> Optional[str]:
        if city is None or not getattr(city, "logo_url", None):
            return None
        try:
            from app.services.city_branding_service import CityBrandingService

            return CityBrandingService().build_test_data_branding_patch(city).get("municipality_logo")
        except Exception as exc:
            logger.warning("Afirme Ler PDF: logo do município indisponível: %s", exc)
            return None

    def _educacional_logo(self) -> Optional[str]:
        """Logo Afirme Alfabetização (capa e fallback do cabeçalho do caderno)."""
        global _EDUCACIONAL_LOGO_CACHE
        if _EDUCACIONAL_LOGO_CACHE is not None:
            return _EDUCACIONAL_LOGO_CACHE or None
        logo_path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            EDUCACIONAL_LOGO_FILENAME,
        )
        try:
            if not os.path.exists(logo_path):
                logger.warning("Afirme Ler PDF: logo Educacional não encontrada em %s", logo_path)
                _EDUCACIONAL_LOGO_CACHE = ""
                return None
            with open(logo_path, "rb") as handle:
                _EDUCACIONAL_LOGO_CACHE = base64.b64encode(handle.read()).decode("utf-8")
            return _EDUCACIONAL_LOGO_CACHE
        except Exception as exc:
            logger.warning("Afirme Ler PDF: falha ao carregar logo Educacional: %s", exc)
            _EDUCACIONAL_LOGO_CACHE = ""
            return None

    def _prepare_question_for_template(
        self,
        item: Dict[str, Any],
        applicator_mode: bool,
    ) -> Dict[str, Any]:
        """Mesmo pré-processamento de uma questão no PDF e na prévia impressa."""
        images = item["images"]
        marks = item.get("dictation_marks") if applicator_mode else None
        marks = marks if isinstance(marks, dict) else {}
        # Índices de dictationMarks.images referem-se às figuras do enunciado (HTML),
        # não ao catálogo completo que também inclui alternativas.
        statement_image_ids = re.findall(
            r"/questions/[^/]+/images/([a-fA-F0-9-]{36})",
            item.get("statement_html") or "",
            flags=re.IGNORECASE,
        )
        marked_indexes = marks.get("images") or []
        marked_image_ids = []
        for index in marked_indexes:
            if isinstance(index, int) and 0 <= index < len(statement_image_ids):
                marked_image_ids.append(statement_image_ids[index])

        title_html = _strip_megaphone_emoji(item.get("title_html") or "")
        statement_prepared = prepare_statement_for_pdf(item.get("statement_html") or "")
        support_source = _support_source_html(item.get("support_html") or "")
        support_prepared = (
            prepare_statement_for_pdf(support_source, statement=False)
            if support_source else {"html": "", "paragraphs": []}
        )
        statement_html = statement_prepared["html"]
        support_html = support_prepared["html"]
        if applicator_mode and marks.get("title") and title_html:
            title_html = _prepend_megaphone(title_html)
        if applicator_mode and statement_html:
            statement_html, _statement_marks, text_missing = apply_statement_megaphones(
                statement_prepared,
                marks,
                statement_mark=bool(marks.get("statement")),
            )
            if text_missing:
                logger.warning(
                    "Afirme Ler PDF: dictationMarks.text sem parágrafo de leitura na questão %s",
                    item.get("id"),
                )
        if applicator_mode and support_html:
            support_started = any(
                paragraph.get("started_with_megaphone")
                for paragraph in support_prepared["paragraphs"]
            )
            if marks.get("support") or support_started:
                support_html, _support_marks, _support_missing = apply_statement_megaphones(
                    support_prepared,
                    {},
                    statement_mark=bool(marks.get("support")),
                )

        dictated_options = set(marks.get("options") or []) if applicator_mode else set()
        alternatives = []
        for alt in item["alternatives"]:
            content_html = alt["content_html"]
            if alt["letter"] in dictated_options:
                content_html = _prepend_megaphone(content_html)
            alternatives.append({
                "letter": alt["letter"],
                "content": self._html(content_html, images),
                "dictated": alt["letter"] in dictated_options,
            })

        writing_lines = int(item.get("writing_lines") or 0)
        dictated_word = item.get("dictated_word") if applicator_mode else None
        if isinstance(dictated_word, str):
            dictated_word = dictated_word.strip() or None
        else:
            dictated_word = None
        return {
            "number": item["number"],
            "type": item["type"],
            "title": self._html(title_html, images, marked_image_ids),
            "statement": self._html(statement_html, images, marked_image_ids),
            "support": self._html(support_html, images, marked_image_ids),
            "alternatives": alternatives,
            "answer_on_card": bool(item.get("answer_on_card")),
            "writing_lines": writing_lines,
            "dictation_marks": marks or None,
            "dictated_word": dictated_word,
        }

    def build_template_context(self, data: Dict[str, Any], city: Any = None) -> Dict[str, Any]:
        mode = data.get("mode") or "student"
        applicator_mode = mode == "applicator"
        questions = [
            self._prepare_question_for_template(item, applicator_mode)
            for item in data["questions"]
        ]

        municipality_logo = self._municipality_logo(city)
        educacional_logo = self._educacional_logo()
        afirme_cover_base64, afirme_cover_mime = self.generator._load_afirme_cover_asset()
        grades = data.get("grades") or []
        grade_name = grades[0] if len(grades) == 1 else (data.get("grades_label") or "")
        return {
            "test": {
                "title": data["title"],
                "grades_label": data["grades_label"],
                "grade_name": grade_name,
                "total_questions": data["total_questions"],
            },
            "municipality": data["municipality"],
            "state": data["state"],
            "questions": questions,
            "mode": mode,
            "applicator_mode": applicator_mode,
            "municipality_logo": municipality_logo,
            "default_logo": educacional_logo,
            "educacional_logo": educacional_logo,
            "afirme_cover_base64": afirme_cover_base64,
            "afirme_cover_mime": afirme_cover_mime or "image/jpeg",
            "cover_subject": COVER_SUBJECT,
            "cover_year": datetime.now().year,
            "generated_date": datetime.now().strftime("%d/%m/%Y %H:%M"),
        }

    def render_html(self, data: Dict[str, Any], city: Any = None) -> str:
        return self.generator._render_template(TEMPLATE_NAME, self.build_template_context(data, city))

    def generate_pdf(
        self,
        written_test: ReadingWrittenTest,
        city: Any = None,
        mode: Optional[str] = None,
    ) -> bytes:
        data = build_pdf_data(written_test, city, mode=mode)
        return self.generator._html_to_pdf_bytes(self.render_html(data, city))

    def render_question_preview_html(self, question_context: Dict[str, Any], applicator_mode: bool) -> str:
        return self.generator._render_template(
            PREVIEW_TEMPLATE_NAME,
            {"question": question_context, "applicator_mode": applicator_mode},
        )


_DATA_IMAGE_SRC = re.compile(
    r"""data:image/[^;]+;base64,([A-Za-z0-9+/=\s]+)""",
    re.IGNORECASE,
)


def _preview_number(data: Dict[str, Any]) -> int:
    raw = data.get("number", data.get("questionNumber", 1))
    if raw is None or raw == "":
        return 1
    try:
        number = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("O número da questão deve ser um inteiro maior que zero.") from exc
    if number < 1:
        raise ValueError("O número da questão deve ser um inteiro maior que zero.")
    return number


def _assert_preview_data_urls(value: Any) -> None:
    """Mesmo teto de entrada do formulário: data URL válida e até 15 MB decodificados."""
    if isinstance(value, dict):
        for item in value.values():
            _assert_preview_data_urls(item)
        return
    if isinstance(value, list):
        for item in value:
            _assert_preview_data_urls(item)
        return
    if not isinstance(value, str) or "data:image/" not in value:
        return
    for match in _DATA_IMAGE_SRC.finditer(value):
        encoded = re.sub(r"\s+", "", match.group(1))
        try:
            raw = base64.b64decode(encoded, validate=True)
        except Exception as exc:
            raise ValueError("A imagem anexada é inválida.") from exc
        if not raw:
            raise ValueError("A imagem anexada é inválida.")
        if len(raw) > PREVIEW_IMAGE_MAX_BYTES:
            raise ValueError("A imagem deve ter no máximo 15 MB.")


def _preview_alternatives(options: Any) -> List[Dict[str, Any]]:
    """Alternativas do rascunho para impressão. O gabarito não entra na folha."""
    if options is None:
        return []
    if not isinstance(options, list):
        raise ValueError("options deve ser uma lista de alternativas.")
    if len(options) > MAX_ALTERNATIVES:
        raise ValueError(
            f"Informe no máximo {MAX_ALTERNATIVES} alternativas (letras A a {LETTERS[-1]})."
        )
    normalized: List[Dict[str, Any]] = []
    for index, alt in enumerate(options):
        if not isinstance(alt, dict):
            raise ValueError(f"A alternativa {LETTERS[index]} deve ser um objeto.")
        normalized.append(alt)
    return normalized


def _saved_question_images(question_id: Any) -> List[Dict[str, Any]]:
    if not question_id or not str(question_id).strip():
        return []
    saved = db.session.get(Question, str(question_id).strip())
    if saved is None or not isinstance(saved.images, list):
        return []
    return [image for image in saved.images if isinstance(image, dict)]


def draft_question_from_payload(data: Any) -> Tuple[Any, str, int]:
    """Monta uma questão em memória a partir do rascunho. Não grava e não envia imagem."""
    if not isinstance(data, dict) or not data:
        raise ValueError("Corpo da requisição inválido.")

    mode = normalize_pdf_mode(data.get("mode"))
    question_type = normalize_ler_question_type(data.get("type"))
    text = _statement_text(data)
    formatted = data.get("formattedText", data.get("formatted_text"))
    if formatted is not None and not isinstance(formatted, str):
        raise ValueError("formattedText deve ser um texto.")
    title = data.get("title")
    if title is not None and not isinstance(title, str):
        raise ValueError("title deve ser um texto.")
    second = None
    if "secondStatement" in data or "secondstatement" in data:
        second = _optional_value(
            "secondStatement",
            data.get("secondStatement", data.get("secondstatement")),
        )
        if second is not None and not isinstance(second, str):
            raise ValueError("secondStatement deve ser um texto.")

    stimulus = parse_stimulus(data.get("stimulus"), question_type)
    if question_type == QUESTION_TYPE_MULTIPLE_CHOICE:
        alternatives = _preview_alternatives(data.get("options"))
        dictated_word = None
    else:
        if "options" in data:
            _assert_without_options(question_type, data.get("options"))
        alternatives = []
        dictated_word = None
        if question_type == QUESTION_TYPE_DICTATION and stimulus == STIMULUS_WORD:
            word = data.get("dictatedWord")
            if isinstance(word, str) and word.strip():
                dictated_word = parse_dictated_word(word)
        elif question_type == QUESTION_TYPE_DICTATION and stimulus == STIMULUS_IMAGE:
            word = data.get("dictatedWord")
            if isinstance(word, str) and word.strip():
                raise ValueError(
                    "Questão com figura não recebe palavra ditada. "
                    "Gere a descrição da figura."
                )

    marks = None
    if "dictationMarks" in data:
        marks = validate_dictation_marks(data.get("dictationMarks"))

    question_id = str(data.get("id") or "preview").strip() or "preview"
    question = SimpleNamespace(
        id=question_id,
        text=text,
        formatted_text=formatted,
        title=title.strip() if isinstance(title, str) else title,
        secondstatement=second,
        question_type=question_type,
        alternatives=alternatives,
        images=_saved_question_images(data.get("id")),
        dictation_marks=marks,
        writing_stimulus=stimulus,
        writing_reference=_accepted_image_description(data, stimulus),
        correct_answer=dictated_word,
    )
    _assert_preview_data_urls({
        "formattedText": formatted,
        "secondStatement": second,
        "options": alternatives,
    })
    if marks:
        _assert_dictation_marks_fit(question)
    return question, mode, _preview_number(data)


def build_question_print_preview_html(data: Any, user: Optional[Dict[str, Any]] = None) -> str:
    """HTML da folha impressa de um rascunho. Reusa o caminho do PDF, sem prova publicada."""
    if user is not None:
        assert_can_write(user)
    question, mode, number = draft_question_from_payload(data)
    marks = question.dictation_marks if mode == "applicator" else None
    item = _question_data(number, question, marks, mode=mode)
    service = WrittenTestPdfService()
    prepared = service._prepare_question_for_template(item, mode == "applicator")
    return service.render_question_preview_html(prepared, mode == "applicator")
