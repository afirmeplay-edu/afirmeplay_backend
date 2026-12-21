# -*- coding: utf-8 -*-
"""Ciclo anual de aplicação de uma prova (instrumento)."""

from app import db
from datetime import datetime
import uuid


class TestApplication(db.Model):
    """
    Aplicação de um Test em um ano letivo.

    O instrumento (Test) é reutilizável. Cada ciclo tem identidade própria
    (test_id + year) e concentra turmas, sessões, respostas e resultados.
    O ano é gravado na criação e não muda depois.
    """

    __tablename__ = "test_applications"
    __table_args__ = (
        db.UniqueConstraint("test_id", "year", name="uq_test_application_test_year"),
        db.Index("idx_test_applications_test_id", "test_id"),
        db.Index("idx_test_applications_year", "year"),
        {"schema": "tenant"},
    )

    id = db.Column(db.String, primary_key=True, default=lambda: str(uuid.uuid4()))
    test_id = db.Column(db.String, db.ForeignKey("tenant.test.id"), nullable=False)
    year = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.TIMESTAMP, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(
        db.TIMESTAMP,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
        nullable=False,
    )

    test = db.relationship("Test", backref="applications")

    def to_dict(self):
        return {
            "id": self.id,
            "application_id": self.id,
            "test_id": self.test_id,
            "year": self.year,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

    def __repr__(self):
        return f"<TestApplication {self.id} test={self.test_id} year={self.year}>"
