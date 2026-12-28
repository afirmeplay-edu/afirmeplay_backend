# -*- coding: utf-8 -*-
"""Tabelas do AfirmePlay Ao Vivo nos schemas city_%.

Revision ID: 20261228_ao_vivo
Revises: 20261221_application_cycles
Create Date: 2026-12-28

Só cria tabelas novas. Não altera nem lê tabelas existentes.
"""
from alembic import op
import sqlalchemy as sa

from app.ao_vivo.ddl import get_ao_vivo_tables_ddl


revision = "20261228_ao_vivo"
down_revision = "20261221_application_cycles"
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


def upgrade():
    bind = op.get_bind()
    for schema in _city_schemas_with_school(bind):
        bind.execute(sa.text(get_ao_vivo_tables_ddl(schema)))


def downgrade():
    bind = op.get_bind()
    for schema in _city_schemas_with_school(bind):
        get_ao_vivo_tables_ddl(schema)  # valida o nome do schema
        for tabela in ("ao_vivo_resposta", "ao_vivo_participante", "ao_vivo_partida", "ao_vivo_pacote"):
            bind.execute(sa.text(f'DROP TABLE IF EXISTS "{schema}".{tabela}'))
