from app import db
import uuid


class PhysicalTestZip(db.Model):
    """
    ZIP de formulários físicos por ciclo de aplicação.

    O instrumento (test_id) pode ter um ZIP por aplicação anual.
    """
    __tablename__ = 'physical_test_zip'
    __table_args__ = (
        db.UniqueConstraint('application_id', name='uq_physical_test_zip_application'),
        {"schema": "tenant"},
    )

    id = db.Column(db.String, primary_key=True, default=lambda: str(uuid.uuid4()))
    test_id = db.Column(db.String, db.ForeignKey('tenant.test.id'), nullable=False, index=True)
    application_id = db.Column(
        db.String, db.ForeignKey('tenant.test_applications.id'), nullable=True, index=True
    )
    minio_url = db.Column(db.String(500), nullable=True)
    minio_object_name = db.Column(db.String(200), nullable=True)
    minio_bucket = db.Column(db.String(100), nullable=True)
    zip_generated_at = db.Column(db.DateTime, nullable=True)

    test = db.relationship('Test', backref=db.backref('physical_test_zips', uselist=True))

    def __repr__(self):
        return f'<PhysicalTestZip test_id={self.test_id} application_id={self.application_id}>'
