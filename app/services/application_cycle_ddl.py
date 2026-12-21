# -*- coding: utf-8 -*-
"""DDL idempotente dos ciclos anuais de prova e cartão-resposta."""


def get_application_cycle_ddl(schema: str) -> str:
    """Tabelas, colunas, índices e uniques do ciclo anual no schema city_*."""
    s = schema
    return f"""
CREATE TABLE IF NOT EXISTS "{s}".test_applications (
    id VARCHAR PRIMARY KEY,
    test_id VARCHAR NOT NULL REFERENCES "{s}".test(id),
    year INTEGER NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_test_application_test_year UNIQUE (test_id, year)
);
CREATE INDEX IF NOT EXISTS idx_test_applications_test_id
    ON "{s}".test_applications(test_id);
CREATE INDEX IF NOT EXISTS idx_test_applications_year
    ON "{s}".test_applications(year);
COMMENT ON TABLE "{s}".test_applications IS
    'Ciclo anual de aplicação de uma prova. O ano pertence ao ciclo, não ao instrumento.';

CREATE TABLE IF NOT EXISTS "{s}".answer_sheet_applications (
    id VARCHAR PRIMARY KEY,
    gabarito_id VARCHAR NOT NULL REFERENCES "{s}".answer_sheet_gabaritos(id),
    year INTEGER NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_answer_sheet_application_gabarito_year UNIQUE (gabarito_id, year)
);
CREATE INDEX IF NOT EXISTS idx_answer_sheet_applications_gabarito_id
    ON "{s}".answer_sheet_applications(gabarito_id);
CREATE INDEX IF NOT EXISTS idx_answer_sheet_applications_year
    ON "{s}".answer_sheet_applications(year);
COMMENT ON TABLE "{s}".answer_sheet_applications IS
    'Ciclo anual de aplicação de um gabarito de cartão-resposta.';

ALTER TABLE "{s}".class_test ADD COLUMN IF NOT EXISTS application_id VARCHAR;
ALTER TABLE "{s}".test_sessions ADD COLUMN IF NOT EXISTS application_id VARCHAR;
ALTER TABLE "{s}".student_answers ADD COLUMN IF NOT EXISTS application_id VARCHAR;
ALTER TABLE "{s}".evaluation_results ADD COLUMN IF NOT EXISTS application_id VARCHAR;
ALTER TABLE "{s}".student_test_olimpics ADD COLUMN IF NOT EXISTS application_id VARCHAR;
ALTER TABLE "{s}".physical_test_forms ADD COLUMN IF NOT EXISTS application_id VARCHAR;
ALTER TABLE "{s}".certificates ADD COLUMN IF NOT EXISTS application_id VARCHAR;
ALTER TABLE "{s}".report_aggregates ADD COLUMN IF NOT EXISTS application_id VARCHAR;
ALTER TABLE "{s}".answer_sheet_results ADD COLUMN IF NOT EXISTS application_id VARCHAR;
ALTER TABLE "{s}".answer_sheet_report_aggregates ADD COLUMN IF NOT EXISTS application_id VARCHAR;
ALTER TABLE "{s}".answer_sheet_identity_codes ADD COLUMN IF NOT EXISTS application_id VARCHAR;
ALTER TABLE "{s}".answer_sheet_identity_codes ADD COLUMN IF NOT EXISTS answer_sheet_application_id VARCHAR;
ALTER TABLE "{s}".physical_test_zip ADD COLUMN IF NOT EXISTS application_id VARCHAR;
ALTER TABLE "{s}".physical_test_zip ADD COLUMN IF NOT EXISTS id VARCHAR;
UPDATE "{s}".physical_test_zip SET id = test_id WHERE id IS NULL;
ALTER TABLE "{s}".answer_sheet_applications ADD COLUMN IF NOT EXISTS minio_url VARCHAR(500);
ALTER TABLE "{s}".answer_sheet_applications ADD COLUMN IF NOT EXISTS minio_object_name VARCHAR(500);
ALTER TABLE "{s}".answer_sheet_applications ADD COLUMN IF NOT EXISTS minio_bucket VARCHAR(100);
ALTER TABLE "{s}".answer_sheet_applications ADD COLUMN IF NOT EXISTS zip_generated_at TIMESTAMP;

CREATE INDEX IF NOT EXISTS idx_class_test_application_id
    ON "{s}".class_test(application_id);
CREATE INDEX IF NOT EXISTS idx_test_sessions_application_id
    ON "{s}".test_sessions(application_id);
CREATE INDEX IF NOT EXISTS idx_student_answers_application_id
    ON "{s}".student_answers(application_id);
CREATE INDEX IF NOT EXISTS idx_evaluation_results_application_id
    ON "{s}".evaluation_results(application_id);
CREATE INDEX IF NOT EXISTS idx_student_test_olimpics_application_id
    ON "{s}".student_test_olimpics(application_id);
CREATE INDEX IF NOT EXISTS idx_physical_test_forms_application_id
    ON "{s}".physical_test_forms(application_id);
CREATE INDEX IF NOT EXISTS idx_certificates_application_id
    ON "{s}".certificates(application_id);
CREATE INDEX IF NOT EXISTS idx_report_aggregates_application_id
    ON "{s}".report_aggregates(application_id);
CREATE INDEX IF NOT EXISTS idx_answer_sheet_results_application_id
    ON "{s}".answer_sheet_results(application_id);
CREATE INDEX IF NOT EXISTS idx_as_report_agg_application_id
    ON "{s}".answer_sheet_report_aggregates(application_id);
CREATE INDEX IF NOT EXISTS idx_asic_application_id
    ON "{s}".answer_sheet_identity_codes(application_id);
CREATE INDEX IF NOT EXISTS idx_asic_answer_sheet_application_id
    ON "{s}".answer_sheet_identity_codes(answer_sheet_application_id);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'fk_class_test_application_id'
          AND connamespace = (SELECT oid FROM pg_namespace WHERE nspname = '{s}')
    ) THEN
        ALTER TABLE "{s}".class_test
            ADD CONSTRAINT fk_class_test_application_id
            FOREIGN KEY (application_id) REFERENCES "{s}".test_applications(id);
    END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_class_test_class_application
    ON "{s}".class_test(class_id, application_id)
    WHERE application_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_evaluation_result_student_application
    ON "{s}".evaluation_results(student_id, application_id)
    WHERE application_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_student_answer_cycle_question
    ON "{s}".student_answers(student_id, application_id, question_id)
    WHERE application_id IS NOT NULL;

ALTER TABLE "{s}".student_test_olimpics
    DROP CONSTRAINT IF EXISTS uq_student_test_olimpics_student_test;
CREATE UNIQUE INDEX IF NOT EXISTS uq_student_test_olimpics_student_application
    ON "{s}".student_test_olimpics(student_id, application_id)
    WHERE application_id IS NOT NULL;

ALTER TABLE "{s}".certificates
    DROP CONSTRAINT IF EXISTS uq_certificate_student_evaluation;
CREATE UNIQUE INDEX IF NOT EXISTS uq_certificate_student_application
    ON "{s}".certificates(student_id, application_id)
    WHERE application_id IS NOT NULL;

ALTER TABLE "{s}".report_aggregates
    DROP CONSTRAINT IF EXISTS uq_report_aggregate_scope;
CREATE UNIQUE INDEX IF NOT EXISTS uq_report_aggregate_application_scope
    ON "{s}".report_aggregates(application_id, scope_type, scope_id)
    WHERE application_id IS NOT NULL;

ALTER TABLE "{s}".answer_sheet_report_aggregates
    DROP CONSTRAINT IF EXISTS uq_answer_sheet_report_aggregate_scope;
CREATE UNIQUE INDEX IF NOT EXISTS uq_answer_sheet_report_aggregate_application_scope
    ON "{s}".answer_sheet_report_aggregates(application_id, scope_type, scope_id)
    WHERE application_id IS NOT NULL;

DROP INDEX IF EXISTS "{s}".uq_asic_student_gabarito;
DROP INDEX IF EXISTS "{s}".uq_asic_student_test;
CREATE UNIQUE INDEX IF NOT EXISTS uq_asic_student_gabarito_application
    ON "{s}".answer_sheet_identity_codes(student_id, gabarito_id, answer_sheet_application_id)
    WHERE gabarito_id IS NOT NULL AND answer_sheet_application_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_asic_student_test_application
    ON "{s}".answer_sheet_identity_codes(student_id, test_id, application_id)
    WHERE test_id IS NOT NULL AND application_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_answer_sheet_result_student_application
    ON "{s}".answer_sheet_results(student_id, application_id)
    WHERE application_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_physical_form_student_application
    ON "{s}".physical_test_forms(student_id, application_id, form_type)
    WHERE application_id IS NOT NULL;

DO $$
DECLARE
    pk_name text;
    pk_cols text;
BEGIN
    SELECT c.conname, pg_get_constraintdef(c.oid)
      INTO pk_name, pk_cols
      FROM pg_constraint c
      JOIN pg_class t ON t.oid = c.conrelid
      JOIN pg_namespace n ON n.oid = t.relnamespace
     WHERE n.nspname = '{s}'
       AND t.relname = 'physical_test_zip'
       AND c.contype = 'p';
    IF pk_name IS NOT NULL AND pk_cols LIKE 'PRIMARY KEY (test_id)%' THEN
        EXECUTE format('ALTER TABLE %I.physical_test_zip DROP CONSTRAINT %I', '{s}', pk_name);
        EXECUTE format('ALTER TABLE %I.physical_test_zip ALTER COLUMN id SET NOT NULL', '{s}');
        EXECUTE format('ALTER TABLE %I.physical_test_zip ADD PRIMARY KEY (id)', '{s}');
    ELSIF pk_name IS NULL THEN
        EXECUTE format('ALTER TABLE %I.physical_test_zip ALTER COLUMN id SET NOT NULL', '{s}');
        EXECUTE format('ALTER TABLE %I.physical_test_zip ADD PRIMARY KEY (id)', '{s}');
    END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_physical_test_zip_application
    ON "{s}".physical_test_zip(application_id)
    WHERE application_id IS NOT NULL;
"""
