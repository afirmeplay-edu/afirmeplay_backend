from app import db
from sqlalchemy.dialects.postgresql import UUID
import uuid

# Uma habilidade pode estar em várias matrizes.
skill_matriz = db.Table(
    "skill_matriz",
    db.metadata,
    db.Column(
        "skill_id",
        UUID(as_uuid=True),
        db.ForeignKey("public.skills.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    db.Column(
        "matriz_id",
        UUID(as_uuid=True),
        db.ForeignKey("public.matrizes.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    schema="public",
)


class Matriz(db.Model):
    __tablename__ = "matrizes"
    __table_args__ = {"schema": "public"}

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = db.Column(db.String(100), nullable=False)
    # BNCC, SAEB, CAED, SAEB/BNCC e SAVEAL. Não podem ser apagadas.
    system = db.Column(db.Boolean, nullable=False, default=False)
