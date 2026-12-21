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
    conn.execute(
        text(
            f"""
            UPDATE "{schema}".student_answers a
            SET application_id = s.application_id
            FROM "{schema}".test_sessions s
            WHERE a.student_id = s.student_id
              AND a.test_id = s.test_id
              AND a.application_id IS NULL
              AND s.application_id IS NOT NULL
            """
        )
    )
    conn.execute(
        text(
            f"""
            UPDATE "{schema}".evaluation_results r
            SET application_id = s.application_id
            FROM "{schema}".test_sessions s
            WHERE r.session_id = s.id
              AND r.application_id IS NULL
              AND s.application_id IS NOT NULL
            """
        )
    )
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
