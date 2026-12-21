# -*- coding: utf-8 -*-
"""Alocação e lookup do token OMR ID-Grid (6 hex) persistido no tenant."""

from __future__ import annotations

import logging
import secrets
import uuid
from typing import Any, Dict, Optional

from app import db
from app.models.answerSheetIdentityCode import AnswerSheetIdentityCode
from app.services.cartao_resposta.identity_grid import (
    KIND_GABARITO,
    KIND_PHYSICAL,
    checksum_nibble,
    decode_token,
)

logger = logging.getLogger(__name__)

_MAX_CODE_ATTEMPTS = 32
_IDENTITY_CODES_MIGRATION = "20261127_identity_codes"
_IDENTITY_CODES_TABLE = "answer_sheet_identity_codes"


class IdentityCodeTableMissingError(RuntimeError):
    """Tabela answer_sheet_identity_codes ausente no schema do tenant."""

    def __init__(self, schema: Optional[str] = None, original: Optional[BaseException] = None):
        schema_label = schema or "desconhecido"
        message = (
            f"Tabela {_IDENTITY_CODES_TABLE} ausente no schema '{schema_label}'. "
            f"Aplique a migração Alembic {_IDENTITY_CODES_MIGRATION} neste município."
        )
        super().__init__(message)
        self.schema = schema
        self.original = original


def _current_schema() -> Optional[str]:
    try:
        from sqlalchemy import text
        row = db.session.execute(text("SELECT current_schema()")).scalar()
        return str(row) if row else None
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass
        return None


def _is_undefined_table_error(exc: BaseException) -> bool:
    msg = str(exc).lower()
    if _IDENTITY_CODES_TABLE in msg and (
        "does not exist" in msg
        or "não existe" in msg
        or "undefinedtable" in msg.replace(" ", "")
    ):
        return True
    orig = getattr(exc, "orig", None)
    if orig is not None and orig is not exc:
        return _is_undefined_table_error(orig)
    return False


def _raise_if_missing_table(exc: BaseException) -> None:
    if _is_undefined_table_error(exc):
        try:
            db.session.rollback()
        except Exception:
            pass
        raise IdentityCodeTableMissingError(schema=_current_schema(), original=exc) from exc


def _safe_rollback() -> None:
    try:
        db.session.rollback()
    except Exception:
        logger.debug("Falha ao fazer rollback da sessão após erro ID-Grid", exc_info=True)


def _build_code_from_token5(token5: str) -> str:
    payload = (token5 or "").strip().upper()
    if len(payload) != 5 or any(ch not in "0123456789ABCDEF" for ch in payload):
        raise ValueError(f"token5 inválido: {token5!r}")
    return f"{payload}{checksum_nibble(payload):X}"


def _generate_unique_code() -> str:
    """Gera code 6 hex (5 aleatórios + checksum) ainda livre no tenant."""
    for _ in range(_MAX_CODE_ATTEMPTS):
        token5 = f"{secrets.randbits(20):05X}"
        code = _build_code_from_token5(token5)
        try:
            exists = (
                AnswerSheetIdentityCode.query.filter_by(code=code).limit(1).first()
            )
        except Exception as e:
            _safe_rollback()
            _raise_if_missing_table(e)
            raise
        if not exists:
            return code
    raise RuntimeError("Não foi possível alocar code ID-Grid sem colisão")


def get_by_code(code: str) -> Optional[AnswerSheetIdentityCode]:
    """Lookup por code impresso. None se checksum inválido ou ausente."""
    decoded = decode_token(code)
    if not decoded:
        return None
    try:
        return AnswerSheetIdentityCode.query.filter_by(code=decoded["raw"]).first()
    except Exception as e:
        _safe_rollback()
        _raise_if_missing_table(e)
        raise


def allocate_code(
    kind: str,
    student_id: str,
    *,
    gabarito_id: Optional[str] = None,
    test_id: Optional[str] = None,
    application_id: Optional[str] = None,
    answer_sheet_application_id: Optional[str] = None,
) -> str:
    """
    Garante 1 code : 1 aluno : 1 gabarito|prova.

    Reimpressão devolve o mesmo code. Cria linha se ainda não existir.
    """
    k = str(kind or "").strip()[:1]
    sid = str(student_id or "").strip()
    gid = str(gabarito_id or "").strip() or None
    tid = str(test_id or "").strip() or None

    if not sid:
        raise ValueError("student_id obrigatório para allocate_code")
    if k == KIND_GABARITO:
        if not gid:
            raise ValueError("gabarito_id obrigatório para kind=1")
        tid = None
    elif k == KIND_PHYSICAL:
        if not tid:
            raise ValueError("test_id obrigatório para kind=2")
        gid = None
    else:
        raise ValueError(f"kind inválido: {kind!r}")

    try:
        if k == KIND_GABARITO:
            if not answer_sheet_application_id:
                from app.services.application_cycle_service import (
                    resolve_answer_sheet_application,
                )

                sheet_app = resolve_answer_sheet_application(
                    gid, create_if_missing=True
                )
                answer_sheet_application_id = getattr(sheet_app, "id", None)
            q = AnswerSheetIdentityCode.query.filter_by(
                student_id=sid, gabarito_id=gid
            )
            if answer_sheet_application_id:
                q = q.filter(
                    AnswerSheetIdentityCode.answer_sheet_application_id
                    == answer_sheet_application_id
                )
            existing = q.first()
        else:
            if not application_id and tid:
                from app.services.application_cycle_service import (
                    get_or_create_test_application,
                    suggested_year,
                )

                cycle, _ = get_or_create_test_application(tid, suggested_year())
                application_id = cycle.id
            q = AnswerSheetIdentityCode.query.filter_by(student_id=sid, test_id=tid)
            if application_id:
                q = q.filter(AnswerSheetIdentityCode.application_id == application_id)
            existing = q.first()
    except Exception as e:
        _safe_rollback()
        _raise_if_missing_table(e)
        logger.error(
            "Falha no SELECT de answer_sheet_identity_codes (kind=%s student=%s…): %s: %s",
            k,
            sid[:8],
            type(e).__name__,
            e,
            exc_info=True,
        )
        raise

    if existing:
        return existing.code

    try:
        code = _generate_unique_code()
        row = AnswerSheetIdentityCode(
            id=str(uuid.uuid4()),
            code=code,
            kind=k,
            student_id=sid,
            gabarito_id=gid,
            test_id=tid,
            application_id=application_id,
            answer_sheet_application_id=answer_sheet_application_id,
        )
        db.session.add(row)
        db.session.commit()
    except IdentityCodeTableMissingError:
        raise
    except Exception as e:
        _safe_rollback()
        _raise_if_missing_table(e)
        # Corrida: outro worker pode ter inserido o par 1:1:1
        try:
            if k == KIND_GABARITO:
                again_q = AnswerSheetIdentityCode.query.filter_by(
                    student_id=sid, gabarito_id=gid
                )
                if answer_sheet_application_id:
                    again_q = again_q.filter(
                        AnswerSheetIdentityCode.answer_sheet_application_id
                        == answer_sheet_application_id
                    )
                again = again_q.first()
            else:
                again_q = AnswerSheetIdentityCode.query.filter_by(
                    student_id=sid, test_id=tid
                )
                if application_id:
                    again_q = again_q.filter(
                        AnswerSheetIdentityCode.application_id == application_id
                    )
                again = again_q.first()
        except Exception as lookup_err:
            _safe_rollback()
            _raise_if_missing_table(lookup_err)
            raise
        if again:
            return again.code
        raise

    logger.info(
        "ID-Grid token alocado code=%s kind=%s student=%s… doc=%s…",
        code,
        k,
        sid[:8],
        (gid or tid or "")[:8],
    )
    return code


def identity_dict_from_code(code: str) -> Optional[Dict[str, Any]]:
    """Checksum + lookup → dict com IDs completos (espelho do QR)."""
    row = get_by_code(code)
    if not row:
        return None
    return row.to_identity_dict()
