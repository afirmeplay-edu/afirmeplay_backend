# -*- coding: utf-8 -*-
"""Coluna matriz em public.skills.

Revision ID: 20261217_skill_matriz
Revises: 20261210_continuing_education_certs
Create Date: 2026-12-17

Habilidade pode ficar sem matriz (NULL). Valores aceitos:
BNCC, SAEB, CAED, SAEB/BNCC, SAVEAL.
"""
from alembic import op
import sqlalchemy as sa


revision = "20261217_skill_matriz"
down_revision = "20261210_continuing_education_certs"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "skills",
        sa.Column("matriz", sa.String(length=32), nullable=True),
        schema="public",
    )
    op.create_check_constraint(
        "ck_skills_matriz",
        "skills",
        "matriz IS NULL OR matriz IN ('BNCC', 'SAEB', 'CAED', 'SAEB/BNCC', 'SAVEAL')",
        schema="public",
    )
    op.create_index("ix_skills_matriz", "skills", ["matriz"], schema="public")


def downgrade():
    op.drop_index("ix_skills_matriz", table_name="skills", schema="public")
    op.drop_constraint("ck_skills_matriz", "skills", type_="check", schema="public")
    op.drop_column("skills", "matriz", schema="public")
