# -*- coding: utf-8 -*-
"""Regras de negócio dos certificados de Formação Continuada."""
from __future__ import annotations

import io
import os
import re
import secrets
import unicodedata
import uuid
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from flask import has_app_context
from sqlalchemy import or_

from app import db
from app.continuing_education import certificate_storage as storage
from app.continuing_education.calendar_sync import DEFAULT_TIMEZONE
from app.continuing_education.certificate_layout import SIDES, readiness, sanitize_layout
from app.continuing_education.certificate_render import (
    CertificateFileError,
    build_qr_png,
    build_values,
    inspect_upload,
    render_certificate_pdf,
    side_background_pdf,
)
from app.continuing_education.models import (
    ContinuingEducationCertificate,
    ContinuingEducationCertificateFile,
    ContinuingEducationFormation,
    ContinuingEducationMeeting,
    format_workload,
)
from app.continuing_education.reports import ContinuingEducationReportService
from app.continuing_education.services import (
    ConflictError,
    NotFoundError,
    ValidationError,
    _apply_formation_scope,
    _city_info,
    _extract_user_id,
    _get_formation_or_404,
    _require_city_id,
)

MIN_REVOCATION_REASON_LENGTH = 10
MAX_REVOCATION_REASON_LENGTH = 1000
MAX_BATCH_SIZE = 500
MAX_ARCHIVE_SIZE = 500
MAX_HISTORY_LIMIT = 500
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # sem caracteres ambíguos (0/O, 1/I)
_MIME_BY_KIND = {"png": "image/png", "jpeg": "image/jpeg", "webp": "image/webp", "pdf": "application/pdf"}


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------


def _frontend_base(city_slug: Optional[str] = None) -> str:
    raw = os.getenv("FRONTEND_URL", "http://localhost:3000").strip().rstrip("/")
    slug = (city_slug or "").strip().lower()
    if not slug:
        return raw
    parsed = urlsplit(raw)
    host = parsed.hostname
    if not host or host.startswith(f"{slug}."):
        return raw
    netloc = f"{slug}.{host}"
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    return urlunsplit((parsed.scheme, netloc, parsed.path.rstrip("/"), "", "")).rstrip("/")


def build_validation_url(code: str, city_id: str, city_slug: Optional[str] = None) -> str:
    slug = (city_slug or "").strip().lower() or None
    if not slug and city_id and has_app_context():
        slug = _city_info(city_id).get("slug")
    base = _frontend_base(slug)
    if slug:
        return f"{base}/certificados/validar/{code}"
    return f"{base}/certificados/validar/{code}?cityId={city_id}"


def _today_local():
    return datetime.now(ZoneInfo(DEFAULT_TIMEZONE)).date()


def _generate_code() -> str:
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(12))
    return f"{raw[0:4]}-{raw[4:8]}-{raw[8:12]}"


def _unique_code() -> str:
    for _ in range(10):
        code = _generate_code()
        if not ContinuingEducationCertificate.query.filter_by(code=code).first():
            return code
    raise RuntimeError("Não foi possível gerar um código de validação único.")


def _slug(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", normalized).strip("_").lower()
    return cleaned[:60] or "certificado"


def _sanitize_filename(name: str) -> str:
    base = os.path.basename(name or "certificado")
    return base[:255] or "certificado"


def _load_files(formation_id: str) -> Dict[str, ContinuingEducationCertificateFile]:
    rows = ContinuingEducationCertificateFile.query.filter_by(formation_id=str(formation_id)).all()
    return {row.side: row for row in rows}


def _page_dims(files: Dict[str, ContinuingEducationCertificateFile]) -> Dict[str, Optional[Tuple[float, float]]]:
    return {
        side: ((files[side].page_width_pt, files[side].page_height_pt) if side in files else None)
        for side in SIDES
    }


def _fields_of(row: Optional[ContinuingEducationCertificateFile]) -> List[Dict[str, Any]]:
    return list(row.fields or []) if row else []


def _formation_context(formation: ContinuingEducationFormation, city_id: str) -> Dict[str, Any]:
    meetings = (
        ContinuingEducationMeeting.query.filter_by(formation_id=formation.id)
        .order_by(ContinuingEducationMeeting.meeting_date.asc(), ContinuingEducationMeeting.created_at.asc())
        .all()
    )
    topics: List[str] = []
    for meeting in meetings:
        topic = (meeting.topic or "").strip()
        if topic and topic not in topics:
            topics.append(topic)
    city = _city_info(city_id)
    return {
        "formation_title": formation.title,
        "institution": formation.institution,
        "trainer": formation.trainer_or_team,
        "topics": topics,
        "secretary_name": formation.secretary_name,
        "secretary_role": formation.secretary_role,
        "municipality_label": city.get("label") or city.get("name") or "",
    }


def _report_items_by_user(formation_id: str, user: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    report = ContinuingEducationReportService.professionals_report(
        formation_id, user, reference_date=_today_local()
    )
    return {str(item["userId"]): item for item in report.get("items", [])}


def _snapshot_values(values: Dict[str, str]) -> Dict[str, str]:
    return {k: v for k, v in values.items() if k != "validacao.codigo"}


class _RenderKit:
    """
    Carrega arquivos, posições e fundos de cada lado uma única vez.
    É usado na pré-visualização, na emissão individual e na emissão em lote.
    """

    def __init__(
        self,
        formation: ContinuingEducationFormation,
        city_id: str,
        fields_override: Optional[Dict[str, List[Dict[str, Any]]]] = None,
        require_ready: bool = False,
    ):
        self.formation = formation
        self.city_id = city_id
        self.files = _load_files(formation.id)
        if "front" not in self.files:
            raise ConflictError(
                "Envie o arquivo da frente do certificado antes de continuar.",
                payload={"missingFile": "front"},
            )
        self.fields: Dict[str, List[Dict[str, Any]]] = {}
        for side in SIDES:
            if fields_override is not None and side in fields_override:
                self.fields[side] = list(fields_override[side])
            else:
                self.fields[side] = _fields_of(self.files.get(side))
        self.readiness = readiness(set(self.files), self.fields)
        if require_ready and not self.readiness["ready"]:
            raise ConflictError(
                "Posicione os campos obrigatórios no certificado antes de emitir.",
                payload={"missingFields": self.readiness["missingFields"]},
            )
        self.context = _formation_context(formation, city_id)
        self._backgrounds: Dict[str, bytes] = {}

    def _background(self, side: str) -> bytes:
        if side not in self._backgrounds:
            row = self.files[side]
            data = storage.download_bytes(row.minio_bucket, row.minio_object_name)
            self._backgrounds[side] = side_background_pdf(
                row.source_kind, data, row.page_width_pt, row.page_height_pt
            )
        return self._backgrounds[side]

    def layout_snapshot(self) -> Dict[str, Any]:
        return {
            "sides": {
                side: {
                    "fileId": row.id,
                    "sourceKind": row.source_kind,
                    "pageWidthPt": row.page_width_pt,
                    "pageHeightPt": row.page_height_pt,
                    "bucket": row.minio_bucket,
                    "objectName": row.minio_object_name,
                    "fields": self.fields.get(side) or [],
                }
                for side, row in self.files.items()
            }
        }

    def render(self, values: Dict[str, str], qr_png: Optional[bytes]) -> bytes:
        sides = []
        for side in SIDES:
            row = self.files.get(side)
            if row is None:
                continue
            sides.append(
                {
                    "background": self._background(side),
                    "page_w": row.page_width_pt,
                    "page_h": row.page_height_pt,
                    "fields": self.fields.get(side) or [],
                }
            )
        return render_certificate_pdf(sides, values, qr_png)


# ----------------------------------------------------------------------
# Serviço
# ----------------------------------------------------------------------


class CertificateService:
    # ------------------------------------------------------------------
    # Arquivos e posições (Cards 5.1 e 5.2)
    # ------------------------------------------------------------------

    @staticmethod
    def get_state(formation_id: str, user: Dict[str, Any]) -> Dict[str, Any]:
        city_id = _require_city_id()
        formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)
        files = _load_files(formation.id)
        fields = {side: _fields_of(files.get(side)) for side in SIDES}
        return {
            "sides": {
                side: {
                    "file": files[side].to_dict() if side in files else None,
                    "fields": fields[side],
                }
                for side in SIDES
            },
            "readiness": readiness(set(files), fields),
        }

    @staticmethod
    def upload_file(
        formation_id: str,
        side: str,
        data: bytes,
        original_filename: str,
        user: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Envia o arquivo de um lado. Trocar o arquivo limpa as posições daquele lado."""
        city_id = _require_city_id()
        formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)
        if side not in SIDES:
            raise ValidationError("Lado do certificado inválido. Use 'front' ou 'back'.")
        try:
            info = inspect_upload(data)
        except CertificateFileError as exc:
            raise ValidationError(str(exc)) from exc

        actor_id = _extract_user_id(user)
        file_id = str(uuid.uuid4())
        bucket = storage.CONTINUING_EDUCATION_BUCKET
        object_name = storage.file_object_name(formation.id, side, file_id, info["extension"])
        storage.upload_bytes(bucket, object_name, data, info["mime_type"])

        existing = ContinuingEducationCertificateFile.query.filter_by(
            formation_id=formation.id, side=side
        ).first()
        old_object = None
        if existing:
            old_object = (existing.minio_bucket, existing.minio_object_name)
            db.session.delete(existing)
            db.session.flush()

        row = ContinuingEducationCertificateFile(
            id=file_id,
            formation_id=formation.id,
            side=side,
            original_filename=_sanitize_filename(original_filename),
            mime_type=info["mime_type"],
            source_kind=info["source_kind"],
            minio_bucket=bucket,
            minio_object_name=object_name,
            page_width_pt=info["page_width_pt"],
            page_height_pt=info["page_height_pt"],
            image_width_px=info["image_width_px"],
            image_height_px=info["image_height_px"],
            fields=[],
            uploaded_by=actor_id,
        )
        db.session.add(row)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            storage.delete_objects_best_effort([(bucket, object_name)])
            raise

        if old_object:
            storage.delete_objects_best_effort([old_object])
        return row.to_dict()

    @staticmethod
    def get_file_content(formation_id: str, side: str, user: Dict[str, Any]) -> Tuple[bytes, str, str]:
        city_id = _require_city_id()
        _get_formation_or_404(formation_id, city_id=city_id, user=user)
        if side not in SIDES:
            raise ValidationError("Lado do certificado inválido. Use 'front' ou 'back'.")
        row = ContinuingEducationCertificateFile.query.filter_by(
            formation_id=str(formation_id), side=side
        ).first()
        if not row:
            raise NotFoundError("Arquivo não encontrado para este lado.")
        data = storage.download_bytes(row.minio_bucket, row.minio_object_name)
        return data, _MIME_BY_KIND.get(row.source_kind, row.mime_type), row.original_filename

    @staticmethod
    def delete_file(formation_id: str, side: str, user: Dict[str, Any]) -> Dict[str, Any]:
        city_id = _require_city_id()
        _get_formation_or_404(formation_id, city_id=city_id, user=user)
        if side not in SIDES:
            raise ValidationError("Lado do certificado inválido. Use 'front' ou 'back'.")
        row = ContinuingEducationCertificateFile.query.filter_by(
            formation_id=str(formation_id), side=side
        ).first()
        if not row:
            raise NotFoundError("Arquivo não encontrado para este lado.")
        obj = (row.minio_bucket, row.minio_object_name)
        db.session.delete(row)
        db.session.commit()
        storage.delete_objects_best_effort([obj])
        return CertificateService.get_state(formation_id, user)

    @staticmethod
    def save_fields(
        formation_id: str,
        user: Dict[str, Any],
        payload: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Recebe as posições desenhadas no frontend e salva. Só valida e grava: quem calcula a posição é o frontend.
        Lados ausentes no payload não são alterados.
        """
        city_id = _require_city_id()
        formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)
        body = payload or {}
        raw = body.get("fields")
        if not isinstance(raw, dict):
            raise ValidationError("Envie 'fields' como objeto com 'front' e/ou 'back'.")

        files = _load_files(formation.id)
        clean = sanitize_layout(raw, _page_dims(files))
        for side, side_fields in clean.items():
            row = files.get(side)
            if row is None:
                continue  # sanitize_layout já garante lista vazia quando não há arquivo
            row.fields = side_fields
        db.session.commit()
        return CertificateService.get_state(formation_id, user)

    @staticmethod
    def preview_pdf(
        formation_id: str,
        user: Dict[str, Any],
        payload: Optional[Dict[str, Any]] = None,
    ) -> bytes:
        city_id = _require_city_id()
        formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)
        files = _load_files(formation.id)
        override = None
        if payload and payload.get("fields") is not None:
            override = sanitize_layout(payload.get("fields"), _page_dims(files))

        kit = _RenderKit(formation, city_id, fields_override=override)
        sample_code = "EXEMPLO-0000-0000"
        values = build_values(
            {
                **kit.context,
                "participant_name": "Maria da Silva Exemplo",
                "completed_minutes": 20 * 60,
                "expected_minutes": 30 * 60,
                "attendance_percent": 85.0,
                "issued_on": _today_local(),
                "code": sample_code,
            }
        )
        qr_png = build_qr_png(build_validation_url(sample_code, city_id))
        return kit.render(values, qr_png)

    # ------------------------------------------------------------------
    # Emissão (Cards 5.3 e 5.4)
    # ------------------------------------------------------------------

    @staticmethod
    def _issue_one(
        kit: _RenderKit,
        formation: ContinuingEducationFormation,
        city_id: str,
        user_id: str,
        items: Dict[str, Dict[str, Any]],
        actor_id: str,
    ) -> Dict[str, Any]:
        item = items.get(str(user_id))
        if not item:
            raise NotFoundError("Profissional não está vinculado a esta formação.")
        if item.get("situation") != "apto":
            raise ConflictError(
                "Somente profissionais aptos podem receber certificado.",
                payload={"situation": item.get("situation"), "situationLabel": item.get("situationLabel")},
            )
        existing = ContinuingEducationCertificate.query.filter_by(
            formation_id=formation.id, user_id=str(user_id), status="issued"
        ).first()
        if existing:
            raise ConflictError(
                "Já existe certificado emitido para este profissional nesta formação.",
                payload={"certificateId": existing.id, "code": existing.code},
            )

        issued_on = _today_local()
        code = _unique_code()
        certificate_id = str(uuid.uuid4())
        participant_name = str(item.get("name") or "")
        values = build_values(
            {
                **kit.context,
                "participant_name": participant_name,
                "completed_minutes": item.get("completedMinutes") or 0,
                "expected_minutes": item.get("expectedMinutes") or 0,
                "attendance_percent": item.get("attendancePercent") or 0.0,
                "issued_on": issued_on,
                "code": code,
            }
        )
        qr_png = build_qr_png(build_validation_url(code, city_id))
        pdf_bytes = kit.render(values, qr_png)

        bucket = storage.CONTINUING_EDUCATION_BUCKET
        object_name = storage.certificate_object_name(formation.id, certificate_id)
        storage.upload_bytes(bucket, object_name, pdf_bytes, "application/pdf")

        certificate = ContinuingEducationCertificate(
            id=certificate_id,
            formation_id=formation.id,
            user_id=str(user_id),
            participant_name=participant_name,
            code=code,
            status="issued",
            issued_at=datetime.now(timezone.utc).replace(tzinfo=None),
            issued_by=actor_id,
            data_snapshot={
                "values": _snapshot_values(values),
                "participant": {
                    "userId": str(user_id),
                    "name": participant_name,
                    "email": item.get("email"),
                    "role": item.get("role"),
                    "schoolNames": item.get("schoolNames"),
                },
                "formation": {
                    "id": formation.id,
                    "title": formation.title,
                    "institution": formation.institution,
                    "minAttendancePercent": formation.min_attendance_percent,
                    "workloadFormatted": format_workload(item.get("expectedMinutes") or 0),
                },
                "issuedOn": issued_on.isoformat(),
            },
            layout_snapshot=kit.layout_snapshot(),
            minio_bucket=bucket,
            minio_object_name=object_name,
        )
        db.session.add(certificate)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            storage.delete_objects_best_effort([(bucket, object_name)])
            raise
        return CertificateService._serialize(certificate)

    @staticmethod
    def issue(formation_id: str, user_id: str, user: Dict[str, Any]) -> Dict[str, Any]:
        city_id = _require_city_id()
        formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)
        actor_id = _extract_user_id(user)
        kit = _RenderKit(formation, city_id, require_ready=True)
        items = _report_items_by_user(formation.id, user)
        try:
            return CertificateService._issue_one(kit, formation, city_id, str(user_id), items, actor_id)
        except Exception:
            db.session.rollback()
            raise

    @staticmethod
    def issue_batch(formation_id: str, user_ids: List[str], user: Dict[str, Any]) -> Dict[str, Any]:
        city_id = _require_city_id()
        formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)
        actor_id = _extract_user_id(user)
        unique_ids: List[str] = []
        for uid in user_ids or []:
            value = str(uid).strip()
            if value and value not in unique_ids:
                unique_ids.append(value)
        if not unique_ids:
            raise ValidationError("Informe ao menos um profissional (userIds).")
        if len(unique_ids) > MAX_BATCH_SIZE:
            raise ValidationError(f"Máximo de {MAX_BATCH_SIZE} profissionais por lote.")

        kit = _RenderKit(formation, city_id, require_ready=True)
        items = _report_items_by_user(formation.id, user)
        issued: List[Dict[str, Any]] = []
        skipped: List[Dict[str, Any]] = []
        for uid in unique_ids:
            item = items.get(uid)
            name = item.get("name") if item else None
            try:
                issued.append(CertificateService._issue_one(kit, formation, city_id, uid, items, actor_id))
            except ConflictError as exc:
                db.session.rollback()
                reason = "ja_emitido" if exc.payload.get("certificateId") else "nao_apto"
                skipped.append({"userId": uid, "name": name, "reason": reason, "message": exc.message, **exc.payload})
            except NotFoundError as exc:
                db.session.rollback()
                skipped.append({"userId": uid, "name": name, "reason": "nao_vinculado", "message": str(exc)})
            except Exception as exc:  # pragma: no cover - falha inesperada não interrompe o lote
                db.session.rollback()
                skipped.append({"userId": uid, "name": name, "reason": "erro", "message": str(exc)})

        return {
            "issuedCount": len(issued),
            "skippedCount": len(skipped),
            "issued": issued,
            "skipped": skipped,
        }

    # ------------------------------------------------------------------
    # Histórico, PDF, ZIP, revogação e validação (Cards 5.5 e 5.6)
    # ------------------------------------------------------------------

    @staticmethod
    def list_certificates(
        user: Dict[str, Any],
        *,
        search: Optional[str] = None,
        formation_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Dict[str, Any]:
        city_id = _require_city_id()
        query = ContinuingEducationCertificate.query.join(
            ContinuingEducationFormation,
            ContinuingEducationFormation.id == ContinuingEducationCertificate.formation_id,
        ).filter(ContinuingEducationFormation.municipality_id == city_id)
        query = _apply_formation_scope(query, user)
        if formation_id:
            query = query.filter(ContinuingEducationCertificate.formation_id == str(formation_id))
        status_filter = (status or "all").strip().lower()
        if status_filter in ("issued", "revoked"):
            query = query.filter(ContinuingEducationCertificate.status == status_filter)
        elif status_filter != "all":
            raise ValidationError("Filtro 'status' inválido. Use 'all', 'issued' ou 'revoked'.")
        term = (search or "").strip()
        if term:
            like = f"%{term}%"
            query = query.filter(
                or_(
                    ContinuingEducationCertificate.participant_name.ilike(like),
                    ContinuingEducationCertificate.code.ilike(like),
                    ContinuingEducationFormation.title.ilike(like),
                )
            )
        total = query.count()
        limit = max(1, min(int(limit or 100), MAX_HISTORY_LIMIT))
        offset = max(0, int(offset or 0))
        rows = (
            query.order_by(ContinuingEducationCertificate.issued_at.desc(), ContinuingEducationCertificate.code.asc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return {
            "data": [CertificateService._serialize(row) for row in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    @staticmethod
    def _serialize(cert: ContinuingEducationCertificate) -> Dict[str, Any]:
        payload = cert.to_dict()
        payload["downloadUrl"] = f"/continuing-education/certificates/{cert.id}/pdf"
        return payload

    @staticmethod
    def _get_certificate_or_404(certificate_id: str, user: Dict[str, Any]) -> ContinuingEducationCertificate:
        city_id = _require_city_id()
        query = (
            ContinuingEducationCertificate.query.join(
                ContinuingEducationFormation,
                ContinuingEducationFormation.id == ContinuingEducationCertificate.formation_id,
            )
            .filter(
                ContinuingEducationCertificate.id == str(certificate_id),
                ContinuingEducationFormation.municipality_id == city_id,
            )
        )
        query = _apply_formation_scope(query, user)
        cert = query.first()
        if not cert:
            raise NotFoundError("Certificado não encontrado.")
        return cert

    @staticmethod
    def get_certificate(certificate_id: str, user: Dict[str, Any]) -> Dict[str, Any]:
        return CertificateService._serialize(CertificateService._get_certificate_or_404(certificate_id, user))

    @staticmethod
    def get_certificate_pdf(certificate_id: str, user: Dict[str, Any]) -> Tuple[bytes, str]:
        cert = CertificateService._get_certificate_or_404(certificate_id, user)
        data = storage.download_bytes(cert.minio_bucket, cert.minio_object_name)
        filename = f"certificado_{_slug(cert.participant_name)}_{cert.code}.pdf"
        return data, filename

    @staticmethod
    def build_archive(certificate_ids: List[str], user: Dict[str, Any]) -> Tuple[bytes, str]:
        ids: List[str] = []
        for cid in certificate_ids or []:
            value = str(cid).strip()
            if value and value not in ids:
                ids.append(value)
        if not ids:
            raise ValidationError("Informe ao menos um certificado (ids).")
        if len(ids) > MAX_ARCHIVE_SIZE:
            raise ValidationError(f"Máximo de {MAX_ARCHIVE_SIZE} certificados por arquivo.")

        buffer = io.BytesIO()
        used_names = set()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for cid in ids:
                cert = CertificateService._get_certificate_or_404(cid, user)
                data = storage.download_bytes(cert.minio_bucket, cert.minio_object_name)
                name = f"certificado_{_slug(cert.participant_name)}_{cert.code}.pdf"
                if name in used_names:
                    name = f"certificado_{_slug(cert.participant_name)}_{cert.code}_{cert.id[:8]}.pdf"
                used_names.add(name)
                archive.writestr(name, data)
        stamp = _today_local().strftime("%Y%m%d")
        return buffer.getvalue(), f"certificados_formacao_{stamp}.zip"

    @staticmethod
    def revoke(certificate_id: str, reason: Any, user: Dict[str, Any]) -> Dict[str, Any]:
        cert = CertificateService._get_certificate_or_404(certificate_id, user)
        actor_id = _extract_user_id(user)
        text = str(reason or "").strip()
        if len(text) < MIN_REVOCATION_REASON_LENGTH:
            raise ValidationError(
                f"Informe a justificativa da revogação (mínimo {MIN_REVOCATION_REASON_LENGTH} caracteres)."
            )
        if len(text) > MAX_REVOCATION_REASON_LENGTH:
            raise ValidationError(f"A justificativa excede {MAX_REVOCATION_REASON_LENGTH} caracteres.")
        if cert.status == "revoked":
            raise ConflictError("Este certificado já foi revogado.", payload={"status": "revoked"})

        cert.status = "revoked"
        cert.revoked_at = datetime.now(timezone.utc).replace(tzinfo=None)
        cert.revoked_by = actor_id
        cert.revocation_reason = text
        db.session.commit()
        return CertificateService._serialize(cert)

    @staticmethod
    def validate_code(code: str, city_id: Optional[str] = None) -> Dict[str, Any]:
        """Validação pública (sem JWT). `city_id` deve ser resolvido pela rota antes da consulta."""
        normalized = str(code or "").strip().upper()
        if not normalized:
            raise NotFoundError("Código de validação não informado.")
        cert = ContinuingEducationCertificate.query.filter_by(code=normalized).first()
        if not cert:
            raise NotFoundError("Certificado não encontrado para este código.")
        formation = cert.formation
        municipality = _city_info(city_id) if city_id else {"label": None}
        snapshot = (cert.data_snapshot or {}).get("formation", {})
        return {
            "valid": cert.status == "issued",
            "status": cert.status,
            "code": cert.code,
            "participantName": cert.participant_name,
            "formationTitle": formation.title if formation else snapshot.get("title"),
            "institution": formation.institution if formation else snapshot.get("institution"),
            "workloadFormatted": snapshot.get("workloadFormatted"),
            "issuedAt": cert.issued_at.isoformat() if cert.issued_at else None,
            "revokedAt": cert.revoked_at.isoformat() if cert.revoked_at else None,
            "revocationReason": cert.revocation_reason if cert.status == "revoked" else None,
            "municipality": municipality.get("label"),
        }
