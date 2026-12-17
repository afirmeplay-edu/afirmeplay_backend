# -*- coding: utf-8 -*-
"""Preenche matriz em skills ainda sem valor, pelo padrão do código.

Revision ID: 20261217_backfill_skill_matriz
Revises: 20261217_skill_matriz
Create Date: 2026-12-17

BNCC: código começa com EF.
CAED: código começa com dígitos + EF (ex.: 2EF01_M, 1EF12_M).
SAEB/BNCC: ano + letra + número (ex.: 9N1.1, 9A2.3).
SAEB e SAVEAL (D1, D2...) e educação infantil ficam NULL.
Só atualiza linhas com matriz IS NULL.
"""
from alembic import op
import sqlalchemy as sa


revision = "20261217_backfill_skill_matriz"
down_revision = "20261217_skill_matriz"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    # BNCC
    conn.execute(
        sa.text(
            """
            UPDATE public.skills
            SET matriz = 'BNCC'
            WHERE matriz IS NULL
              AND code IS NOT NULL
              AND UPPER(TRIM(code)) LIKE 'EF%'
            """
        )
    )
    # CAED: 1EF12_M, 2EF01_M (dígitos + EF). Não pega 2E1.1.
    conn.execute(
        sa.text(
            """
            UPDATE public.skills
            SET matriz = 'CAED'
            WHERE matriz IS NULL
              AND code IS NOT NULL
              AND TRIM(code) ~* '^[0-9]+EF'
            """
        )
    )
    # SAEB/BNCC: 9N1.1, 9A2.3, 2E1.1
    conn.execute(
        sa.text(
            """
            UPDATE public.skills
            SET matriz = 'SAEB/BNCC'
            WHERE matriz IS NULL
              AND code IS NOT NULL
              AND TRIM(code) ~ '^[0-9]+[A-Za-z][0-9]+\\.[0-9]+$'
            """
        )
    )


def downgrade():
    # Não reverte o backfill: valores podem ter sido editados depois.
    pass
