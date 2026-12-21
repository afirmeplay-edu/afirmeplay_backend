# -*- coding: utf-8 -*-
"""Ciclo anual de aplicação de um gabarito de cartão-resposta."""

from app import db
from datetime import datetime
import uuid


class AnswerSheetApplication(db.Model):
    """
    Aplicação de um AnswerSheetGabarito em um ano letivo.

    O gabarito pode ser reutilizado em anos diferentes. Resultados, QR,
    ID-Grid e cache pertencem a este ciclo, não só ao gabarito_id.
    """

    __tablename__ = "answer_sheet_applications"
    __table_args__ = (
        db.UniqueConstraint(
            "gabarito_id", "year", name="uq_answer_sheet_application_gabarito_year"
        ),
        db.Index("idx_answer_sheet_applications_gabarito_id", "gabarito_id"),
        db.Index("idx_answer_sheet_applications_year", "year"),
        {"schema": "tenant"},
    )

    id = db.Column(db.String, primary_key=True, default=lambda: str(uuid.uuid4()))
    gabarito_id = db.Column(
        db.String, db.ForeignKey("tenant.answer_sheet_gabaritos.id"), nullable=False
    )
    year = db.Column(db.Integer, nullable=False)
    minio_url = db.Column(db.String(500), nullable=True)
    minio_object_name = db.Column(db.String(500), nullable=True)
    minio_bucket = db.Column(db.String(100), nullable=True)
    zip_generated_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.TIMESTAMP, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(
        db.TIMESTAMP,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
        nullable=False,
    )

    gabarito = db.relationship("AnswerSheetGabarito", backref="applications")

    def to_dict(self):
        return {
            "id": self.id,
            "application_id": self.id,
            "gabarito_id": self.gabarito_id,
            "year": self.year,
            "minio_object_name": self.minio_object_name,
            "zip_generated_at": self.zip_generated_at.isoformat() if self.zip_generated_at else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

    def __repr__(self):
        return (
            f"<AnswerSheetApplication {self.id} gabarito={self.gabarito_id} "
            f"year={self.year}>"
        )
