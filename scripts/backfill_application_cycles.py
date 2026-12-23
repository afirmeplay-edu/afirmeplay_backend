#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Relatório e backfill não ambíguo dos ciclos anuais.

Uso:
  python scripts/backfill_application_cycles.py
  python scripts/backfill_application_cycles.py --apply-unambiguous

O modo padrão só relata. Não atribui ano quando houver mais de uma
possibilidade. Test.created_at entra apenas como fallback documentado
quando ClassTest.application e demais evidências estão ausentes, e mesmo
assim o registro vai para o relatório se o fallback for a única fonte.
Não executa em produção automaticamente.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from collections import defaultdict
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from sqlalchemy import create_engine, text


def year_from_text(value):
    if not value:
        return None
    text_value = str(value).strip()
    if len(text_value) >= 4 and text_value[:4].isdigit():
        year = int(text_value[:4])
        if 2000 <= year <= 2100:
            return year
    return None


def city_schemas(conn):
    rows = conn.execute(
        text(
            "SELECT table_schema FROM information_schema.tables "
            "WHERE table_name = 'class_test' AND table_schema LIKE 'city_%' "
            "ORDER BY table_schema"
        )
    )
    return [row[0] for row in rows]


def analyze_schema(conn, schema):
    report = {
        "schema": schema,
        "class_tests": 0,
        "applications_to_create": [],
        "unmatched_class_tests": [],
        "ambiguous_tests": [],
        "answers_without_cycle": 0,
        "results_without_cycle": 0,
        "sessions_without_cycle": 0,
        "answer_sheet_applications_to_create": [],
        "ambiguous_answer_sheets": [],
    }
    class_rows = conn.execute(
        text(
            f'SELECT id, test_id, class_id, application FROM "{schema}".class_test'
        )
    ).mappings().all()
    report["class_tests"] = len(class_rows)
    years_by_test = defaultdict(set)
    missing = []
    for row in class_rows:
        year = year_from_text(row["application"])
        if year is None:
            missing.append(dict(row))
            continue
        years_by_test[str(row["test_id"])].add(year)

    for test_id, years in years_by_test.items():
        if len(years) > 1:
            # Vários anos no mesmo instrumento são esperados depois da feature,
            # mas no backfill inicial cada ClassTest precisa de um único ano próprio.
            pass
        for year in sorted(years):
            report["applications_to_create"].append({"test_id": test_id, "year": year})

    for row in missing:
        created = conn.execute(
            text(f'SELECT created_at FROM "{schema}".test WHERE id = :tid'),
            {"tid": row["test_id"]},
        ).scalar()
        report["unmatched_class_tests"].append(
            {
                "class_test_id": row["id"],
                "test_id": row["test_id"],
                "application": row["application"],
                "fallback_created_at": str(created) if created else None,
                "reason": "ClassTest.application sem ano legível",
            }
        )

    # Um ClassTest é ambíguo se o mesmo par turma+prova aparece mais de uma vez
    # com anos diferentes ainda não separados por application_id.
    dupes = conn.execute(
        text(
            f'SELECT class_id, test_id, COUNT(*) AS n FROM "{schema}".class_test '
            "GROUP BY class_id, test_id HAVING COUNT(*) > 1"
        )
    ).mappings().all()
    for row in dupes:
        report["ambiguous_tests"].append(
            {
                "class_id": str(row["class_id"]),
                "test_id": row["test_id"],
                "count": int(row["n"]),
                "reason": "mais de um ClassTest para a mesma turma e prova",
            }
        )

    for table, key in (
        ("student_answers", "answers_without_cycle"),
        ("evaluation_results", "results_without_cycle"),
        ("test_sessions", "sessions_without_cycle"),
    ):
        exists = conn.execute(
            text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = :schema AND table_name = :table "
                "AND column_name = 'application_id'"
            ),
            {"schema": schema, "table": table},
        ).first()
        if not exists:
            report[key] = None
            continue
        report[key] = conn.execute(
            text(
                f'SELECT COUNT(*) FROM "{schema}".{table} WHERE application_id IS NULL'
            )
        ).scalar()

    gabarito_table = conn.execute(
        text(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = :schema AND table_name = 'answer_sheet_results'"
        ),
        {"schema": schema},
    ).first()
    if gabarito_table:
        rows = conn.execute(
            text(
                f'SELECT gabarito_id, corrected_at FROM "{schema}".answer_sheet_results'
            )
        ).mappings().all()
        years_by_gab = defaultdict(set)
        missing_gab = set()
        for row in rows:
            year = None
            if row["corrected_at"] is not None:
                year = getattr(row["corrected_at"], "year", None) or year_from_text(row["corrected_at"])
            if year is None:
                missing_gab.add(str(row["gabarito_id"]))
                continue
            years_by_gab[str(row["gabarito_id"])].add(int(year))
        for gabarito_id, years in years_by_gab.items():
            if gabarito_id in missing_gab or len(years) != 1:
                report["ambiguous_answer_sheets"].append(
                    {
                        "gabarito_id": gabarito_id,
                        "years": sorted(years),
                        "missing_corrected_at": gabarito_id in missing_gab,
                        "reason": "ano do cartão não é único ou há correção sem data",
                    }
                )
                continue
            report["answer_sheet_applications_to_create"].append(
                {"gabarito_id": gabarito_id, "year": next(iter(years))}
            )
    return report


def _has_column(conn, schema, table, column):
    return conn.execute(
        text(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = :schema AND table_name = :table AND column_name = :column"
        ),
        {"schema": schema, "table": table, "column": column},
    ).first() is not None


def _create_orphan_test_applications(conn, schema):
    """Cria ciclo para provas sem ClassTest quando sessões/resultados têm um único ano."""
    rows = conn.execute(
        text(
            f"""
            SELECT t.id AS test_id,
                   EXTRACT(YEAR FROM COALESCE(s.started_at, s.created_at))::int AS year
            FROM "{schema}".test t
            JOIN "{schema}".test_sessions s ON s.test_id = t.id
            WHERE NOT EXISTS (SELECT 1 FROM "{schema}".class_test ct WHERE ct.test_id = t.id)
              AND NOT EXISTS (SELECT 1 FROM "{schema}".test_applications ta WHERE ta.test_id = t.id)
            UNION
            SELECT t.id AS test_id,
                   EXTRACT(YEAR FROM r.calculated_at)::int AS year
            FROM "{schema}".test t
            JOIN "{schema}".evaluation_results r ON r.test_id = t.id
            WHERE NOT EXISTS (SELECT 1 FROM "{schema}".class_test ct WHERE ct.test_id = t.id)
              AND NOT EXISTS (SELECT 1 FROM "{schema}".test_applications ta WHERE ta.test_id = t.id)
            """
        )
    ).mappings().all()
    if _has_column(conn, schema, "student_test_olimpics", "application"):
        rows = list(rows) + list(
            conn.execute(
                text(
                    f"""
                    SELECT o.test_id,
                           CASE WHEN o.application ~ '^[0-9]{{4}}' THEN left(o.application, 4)::int END AS year
                    FROM "{schema}".student_test_olimpics o
                    JOIN "{schema}".test t ON t.id = o.test_id
                    WHERE NOT EXISTS (SELECT 1 FROM "{schema}".class_test ct WHERE ct.test_id = o.test_id)
                      AND NOT EXISTS (SELECT 1 FROM "{schema}".test_applications ta WHERE ta.test_id = o.test_id)
                    """
                )
            ).mappings().all()
        )
    years_by_test = defaultdict(set)
    for row in rows:
        if row["year"] is not None:
            years_by_test[str(row["test_id"])].add(int(row["year"]))
    created = 0
    for test_id, years in years_by_test.items():
        if len(years) != 1:
            continue
        conn.execute(
            text(
                f'INSERT INTO "{schema}".test_applications '
                "(id, test_id, year, created_at, updated_at) "
                "VALUES (:id, :tid, :year, :now, :now)"
            ),
            {"id": str(uuid.uuid4()), "tid": test_id, "year": next(iter(years)), "now": datetime.utcnow()},
        )
        created += 1
    return created


def _link_orphan_sessions_and_results(conn, schema):
    """Vincula sessão/resultado quando a prova tem um único ciclo."""
    conn.execute(
        text(
            f"""
            UPDATE "{schema}".test_sessions s
            SET application_id = only_app.id
            FROM (
                SELECT test_id, MIN(id) AS id
                FROM "{schema}".test_applications
                GROUP BY test_id
                HAVING COUNT(*) = 1
            ) only_app
            WHERE s.test_id = only_app.test_id
              AND s.application_id IS NULL
            """
        )
    )
    conn.execute(
        text(
            f"""
            UPDATE "{schema}".evaluation_results r
            SET application_id = only_app.id
            FROM (
                SELECT test_id, MIN(id) AS id
                FROM "{schema}".test_applications
                GROUP BY test_id
                HAVING COUNT(*) = 1
            ) only_app
            WHERE r.test_id = only_app.test_id
              AND r.application_id IS NULL
              AND NOT EXISTS (
                SELECT 1 FROM "{schema}".evaluation_results other
                WHERE other.student_id = r.student_id
                  AND other.application_id = only_app.id
              )
              AND r.id = (
                SELECT r2.id FROM "{schema}".evaluation_results r2
                WHERE r2.student_id = r.student_id
                  AND r2.test_id = r.test_id
                  AND r2.application_id IS NULL
                ORDER BY r2.calculated_at DESC NULLS LAST, r2.id DESC
                LIMIT 1
              )
            """
        )
    )


def _link_student_answers(conn, schema):
    """Liga uma resposta por aluno, ciclo e questão. Duplicatas legadas ficam sem ciclo."""
    conn.execute(
        text(
            f"""
            WITH session_cycle AS (
                SELECT student_id, test_id, MIN(application_id) AS application_id
                FROM "{schema}".test_sessions
                WHERE application_id IS NOT NULL
                GROUP BY student_id, test_id
                HAVING COUNT(DISTINCT application_id) = 1
            ),
            candidates AS (
                SELECT a.id,
                       s.application_id,
                       ROW_NUMBER() OVER (
                           PARTITION BY a.student_id, s.application_id, a.question_id
                           ORDER BY a.answered_at DESC NULLS LAST, a.id DESC
                       ) AS rn
                FROM "{schema}".student_answers a
                JOIN session_cycle s
                  ON a.student_id = s.student_id
                 AND a.test_id = s.test_id
                WHERE a.application_id IS NULL
            ),
            chosen AS (
                SELECT DISTINCT ON (id) id, application_id
                FROM candidates
                WHERE rn = 1
                ORDER BY id, application_id
            )
            UPDATE "{schema}".student_answers a
            SET application_id = chosen.application_id
            FROM chosen
            WHERE a.id = chosen.id
              AND a.application_id IS NULL
              AND NOT EXISTS (
                SELECT 1 FROM "{schema}".student_answers other
                WHERE other.student_id = a.student_id
                  AND other.question_id = a.question_id
                  AND other.application_id = chosen.application_id
              )
            """
        )
    )


def _link_secondary_test_rows(conn, schema):
    only_app = f"""
        SELECT test_id, MIN(id) AS id
        FROM "{schema}".test_applications
        GROUP BY test_id
        HAVING COUNT(*) = 1
    """
    if _has_column(conn, schema, "physical_test_forms", "application_id"):
        conn.execute(
            text(
                f"""
                UPDATE "{schema}".physical_test_forms f
                SET application_id = ct.application_id
                FROM "{schema}".class_test ct
                WHERE f.class_test_id = ct.id
                  AND f.application_id IS NULL
                  AND ct.application_id IS NOT NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM "{schema}".physical_test_forms other
                    WHERE other.student_id = f.student_id
                      AND other.application_id = ct.application_id
                      AND other.form_type IS NOT DISTINCT FROM f.form_type
                  )
                  AND f.id = (
                    SELECT f2.id FROM "{schema}".physical_test_forms f2
                    JOIN "{schema}".class_test ct2 ON f2.class_test_id = ct2.id
                    WHERE f2.student_id = f.student_id
                      AND ct2.application_id = ct.application_id
                      AND f2.form_type IS NOT DISTINCT FROM f.form_type
                      AND f2.application_id IS NULL
                    ORDER BY f2.generated_at DESC NULLS LAST, f2.id DESC
                    LIMIT 1
                  )
                """
            )
        )
        conn.execute(
            text(
                f"""
                UPDATE "{schema}".physical_test_forms f
                SET application_id = only_app.id
                FROM ({only_app}) only_app
                WHERE f.test_id = only_app.test_id
                  AND f.application_id IS NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM "{schema}".physical_test_forms other
                    WHERE other.student_id = f.student_id
                      AND other.application_id = only_app.id
                      AND other.form_type IS NOT DISTINCT FROM f.form_type
                  )
                  AND f.id = (
                    SELECT f2.id FROM "{schema}".physical_test_forms f2
                    WHERE f2.student_id = f.student_id
                      AND f2.test_id = f.test_id
                      AND f2.form_type IS NOT DISTINCT FROM f.form_type
                      AND f2.application_id IS NULL
                    ORDER BY f2.generated_at DESC NULLS LAST, f2.id DESC
                    LIMIT 1
                  )
                """
            )
        )
    if _has_column(conn, schema, "certificates", "application_id"):
        conn.execute(
            text(
                f"""
                UPDATE "{schema}".certificates c
                SET application_id = only_app.id
                FROM ({only_app}) only_app
                WHERE c.evaluation_id = only_app.test_id
                  AND c.application_id IS NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM "{schema}".certificates other
                    WHERE other.student_id = c.student_id
                      AND other.application_id = only_app.id
                  )
                  AND c.id = (
                    SELECT c2.id FROM "{schema}".certificates c2
                    WHERE c2.student_id = c.student_id
                      AND c2.evaluation_id = c.evaluation_id
                      AND c2.application_id IS NULL
                    ORDER BY c2.created_at DESC NULLS LAST, c2.id DESC
                    LIMIT 1
                  )
                """
            )
        )
    if _has_column(conn, schema, "student_test_olimpics", "application_id"):
        conn.execute(
            text(
                f"""
                UPDATE "{schema}".student_test_olimpics o
                SET application_id = only_app.id
                FROM ({only_app}) only_app
                WHERE o.test_id = only_app.test_id
                  AND o.application_id IS NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM "{schema}".student_test_olimpics other
                    WHERE other.student_id = o.student_id
                      AND other.application_id = only_app.id
                  )
                  AND o.id = (
                    SELECT o2.id FROM "{schema}".student_test_olimpics o2
                    WHERE o2.student_id = o.student_id
                      AND o2.test_id = o.test_id
                      AND o2.application_id IS NULL
                    ORDER BY o2.id DESC
                    LIMIT 1
                  )
                """
            )
        )
    if _has_column(conn, schema, "report_aggregates", "application_id"):
        conn.execute(
            text(
                f"""
                UPDATE "{schema}".report_aggregates a
                SET application_id = only_app.id
                FROM ({only_app}) only_app
                WHERE a.test_id = only_app.test_id
                  AND a.application_id IS NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM "{schema}".report_aggregates other
                    WHERE other.application_id = only_app.id
                      AND other.scope_type = a.scope_type
                      AND other.scope_id IS NOT DISTINCT FROM a.scope_id
                  )
                  AND a.id = (
                    SELECT a2.id FROM "{schema}".report_aggregates a2
                    WHERE a2.test_id = a.test_id
                      AND a2.scope_type = a.scope_type
                      AND a2.scope_id IS NOT DISTINCT FROM a.scope_id
                      AND a2.application_id IS NULL
                    ORDER BY a2.updated_at DESC NULLS LAST, a2.id DESC
                    LIMIT 1
                  )
                """
            )
        )
    if _has_column(conn, schema, "answer_sheet_identity_codes", "application_id"):
        conn.execute(
            text(
                f"""
                UPDATE "{schema}".answer_sheet_identity_codes i
                SET application_id = only_app.id
                FROM ({only_app}) only_app
                WHERE i.test_id = only_app.test_id
                  AND i.application_id IS NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM "{schema}".answer_sheet_identity_codes other
                    WHERE other.student_id = i.student_id
                      AND other.test_id = i.test_id
                      AND other.application_id = only_app.id
                  )
                  AND i.id = (
                    SELECT i2.id FROM "{schema}".answer_sheet_identity_codes i2
                    WHERE i2.student_id = i.student_id
                      AND i2.test_id = i.test_id
                      AND i2.application_id IS NULL
                    ORDER BY i2.created_at DESC NULLS LAST, i2.id DESC
                    LIMIT 1
                  )
                """
            )
        )


def _link_secondary_sheet_rows(conn, schema):
    only_app = f"""
        SELECT gabarito_id, MIN(id) AS id
        FROM "{schema}".answer_sheet_applications
        GROUP BY gabarito_id
        HAVING COUNT(*) = 1
    """
    if _has_column(conn, schema, "answer_sheet_report_aggregates", "application_id"):
        conn.execute(
            text(
                f"""
                UPDATE "{schema}".answer_sheet_report_aggregates a
                SET application_id = only_app.id
                FROM ({only_app}) only_app
                WHERE a.gabarito_id = only_app.gabarito_id
                  AND a.application_id IS NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM "{schema}".answer_sheet_report_aggregates other
                    WHERE other.application_id = only_app.id
                      AND other.scope_type = a.scope_type
                      AND other.scope_id IS NOT DISTINCT FROM a.scope_id
                  )
                  AND a.id = (
                    SELECT a2.id FROM "{schema}".answer_sheet_report_aggregates a2
                    WHERE a2.gabarito_id = a.gabarito_id
                      AND a2.scope_type = a.scope_type
                      AND a2.scope_id IS NOT DISTINCT FROM a.scope_id
                      AND a2.application_id IS NULL
                    ORDER BY a2.updated_at DESC NULLS LAST, a2.id DESC
                    LIMIT 1
                  )
                """
            )
        )
    if _has_column(conn, schema, "answer_sheet_identity_codes", "answer_sheet_application_id"):
        conn.execute(
            text(
                f"""
                UPDATE "{schema}".answer_sheet_identity_codes i
                SET answer_sheet_application_id = only_app.id
                FROM ({only_app}) only_app
                WHERE i.gabarito_id = only_app.gabarito_id
                  AND i.answer_sheet_application_id IS NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM "{schema}".answer_sheet_identity_codes other
                    WHERE other.student_id = i.student_id
                      AND other.gabarito_id = i.gabarito_id
                      AND other.answer_sheet_application_id = only_app.id
                  )
                  AND i.id = (
                    SELECT i2.id FROM "{schema}".answer_sheet_identity_codes i2
                    WHERE i2.student_id = i.student_id
                      AND i2.gabarito_id = i.gabarito_id
                      AND i2.answer_sheet_application_id IS NULL
                    ORDER BY i2.created_at DESC NULLS LAST, i2.id DESC
                    LIMIT 1
                  )
                """
            )
        )


def apply_unambiguous(conn, schema, report):
    created = 0
    linked = 0
    ambiguous_pairs = {
        (str(item["class_id"]), str(item["test_id"]))
        for item in report.get("ambiguous_tests") or []
    }
    for item in report["applications_to_create"]:
        existing = conn.execute(
            text(
                f'SELECT id FROM "{schema}".test_applications '
                "WHERE test_id = :tid AND year = :year"
            ),
            {"tid": item["test_id"], "year": item["year"]},
        ).scalar()
        if not existing:
            existing = str(uuid.uuid4())
            conn.execute(
                text(
                    f'INSERT INTO "{schema}".test_applications '
                    "(id, test_id, year, created_at, updated_at) "
                    "VALUES (:id, :tid, :year, :now, :now)"
                ),
                {
                    "id": existing,
                    "tid": item["test_id"],
                    "year": item["year"],
                    "now": datetime.utcnow(),
                },
            )
            created += 1
        result = conn.execute(
            text(
                f'UPDATE "{schema}".class_test ct SET application_id = :aid '
                "WHERE ct.test_id = :tid AND ct.application_id IS NULL "
                "AND LEFT(ct.application, 4) = :year "
                "AND NOT EXISTS ("
                f'  SELECT 1 FROM "{schema}".class_test other '
                "  WHERE other.test_id = ct.test_id AND other.class_id = ct.class_id "
                "  AND other.id <> ct.id"
                ")"
            ),
            {"aid": existing, "tid": item["test_id"], "year": str(item["year"])},
        )
        linked += result.rowcount or 0
        _ = ambiguous_pairs

    # Sessões, respostas e resultados: só vincula quando o aluno tem um único
    # ClassTest daquela prova já ligado a um ciclo.
    conn.execute(
        text(
            f"""
            UPDATE "{schema}".test_sessions s
            SET application_id = ct.application_id
            FROM "{schema}".student st
            JOIN "{schema}".class_test ct ON ct.class_id = st.class_id
            WHERE s.student_id = st.id
              AND s.test_id = ct.test_id
              AND s.application_id IS NULL
              AND ct.application_id IS NOT NULL
              AND (
                SELECT COUNT(*) FROM "{schema}".class_test ct2
                WHERE ct2.test_id = s.test_id AND ct2.class_id = st.class_id
              ) = 1
            """
        )
    )
    created += _create_orphan_test_applications(conn, schema)
    _link_orphan_sessions_and_results(conn, schema)
    _link_student_answers(conn, schema)
    conn.execute(
        text(
            f"""
            UPDATE "{schema}".evaluation_results r
            SET application_id = s.application_id
            FROM "{schema}".test_sessions s
            WHERE r.session_id = s.id
              AND r.application_id IS NULL
              AND s.application_id IS NOT NULL
              AND NOT EXISTS (
                SELECT 1 FROM "{schema}".evaluation_results other
                WHERE other.student_id = r.student_id
                  AND other.application_id = s.application_id
                  AND other.id <> r.id
              )
            """
        )
    )
    _link_secondary_test_rows(conn, schema)
    sheet_created = 0
    sheet_linked = 0
    tables_ready = conn.execute(
        text(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = :schema AND table_name = 'answer_sheet_applications'"
        ),
        {"schema": schema},
    ).first()
    if tables_ready:
        for item in report.get("answer_sheet_applications_to_create") or []:
            existing = conn.execute(
                text(
                    f'SELECT id FROM "{schema}".answer_sheet_applications '
                    "WHERE gabarito_id = :gid AND year = :year"
                ),
                {"gid": item["gabarito_id"], "year": item["year"]},
            ).scalar()
            if not existing:
                existing = str(uuid.uuid4())
                conn.execute(
                    text(
                        f'INSERT INTO "{schema}".answer_sheet_applications '
                        "(id, gabarito_id, year, created_at, updated_at) "
                        "VALUES (:id, :gid, :year, :now, :now)"
                    ),
                    {
                        "id": existing,
                        "gid": item["gabarito_id"],
                        "year": item["year"],
                        "now": datetime.utcnow(),
                    },
                )
                sheet_created += 1
            result = conn.execute(
                text(
                    f'UPDATE "{schema}".answer_sheet_results '
                    "SET application_id = :aid "
                    "WHERE gabarito_id = :gid AND application_id IS NULL"
                ),
                {"aid": existing, "gid": item["gabarito_id"]},
            )
            sheet_linked += result.rowcount or 0
        _link_secondary_sheet_rows(conn, schema)
    return {
        "applications_created": created,
        "class_tests_linked": linked,
        "answer_sheet_applications_created": sheet_created,
        "answer_sheet_results_linked": sheet_linked,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply-unambiguous", action="store_true")
    parser.add_argument("--output", default="tmp_application_cycle_backfill.json")
    args = parser.parse_args()

    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        env_path = os.path.join(os.path.dirname(__file__), "..", "app", ".env")
        if os.path.exists(env_path):
            for line in open(env_path, encoding="utf-8"):
                if line.startswith("DATABASE_URL=") and not line.startswith("#"):
                    database_url = line.split("=", 1)[1].strip()
                    break
    if not database_url:
        raise SystemExit("DATABASE_URL não configurada")

    engine = create_engine(database_url)
    reports = []
    applied = []
    with engine.begin() as conn:
        schemas = city_schemas(conn)
        tables_ready = conn.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_name = 'test_applications' AND table_schema LIKE 'city_%' "
                "LIMIT 1"
            )
        ).first()
        for schema in schemas:
            report = analyze_schema(conn, schema)
            reports.append(report)
            if args.apply_unambiguous:
                if not tables_ready:
                    raise SystemExit(
                        "Tabela test_applications ausente. Aplique a migration antes do backfill."
                    )
                applied.append({"schema": schema, **apply_unambiguous(conn, schema, report)})

    payload = {
        "generated_at": datetime.utcnow().isoformat(),
        "mode": "apply-unambiguous" if args.apply_unambiguous else "report-only",
        "schemas": reports,
        "applied": applied,
        "note": (
            "Test.created_at não foi usado para gravar ano. "
            "Registros sem ClassTest.application legível permanecem no relatório."
        ),
    }
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, default=str)
    print(json.dumps({"schemas": len(reports), "output": args.output, "mode": payload["mode"]}))


if __name__ == "__main__":
    main()
