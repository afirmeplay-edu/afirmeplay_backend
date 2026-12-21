# -*- coding: utf-8 -*-
"""
Importação DOCX do banco de questões do Afirme Ler.

Roda em SQLite em memória; não conecta no Postgres.
Execução: python -m pytest tests/test_afirme_ler_docx_import.py -q
"""
import uuid
from io import BytesIO
from unittest.mock import patch

import pytest
from docx import Document
from flask import Flask
from sqlalchemy import event
from sqlalchemy.pool import StaticPool

from app import db
import app.models  # noqa: F401
from app.models.educationStage import EducationStage
from app.models.grades import Grade
from app.models.question import Question
from app.models.subject import Subject
from app.models.user import User
from app.afirme_ler.services.docx_import_service import import_questions

SUBJECT_ID = "11111111-2222-3333-4444-555555555555"
GRADE_ID = uuid.UUID("5600f4b8-af7e-429d-b03c-f7886c046b39")
STAGE_ID = uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
CITY_ID = "city-1"
PROFESSOR = {"id": "u-prof", "role": "professor", "city_id": CITY_ID, "tenant_id": CITY_ID}
DEFAULTS = {"grade": str(GRADE_ID), "subjectId": SUBJECT_ID}


class MemoryDocx:
    def __init__(self, data: bytes, filename: str = "questoes.docx"):
        self.filename = filename
        self._data = data

    def read(self):
        return self._data


def _docx(blocks):
    document = Document()
    for lines in blocks:
        for line in lines:
            document.add_paragraph(line)
    buffer = BytesIO()
    document.save(buffer)
    return MemoryDocx(buffer.getvalue())


def _mc_block(*, title, correct=None, solution="", extra_meta=None, alternatives=None):
    lines = [
        "=== QUESTÃO ===",
        "Tipo: múltipla escolha",
        f"Título: {title}",
        "Enunciado:",
        "Qual palavra começa com a mesma letra de BOLA?",
        "Alternativas:",
    ]
    options = alternatives or ["A) Dado", "B) Casa", "C) Bota", "D) Pato"]
    for option in options:
        letter = option[0]
        if correct and letter == correct:
            lines.append(f"{option} [CORRETA]")
        else:
            lines.append(option)
    lines.extend(["Solução:", solution, "=== FIM ==="])
    if extra_meta:
        # metadados ficam antes do enunciado
        insert_at = 3
        for item in extra_meta:
            lines.insert(insert_at, item)
            insert_at += 1
    return lines


def _preview(blocks):
    return import_questions(_docx(blocks), PROFESSOR, DEFAULTS, commit=False)


@pytest.fixture()
def flask_app():
    application = Flask("afirme_ler_docx_import_tests")
    application.config["SQLALCHEMY_DATABASE_URI"] = "sqlite://"
    application.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
        "poolclass": StaticPool,
        "connect_args": {"check_same_thread": False},
    }
    db.init_app(application)
    with application.app_context():
        engine = db.engine

        @event.listens_for(engine, "connect")
        def _attach_public(dbapi_conn, _record):
            dbapi_conn.execute("ATTACH DATABASE ':memory:' AS public")

        engine.dispose()
        tables = [m.__table__ for m in (EducationStage, Subject, Grade, User, Question)]
        db.metadata.create_all(engine, tables=tables)
        db.session.add_all([
            EducationStage(id=STAGE_ID, name="Anos Iniciais"),
            Subject(id=SUBJECT_ID, name="Português"),
            Grade(id=GRADE_ID, name="1º ano", education_stage_id=STAGE_ID),
        ])
        db.session.commit()

        with patch(
            "app.afirme_ler.services.scope_service.get_current_tenant_context",
            return_value=None,
        ):
            yield application

        db.session.remove()
        db.metadata.drop_all(engine, tables=tables)


def test_preview_multiple_choice_with_correta(flask_app):
    result = _preview([_mc_block(title="Com marca", correct="C", solution="C")])
    question = result["questions"][0]
    assert question["valid"] is True, question["errors"]
    assert question["errors"] == []
    options = question["payload"]["options"]
    assert [opt["text"] for opt in options] == ["Dado", "Casa", "Bota", "Pato"]
    assert [opt["id"] for opt in options] == ["A", "B", "C", "D"]
    assert [opt["isCorrect"] for opt in options] == [False, False, True, False]


def test_preview_multiple_choice_solution_letter_only(flask_app):
    result = _preview([_mc_block(title="Só letra", solution="B")])
    question = result["questions"][0]
    assert question["valid"] is True
    options = question["payload"]["options"]
    assert [opt["isCorrect"] for opt in options] == [False, True, False, False]


def test_preview_correta_conflicts_with_solution(flask_app):
    result = _preview([_mc_block(title="Conflito", correct="C", solution="B")])
    question = result["questions"][0]
    assert question["valid"] is False
    assert any("não confere" in error for error in question["errors"])


def test_preview_dictation_and_text_production(flask_app):
    result = _preview([
        [
            "=== QUESTÃO ===",
            "Tipo: ditado",
            "Título: Ditado",
            "Enunciado:",
            "Escreva a palavra que o aplicador vai ditar.",
            "Solução:",
            "borboleta",
            "=== FIM ===",
        ],
        [
            "=== QUESTÃO ===",
            "Tipo: produção escrita",
            "Título: Bilhete",
            "Enunciado:",
            "Escreva um bilhete para a família.",
            "Solução:",
            "Observe destinatário e despedida.",
            "=== FIM ===",
        ],
    ])
    dictation, production = result["questions"]
    assert dictation["valid"] is True
    assert dictation["payload"]["type"] == "dictation"
    assert dictation["payload"]["dictatedWord"] == "borboleta"
    assert "options" not in dictation["payload"]
    assert production["valid"] is True
    assert production["payload"]["type"] == "text_production"
    assert "options" not in production["payload"]


def test_preview_invalid_subjective_type(flask_app):
    result = _preview([[
        "=== QUESTÃO ===",
        "Tipo: subjetiva",
        "Título: Aberta",
        "Enunciado:",
        "Explique o texto.",
        "Solução:",
        "Resposta livre.",
        "=== FIM ===",
    ]])
    question = result["questions"][0]
    assert question["valid"] is False
    assert "Tipo de questão inválido. Use múltipla escolha, ditado ou produção escrita." in question["errors"]
    assert "options" not in question["payload"]


def test_preview_value_comma_and_pontuacao(flask_app):
    comma = _preview([_mc_block(title="Virgula", correct="A", extra_meta=["Valor: 1,5"])])
    named = _preview([_mc_block(title="Pontuacao", correct="A", extra_meta=["Pontuação: 2"])])
    omitted = _preview([_mc_block(title="Padrao", correct="A")])
    assert comma["questions"][0]["valid"] is True
    assert comma["questions"][0]["payload"]["value"] == "1.5"
    assert named["questions"][0]["valid"] is True
    assert named["questions"][0]["payload"]["value"] == "2"
    assert omitted["questions"][0]["valid"] is True
    assert "value" not in omitted["questions"][0]["payload"]


def test_commit_keeps_valid_items_when_middle_is_invalid(flask_app):
    blocks = [
        _mc_block(title="Primeira", correct="A", solution="A"),
        [
            "=== QUESTÃO ===",
            "Tipo: subjetiva",
            "Título: Inválida",
            "Enunciado:",
            "Explique.",
            "=== FIM ===",
        ],
        [
            "=== QUESTÃO ===",
            "Tipo: ditado",
            "Título: Terceira",
            "Enunciado:",
            "Escreva a palavra ditada.",
            "Solução:",
            "casa",
            "=== FIM ===",
        ],
    ]
    result = import_questions(
        _docx(blocks),
        PROFESSOR,
        DEFAULTS,
        commit=True,
        indexes=[1, 2, 3],
    )
    assert result["mode"] == "commit"
    assert result["summary"]["created"] == 2
    assert result["summary"]["failed"] == 1
    assert result["summary"]["total"] == 3
    assert [item["index"] for item in result["created"]] == [1, 3]
    assert result["failed"][0]["index"] == 2
    assert result["failed"][0]["errors"]
    saved = Question.query.filter_by(origin="afirme_ler").order_by(Question.title.asc()).all()
    assert [question.title for question in saved] == ["Primeira", "Terceira"]
    assert saved[0].correct_answer == "A"
    assert saved[0].alternatives[0]["text"] == "Dado"
    assert saved[1].question_type == "dictation"
    assert saved[1].correct_answer == "casa"
