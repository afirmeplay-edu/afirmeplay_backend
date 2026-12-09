# -*- coding: utf-8 -*-
"""Tabelas do módulo Formação Continuada nos schemas city_%.

Revision ID: 20261209_continuing_education
Revises: 20261127_identity_codes
Create Date: 2026-12-09
"""
from alembic import op
import sqlalchemy as sa

from app.continuing_education.ddl import get_continuing_education_tables_ddl


revision = "20261209_continuing_education"
down_revision = "20261127_identity_codes"
branch_labels = None
depends_on = None


def _city_schemas_with_school(conn):
    rows = conn.execute(
        sa.text(
            "SELECT table_schema FROM information_schema.tables "
            "WHERE table_name = 'school' AND table_schema LIKE 'city_%' "
            "ORDER BY table_schema"
        )
    )
    return [row[0] for row in rows]


def _safe_city_schema(schema: str) -> str:
    if not schema.startswith("city_") or not schema.replace("_", "").isalnum():
        raise ValueError(f"Nome de schema inválido: {schema}")
    return schema


def upgrade():
    bind = op.get_bind()
    for schema in _city_schemas_with_school(bind):
        schema = _safe_city_schema(schema)
        bind.execute(sa.text(get_continuing_education_tables_ddl(schema)))


def downgrade():
    bind = op.get_bind()
    for schema in _city_schemas_with_school(bind):
        schema = _safe_city_schema(schema)
        bind.execute(sa.text(f'DROP TABLE IF EXISTS "{schema}".continuing_education_attendances CASCADE'))
        bind.execute(sa.text(f'DROP TABLE IF EXISTS "{schema}".continuing_education_participants CASCADE'))
        bind.execute(sa.text(f'DROP TABLE IF EXISTS "{schema}".continuing_education_meetings CASCADE'))
        bind.execute(sa.text(f'DROP TABLE IF EXISTS "{schema}".continuing_education_formations CASCADE'))
