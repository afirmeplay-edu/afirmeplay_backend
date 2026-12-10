# -*- coding: utf-8 -*-
"""Testes do módulo Formação Continuada (regras de negócio, multitenant e sincronização com Agenda)."""
from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from flask import Flask
from sqlalchemy import event
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles

from app import db
from app.continuing_education.calendar_sync import CALENDAR_EVENT_KIND
from app.continuing_education.ddl import (
    get_continuing_education_certificates_ddl,
    get_continuing_education_tables_ddl,
)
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
from app.entitlements.features import BASIC_FEATURES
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


@pytest.fixture
def ce_app():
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


def _seed_municipality_data():
    city_a = City(id="city-a", name="Limoeiro do Norte", state="CE", slug="limoeiro")
    city_b = City(id="city-b", name="Outro Município", state="CE", slug="outro")
    db.session.add_all([city_a, city_b])

    creator = User(
        id="user-admin",
        name="Admin Municipal",
        email="admin@limoeiro.gov.br",
        role=RoleEnum.TECADM,
        city_id="city-a",
    )
    prof_1 = User(
        id="user-prof-1",
        name="Ana Paula Professora",
        email="ana@escola.gov.br",
        role=RoleEnum.PROFESSOR,
        city_id="city-a",
    )
    dir_1 = User(
        id="user-dir-1",
        name="Bruno Diretor",
        email="bruno@escola.gov.br",
        role=RoleEnum.DIRETOR,
        city_id="city-a",
    )
    coord_1 = User(
        id="user-coord-1",
        name="Carla Coordenadora",
        email="carla@escola.gov.br",
        role=RoleEnum.COORDENADOR,
        city_id="city-a",
    )
    other_city_dir = User(
        id="user-dir-other",
        name="Daniel Outro Municipio",
        email="daniel@outro.gov.br",
        role=RoleEnum.DIRETOR,
        city_id="city-b",
    )
    aluno_1 = User(
        id="user-aluno-1",
        name="Eduardo Aluno",
        email="eduardo@escola.gov.br",
        role=RoleEnum.ALUNO,
        city_id="city-a",
    )
    db.session.add_all([creator, prof_1, dir_1, coord_1, other_city_dir, aluno_1])

    school_1 = School(id="school-1", name="EMEF Centro", city_id="city-a")
    db.session.add(school_1)
    db.session.flush()

    teacher_1 = Teacher(id="teacher-1", name="Ana Paula Professora", user_id="user-prof-1")
    db.session.add(teacher_1)
    db.session.flush()

    db.session.add(SchoolTeacher(teacher_id="teacher-1", school_id="school-1"))
    db.session.add(Manager(id="mgr-1", name="Bruno Diretor", user_id="user-dir-1", school_id="school-1", city_id="city-a"))
    db.session.add(Manager(id="mgr-2", name="Carla Coordenadora", user_id="user-coord-1", school_id="school-1", city_id="city-a"))
    db.session.add(Manager(id="mgr-other", name="Daniel Outro Municipio", user_id="user-dir-other", city_id="city-b"))
    db.session.commit()


def _tenant_ctx(city_id="city-a"):
    return SimpleNamespace(city_id=city_id, has_tenant_context=True, schema=f"city_{city_id}")


def test_ddl_and_feature_flag():
    ddl = get_continuing_education_tables_ddl("city_abc123")
    assert '"city_abc123".continuing_education_formations' in ddl
    assert '"city_abc123".continuing_education_meetings' in ddl
    assert '"city_abc123".continuing_education_participants' in ddl
    assert '"city_abc123".continuing_education_attendances' in ddl
    assert "continuing_education" in BASIC_FEATURES

    cert_ddl = get_continuing_education_certificates_ddl("city_abc123")
    assert '"city_abc123".continuing_education_certificate_files' in cert_ddl
    assert "continuing_education_certificate_layouts" not in cert_ddl
    assert '"city_abc123".continuing_education_certificates' in cert_ddl
    assert "uq_ce_certificate_issued_per_user" in cert_ddl

    with pytest.raises(ValueError):
        get_continuing_education_tables_ddl("public")
    with pytest.raises(ValueError):
        get_continuing_education_certificates_ddl("public")


def test_full_continuing_education_flow_and_calendar_sync(ce_app):
    _seed_municipality_data()
    actor = {"id": "user-admin", "role": "tecadm"}

    with patch(
        "app.continuing_education.services.get_current_tenant_context",
        return_value=_tenant_ctx("city-a"),
    ):
        # 1. Criar formação com primeiro encontro (município automático do tenant)
        created = ContinuingEducationService.create_formation(
            actor,
            {
                "title": "Alfabetização na Idade Certa",
                "institution": "SEMED Limoeiro",
                "minAttendancePercent": 75,
                "secretaryName": "Maria Secretária",
                "secretaryRole": "Secretária Municipal de Educação",
                "trainerOrTeam": "Equipe Pedagógica",
                "municipalityId": "city-b",  # deve ser ignorado!
                "firstMeeting": {
                    "meetingDate": "2026-05-10",
                    "topic": "Abertura e Diagnóstico",
                    "workloadHours": 3,
                    "workloadMinutes": 30,
                },
            },
        )
        formation_id = created["id"]
        first_meeting_id = created["firstMeeting"]["id"]
        assert created["municipalityId"] == "city-a"
        assert created["municipality"]["label"] == "Limoeiro do Norte/CE"
        assert created["meetingsCount"] == 1
        assert created["firstMeeting"]["totalMinutes"] == 210
        assert created["firstMeeting"]["workloadFormatted"] == "3h30min"
        assert created["firstMeeting"]["calendarEventId"] is not None

        # Evento criado na Agenda
        ev = CalendarEvent.query.get(created["firstMeeting"]["calendarEventId"])
        assert ev is not None
        assert ev.metadata_json["kind"] == CALENDAR_EVENT_KIND
        assert ev.metadata_json["formation_id"] == formation_id
        assert ev.metadata_json["meeting_id"] == first_meeting_id
        assert CalendarEventUser.query.filter_by(event_id=ev.id).count() == 0

        # 2. Isolamento multitenant: outro município não vê a formação
        with patch(
            "app.continuing_education.services.get_current_tenant_context",
            return_value=_tenant_ctx("city-b"),
        ):
            assert ContinuingEducationService.list_formations() == []
            with pytest.raises(NotFoundError):
                ContinuingEducationService.get_formation(formation_id)

        # 3. Cadastrar 2º encontro em data anterior para validar ordem cronológica
        m2 = ContinuingEducationService.create_meeting(
            formation_id,
            actor,
            {
                "meetingDate": "2026-05-05",
                "topic": "Oficina Preparatória",
                "workloadHours": 2,
                "workloadMinutes": 0,
            },
        )
        meetings = ContinuingEducationService.list_meetings(formation_id)
        assert [m["id"] for m in meetings] == [m2["id"], first_meeting_id]

        # 4. Listagem de profissionais vinculáveis (somente professor/diretor/coordenador do city-a)
        profs = ContinuingEducationService.list_professionals(formation_id, status="all")
        prof_ids = {p["userId"] for p in profs["items"]}
        assert prof_ids == {"user-prof-1", "user-dir-1", "user-coord-1"}
        assert "user-dir-other" not in prof_ids
        assert "user-aluno-1" not in prof_ids

        # Busca por nome
        filtered = ContinuingEducationService.list_professionals(formation_id, search="bruno")
        assert [p["userId"] for p in filtered["items"]] == ["user-dir-1"]

        # 5. Vincular em lote ("vincular todos os visíveis")
        batch_link = ContinuingEducationService.link_participants_batch(
            formation_id, actor, {"status": "unlinked"}
        )
        assert batch_link["linked"] == 3
        assert batch_link["totalParticipants"] == 3

        # Todos os 3 vinculados devem aparecer como destinatários na Agenda em ambos os encontros!
        for m in meetings:
            rec_uids = {
                r.user_id
                for r in CalendarEventUser.query.filter_by(event_id=m["calendarEventId"]).all()
            }
            assert rec_uids == {"user-prof-1", "user-dir-1", "user-coord-1"}

        # Rejeita vincular usuário de outro município
        with pytest.raises(ValidationError):
            ContinuingEducationService.link_participants(formation_id, actor, ["user-dir-other"])

        # 6. Chamada por encontro: salvamento automático + parcial + lote
        # Parcial sem minutos ou >= carga horária falha
        with pytest.raises(ValidationError):
            ContinuingEducationService.set_attendance(
                formation_id, first_meeting_id, "user-prof-1", actor, {"status": "parcial"}
            )
        with pytest.raises(ValidationError):
            ContinuingEducationService.set_attendance(
                formation_id,
                first_meeting_id,
                "user-prof-1",
                actor,
                {"status": "parcial", "attendedMinutes": 210},
            )

        # Marca parcial válida (120 min) para prof-1
        att_partial = ContinuingEducationService.set_attendance(
            formation_id,
            first_meeting_id,
            "user-prof-1",
            actor,
            {"status": "parcial", "attendedMinutes": 120},
        )
        assert att_partial["status"] == "parcial"
        assert att_partial["attendedMinutes"] == 120

        # Ação em lote: marcar pendências restantes como Presente
        batch_att = ContinuingEducationService.batch_set_attendance(
            formation_id,
            first_meeting_id,
            actor,
            {"status": "presente", "currentStatus": "pendente"},
        )
        assert batch_att["updatedCount"] == 2
        assert set(batch_att["updatedUserIds"]) == {"user-dir-1", "user-coord-1"}

        # 7. Bloquear exclusão de encontro com chamada registrada
        with pytest.raises(ConflictError) as exc_info:
            ContinuingEducationService.delete_meeting(formation_id, first_meeting_id)
        assert exc_info.value.payload["hasAttendance"] is True

        # Encontro sem chamada pode ser excluído e remove o CalendarEvent associado
        m2_cal_id = m2["calendarEventId"]
        ContinuingEducationService.delete_meeting(formation_id, m2["id"])
        assert CalendarEvent.query.get(m2_cal_id) is None

        # 8. Painel (home) da formação
        dashboard = ContinuingEducationService.get_dashboard(formation_id)
        ind = dashboard["indicators"]
        assert ind["callsCompleted"] == 1
        assert ind["totalMeetings"] == 1
        assert ind["linkedProfessionalsCount"] == 3
        # Esperado: 3 * 210 = 630 min; Cumprido: 120 + 210 + 210 = 540 min
        assert ind["expectedMinutes"] == 630
        assert ind["completedMinutes"] == 540
        assert ind["attendanceRatePercent"] == round((540 / 630) * 100, 1)
        assert dashboard["participationByMeeting"][0]["presentCount"] == 3
        assert dashboard["nextActions"]["certificatesEnabled"] is True

        # 9. Lista de presença para impressão (JSON)
        sheet = ContinuingEducationService.get_attendance_sheet(
            formation_id, first_meeting_id, actor
        )
        assert sheet["header"]["formationTitle"] == "Alfabetização na Idade Certa"
        assert sheet["header"]["municipality"]["label"] == "Limoeiro do Norte/CE"
        assert sheet["meeting"]["meetingDateFormatted"] == "10/05/2026"
        assert sheet["meeting"]["workloadFormatted"] == "3h30min"
        assert sheet["totalParticipants"] == 3
        assert [p["name"] for p in sheet["participants"]] == [
            "Ana Paula Professora",
            "Bruno Diretor",
            "Carla Coordenadora",
        ]
        assert "responsibleSignature" in sheet

        # 10. Desvincular quem tem frequência registrada exige confirmação
        with pytest.raises(ConflictError) as unlink_exc:
            ContinuingEducationService.unlink_participant(
                formation_id, "user-prof-1", actor, confirm=False
            )
        assert unlink_exc.value.payload["requiresConfirmation"] is True
        assert unlink_exc.value.payload["hasAttendance"] is True

        # Com confirm=True desvincula e remove da Agenda!
        unlinked = ContinuingEducationService.unlink_participant(
            formation_id, "user-prof-1", actor, confirm=True
        )
        assert unlinked["unlinked"] is True
        assert unlinked["removedAttendanceCount"] == 1
        remaining_cal_uids = {
            r.user_id
            for r in CalendarEventUser.query.filter_by(
                event_id=created["firstMeeting"]["calendarEventId"]
            ).all()
        }
        assert remaining_cal_uids == {"user-dir-1", "user-coord-1"}
