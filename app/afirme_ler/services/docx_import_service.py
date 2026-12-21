# -*- coding: utf-8 -*-
"""Importação DOCX exclusiva do Afirme Ler (preview e commit)."""
from __future__ import annotations

import io
import json
import re
import unicodedata
from typing import Any, Dict, List, Optional
from uuid import UUID

from app import db
from app.models.grades import Grade
from app.models.subject import Subject
from app.question_import.docx_parser import parse_questions_docx
from app.question_import.importer import _form_subject_id, _parse_subject_ids_list
from app.afirme_ler.services.question_bank_service import (
    QUESTION_TYPE_DICTATION,
    QUESTION_TYPE_MULTIPLE_CHOICE,
    QUESTION_TYPE_TEXT_PRODUCTION,
    QuestionBankService,
    canonical_ler_question_type,
    parse_create_payload,
    validate_dictation_marks,
)
from app.afirme_ler.services.written_test_service import (
    WrittenTestService,
    _optional_description,
    _required_title,
    to_detail,
    validate_scope,
)

MAX_DOCX_BYTES = 25 * 1024 * 1024
INVALID_TYPE_MESSAGE = (
    "Tipo de questão inválido. Use múltipla escolha, ditado ou produção escrita."
)
_SOLUTION_LETTER_RE = re.compile(r"^\s*([A-Ha-h])\s*\.?\s*$")
_SCORE_META_RE = re.compile(
    r"^(pontua[cç][aã]o|valor|value)\s*:\s*(.*)$",
    re.IGNORECASE,
)
_UNKNOWN_SCORE_META_RE = re.compile(
    r"metadado desconhecido:\s*pontua",
    re.IGNORECASE,
)
_SECTION_START_RE = re.compile(r"^===\s*QUEST[AÃ]O\s*===$", re.IGNORECASE)
_SECTION_END_RE = re.compile(r"^===\s*FIM\s*===$", re.IGNORECASE)


def _is_uuid(value: Any) -> bool:
    if value is None:
        return False
    try:
        UUID(str(value).strip())
        return True
    except (ValueError, AttributeError, TypeError):
        return False


def _norm_name(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", text).strip().lower()


def _resolve_subject(meta: Dict[str, Any], defaults: Dict[str, Any]) -> str:
    """
    Disciplina por bloco.
    Prioridade: SubjectId do DOCX → nome Disciplina → subjectId/default do formulário.
    Se allowedSubjectIds existir, a disciplina precisa estar na lista.
    """
    allowed = defaults.get("allowedSubjectIds")
    allowed_set = {str(a) for a in allowed} if allowed else None

    subject_id = None
    if _is_uuid(meta.get("subjectId")):
        subject_id = str(meta.get("subjectId")).strip()
    elif _is_uuid(meta.get("subject")):
        subject_id = str(meta.get("subject")).strip()

    subject_name = meta.get("subject") if not _is_uuid(meta.get("subject")) else None

    if subject_id:
        subject = Subject.query.get(subject_id)
        if not subject:
            raise ValueError("Disciplina não encontrada neste bloco. Confira o nome da disciplina.")
        if allowed_set is not None and str(subject.id) not in allowed_set:
            name = (subject.name or "").strip() or "informada"
            raise ValueError(
                f"A disciplina '{name}' não está entre as disciplinas selecionadas na importação."
            )
        return str(subject.id)

    if subject_name:
        needle = _norm_name(str(subject_name))
        if allowed_set is not None:
            candidates = [Subject.query.get(sid) for sid in allowed_set]
            candidates = [s for s in candidates if s]
        else:
            candidates = Subject.query.all()
        match = next((s for s in candidates if _norm_name(s.name or "") == needle), None)
        if not match:
            match = next((s for s in candidates if needle in _norm_name(s.name or "")), None)
        if not match:
            raise ValueError(
                f"Disciplina não encontrada: {subject_name}. "
                "Use o nome exato de uma das disciplinas selecionadas na importação."
            )
        return str(match.id)

    form_sid = defaults.get("subjectId") or defaults.get("defaultSubjectId")
    if form_sid and _is_uuid(form_sid):
        subject = Subject.query.get(str(form_sid).strip())
        if not subject:
            raise ValueError("Disciplina padrão da importação não encontrada. Selecione novamente.")
        if allowed_set is not None and str(subject.id) not in allowed_set:
            name = (subject.name or "").strip() or "informada"
            raise ValueError(
                f"A disciplina '{name}' não está entre as disciplinas selecionadas na importação."
            )
        return str(subject.id)

    raise ValueError(
        "Disciplina obrigatória neste bloco. Informe o nome da disciplina "
        "ou selecione as disciplinas no formulário de importação."
    )


def _resolve_grade(meta: Dict[str, Any], defaults: Dict[str, Any]) -> str:
    """Prioriza série do formulário; fallback GradeId/Série do bloco."""
    for key in ("grade", "gradeId"):
        value = defaults.get(key)
        if value and _is_uuid(value):
            return str(value).strip()
    for key in ("gradeId", "grade"):
        value = meta.get(key)
        if value and _is_uuid(value):
            return str(value).strip()
    raise ValueError("Série (grade) obrigatória. Selecione a série no formulário.")


def _validate_ler_import_defaults(defaults: Dict[str, Any]) -> Dict[str, Any]:
    """Mesma regra do importador do Play, com lookup de série por UUID."""
    grade_raw = defaults.get("gradeId") or defaults.get("grade")
    if not grade_raw or not _is_uuid(grade_raw):
        raise ValueError(
            "Campo obrigatório do formulário ausente: grade. "
            "Selecione a série antes de baixar/enviar o arquivo."
        )
    grade = db.session.get(Grade, UUID(str(grade_raw).strip()))
    if not grade:
        raise ValueError(f"Série não encontrada para grade={grade_raw}")

    subject_ids = _parse_subject_ids_list(
        defaults.get("subjectIds") or defaults.get("subjects")
    )
    single = _form_subject_id(defaults)
    if single and single not in subject_ids:
        subject_ids.insert(0, single)

    subjects: List[Dict[str, Any]] = []
    seen = set()
    for sid in subject_ids:
        if sid in seen:
            continue
        seen.add(sid)
        subject = db.session.get(Subject, sid)
        if not subject:
            raise ValueError(f"Disciplina não encontrada para subjectId={sid}")
        subjects.append({"id": subject.id, "name": subject.name})

    default_subject = subjects[0] if len(subjects) == 1 else None
    if single and not default_subject:
        default_subject = next((item for item in subjects if item["id"] == single), None)

    return {
        "gradeId": str(grade.id),
        "gradeName": grade.name,
        "subjects": subjects,
        "defaultSubjectId": single or (subjects[0]["id"] if len(subjects) == 1 else None),
        "allowedSubjectIds": [item["id"] for item in subjects] if subjects else None,
        "defaultSubjectName": default_subject["name"] if default_subject else None,
    }


def _enrich_defaults(defaults: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Valida grade/disciplinas do form e acrescenta whitelist."""
    defaults = dict(defaults or {})
    if not defaults.get("grade") and not defaults.get("gradeId"):
        raise ValueError("Campo obrigatório do formulário ausente: grade.")
    ctx = _validate_ler_import_defaults(defaults)
    merged = {
        **defaults,
        "grade": ctx.get("gradeId") or defaults.get("grade"),
        "gradeId": ctx.get("gradeId"),
        "subjectId": ctx.get("defaultSubjectId") or defaults.get("subjectId"),
        "defaultSubjectId": ctx.get("defaultSubjectId"),
        "allowedSubjectIds": ctx.get("allowedSubjectIds"),
        "subjects": ctx.get("subjects") or [],
    }
    return merged


def _directive_marks(raw: Any) -> Dict[str, Any]:
    marks: Dict[str, Any] = {}
    text = str(raw or "").strip()
    if not text:
        return marks
    normalized = text.lower().replace(";", ",")
    for part in normalized.split(","):
        chunk = part.strip()
        if not chunk:
            continue
        if chunk.startswith(("titulo", "título")):
            marks["title"] = True
            continue
        if chunk.startswith(("enunciado", "comando")):
            marks["statement"] = True
            continue
        if chunk.startswith(("apoio", "texto de apoio")):
            marks["support"] = True
            continue
        if chunk.startswith(("alternativa", "alternativas")):
            letters = "".join(ch for ch in chunk.upper() if ch in "ABCDEFGH")
            if letters:
                marks.setdefault("options", [])
                marks["options"].extend(list(letters))
            continue
        raise ValueError(f"Item inválido em Ditar: {chunk}.")
    if "options" in marks:
        marks["options"] = list(dict.fromkeys(marks["options"]))
    return marks


def _merge_marks(block: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    marks: Dict[str, Any] = {}
    existing = block.get("dictationMarks")
    if isinstance(existing, dict):
        marks.update(existing)
    meta = block.get("meta") or {}
    directive = _directive_marks(meta.get("dictationDirective"))
    for key in ("title", "statement", "support"):
        if directive.get(key):
            marks[key] = True
    for key in ("images", "options"):
        if key in directive:
            values = list(dict.fromkeys([*(marks.get(key) or []), *directive[key]]))
            if values:
                marks[key] = values
    return validate_dictation_marks(marks or None)


def _normalize_import_value(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    return text.replace(",", ".")


def _map_multiple_choice_option(opt: Dict[str, Any], index: int) -> Dict[str, Any]:
    letter = str(opt.get("id") or opt.get("letter") or chr(65 + index)).strip().upper()
    if "isCorrect" in opt:
        is_correct = bool(opt.get("isCorrect"))
    else:
        is_correct = bool(opt.get("is_correct"))
    item: Dict[str, Any] = {
        "id": letter or chr(65 + index),
        "text": "" if opt.get("text") is None else str(opt.get("text")),
        "isCorrect": is_correct,
    }
    formatted = opt.get("formattedText") or opt.get("formatted_text")
    if formatted:
        item["formattedText"] = formatted
    image = opt.get("image")
    if image:
        item["image"] = image
    return item


def _solution_letter(raw: Any) -> Optional[str]:
    match = _SOLUTION_LETTER_RE.match(str(raw or ""))
    if not match:
        return None
    return match.group(1).upper()


def _apply_solution_gabarito(options: List[Dict[str, Any]], solution_text: Any) -> List[Dict[str, Any]]:
    marked = [str(opt.get("id") or "").upper() for opt in options if opt.get("isCorrect")]
    letter = _solution_letter(solution_text)
    available = {str(opt.get("id") or "").upper() for opt in options}
    if letter and letter not in available:
        raise ValueError(
            f"A letra {letter} da Solução não existe entre as alternativas desta questão."
        )
    if marked and letter and letter not in marked:
        marked_label = ", ".join(marked)
        raise ValueError(
            f"A alternativa marcada com [CORRETA] ({marked_label}) não confere "
            f"com a letra da Solução ({letter})."
        )
    if not marked and letter:
        for opt in options:
            opt["isCorrect"] = str(opt.get("id") or "").upper() == letter
    return options


def _canonical_import_type(raw_type: Any) -> str:
    if raw_type in (None, "") or not str(raw_type).strip():
        return QUESTION_TYPE_MULTIPLE_CHOICE
    canonical = canonical_ler_question_type(raw_type)
    if canonical is None:
        raise ValueError(INVALID_TYPE_MESSAGE)
    return canonical


def _payload(block: Dict[str, Any], defaults: Dict[str, Any]) -> Dict[str, Any]:
    meta = block.get("meta") or {}
    question_type = _canonical_import_type(meta.get("type"))
    subject_id = _resolve_subject(meta, defaults)
    grade_id = _resolve_grade(meta, defaults)
    enunciado = block.get("enunciado") or {}
    solution = block.get("solution") or {}
    marks = _merge_marks(block)

    payload: Dict[str, Any] = {
        "text": (enunciado.get("text") or "").strip() or " ",
        "formattedText": enunciado.get("html") or "",
        "type": question_type,
        "subjectId": subject_id,
        "grade": grade_id,
        "title": meta.get("title"),
        "secondStatement": meta.get("secondStatement"),
        "difficulty": meta.get("difficulty"),
        "value": _normalize_import_value(meta.get("value")),
        "skills": meta.get("skill"),
        "dictationMarks": marks,
    }

    options = block.get("options") or []
    if marks and marks.get("options") and question_type == QUESTION_TYPE_MULTIPLE_CHOICE:
        available = [
            str(opt.get("id") or chr(65 + index)).strip().upper()
            for index, opt in enumerate(options[:8])
        ]
        invalid = next((letter for letter in marks["options"] if letter not in available), None)
        if invalid is not None:
            raise ValueError(f"dictationMarks.options contém alternativa inexistente: {invalid}.")
    if marks and marks.get("options") and question_type == QUESTION_TYPE_DICTATION:
        raise ValueError("dictationMarks.options só é permitido em multipleChoice.")

    if question_type == QUESTION_TYPE_DICTATION:
        payload["dictatedWord"] = (solution.get("text") or meta.get("dictatedWord") or "").strip() or None
    elif question_type == QUESTION_TYPE_TEXT_PRODUCTION:
        payload["formattedSolution"] = solution.get("html") or solution.get("text")
    else:
        mapped = [
            _map_multiple_choice_option(opt, index)
            for index, opt in enumerate(options)
        ]
        payload["options"] = _apply_solution_gabarito(mapped, solution.get("text"))
    return {key: value for key, value in payload.items() if value is not None or key == "dictationMarks"}


def _apply_ler_score_metadata(raw: bytes, blocks: List[Dict[str, Any]]) -> None:
    """
    O parser compartilhado só reconhece Valor/value. Pontuação é metadado do
    Afirme Ler: recupera o valor no DOCX e tira o erro de campo desconhecido.
    """
    from docx import Document

    document = Document(io.BytesIO(raw))
    scores: Dict[int, str] = {}
    index = 0
    in_block = False
    for paragraph in document.paragraphs:
        plain = (paragraph.text or "").strip()
        if _SECTION_START_RE.match(plain):
            index += 1
            in_block = True
            continue
        if not in_block:
            continue
        if _SECTION_END_RE.match(plain):
            in_block = False
            continue
        match = _SCORE_META_RE.match(plain)
        if match and index:
            scores[index] = (match.group(2) or "").strip()

    for block in blocks:
        meta = block.setdefault("meta", {})
        recovered = scores.get(block.get("index"))
        if recovered and not str(meta.get("value") or "").strip():
            meta["value"] = recovered
        errors = list(block.get("parseErrors") or [])
        block["parseErrors"] = [
            error for error in errors if not _UNKNOWN_SCORE_META_RE.search(str(error))
        ]


def _read_blocks(file_storage) -> List[Dict[str, Any]]:
    filename = str(getattr(file_storage, "filename", "") or "").lower()
    if not filename.endswith(".docx"):
        raise ValueError("Envie um arquivo .docx.")
    raw = file_storage.read()
    if not raw:
        raise ValueError("Arquivo vazio.")
    if len(raw) > MAX_DOCX_BYTES:
        raise ValueError("Arquivo excede o limite de 25 MB.")
    blocks = parse_questions_docx(io.BytesIO(raw))
    _apply_ler_score_metadata(raw, blocks)
    return blocks


def prepare(file_storage, defaults: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    defaults = _enrich_defaults(defaults)
    blocks = _read_blocks(file_storage)
    items = []
    prepared = []
    for block in blocks:
        errors = list(block.get("parseErrors") or [])
        payload = None
        fields = None
        try:
            payload = _payload(block, defaults)
            fields = parse_create_payload(payload)
            if fields.get("subject_id") and not db.session.get(Subject, fields["subject_id"]):
                errors.append("Disciplina (subjectId) não encontrada.")
            if fields.get("grade_level") and not db.session.get(Grade, fields["grade_level"]):
                errors.append("Série (grade) não encontrada.")
        except ValueError as exc:
            errors.append(str(exc))
            fields = None
        item = {
            "index": block.get("index"),
            "valid": not errors,
            "errors": errors,
            "payload": payload or {},
            "dictationMarks": (payload or {}).get("dictationMarks"),
            "hasDictationMarks": bool((payload or {}).get("dictationMarks")),
        }
        items.append(item)
        prepared.append({"block": block, "item": item, "fields": fields})

    summary = {
        "total": len(items),
        "valid": sum(1 for item in items if item["valid"]),
        "invalid": sum(1 for item in items if not item["valid"]),
    }
    return {
        "items": items,
        "prepared": prepared,
        "summary": summary,
        "form": {
            "gradeId": defaults.get("gradeId") or defaults.get("grade"),
            "subjects": defaults.get("subjects") or [],
            "allowedSubjectIds": defaults.get("allowedSubjectIds"),
        },
    }


def _selected(pack: Dict[str, Any], indexes: Optional[List[int]]) -> List[Dict[str, Any]]:
    prepared = pack["prepared"]
    if not indexes:
        chosen = [row for row in prepared if row["item"]["valid"]]
        if not chosen:
            raise ValueError("Selecione ao menos uma questão para importar.")
        return chosen
    by_index = {row["item"]["index"]: row for row in prepared}
    chosen = []
    missing = []
    for index in sorted(indexes):
        row = by_index.get(index)
        if row is None:
            missing.append(index)
        else:
            chosen.append(row)
    if missing:
        raise ValueError(f"Índice {missing[0]} não existe no arquivo.")
    if not chosen:
        raise ValueError("Selecione ao menos uma questão para importar.")
    return chosen


def import_questions(
    file_storage,
    user: Dict[str, Any],
    defaults: Optional[Dict[str, Any]] = None,
    *,
    commit: bool = False,
    indexes: Optional[List[int]] = None,
    dictation_overrides: Optional[Dict[int, Any]] = None,
) -> Dict[str, Any]:
    pack = prepare(file_storage, defaults)
    if not commit:
        return {
            "mode": "preview",
            "form": pack.get("form"),
            "summary": pack["summary"],
            "questions": pack["items"],
        }

    overrides = dictation_overrides or {}
    for index, raw_marks in overrides.items():
        item = next((row for row in pack["items"] if row["index"] == index), None)
        if item is None:
            raise ValueError(f"Índice {index} não existe no arquivo.")
        marks = validate_dictation_marks(raw_marks)
        item["dictationMarks"] = marks
        item["hasDictationMarks"] = bool(marks)
        item["payload"]["dictationMarks"] = marks

    selected = _selected(pack, indexes)
    created = []
    failed = []
    for row in selected:
        item = row["item"]
        if not item["valid"]:
            failed.append({"index": item["index"], "errors": item["errors"]})
            continue
        try:
            with db.session.begin_nested():
                question = QuestionBankService.create_pending(user, item["payload"])
                created.append({
                    "index": item["index"],
                    "id": question.id,
                    "type": question.question_type,
                    "origin": question.origin,
                    "dictationMarks": question.dictation_marks,
                })
        except Exception as exc:  # noqa: BLE001 - agrega falhas por bloco
            failed.append({"index": item["index"], "errors": [str(exc)]})

    if created:
        db.session.commit()
    else:
        db.session.rollback()

    summary = {
        **pack["summary"],
        "created": len(created),
        "failed": len(failed),
        "total": pack["summary"].get("total", len(pack["items"])),
    }
    return {
        "mode": "commit",
        "summary": summary,
        "questions": pack["items"],
        "created": created,
        "failed": failed,
    }


def import_written_test(
    file_storage,
    user: Dict[str, Any],
    defaults: Optional[Dict[str, Any]] = None,
    test_payload: Optional[Dict[str, Any]] = None,
    *,
    commit: bool = False,
    indexes: Optional[List[int]] = None,
) -> Dict[str, Any]:
    test_payload = test_payload or {}
    validated_test_payload = {
        "title": _required_title(test_payload.get("title")),
        "description": _optional_description(test_payload.get("description")),
    }
    scope = validate_scope(test_payload)
    validated_test_payload.update({
        "gradeIds": scope["grade_ids"],
        "schoolIds": scope["school_ids"],
        "classIds": scope["class_ids"],
    })
    pack = prepare(file_storage, defaults)
    selected = _selected(pack, indexes)
    if not commit:
        return {
            "mode": "preview",
            "summary": pack["summary"],
            "questions": pack["items"],
            "assessment": validated_test_payload,
        }

    created_questions = []
    question_refs = []
    for order, row in enumerate(selected, start=1):
        item = row["item"]
        if not item["valid"]:
            raise ValueError(
                f"A avaliação não foi criada: a questão {item['index']} é inválida."
            )
        question = QuestionBankService.create_pending(user, item["payload"])
        created_questions.append({
            "index": item["index"],
            "id": question.id,
            "type": question.question_type,
        })
        question_refs.append({"id": question.id, "order": order})

    payload = {
        **validated_test_payload,
        "questions": question_refs,
    }
    written_test = WrittenTestService.create(user, payload)
    return {
        "mode": "commit",
        "summary": {**pack["summary"], "created": len(created_questions), "failed": 0},
        "createdQuestions": created_questions,
        "writtenTest": to_detail(written_test),
    }


def parse_import_form(request) -> Dict[str, Any]:
    """Extrai defaults/commit/indexes/confirmation do multipart do FE."""
    commit_raw = str(request.form.get("commit") or "false").strip().lower()
    commit = commit_raw in ("1", "true", "yes", "sim")
    grade = request.form.get("grade") or request.form.get("gradeId")
    subject_id = request.form.get("subjectId") or request.form.get("subject_id")
    subject_ids_raw = request.form.get("subjectIds") or request.form.get("subjects")
    listed = request.form.getlist("subjectIds") or request.form.getlist("subjectIds[]")
    if listed and not subject_ids_raw:
        subject_ids_raw = ",".join(v.strip() for v in listed if v and str(v).strip())
    indexes_raw = request.form.get("indexes") or ""
    indexes = None
    if indexes_raw.strip():
        indexes = [int(part.strip()) for part in indexes_raw.split(",") if part.strip()]
    confirmation_raw = request.form.get("confirmation")
    overrides: Dict[int, Any] = {}
    if confirmation_raw:
        data = json.loads(confirmation_raw)
        for item in data.get("questions") or []:
            overrides[int(item["index"])] = item.get("dictationMarks")
    defaults: Dict[str, Any] = {"grade": grade, "subjectId": subject_id}
    if subject_ids_raw:
        defaults["subjectIds"] = subject_ids_raw
    return {
        "commit": commit,
        "defaults": defaults,
        "indexes": indexes,
        "dictation_overrides": overrides,
    }
