# -*- coding: utf-8 -*-
"""Tabelas do AfirmePlay Ao Vivo. O DDL dos municípios está em app/ao_vivo/ddl.py."""
import uuid

from app import db


def _novo_id():
    return str(uuid.uuid4())


class AoVivoPacote(db.Model):
    __tablename__ = "ao_vivo_pacote"
    __table_args__ = {"schema": "tenant"}

    id = db.Column(db.String(36), primary_key=True, default=_novo_id)
    class_id = db.Column(db.String(36), nullable=False, index=True)
    school_id = db.Column(db.String(36))
    created_by = db.Column(db.String, nullable=False)
    token_hash = db.Column(db.String(64), nullable=False)
    alunos = db.Column(db.JSON, nullable=False)  # {student_id: nome}
    gabarito = db.Column(db.JSON, nullable=False)  # {question_id: letra}
    criado_em = db.Column(db.TIMESTAMP, nullable=False)
    valido_ate = db.Column(db.TIMESTAMP, nullable=False)


class AoVivoPartida(db.Model):
    __tablename__ = "ao_vivo_partida"
    __table_args__ = {"schema": "tenant"}

    id = db.Column(db.String(36), primary_key=True)  # gerado pelo programa do professor
    pacote_id = db.Column(
        db.String(36), db.ForeignKey("tenant.ao_vivo_pacote.id", ondelete="CASCADE"), nullable=False, index=True
    )
    titulo = db.Column(db.String(120))
    jogo = db.Column(db.String(80))
    segundos = db.Column(db.Integer, nullable=False)
    valor_estrela = db.Column(db.Integer, nullable=False)
    questoes_previstas = db.Column(db.Integer, nullable=False)
    questoes_corrigidas = db.Column(db.Integer, nullable=False)
    situacao = db.Column(db.String(20), nullable=False)
    criada_em = db.Column(db.TIMESTAMP, nullable=False)
    atualizado_em = db.Column(db.TIMESTAMP, nullable=False)
    recebido_em = db.Column(db.TIMESTAMP, nullable=False)

    participantes = db.relationship(
        "AoVivoParticipante", cascade="all, delete-orphan", order_by="AoVivoParticipante.posicao"
    )


class AoVivoParticipante(db.Model):
    __tablename__ = "ao_vivo_participante"
    __table_args__ = (
        db.UniqueConstraint("partida_id", "student_id", name="uq_ao_vivo_participante"),
        {"schema": "tenant"},
    )

    id = db.Column(db.String(36), primary_key=True, default=_novo_id)
    partida_id = db.Column(
        db.String(36), db.ForeignKey("tenant.ao_vivo_partida.id", ondelete="CASCADE"), nullable=False
    )
    student_id = db.Column(db.String(36), nullable=False, index=True)
    nome = db.Column(db.String(120), nullable=False)
    posicao = db.Column(db.Integer, nullable=False)
    pontos = db.Column(db.Integer, nullable=False)
    acertos = db.Column(db.Integer, nullable=False)
    bonus = db.Column(db.Integer, nullable=False)
    estrelas = db.Column(db.Integer, nullable=False)

    respostas = db.relationship("AoVivoResposta", cascade="all, delete-orphan", order_by="AoVivoResposta.ordem")


class AoVivoResposta(db.Model):
    __tablename__ = "ao_vivo_resposta"
    __table_args__ = (
        db.UniqueConstraint("participante_id", "question_id", name="uq_ao_vivo_resposta"),
        {"schema": "tenant"},
    )

    id = db.Column(db.String(36), primary_key=True, default=_novo_id)
    participante_id = db.Column(
        db.String(36), db.ForeignKey("tenant.ao_vivo_participante.id", ondelete="CASCADE"), nullable=False
    )
    question_id = db.Column(db.String, nullable=False, index=True)
    ordem = db.Column(db.Integer, nullable=False)
    resposta = db.Column(db.String(1))
    correta = db.Column(db.Boolean, nullable=False)
    tempo_ms = db.Column(db.Integer)
    pontos = db.Column(db.Integer, nullable=False)
    bonus = db.Column(db.Integer, nullable=False)
