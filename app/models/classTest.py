from app import db
from sqlalchemy.dialects.postgresql import UUID
import uuid

class ClassTest(db.Model):
    __tablename__ = 'class_test'
    __table_args__ = (
        db.UniqueConstraint('class_id', 'application_id', name='uq_class_test_class_application'),
        db.Index('idx_class_test_application_id', 'application_id'),
        {"schema": "tenant"},
    )

    id = db.Column(db.String, primary_key=True, default=lambda: str(uuid.uuid4()))
    class_id = db.Column(UUID(as_uuid=True), db.ForeignKey('tenant.class.id'))
    test_id = db.Column(db.String, db.ForeignKey('tenant.test.id'))
    application_id = db.Column(
        db.String, db.ForeignKey('tenant.test_applications.id'), nullable=True, index=True
    )
    status = db.Column(db.String, default='agendada')
    application = db.Column(db.Text, nullable=False)
    expiration = db.Column(db.Text, nullable=False)
    timezone = db.Column(db.String(50), nullable=True, comment='Timezone da aplicação da avaliação (ex: America/Sao_Paulo)')