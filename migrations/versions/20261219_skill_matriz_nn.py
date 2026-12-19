# -*- coding: utf-8 -*-
"""Matrizes cadastráveis e vínculo N:N com habilidades.

Revision ID: 20261219_skill_matriz_nn
Revises: 20261217_backfill_skill_matriz
Create Date: 2026-12-19

Cria public.matrizes e public.skill_matriz.
Copia skills.matriz para o vínculo e remove a coluna de texto.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20261219_skill_matriz_nn"
down_revision = "20261217_backfill_skill_matriz"
branch_labels = None
depends_on = None

SYSTEM_MATRIZES = ("BNCC", "SAEB", "CAED", "SAEB/BNCC", "SAVEAL")


def upgrade():
    op.create_table(
        "matrizes",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("system", sa.Boolean(), nullable=False, server_default=sa.false()),
        schema="public",
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_matrizes_name_lower ON public.matrizes (LOWER(name))"
    )

    for name in SYSTEM_MATRIZES:
        op.execute(
            f"INSERT INTO public.matrizes (name, system) VALUES ('{name}', true)"
        )

    op.create_table(
        "skill_matriz",
        sa.Column(
            "skill_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("public.skills.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "matriz_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("public.matrizes.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        schema="public",
    )

    op.execute(
        """
        INSERT INTO public.skill_matriz (skill_id, matriz_id)
        SELECT s.id, m.id
        FROM public.skills s
        JOIN public.matrizes m ON UPPER(m.name) = UPPER(s.matriz)
        WHERE s.matriz IS NOT NULL
        ON CONFLICT DO NOTHING
        """
    )

    op.drop_index("ix_skills_matriz", table_name="skills", schema="public")
    op.drop_constraint("ck_skills_matriz", "skills", type_="check", schema="public")
    op.drop_column("skills", "matriz", schema="public")


def downgrade():
    op.add_column(
        "skills",
        sa.Column("matriz", sa.String(length=32), nullable=True),
        schema="public",
    )
    op.execute(
        """
        UPDATE public.skills s
        SET matriz = sub.name
        FROM (
            SELECT sm.skill_id, MIN(m.name) AS name
            FROM public.skill_matriz sm
            JOIN public.matrizes m ON m.id = sm.matriz_id
            WHERE m.system = true
            GROUP BY sm.skill_id
        ) sub
        WHERE s.id = sub.skill_id
        """
    )
    op.create_check_constraint(
        "ck_skills_matriz",
        "skills",
        "matriz IS NULL OR matriz IN ('BNCC', 'SAEB', 'CAED', 'SAEB/BNCC', 'SAVEAL')",
        schema="public",
    )
    op.create_index("ix_skills_matriz", "skills", ["matriz"], schema="public")
    op.drop_table("skill_matriz", schema="public")
    op.execute("DROP INDEX IF EXISTS public.uq_matrizes_name_lower")
    op.drop_table("matrizes", schema="public")
