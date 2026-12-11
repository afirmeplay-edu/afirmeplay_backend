# -*- coding: utf-8 -*-
"""Testes dos certificados da Formação Continuada: arquivos por lado, posições vindas do frontend, emissão, lote, revogação e validação."""
from __future__ import annotations

import io
import re
import zipfile
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from flask import Flask
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import RectangleObject
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles

from app import db
from app.continuing_education import certificate_storage
from app.continuing_education.certificate_layout import readiness, sanitize_layout
from app.continuing_education.certificate_render import (
    MAX_CERTIFICATE_FILE_BYTES,
    CertificateFileError,
    inspect_upload,
    normalize_pdf_page,
)
from app.continuing_education.certificate_service import CertificateService, build_validation_url
from app.continuing_education.models import (
    ContinuingEducationAttendance,
    ContinuingEducationCertificate,
    ContinuingEducationCertificateFile,
    ContinuingEducationFormation,
    ContinuingEducationMeeting,
    ContinuingEducationParticipant,
)
from app.continuing_education.services import (
    ConflictError,
    ContinuingEducationService,
    NotFoundError,
    ValidationError,
)
from app.models.calendar_event import CalendarEvent
from app.models.calendar_event_resource import CalendarEventResource
from app.models.calendar_event_target import CalendarEventTarget
from app.models.calendar_event_user import CalendarEventUser
from app.models.city import City
from app.models.manager import Manager
from app.models.school import School
from app.models.schoolTeacher import SchoolTeacher
from app.models.teacher import Teacher
from app.models.user import RoleEnum, User


@compiles(PG_UUID, "sqlite")
def _compile_pg_uuid_sqlite(type_, compiler, **kw):
    return "VARCHAR(36)"


class FakeMinIO:
    """Substituto em memória do MinIOService (sem rede)."""

    def __init__(self):
        self.objects = {}

    def upload_file(self, bucket_name, object_name, data, content_type=None, metadata=None):
        self.objects[(bucket_name, object_name)] = bytes(data)
        return {"url": object_name, "object_name": object_name, "bucket": bucket_name, "size": len(data)}

    def download_file(self, bucket_name, object_name):
        return self.objects[(bucket_name, object_name)]

    def delete_file(self, bucket_name, object_name):
        self.objects.pop((bucket_name, object_name), None)
        return True


@pytest.fixture
def fake_storage():
    fake = FakeMinIO()
    with patch.object(certificate_storage, "_client", lambda: fake):
        yield fake


@pytest.fixture
def cert_app():
    from app.multitenant.tenant_aware_session import TenantAwareSession

    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["TESTING"] = True
    db.init_app(app)

    tables = [
        City.__table__,
        User.__table__,
        School.__table__,
        Teacher.__table__,
        SchoolTeacher.__table__,
        Manager.__table__,
        CalendarEvent.__table__,
        CalendarEventResource.__table__,
        CalendarEventTarget.__table__,
        CalendarEventUser.__table__,
        ContinuingEducationFormation.__table__,
        ContinuingEducationMeeting.__table__,
        ContinuingEducationParticipant.__table__,
        ContinuingEducationAttendance.__table__,
        ContinuingEducationCertificateFile.__table__,
        ContinuingEducationCertificate.__table__,
    ]

    with app.app_context():
        translated_engine = db.engine.execution_options(
            schema_translate_map={"public": None, "tenant": None}
        )
        with translated_engine.begin() as conn:
            db.metadata.create_all(bind=conn, tables=tables)

        with patch.object(
            TenantAwareSession,
            "get_bind",
            lambda self, mapper=None, clause=None, **kw: translated_engine,
        ):
            yield app
            db.session.remove()


def _seed():
    db.session.add_all(
        [
            City(id="city-a", name="Limoeiro do Norte", state="CE", slug="limoeiro"),
            City(id="city-b", name="Outro Município", state="CE", slug="outro"),
        ]
    )
    db.session.add_all(
        [
            User(id="user-admin", name="Admin Municipal", email="admin@l.gov.br", role=RoleEnum.TECADM, city_id="city-a"),
            User(id="user-prof-1", name="Ana Paula Professora", email="ana@l.gov.br", role=RoleEnum.PROFESSOR, city_id="city-a"),
            User(id="user-dir-1", name="Bruno Diretor", email="bruno@l.gov.br", role=RoleEnum.DIRETOR, city_id="city-a"),
            User(id="user-coord-1", name="Carla Coordenadora", email="carla@l.gov.br", role=RoleEnum.COORDENADOR, city_id="city-a"),
            User(id="user-dir-other", name="Daniel Outro", email="daniel@o.gov.br", role=RoleEnum.DIRETOR, city_id="city-b"),
            User(id="user-aluno-1", name="Eduardo Aluno", email="eduardo@l.gov.br", role=RoleEnum.ALUNO, city_id="city-a"),
        ]
    )
    school = School(id="school-1", name="EMEF Centro", city_id="city-a")
    db.session.add(school)
    db.session.flush()
    db.session.add(Teacher(id="teacher-1", name="Ana Paula Professora", user_id="user-prof-1"))
    db.session.flush()
    db.session.add(SchoolTeacher(teacher_id="teacher-1", school_id="school-1"))
    db.session.add(Manager(id="mgr-1", name="Bruno Diretor", user_id="user-dir-1", school_id="school-1", city_id="city-a"))
    db.session.add(Manager(id="mgr-2", name="Carla Coordenadora", user_id="user-coord-1", school_id="school-1", city_id="city-a"))
    db.session.add(Manager(id="mgr-other", name="Daniel Outro", user_id="user-dir-other", city_id="city-b"))
    db.session.commit()


def _ctx(city_id="city-a"):
    return SimpleNamespace(city_id=city_id, has_tenant_context=True, schema=f"city_{city_id}")


def _png_bytes(width=1123, height=794, color=(240, 230, 200)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="PNG")
    return buffer.getvalue()


def _jpeg_bytes(width=800, height=1100) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (200, 220, 240)).save(buffer, format="JPEG")
    return buffer.getvalue()


def _webp_bytes(width=900, height=600) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGBA", (width, height), (10, 120, 80, 128)).save(buffer, format="WEBP")
    return buffer.getvalue()


def _pdf_bytes(pages: int = 1, width: float = 841.89, height: float = 595.28, label: str = "MODELO") -> bytes:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=(width, height))
    for index in range(pages):
        canvas.setFont("Helvetica", 12)
        canvas.drawString(40, height - 40, f"{label} PAGINA {index + 1}")
        canvas.rect(20, 20, width - 40, height - 40)
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def _pdf_text(pdf_bytes: bytes) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_bytes)).pages)


def _page_texts(pdf_bytes: bytes):
    return [page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_bytes)).pages]


FRONT_FIELDS = [
    {"key": "formacao.titulo", "x_norm": 0.1, "y_norm_from_top": 0.3, "w_norm": 0.8, "h_norm": 0.08,
     "font_name": "Helvetica", "font_size_pt": 18, "align": "center"},
    {"key": "participante.nome", "x_norm": 0.1, "y_norm_from_top": 0.42, "w_norm": 0.8, "h_norm": 0.1,
     "font_name": "Helvetica-Bold", "font_size_pt": 28, "align": "center", "valign": "middle", "overflow": "ellipsis"},
    {"key": "carga.cumprida_prevista", "x_norm": 0.1, "y_norm_from_top": 0.6, "w_norm": 0.8, "h_norm": 0.06,
     "font_name": "Helvetica", "font_size_pt": 14, "align": "center"},
    {"key": "validacao.qr", "x_norm": 0.85, "y_norm_from_top": 0.8, "w_norm": 0.1, "h_norm": 0.14},
]
BACK_FIELDS = [
    {"key": "validacao.codigo", "x_norm": 0.05, "y_norm_from_top": 0.9, "w_norm": 0.4, "h_norm": 0.04,
     "font_name": "Courier", "font_size_pt": 9, "align": "left"},
]

ACTOR = {"id": "user-admin", "role": "tecadm"}


# ----------------------------------------------------------------------
# Unitários: upload, rotação, posições e prontidão
# ----------------------------------------------------------------------


def test_inspect_upload_accepts_pdf_and_images_and_rejects_others():
    png = inspect_upload(_png_bytes())
    assert png["source_kind"] == "png"
    assert png["page_width_pt"] > png["page_height_pt"]  # paisagem

    assert inspect_upload(_jpeg_bytes())["source_kind"] == "jpeg"
    assert inspect_upload(_webp_bytes())["mime_type"] == "image/webp"

    pdf = inspect_upload(_pdf_bytes())
    assert pdf["source_kind"] == "pdf"
    assert pdf["image_width_px"] is None
    assert round(pdf["page_width_pt"], 2) == 841.89

    with pytest.raises(CertificateFileError):
        inspect_upload(_pdf_bytes(pages=2))  # um arquivo por lado
    with pytest.raises(CertificateFileError):
        inspect_upload(b"texto qualquer")
    with pytest.raises(CertificateFileError):
        inspect_upload(b"")
    with pytest.raises(CertificateFileError):
        inspect_upload(b"x" * (MAX_CERTIFICATE_FILE_BYTES + 1))


def test_pdf_rotation_and_origin_are_normalized():
    # Página paisagem com /Rotate 90 => efetivamente retrato 595x842
    writer = PdfWriter()
    page = writer.add_blank_page(width=842, height=595)
    page.rotate(90)
    buffer = io.BytesIO()
    writer.write(buffer)
    rotated = buffer.getvalue()
    assert inspect_upload(rotated)["page_width_pt"] == pytest.approx(595)
    assert inspect_upload(rotated)["page_height_pt"] == pytest.approx(842)

    normalized = PdfReader(io.BytesIO(normalize_pdf_page(rotated))).pages[0]
    assert int(normalized.get("/Rotate", 0) or 0) % 360 == 0
    assert float(normalized.mediabox.width) == pytest.approx(595)
    assert float(normalized.mediabox.height) == pytest.approx(842)

    # Caixa deslocada (origem fora de 0,0) volta para 0,0
    writer = PdfWriter()
    page = writer.add_blank_page(width=842, height=595)
    page.mediabox = RectangleObject([100, 100, 942, 695])
    buffer = io.BytesIO()
    writer.write(buffer)
    shifted = PdfReader(io.BytesIO(normalize_pdf_page(buffer.getvalue()))).pages[0]
    assert float(shifted.mediabox.left) == pytest.approx(0)
    assert float(shifted.mediabox.bottom) == pytest.approx(0)


def test_sanitize_layout_accepts_partial_sides_and_rejects_bad_input():
    dims = {"front": (841.0, 595.0), "back": None}
    clean = sanitize_layout({"front": [FRONT_FIELDS[1]]}, dims)
    assert set(clean) == {"front"}  # verso não foi enviado: não aparece no resultado
    assert clean["front"][0]["key"] == "participante.nome"

    assert sanitize_layout({"front": [], "back": []}, dims) == {"front": [], "back": []}

    with pytest.raises(ValidationError):
        sanitize_layout({"front": [{"key": "campo.inexistente", "x_norm": 0, "y_norm_from_top": 0, "w_norm": 0.1, "h_norm": 0.1}]}, dims)
    with pytest.raises(ValidationError):
        sanitize_layout({"front": [{"key": "formacao.titulo", "x_norm": 0.1, "y_norm_from_top": 0.1, "w_norm": 0.1, "h_norm": 0.1, "font_name": "Comic Sans"}]}, dims)
    with pytest.raises(ValidationError):
        sanitize_layout({"front": [{"key": "formacao.titulo", "x_norm": 0.1, "y_norm_from_top": 0.1, "w_norm": 0.1, "h_norm": 0.1, "font_size_pt": 200}]}, dims)
    with pytest.raises(ValidationError):
        sanitize_layout({"front": [{"key": "formacao.titulo", "x_norm": 1.5, "y_norm_from_top": 0.1, "w_norm": 0.1, "h_norm": 0.1}]}, dims)
    # Verso sem arquivo não pode receber campos
    with pytest.raises(ValidationError):
        sanitize_layout({"back": [BACK_FIELDS[0]]}, dims)


def test_readiness_requires_front_file_and_participant_name():
    nome = FRONT_FIELDS[1]
    assert readiness(set(), {"front": [], "back": []})["missingFile"] == ["front"]
    assert readiness({"front"}, {"front": [], "back": []})["missingFields"] == {"front": ["participante.nome"]}
    assert readiness({"front"}, {"front": [nome], "back": []})["ready"] is True
    # Verso não exige campos
    assert readiness({"front", "back"}, {"front": [nome], "back": []})["ready"] is True


def test_validation_url_uses_frontend_base(monkeypatch):
    monkeypatch.setenv("FRONTEND_URL", "https://afirmeplay.com.br/")
    assert (
        build_validation_url("ABCD-EFGH-JKLM", "city-a", city_slug="jiparana")
        == "https://jiparana.afirmeplay.com.br/certificados/validar/ABCD-EFGH-JKLM"
    )
    # Sem slug disponível, mantém fallback com cityId na query
    assert (
        build_validation_url("ABCD-EFGH-JKLM", "city-a")
        == "https://afirmeplay.com.br/certificados/validar/ABCD-EFGH-JKLM?cityId=city-a"
    )
    # Preserva porta em ambiente local
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:3000")
    assert (
        build_validation_url("ABCD-EFGH-JKLM", "city-a", city_slug="jaru")
        == "http://jaru.localhost:3000/certificados/validar/ABCD-EFGH-JKLM"
    )


# ----------------------------------------------------------------------
# Fluxo completo
# ----------------------------------------------------------------------


def test_certificate_full_flow(cert_app, fake_storage):
    _seed()

    with patch("app.continuing_education.services.get_current_tenant_context", return_value=_ctx("city-a")):
        created = ContinuingEducationService.create_formation(
            ACTOR,
            {
                "title": "Alfabetização na Idade Certa",
                "institution": "SEMED Limoeiro",
                "minAttendancePercent": 75,
                "secretaryName": "Maria Secretária",
                "secretaryRole": "Secretária Municipal de Educação",
                "trainerOrTeam": "Equipe Pedagógica",
                "firstMeeting": {
                    "meetingDate": "2026-05-10",
                    "topic": "Abertura e Diagnóstico",
                    "workloadHours": 3,
                    "workloadMinutes": 30,
                },
            },
        )
        fid = created["id"]
        meeting_id = created["firstMeeting"]["id"]

        ContinuingEducationService.link_participants_batch(fid, ACTOR, {"status": "unlinked"})
        ContinuingEducationService.set_attendance(fid, meeting_id, "user-prof-1", ACTOR, {"status": "presente"})
        ContinuingEducationService.set_attendance(fid, meeting_id, "user-dir-1", ACTOR, {"status": "presente"})
        ContinuingEducationService.set_attendance(
            fid, meeting_id, "user-coord-1", ACTOR, {"status": "parcial", "attendedMinutes": 60}
        )

        # --- Sem arquivo: nada pode ser emitido -----------------------
        with pytest.raises(ConflictError) as no_file:
            CertificateService.issue(fid, "user-prof-1", ACTOR)
        assert no_file.value.payload["missingFile"] == "front"
        with pytest.raises(ConflictError):
            CertificateService.preview_pdf(fid, ACTOR)

        # Entradas inválidas
        with pytest.raises(ValidationError):
            CertificateService.upload_file(fid, "front", b"nao e arquivo", "x.txt", ACTOR)
        with pytest.raises(ValidationError):
            CertificateService.upload_file(fid, "front", _pdf_bytes(pages=3), "x.pdf", ACTOR)
        with pytest.raises(ValidationError):
            CertificateService.upload_file(fid, "meio", _png_bytes(), "x.png", ACTOR)

        # --- Frente em imagem, verso em PDF -----------------------------
        front = CertificateService.upload_file(fid, "front", _png_bytes(), "frente.png", ACTOR)
        assert front["side"] == "front" and front["sourceKind"] == "png"
        back = CertificateService.upload_file(fid, "back", _pdf_bytes(label="VERSO"), "verso.pdf", ACTOR)
        assert back["sourceKind"] == "pdf"
        assert len(fake_storage.objects) == 2

        state = CertificateService.get_state(fid, ACTOR)
        assert state["sides"]["front"]["file"]["id"] == front["id"]
        assert state["readiness"]["ready"] is False
        assert state["readiness"]["missingFields"] == {"front": ["participante.nome"]}

        # Emissão exige o nome do participante posicionado
        with pytest.raises(ConflictError) as not_ready:
            CertificateService.issue(fid, "user-prof-1", ACTOR)
        assert not_ready.value.payload["missingFields"] == {"front": ["participante.nome"]}

        # --- Posições salvas pelo frontend (só valida e grava) ----------
        # Lado sem campo obrigatório: salva, mas o certificado continua pendente
        partial = CertificateService.save_fields(fid, ACTOR, {"fields": {"front": [FRONT_FIELDS[0]]}})
        assert partial["readiness"]["ready"] is False
        assert len(partial["sides"]["front"]["fields"]) == 1

        with pytest.raises(ValidationError):
            CertificateService.save_fields(fid, ACTOR, {"fields": {"front": [{"key": "nope", "x_norm": 0, "y_norm_from_top": 0, "w_norm": 0.1, "h_norm": 0.1}]}})
        with pytest.raises(ValidationError):
            CertificateService.save_fields(fid, ACTOR, {"fields": "não é objeto"})

        saved = CertificateService.save_fields(fid, ACTOR, {"fields": {"front": FRONT_FIELDS, "back": BACK_FIELDS}})
        assert saved["readiness"]["ready"] is True
        assert len(saved["sides"]["front"]["fields"]) == 4
        assert len(saved["sides"]["back"]["fields"]) == 1

        # Pré-visualização com rascunho de posições (não salva)
        draft = [{"key": "participante.nome", "x_norm": 0.2, "y_norm_from_top": 0.5, "w_norm": 0.6, "h_norm": 0.1}]
        preview = CertificateService.preview_pdf(fid, ACTOR, {"fields": {"front": draft}})
        assert preview.startswith(b"%PDF")
        assert len(PdfReader(io.BytesIO(preview)).pages) == 2  # frente + verso
        assert len(CertificateService.get_state(fid, ACTOR)["sides"]["front"]["fields"]) == 4  # rascunho não salvou

        # --- Emissão individual: PDF com frente e verso ------------------
        cert_prof = CertificateService.issue(fid, "user-prof-1", ACTOR)
        assert cert_prof["status"] == "issued"
        assert re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}", cert_prof["code"])
        assert cert_prof["participantName"] == "Ana Paula Professora"
        assert cert_prof["downloadUrl"].endswith("/pdf")

        pdf, filename = CertificateService.get_certificate_pdf(cert_prof["id"], ACTOR)
        assert pdf.startswith(b"%PDF")
        assert filename.startswith("certificado_ana_paula_professora_")
        texts = _page_texts(pdf)
        assert len(texts) == 2
        assert "Ana Paula Professora" in texts[0]
        assert "Alfabetização na Idade Certa" in texts[0]
        assert "VERSO" in texts[1]
        assert cert_prof["code"] in texts[1]  # código posicionado no verso

        # Snapshot de layout guarda as posições usadas
        snap = ContinuingEducationCertificate.query.get(cert_prof["id"]).layout_snapshot
        assert len(snap["sides"]["front"]["fields"]) == 4
        assert snap["sides"]["back"]["sourceKind"] == "pdf"

        # Não apto (60 de 210 min → abaixo do mínimo)
        with pytest.raises(ConflictError) as not_apt:
            CertificateService.issue(fid, "user-coord-1", ACTOR)
        assert not_apt.value.payload["situation"] == "abaixo_do_minimo"

        # Não vinculado
        with pytest.raises(NotFoundError):
            CertificateService.issue(fid, "user-aluno-1", ACTOR)

        # Duplicidade
        with pytest.raises(ConflictError) as dup:
            CertificateService.issue(fid, "user-prof-1", ACTOR)
        assert dup.value.payload["certificateId"] == cert_prof["id"]

        # --- Lote ------------------------------------------------------
        batch = CertificateService.issue_batch(
            fid, ["user-prof-1", "user-dir-1", "user-coord-1", "user-prof-1"], ACTOR
        )
        assert batch["issuedCount"] == 1
        assert batch["issued"][0]["participantName"] == "Bruno Diretor"
        reasons = {s["userId"]: s["reason"] for s in batch["skipped"]}
        assert reasons == {"user-prof-1": "ja_emitido", "user-coord-1": "nao_apto"}

        cert_dir = batch["issued"][0]
        archive_bytes, archive_name = CertificateService.build_archive([cert_prof["id"], cert_dir["id"]], ACTOR)
        assert archive_name.endswith(".zip")
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
            names = zf.namelist()
            assert len(names) == 2
            assert all(zf.read(n).startswith(b"%PDF") for n in names)

        # --- Guardas ---------------------------------------------------
        with pytest.raises(ConflictError) as unlink_exc:
            ContinuingEducationService.unlink_participant(fid, "user-prof-1", ACTOR, confirm=True)
        assert unlink_exc.value.payload["hasCertificate"] is True
        ContinuingEducationService.unlink_participant(fid, "user-coord-1", ACTOR, confirm=True)

        # --- Histórico ---------------------------------------------------
        history = CertificateService.list_certificates(ACTOR, search="bruno")
        assert history["total"] == 1
        assert history["data"][0]["formationTitle"] == "Alfabetização na Idade Certa"
        by_code = CertificateService.list_certificates(ACTOR, search=cert_prof["code"].lower())
        assert by_code["total"] == 1 and by_code["data"][0]["id"] == cert_prof["id"]
        assert CertificateService.list_certificates(ACTOR, status="revoked")["total"] == 0

        # --- Revogação -------------------------------------------------
        with pytest.raises(ValidationError):
            CertificateService.revoke(cert_prof["id"], "curto", ACTOR)
        revoked = CertificateService.revoke(
            cert_prof["id"], "Certificado emitido em duplicidade pela secretaria.", ACTOR
        )
        assert revoked["status"] == "revoked"
        with pytest.raises(ConflictError):
            CertificateService.revoke(cert_prof["id"], "Tentando revogar de novo mesmo.", ACTOR)
        assert CertificateService.get_certificate_pdf(cert_prof["id"], ACTOR)[0].startswith(b"%PDF")

        # Revogado não bloqueia nova emissão (índice único só vale para 'issued')
        reissued = CertificateService.issue(fid, "user-prof-1", ACTOR)
        assert reissued["id"] != cert_prof["id"]

        # --- Validação pública ----------------------------------------
        validation_revoked = CertificateService.validate_code(cert_prof["code"].lower())
        assert validation_revoked["valid"] is False
        assert validation_revoked["status"] == "revoked"
        validation_ok = CertificateService.validate_code(reissued["code"], city_id="city-a")
        assert validation_ok["valid"] is True
        assert validation_ok["municipality"] == "Limoeiro do Norte/CE"
        with pytest.raises(NotFoundError):
            CertificateService.validate_code("ZZZZ-ZZZZ-ZZZZ")

        # --- Troca e remoção de arquivo -----------------------------------
        # Trocar a frente limpa as posições da frente e remove o arquivo antigo do storage
        objects_before = len(fake_storage.objects)
        new_front = CertificateService.upload_file(fid, "front", _jpeg_bytes(), "frente.jpg", ACTOR)
        assert new_front["id"] != front["id"]
        state_after_swap = CertificateService.get_state(fid, ACTOR)
        assert state_after_swap["sides"]["front"]["fields"] == []
        assert state_after_swap["readiness"]["ready"] is False
        assert len(fake_storage.objects) == objects_before
        # Frente sem posições: volta a ser bloqueada para emitir
        with pytest.raises(ConflictError):
            CertificateService.issue(fid, "user-dir-1", ACTOR)
        CertificateService.save_fields(fid, ACTOR, {"fields": {"front": FRONT_FIELDS}})

        data, mime, filename = CertificateService.get_file_content(fid, "front", ACTOR)
        assert mime == "image/jpeg" and filename == "frente.jpg"
        assert CertificateService.get_file_content(fid, "back", ACTOR)[1] == "application/pdf"

        # Remover o verso: o estado mostra o lado vazio e o arquivo sai do storage
        after_delete = CertificateService.delete_file(fid, "back", ACTOR)
        assert after_delete["sides"]["back"]["file"] is None
        with pytest.raises(NotFoundError):
            CertificateService.get_file_content(fid, "back", ACTOR)

        # --- Exclusão de formação com certificados -------------------------
        with pytest.raises(ConflictError) as delete_exc:
            ContinuingEducationService.delete_formation(fid, ACTOR)
        assert delete_exc.value.payload["hasCertificates"] is True

        # Formação sem certificados é excluída e limpa os arquivos do certificado
        other = ContinuingEducationService.create_formation(
            ACTOR,
            {
                "title": "Outra formação",
                "institution": "SEMED",
                "trainerOrTeam": "Equipe",
                "minAttendancePercent": 75,
                "firstMeeting": {"meetingDate": "2026-06-01", "topic": "Abertura", "workloadHours": 1, "workloadMinutes": 0},
            },
        )
        CertificateService.upload_file(other["id"], "front", _png_bytes(), "frente.png", ACTOR)
        objects_with_other = len(fake_storage.objects)
        ContinuingEducationService.delete_formation(other["id"], ACTOR)
        assert len(fake_storage.objects) == objects_with_other - 1

        # --- Isolamento multitenant ----------------------------------------
        with patch("app.continuing_education.services.get_current_tenant_context", return_value=_ctx("city-b")):
            with pytest.raises(NotFoundError):
                CertificateService.get_certificate(reissued["id"], ACTOR)
            assert CertificateService.list_certificates(ACTOR)["total"] == 0


def test_dashboard_reports_certificates_enabled(cert_app, fake_storage):
    _seed()
    with patch("app.continuing_education.services.get_current_tenant_context", return_value=_ctx("city-a")):
        created = ContinuingEducationService.create_formation(
            ACTOR,
            {
                "title": "Formação simples",
                "institution": "SEMED",
                "trainerOrTeam": "Equipe",
                "minAttendancePercent": 75,
                "firstMeeting": {"meetingDate": "2026-05-10", "topic": "Abertura", "workloadHours": 1, "workloadMinutes": 0},
            },
        )
        dashboard = ContinuingEducationService.get_dashboard(created["id"], ACTOR)
        assert dashboard["nextActions"]["certificatesEnabled"] is True


def test_certificates_owner_and_city_scope_isolation_and_public_validation(cert_app, fake_storage):
    from app.continuing_education.certificate_routes import certificate_bp

    cert_app.register_blueprint(certificate_bp)
    _seed()
    db.session.add(
        User(id="user-super-admin", name="Admin Global", email="admin@afirme.com.br", role=RoleEnum.ADMIN, city_id=None)
    )
    db.session.commit()

    prof = {"id": "user-prof-1", "role": "professor"}
    diretor = {"id": "user-dir-1", "role": "diretor"}
    coordenador = {"id": "user-coord-1", "role": "coordenador"}
    tecadm = {"id": "user-admin", "role": "tecadm"}
    admin = {"id": "user-super-admin", "role": "admin"}

    def _create_ready_formation_and_issue(owner, title, participant_uid):
        f = ContinuingEducationService.create_formation(
            owner,
            {
                "title": title,
                "institution": "SEMED",
                "trainerOrTeam": "Equipe",
                "minAttendancePercent": 75,
                "firstMeeting": {"meetingDate": "2026-05-10", "topic": "Abertura", "workloadHours": 2, "workloadMinutes": 0},
            },
        )
        fid = f["id"]
        mid = f["firstMeeting"]["id"]
        ContinuingEducationService.link_participants(fid, owner, [participant_uid])
        ContinuingEducationService.set_attendance(fid, mid, participant_uid, owner, {"status": "presente"})
        CertificateService.upload_file(fid, "front", _png_bytes(), "frente.png", owner)
        CertificateService.save_fields(fid, owner, {"fields": {"front": FRONT_FIELDS}})
        cert = CertificateService.issue(fid, participant_uid, owner)
        return fid, cert

    with patch("app.continuing_education.services.get_current_tenant_context", return_value=_ctx("city-a")):
        fid_prof, cert_prof = _create_ready_formation_and_issue(prof, "Formação Prof", "user-prof-1")
        fid_dir, cert_dir = _create_ready_formation_and_issue(diretor, "Formação Dir", "user-dir-1")

        # Histórico "todas as formações" respeita escopo do dono
        hist_prof = CertificateService.list_certificates(prof)
        assert [c["id"] for c in hist_prof["data"]] == [cert_prof["id"]]
        assert CertificateService.list_certificates(prof, formation_id=fid_dir)["total"] == 0

        hist_dir = CertificateService.list_certificates(diretor)
        assert [c["id"] for c in hist_dir["data"]] == [cert_dir["id"]]
        assert CertificateService.list_certificates(diretor, formation_id=fid_prof)["total"] == 0

        # Coordenador não criou nenhuma formação -> histórico vazio
        assert CertificateService.list_certificates(coordenador)["total"] == 0

        # Professor não acessa arquivos, layout, emissão ou certificados da formação do diretor
        for fn in [
            lambda: CertificateService.get_state(fid_dir, prof),
            lambda: CertificateService.upload_file(fid_dir, "front", _png_bytes(), "f.png", prof),
            lambda: CertificateService.get_file_content(fid_dir, "front", prof),
            lambda: CertificateService.delete_file(fid_dir, "front", prof),
            lambda: CertificateService.save_fields(fid_dir, prof, {"fields": {"front": FRONT_FIELDS}}),
            lambda: CertificateService.preview_pdf(fid_dir, prof),
            lambda: CertificateService.issue(fid_dir, "user-prof-1", prof),
            lambda: CertificateService.issue_batch(fid_dir, ["user-prof-1"], prof),
        ]:
            with pytest.raises(NotFoundError) as exc_info:
                fn()
            assert str(exc_info.value) == "Formação não encontrada."

        for fn in [
            lambda: CertificateService.get_certificate(cert_dir["id"], prof),
            lambda: CertificateService.get_certificate_pdf(cert_dir["id"], prof),
            lambda: CertificateService.build_archive([cert_dir["id"]], prof),
            lambda: CertificateService.build_archive([cert_prof["id"], cert_dir["id"]], prof),
            lambda: CertificateService.revoke(cert_dir["id"], "Motivo de teste com mais de dez caracteres.", prof),
        ]:
            with pytest.raises(NotFoundError) as exc_info:
                fn()
            assert str(exc_info.value) == "Certificado não encontrado."

        # Diretor e coordenador também recebem NotFoundError no certificado de outro dono
        for other in (diretor, coordenador):
            with pytest.raises(NotFoundError):
                CertificateService.get_certificate(cert_prof["id"], other)
            with pytest.raises(NotFoundError):
                CertificateService.get_certificate_pdf(cert_prof["id"], other)

        # tecadm e admin na cidade A veem ambos os certificados, baixam ZIP e podem revogar
        for city_actor in (tecadm, admin):
            hist_all = CertificateService.list_certificates(city_actor)
            assert {c["id"] for c in hist_all["data"]} == {cert_prof["id"], cert_dir["id"]}
            zip_bytes, _ = CertificateService.build_archive([cert_prof["id"], cert_dir["id"]], city_actor)
            with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
                assert len(zf.namelist()) == 2

        revoked = CertificateService.revoke(
            cert_dir["id"], "Revogado pela secretaria para validação do escopo de cidade.", tecadm
        )
        assert revoked["status"] == "revoked"

        # Validação pública (sem JWT) continua funcionando via serviço e via rota HTTP
        val_service = CertificateService.validate_code(cert_prof["code"], city_id="city-a")
        assert val_service["valid"] is True
        assert val_service["participantName"] == "Ana Paula Professora"

        client = cert_app.test_client()
        with patch("app.continuing_education.certificate_routes.set_search_path"):
            resp_public = client.get(f"/continuing-education/certificates/validate/{cert_prof['code']}?cityId=city-a")
        assert resp_public.status_code == 200
        body = resp_public.get_json()
        assert body["valid"] is True
        assert body["code"] == cert_prof["code"]
