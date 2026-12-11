# -*- coding: utf-8 -*-
"""Modelos SQLAlchemy do módulo Formação Continuada (schema tenant)."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import text as sa_text

from app import db

VALID_PARTICIPANT_ROLES = frozenset({"professor", "diretor", "coordenador"})
VALID_CERTIFICATE_STATUSES = frozenset({"issued", "revoked"})
VALID_ATTENDANCE_STATUSES = frozenset({"pendente", "falta", "presente", "parcial"})
RECORDED_ATTENDANCE_STATUSES = frozenset({"falta", "presente", "parcial"})
PRESENT_ATTENDANCE_STATUSES = frozenset({"presente", "parcial"})


def format_workload(total_minutes: int) -> str:
    """Formata carga horária em minutos como '4h', '4h30min' ou '45min'."""
    mins = max(0, int(total_minutes or 0))
    hours, rem = divmod(mins, 60)
    if hours and rem:
        return f"{hours}h{rem:02d}min"
    if hours:
        return f"{hours}h"
    return f"{rem}min"


class ContinuingEducationFormation(db.Model):
    __tablename__ = "continuing_education_formations"
    __table_args__ = (
        db.CheckConstraint(
            "min_attendance_percent >= 0 AND min_attendance_percent <= 100",
            name="chk_ce_formation_min_attendance",
        ),
        {"schema": "tenant"},
    )

    id = db.Column(db.String, primary_key=True, default=lambda: str(uuid.uuid4()))
    municipality_id = db.Column(
        db.String, db.ForeignKey("public.city.id"), nullable=False, index=True
    )
    title = db.Column(db.String(255), nullable=False)
    institution = db.Column(db.String(255), nullable=False)
    min_attendance_percent = db.Column(db.Integer, nullable=False, default=75)
    secretary_name = db.Column(db.String(255), nullable=True)
    secretary_role = db.Column(db.String(255), nullable=True)
    trainer_or_team = db.Column(db.String(255), nullable=False)
    created_by = db.Column(db.String, db.ForeignKey("public.users.id"), nullable=False)
    created_at = db.Column(db.TIMESTAMP, server_default=db.text("CURRENT_TIMESTAMP"))
    updated_at = db.Column(
        db.TIMESTAMP,
        server_default=db.text("CURRENT_TIMESTAMP"),
        onupdate=db.text("CURRENT_TIMESTAMP"),
    )

    creator = db.relationship("User", foreign_keys=[created_by])
    meetings = db.relationship(
        "ContinuingEducationMeeting",
        back_populates="formation",
        cascade="all, delete-orphan",
        order_by="ContinuingEducationMeeting.meeting_date, ContinuingEducationMeeting.created_at",
    )
    participants = db.relationship(
        "ContinuingEducationParticipant",
        back_populates="formation",
        cascade="all, delete-orphan",
        order_by="ContinuingEducationParticipant.created_at",
    )

    def to_dict(
        self,
        city_info: dict | None = None,
        include_counts: bool = True,
        created_by_name: str | None = None,
    ) -> dict:
        total_minutes = sum(int(m.total_minutes or 0) for m in (self.meetings or []))
        creator_name = created_by_name
        if creator_name is None and self.creator is not None:
            creator_name = self.creator.name
        payload = {
            "id": self.id,
            "municipalityId": self.municipality_id,
            "municipality": city_info,
            "title": self.title,
            "institution": self.institution,
            "minAttendancePercent": self.min_attendance_percent,
            "secretaryName": self.secretary_name,
            "secretaryRole": self.secretary_role,
            "trainerOrTeam": self.trainer_or_team,
            "createdBy": self.created_by,
            "createdByName": creator_name,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }
        if include_counts:
            payload["meetingsCount"] = len(self.meetings or [])
            payload["participantsCount"] = len(self.participants or [])
            payload["totalWorkloadMinutes"] = total_minutes
            payload["totalWorkloadFormatted"] = format_workload(total_minutes)
        return payload


class ContinuingEducationMeeting(db.Model):
    __tablename__ = "continuing_education_meetings"
    __table_args__ = (
        db.CheckConstraint("workload_hours >= 0", name="chk_ce_meeting_hours"),
        db.CheckConstraint(
            "workload_minutes >= 0 AND workload_minutes <= 59",
            name="chk_ce_meeting_minutes",
        ),
        db.CheckConstraint("total_minutes > 0", name="chk_ce_meeting_total_minutes"),
        {"schema": "tenant"},
    )

    id = db.Column(db.String, primary_key=True, default=lambda: str(uuid.uuid4()))
    formation_id = db.Column(
        db.String,
        db.ForeignKey("tenant.continuing_education_formations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    meeting_date = db.Column(db.Date, nullable=False)
    topic = db.Column(db.String(255), nullable=True)
    workload_hours = db.Column(db.Integer, nullable=False, default=0)
    workload_minutes = db.Column(db.Integer, nullable=False, default=0)
    total_minutes = db.Column(db.Integer, nullable=False)
    calendar_event_id = db.Column(
        db.String,
        db.ForeignKey("tenant.calendar_events.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_by = db.Column(db.String, db.ForeignKey("public.users.id"), nullable=False)
    created_at = db.Column(db.TIMESTAMP, server_default=db.text("CURRENT_TIMESTAMP"))
    updated_at = db.Column(
        db.TIMESTAMP,
        server_default=db.text("CURRENT_TIMESTAMP"),
        onupdate=db.text("CURRENT_TIMESTAMP"),
    )

    formation = db.relationship("ContinuingEducationFormation", back_populates="meetings")
    attendances = db.relationship(
        "ContinuingEducationAttendance",
        back_populates="meeting",
        cascade="all, delete-orphan",
    )

    def to_dict(self, attendance_summary: dict | None = None) -> dict:
        data = {
            "id": self.id,
            "formationId": self.formation_id,
            "meetingDate": self.meeting_date.isoformat() if self.meeting_date else None,
            "topic": self.topic,
            "workloadHours": self.workload_hours,
            "workloadMinutes": self.workload_minutes,
            "totalMinutes": self.total_minutes,
            "workloadFormatted": format_workload(self.total_minutes),
            "calendarEventId": self.calendar_event_id,
            "createdBy": self.created_by,
            "createdAt": self.created_at.isoformat() if self.created_at else None,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }
        if attendance_summary is not None:
            data["hasAttendance"] = attendance_summary["hasAttendance"]
            data["attendanceSummary"] = attendance_summary
        return data


class ContinuingEducationParticipant(db.Model):
    __tablename__ = "continuing_education_participants"
    __table_args__ = (
        db.UniqueConstraint("formation_id", "user_id", name="uq_ce_participant_formation_user"),
        db.CheckConstraint(
            "role_snapshot IN ('professor', 'diretor', 'coordenador')",
            name="chk_ce_participant_role",
        ),
        {"schema": "tenant"},
    )

    id = db.Column(db.String, primary_key=True, default=lambda: str(uuid.uuid4()))
    formation_id = db.Column(
        db.String,
        db.ForeignKey("tenant.continuing_education_formations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = db.Column(
        db.String, db.ForeignKey("public.users.id"), nullable=False, index=True
    )
    role_snapshot = db.Column(db.String(32), nullable=False)
    linked_by = db.Column(db.String, db.ForeignKey("public.users.id"), nullable=False)
    created_at = db.Column(db.TIMESTAMP, server_default=db.text("CURRENT_TIMESTAMP"))

    formation = db.relationship("ContinuingEducationFormation", back_populates="participants")
    user = db.relationship("User", foreign_keys=[user_id])


class ContinuingEducationAttendance(db.Model):
    __tablename__ = "continuing_education_attendances"
    __table_args__ = (
        db.UniqueConstraint("meeting_id", "user_id", name="uq_ce_attendance_meeting_user"),
        db.CheckConstraint(
            "status IN ('pendente', 'falta', 'presente', 'parcial')",
            name="chk_ce_attendance_status",
        ),
        db.CheckConstraint("attended_minutes >= 0", name="chk_ce_attendance_minutes"),
        {"schema": "tenant"},
    )

    id = db.Column(db.String, primary_key=True, default=lambda: str(uuid.uuid4()))
    meeting_id = db.Column(
        db.String,
        db.ForeignKey("tenant.continuing_education_meetings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = db.Column(
        db.String, db.ForeignKey("public.users.id"), nullable=False, index=True
    )
    status = db.Column(db.String(20), nullable=False, default="pendente")
    attended_minutes = db.Column(db.Integer, nullable=False, default=0)
    recorded_by = db.Column(db.String, db.ForeignKey("public.users.id"), nullable=True)
    updated_at = db.Column(
        db.TIMESTAMP,
        server_default=db.text("CURRENT_TIMESTAMP"),
        onupdate=db.text("CURRENT_TIMESTAMP"),
    )

    meeting = db.relationship("ContinuingEducationMeeting", back_populates="attendances")
    user = db.relationship("User", foreign_keys=[user_id])


class ContinuingEducationCertificateFile(db.Model):
    """
    Arquivo do certificado enviado pelo usuário (um por lado: frente e verso) e as posições
    dos campos desenhadas no frontend. As coordenadas são normalizadas (origem no topo à esquerda).
    """

    __tablename__ = "continuing_education_certificate_files"
    __table_args__ = (
        db.UniqueConstraint("formation_id", "side", name="uq_ce_cert_file_side"),
        db.CheckConstraint("side IN ('front', 'back')", name="chk_ce_cert_file_side"),
        db.CheckConstraint("source_kind IN ('png', 'jpeg', 'webp', 'pdf')", name="chk_ce_cert_file_kind"),
        {"schema": "tenant"},
    )

    id = db.Column(db.String, primary_key=True, default=lambda: str(uuid.uuid4()))
    formation_id = db.Column(
        db.String,
        db.ForeignKey("tenant.continuing_education_formations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    side = db.Column(db.String(10), nullable=False)
    original_filename = db.Column(db.String(255), nullable=False)
    mime_type = db.Column(db.String(100), nullable=False)
    source_kind = db.Column(db.String(10), nullable=False)
    minio_bucket = db.Column(db.String(100), nullable=False)
    minio_object_name = db.Column(db.String(500), nullable=False)
    page_width_pt = db.Column(db.Float, nullable=False)
    page_height_pt = db.Column(db.Float, nullable=False)
    image_width_px = db.Column(db.Integer, nullable=True)
    image_height_px = db.Column(db.Integer, nullable=True)
    fields = db.Column(db.JSON, nullable=False, default=list)
    uploaded_by = db.Column(db.String, db.ForeignKey("public.users.id"), nullable=False)
    created_at = db.Column(db.TIMESTAMP, server_default=db.text("CURRENT_TIMESTAMP"))
    updated_at = db.Column(
        db.TIMESTAMP,
        server_default=db.text("CURRENT_TIMESTAMP"),
        onupdate=db.text("CURRENT_TIMESTAMP"),
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "formationId": self.formation_id,
            "side": self.side,
            "originalFilename": self.original_filename,
            "mimeType": self.mime_type,
            "sourceKind": self.source_kind,
            "pageWidthPt": self.page_width_pt,
            "pageHeightPt": self.page_height_pt,
            "imageWidthPx": self.image_width_px,
            "imageHeightPx": self.image_height_px,
            "updatedAt": self.updated_at.isoformat() if self.updated_at else None,
        }


class ContinuingEducationCertificate(db.Model):
    """Certificado emitido para um profissional apto. Guarda snapshot de dados e layout."""

    __tablename__ = "continuing_education_certificates"
    __table_args__ = (
        db.UniqueConstraint("code", name="uq_ce_certificate_code"),
        db.CheckConstraint("status IN ('issued', 'revoked')", name="chk_ce_certificate_status"),
        db.CheckConstraint(
            "(status = 'issued' AND revoked_at IS NULL) OR "
            "(status = 'revoked' AND revoked_at IS NOT NULL AND revocation_reason IS NOT NULL)",
            name="chk_ce_certificate_revocation",
        ),
        db.Index(
            "uq_ce_certificate_issued_per_user",
            "formation_id",
            "user_id",
            unique=True,
            postgresql_where=sa_text("status = 'issued'"),
            sqlite_where=sa_text("status = 'issued'"),
        ),
        {"schema": "tenant"},
    )

    id = db.Column(db.String, primary_key=True, default=lambda: str(uuid.uuid4()))
    formation_id = db.Column(
        db.String,
        db.ForeignKey("tenant.continuing_education_formations.id"),
        nullable=False,
        index=True,
    )
    user_id = db.Column(db.String, db.ForeignKey("public.users.id"), nullable=False, index=True)
    participant_name = db.Column(db.String(255), nullable=False)
    code = db.Column(db.String(32), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="issued")
    issued_at = db.Column(db.TIMESTAMP, nullable=False, default=lambda: datetime.utcnow())
    issued_by = db.Column(db.String, db.ForeignKey("public.users.id"), nullable=False)
    revoked_at = db.Column(db.TIMESTAMP, nullable=True)
    revoked_by = db.Column(db.String, db.ForeignKey("public.users.id"), nullable=True)
    revocation_reason = db.Column(db.Text, nullable=True)
    data_snapshot = db.Column(db.JSON, nullable=False)
    layout_snapshot = db.Column(db.JSON, nullable=False)
    minio_bucket = db.Column(db.String(100), nullable=False)
    minio_object_name = db.Column(db.String(500), nullable=False)
    created_at = db.Column(db.TIMESTAMP, server_default=db.text("CURRENT_TIMESTAMP"))

    formation = db.relationship("ContinuingEducationFormation")

    def to_dict(self) -> dict:
        formation = self.formation
        return {
            "id": self.id,
            "formationId": self.formation_id,
            "formationTitle": formation.title if formation else None,
            "userId": self.user_id,
            "participantName": self.participant_name,
            "code": self.code,
            "status": self.status,
            "issuedAt": self.issued_at.isoformat() if self.issued_at else None,
            "issuedBy": self.issued_by,
            "revokedAt": self.revoked_at.isoformat() if self.revoked_at else None,
            "revokedBy": self.revoked_by,
            "revocationReason": self.revocation_reason,
        }
