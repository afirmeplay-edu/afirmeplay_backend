# -*- coding: utf-8 -*-
"""DDL idempotente do módulo Formação Continuada no schema tenant (city_xxx)."""
from __future__ import annotations


def _safe_city_schema(schema: str) -> str:
    if not schema or not schema.startswith("city_") or not schema.replace("_", "").isalnum():
        raise ValueError(f"Nome de schema inválido: {schema}")
    return schema


def get_continuing_education_certificates_ddl(schema: str) -> str:
    """
    DDL idempotente das tabelas de certificados de Formação Continuada (Fase 5).
    Depende de continuing_education_formations (aplicada por get_continuing_education_tables_ddl).
    """
    schema = _safe_city_schema(schema)
    return f"""
CREATE TABLE IF NOT EXISTS "{schema}".continuing_education_certificate_files (
    id VARCHAR PRIMARY KEY,
    formation_id VARCHAR NOT NULL REFERENCES "{schema}".continuing_education_formations(id) ON DELETE CASCADE,
    side VARCHAR(10) NOT NULL,
    original_filename VARCHAR(255) NOT NULL,
    mime_type VARCHAR(100) NOT NULL,
    source_kind VARCHAR(10) NOT NULL,
    minio_bucket VARCHAR(100) NOT NULL,
    minio_object_name VARCHAR(500) NOT NULL,
    page_width_pt DOUBLE PRECISION NOT NULL,
    page_height_pt DOUBLE PRECISION NOT NULL,
    image_width_px INTEGER,
    image_height_px INTEGER,
    fields JSON NOT NULL DEFAULT '[]',
    uploaded_by VARCHAR NOT NULL REFERENCES public.users(id),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_ce_cert_file_side UNIQUE (formation_id, side),
    CONSTRAINT chk_ce_cert_file_side CHECK (side IN ('front', 'back')),
    CONSTRAINT chk_ce_cert_file_kind CHECK (source_kind IN ('png', 'jpeg', 'webp', 'pdf'))
);
COMMENT ON TABLE "{schema}".continuing_education_certificate_files IS 'Formação Continuada: arquivos do certificado (frente e verso) com as posições dos campos';

CREATE TABLE IF NOT EXISTS "{schema}".continuing_education_certificates (
    id VARCHAR PRIMARY KEY,
    formation_id VARCHAR NOT NULL REFERENCES "{schema}".continuing_education_formations(id),
    user_id VARCHAR NOT NULL REFERENCES public.users(id),
    participant_name VARCHAR(255) NOT NULL,
    code VARCHAR(32) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'issued',
    issued_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    issued_by VARCHAR NOT NULL REFERENCES public.users(id),
    revoked_at TIMESTAMP,
    revoked_by VARCHAR REFERENCES public.users(id),
    revocation_reason TEXT,
    data_snapshot JSON NOT NULL,
    layout_snapshot JSON NOT NULL,
    minio_bucket VARCHAR(100) NOT NULL,
    minio_object_name VARCHAR(500) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_ce_certificate_code UNIQUE (code),
    CONSTRAINT chk_ce_certificate_status CHECK (status IN ('issued', 'revoked')),
    CONSTRAINT chk_ce_certificate_revocation CHECK (
        (status = 'issued' AND revoked_at IS NULL)
        OR (status = 'revoked' AND revoked_at IS NOT NULL AND revocation_reason IS NOT NULL)
    )
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ce_certificate_issued_per_user
    ON "{schema}".continuing_education_certificates(formation_id, user_id)
    WHERE status = 'issued';
CREATE INDEX IF NOT EXISTS ix_ce_certificates_formation
    ON "{schema}".continuing_education_certificates(formation_id);
CREATE INDEX IF NOT EXISTS ix_ce_certificates_user
    ON "{schema}".continuing_education_certificates(user_id);
COMMENT ON TABLE "{schema}".continuing_education_certificates IS 'Formação Continuada: certificados emitidos (com snapshot e revogação)';
"""


def get_continuing_education_tables_ddl(schema: str) -> str:
    """
    DDL idempotente das tabelas de Formação Continuada no schema city_xxx.
    Usado por provision_city_schema e pela migração Alembic.
    """
    schema = _safe_city_schema(schema)
    return f"""
CREATE TABLE IF NOT EXISTS "{schema}".continuing_education_formations (
    id VARCHAR PRIMARY KEY,
    municipality_id VARCHAR NOT NULL REFERENCES public.city(id),
    title VARCHAR(255) NOT NULL,
    institution VARCHAR(255) NOT NULL,
    min_attendance_percent INTEGER NOT NULL DEFAULT 75,
    secretary_name VARCHAR(255),
    secretary_role VARCHAR(255),
    trainer_or_team VARCHAR(255) NOT NULL,
    created_by VARCHAR NOT NULL REFERENCES public.users(id),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_ce_formation_min_attendance CHECK (
        min_attendance_percent >= 0 AND min_attendance_percent <= 100
    )
);
CREATE INDEX IF NOT EXISTS ix_ce_formations_municipality
    ON "{schema}".continuing_education_formations(municipality_id);
CREATE INDEX IF NOT EXISTS ix_ce_formations_created_at
    ON "{schema}".continuing_education_formations(created_at);
COMMENT ON TABLE "{schema}".continuing_education_formations IS 'Formação Continuada: formações do município (schema tenant)';

CREATE TABLE IF NOT EXISTS "{schema}".continuing_education_meetings (
    id VARCHAR PRIMARY KEY,
    formation_id VARCHAR NOT NULL REFERENCES "{schema}".continuing_education_formations(id) ON DELETE CASCADE,
    meeting_date DATE NOT NULL,
    topic VARCHAR(255),
    workload_hours INTEGER NOT NULL DEFAULT 0,
    workload_minutes INTEGER NOT NULL DEFAULT 0,
    total_minutes INTEGER NOT NULL,
    calendar_event_id VARCHAR REFERENCES "{schema}".calendar_events(id) ON DELETE SET NULL,
    created_by VARCHAR NOT NULL REFERENCES public.users(id),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT chk_ce_meeting_hours CHECK (workload_hours >= 0),
    CONSTRAINT chk_ce_meeting_minutes CHECK (workload_minutes >= 0 AND workload_minutes <= 59),
    CONSTRAINT chk_ce_meeting_total_minutes CHECK (total_minutes > 0)
);
CREATE INDEX IF NOT EXISTS ix_ce_meetings_formation_date
    ON "{schema}".continuing_education_meetings(formation_id, meeting_date);
CREATE INDEX IF NOT EXISTS ix_ce_meetings_calendar_event
    ON "{schema}".continuing_education_meetings(calendar_event_id);
COMMENT ON TABLE "{schema}".continuing_education_meetings IS 'Formação Continuada: encontros agendados da formação';

CREATE TABLE IF NOT EXISTS "{schema}".continuing_education_participants (
    id VARCHAR PRIMARY KEY,
    formation_id VARCHAR NOT NULL REFERENCES "{schema}".continuing_education_formations(id) ON DELETE CASCADE,
    user_id VARCHAR NOT NULL REFERENCES public.users(id),
    role_snapshot VARCHAR(32) NOT NULL,
    linked_by VARCHAR NOT NULL REFERENCES public.users(id),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_ce_participant_formation_user UNIQUE (formation_id, user_id),
    CONSTRAINT chk_ce_participant_role CHECK (role_snapshot IN ('professor', 'diretor', 'coordenador'))
);
CREATE INDEX IF NOT EXISTS ix_ce_participants_formation
    ON "{schema}".continuing_education_participants(formation_id);
CREATE INDEX IF NOT EXISTS ix_ce_participants_user
    ON "{schema}".continuing_education_participants(user_id);
COMMENT ON TABLE "{schema}".continuing_education_participants IS 'Formação Continuada: profissionais vinculados à formação';

CREATE TABLE IF NOT EXISTS "{schema}".continuing_education_attendances (
    id VARCHAR PRIMARY KEY,
    meeting_id VARCHAR NOT NULL REFERENCES "{schema}".continuing_education_meetings(id) ON DELETE CASCADE,
    user_id VARCHAR NOT NULL REFERENCES public.users(id),
    status VARCHAR(20) NOT NULL DEFAULT 'pendente',
    attended_minutes INTEGER NOT NULL DEFAULT 0,
    recorded_by VARCHAR REFERENCES public.users(id),
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_ce_attendance_meeting_user UNIQUE (meeting_id, user_id),
    CONSTRAINT chk_ce_attendance_status CHECK (status IN ('pendente', 'falta', 'presente', 'parcial')),
    CONSTRAINT chk_ce_attendance_minutes CHECK (attended_minutes >= 0)
);
CREATE INDEX IF NOT EXISTS ix_ce_attendances_meeting
    ON "{schema}".continuing_education_attendances(meeting_id);
CREATE INDEX IF NOT EXISTS ix_ce_attendances_user
    ON "{schema}".continuing_education_attendances(user_id);
COMMENT ON TABLE "{schema}".continuing_education_attendances IS 'Formação Continuada: registros de frequência (chamada) por encontro';
"""
