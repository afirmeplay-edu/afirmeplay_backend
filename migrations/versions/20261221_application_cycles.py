# -*- coding: utf-8 -*-
"""Ciclos anuais de aplicação de provas e cartão-resposta.

Revision ID: 20261221_application_cycles
Revises: 20261219_skill_matriz_nn
Create Date: 2026-12-21

Cria test_applications e answer_sheet_applications em cada schema city_*.
Adiciona application_id anulável nas entidades operacionais.
Não executa backfill: o script scripts/backfill_application_cycles.py
gera o relatório de inconsistências e só aplica vínculos não ambíguos
quando chamado com --apply-unambiguous.
"""
from alembic import op
import sqlalchemy as sa

from app.services.application_cycle_ddl import get_application_cycle_ddl


revision = "20261221_application_cycles"
down_revision = "20261219_skill_matriz_nn"
branch_labels = None
depends_on = None


def _city_schemas_with_test(conn):
    rows = conn.execute(
        sa.text(
            "SELECT table_schema FROM information_schema.tables "
            "WHERE table_name = 'test' "
            "AND table_schema LIKE 'city_%' "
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
    for schema in _city_schemas_with_test(bind):
        schema = _safe_city_schema(schema)
        bind.execute(sa.text(get_application_cycle_ddl(schema)))


def downgrade():
    bind = op.get_bind()
    for schema in _city_schemas_with_test(bind):
        schema = _safe_city_schema(schema)
        bind.execute(sa.text(f'DROP TABLE IF EXISTS "{schema}".answer_sheet_applications CASCADE'))
        bind.execute(sa.text(f'DROP TABLE IF EXISTS "{schema}".test_applications CASCADE'))
