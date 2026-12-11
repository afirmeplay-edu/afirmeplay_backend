# -*- coding: utf-8 -*-
"""Testes dos relatórios e exportação Excel da Formação Continuada (Fase 4)."""
from __future__ import annotations

from datetime import date
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from flask import Flask
from openpyxl import load_workbook
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles

from app import db
from app.continuing_education.models import (
    ContinuingEducationAttendance,
    ContinuingEducationFormation,
    ContinuingEducationMeeting,
    ContinuingEducationParticipant,
)
from app.continuing_education.reports import ContinuingEducationReportService
from app.continuing_education.services import ContinuingEducationService, NotFoundError, ValidationError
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
def report_app():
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


def _tenant_ctx(city_id="city-a"):
    return SimpleNamespace(city_id=city_id, has_tenant_context=True, schema=f"city_{city_id}")


def _seed():
    db.session.add(City(id="city-a", name="Limoeiro do Norte", state="CE", slug="limoeiro"))
    db.session.add_all(
        [
            User(id="u-adm", name="Gestor", email="adm@lim.gov.br", role=RoleEnum.TECADM, city_id="city-a"),
            User(id="u-1", name="Ana Apta", email="ana@lim.gov.br", role=RoleEnum.PROFESSOR, city_id="city-a"),
            User(id="u-2", name="Bruno Abaixo", email="bruno@lim.gov.br", role=RoleEnum.DIRETOR, city_id="city-a"),
            User(id="u-3", name="Carla Pendente", email="carla@lim.gov.br", role=RoleEnum.COORDENADOR, city_id="city-a"),
        ]
    )
    db.session.add(School(id="sch-1", name="EMEF Centro", city_id="city-a"))
    db.session.flush()
    db.session.add(Teacher(id="t-1", name="Ana Apta", user_id="u-1"))
    db.session.flush()
    db.session.add(SchoolTeacher(teacher_id="t-1", school_id="sch-1"))
    db.session.add(Manager(id="m-2", name="Bruno Abaixo", user_id="u-2", school_id="sch-1", city_id="city-a"))
    db.session.add(Manager(id="m-3", name="Carla Pendente", user_id="u-3", school_id="sch-1", city_id="city-a"))
    db.session.commit()


def test_reports_professionals_meetings_print_and_excel(report_app):
    _seed()
    actor = {"id": "u-adm", "role": "tecadm"}
    ref_today = date(2026, 5, 20)

    with patch(
        "app.continuing_education.services.get_current_tenant_context",
        return_value=_tenant_ctx("city-a"),
    ):
        created = ContinuingEducationService.create_formation(
            actor,
            {
                "title": "Gestão Pedagógica",
                "institution": "SEMED",
                "minAttendancePercent": 75,
                "trainerOrTeam": "Equipe SEMED",
                "firstMeeting": {
                    "meetingDate": "2026-05-10",
                    "topic": "Encontro 1",
                    "workloadHours": 4,
                    "workloadMinutes": 0,
                },
            },
        )
        fid = created["id"]
        m1_id = created["firstMeeting"]["id"]

        m2 = ContinuingEducationService.create_meeting(
            fid,
            actor,
            {
                "meetingDate": "2026-05-15",
                "topic": "Encontro 2",
                "workloadHours": 2,
                "workloadMinutes": 0,
            },
        )
        m2_id = m2["id"]

        # Encontro futuro (não gera pendência em 2026-05-20)
        ContinuingEducationService.create_meeting(
            fid,
            actor,
            {
                "meetingDate": "2026-06-01",
                "topic": "Encontro 3 Futuro",
                "workloadHours": 2,
                "workloadMinutes": 0,
            },
        )

        ContinuingEducationService.link_participants(fid, actor, ["u-1", "u-2", "u-3"])

        # Ana (u-1): presente no m1 (240) + parcial 60min no m2 (120) -> 300/360 = 83.3% -> Apto
        ContinuingEducationService.set_attendance(fid, m1_id, "u-1", actor, {"status": "presente"})
        ContinuingEducationService.set_attendance(fid, m2_id, "u-1", actor, {"status": "parcial", "attendedMinutes": 60})

        # Bruno (u-2): falta no m1 (0/240) + presente no m2 (120/120) -> 120/360 = 33.3% -> Abaixo do mínimo
        ContinuingEducationService.set_attendance(fid, m1_id, "u-2", actor, {"status": "falta"})
        ContinuingEducationService.set_attendance(fid, m2_id, "u-2", actor, {"status": "presente"})

        # Carla (u-3): presente no m1, pendente no m2 (que já passou) -> 1 pendência -> Chamada pendente
        ContinuingEducationService.set_attendance(fid, m1_id, "u-3", actor, {"status": "presente"})

        # 1. Relatório por profissional (sem filtro)
        rep = ContinuingEducationReportService.professionals_report(fid, actor, reference_date=ref_today)
        assert rep["minAttendancePercent"] == 75
        assert rep["summary"]["total"] == 3
        assert rep["summary"]["bySituation"]["apto"] == 1
        assert rep["summary"]["bySituation"]["abaixo_do_minimo"] == 1
        assert rep["summary"]["bySituation"]["chamada_pendente"] == 1

        by_uid = {i["userId"]: i for i in rep["items"]}
        assert by_uid["u-1"]["situation"] == "apto"
        assert by_uid["u-1"]["completedMinutes"] == 300
        assert by_uid["u-1"]["launchedMinutes"] == 360
        assert by_uid["u-1"]["attendancePercent"] == 83.3
        assert by_uid["u-1"]["pendingCount"] == 0

        assert by_uid["u-2"]["situation"] == "abaixo_do_minimo"
        assert by_uid["u-2"]["attendancePercent"] == 33.3
        assert by_uid["u-2"]["pendingCount"] == 0

        assert by_uid["u-3"]["situation"] == "chamada_pendente"
        assert by_uid["u-3"]["pendingCount"] == 1

        # Filtro por situação
        only_apto = ContinuingEducationReportService.professionals_report(
            fid, actor, situation="apto", reference_date=ref_today
        )
        assert [i["userId"] for i in only_apto["items"]] == ["u-1"]

        with pytest.raises(ValidationError):
            ContinuingEducationReportService.professionals_report(fid, actor, situation="invalida")

        # 2. Relatório por encontro
        mrep = ContinuingEducationReportService.meetings_report(fid, actor)
        assert len(mrep["items"]) == 3
        # m1: u-1 presente, u-2 falta, u-3 presente -> 2/3 = 66.7%
        assert mrep["items"][0]["participatedCount"] == 2
        assert mrep["items"][0]["participationRatePercent"] == 66.7
        # m2: u-1 parcial, u-2 presente, u-3 pendente -> 2/3 = 66.7%
        assert mrep["items"][1]["presentCount"] == 1
        assert mrep["items"][1]["partialCount"] == 1
        assert mrep["items"][1]["participatedCount"] == 2
        assert mrep["items"][1]["pendingCount"] == 1

        # 3. Impressão sempre traz a turma inteira
        printed = ContinuingEducationReportService.print_report(fid, actor, reference_date=ref_today)
        assert len(printed["professionals"]) == 3
        assert len(printed["meetings"]) == 3

        # 4. Excel respeita o filtro de situação aplicado na tela
        xlsx_bytes, filename = ContinuingEducationReportService.export_excel(
            fid, actor, situation="apto", reference_date=ref_today
        )
        assert filename.endswith(".xlsx")
        wb = load_workbook(BytesIO(xlsx_bytes))
        assert wb.sheetnames == ["Por Profissional", "Por Encontro"]
        ws_prof = wb["Por Profissional"]
        # Linha 5 = cabeçalho, Linha 6 = única linha (Ana Apta)
        assert ws_prof["A6"].value == "Ana Apta"
        assert ws_prof["H6"].value == "Apto"
        assert ws_prof["A7"].value is None
        ws_meet = wb["Por Encontro"]
        assert ws_meet["B5"].value == "Encontro 1"


def test_situation_em_andamento_and_sem_encontros(report_app):
    _seed()
    actor = {"id": "u-adm", "role": "tecadm"}
    ref_today = date(2026, 5, 1)

    with patch(
        "app.continuing_education.services.get_current_tenant_context",
        return_value=_tenant_ctx("city-a"),
    ):
        created = ContinuingEducationService.create_formation(
            actor,
            {
                "title": "Formação Futura",
                "institution": "SEMED",
                "minAttendancePercent": 75,
                "trainerOrTeam": "Equipe",
                "firstMeeting": {
                    "meetingDate": "2026-06-10",
                    "topic": "Futuro",
                    "workloadHours": 2,
                    "workloadMinutes": 0,
                },
            },
        )
        fid = created["id"]
        m_id = created["firstMeeting"]["id"]
        ContinuingEducationService.link_participants(fid, actor, ["u-1"])

        # Apenas encontro futuro sem chamada -> Em andamento
        rep = ContinuingEducationReportService.professionals_report(fid, actor, reference_date=ref_today)
        assert rep["items"][0]["situation"] == "em_andamento"
        assert rep["items"][0]["pendingCount"] == 0

        # Remove o único encontro -> Sem encontros
        ContinuingEducationService.delete_meeting(fid, m_id, actor)
        rep_empty = ContinuingEducationReportService.professionals_report(fid, actor, reference_date=ref_today)
        assert rep_empty["items"][0]["situation"] == "sem_encontros"


def test_reports_owner_and_city_scope_isolation(report_app):
    _seed()
    db.session.add(
        User(id="u-super", name="Admin Global", email="admin@afirme.com.br", role=RoleEnum.ADMIN, city_id=None)
    )
    db.session.commit()

    prof = {"id": "u-1", "role": "professor"}
    diretor = {"id": "u-2", "role": "diretor"}
    coordenador = {"id": "u-3", "role": "coordenador"}
    tecadm = {"id": "u-adm", "role": "tecadm"}
    admin = {"id": "u-super", "role": "admin"}
    ref_today = date(2026, 5, 20)

    with patch(
        "app.continuing_education.services.get_current_tenant_context",
        return_value=_tenant_ctx("city-a"),
    ):
        f_prof = ContinuingEducationService.create_formation(
            prof,
            {
                "title": "Relatório Prof",
                "institution": "SEMED",
                "minAttendancePercent": 75,
                "trainerOrTeam": "Equipe",
                "firstMeeting": {
                    "meetingDate": "2026-05-10",
                    "topic": "Encontro Prof",
                    "workloadHours": 2,
                    "workloadMinutes": 0,
                },
            },
        )
        f_dir = ContinuingEducationService.create_formation(
            diretor,
            {
                "title": "Relatório Diretor",
                "institution": "SEMED",
                "minAttendancePercent": 75,
                "trainerOrTeam": "Equipe",
                "firstMeeting": {
                    "meetingDate": "2026-05-10",
                    "topic": "Encontro Diretor",
                    "workloadHours": 2,
                    "workloadMinutes": 0,
                },
            },
        )

        # Professor acessa relatórios da própria formação
        assert ContinuingEducationReportService.professionals_report(f_prof["id"], prof, reference_date=ref_today)["formation"]["id"] == f_prof["id"]
        assert ContinuingEducationReportService.meetings_report(f_prof["id"], prof)["formation"]["id"] == f_prof["id"]
        assert ContinuingEducationReportService.print_report(f_prof["id"], prof, reference_date=ref_today)["formation"]["id"] == f_prof["id"]
        xlsx_bytes, _ = ContinuingEducationReportService.export_excel(f_prof["id"], prof, reference_date=ref_today)
        assert len(xlsx_bytes) > 0

        # Professor recebe 404 (NotFoundError) em todos os relatórios da formação do diretor
        for fn in [
            lambda: ContinuingEducationReportService.professionals_report(f_dir["id"], prof, reference_date=ref_today),
            lambda: ContinuingEducationReportService.meetings_report(f_dir["id"], prof),
            lambda: ContinuingEducationReportService.print_report(f_dir["id"], prof, reference_date=ref_today),
            lambda: ContinuingEducationReportService.export_excel(f_dir["id"], prof, reference_date=ref_today),
        ]:
            with pytest.raises(NotFoundError) as exc_info:
                fn()
            assert str(exc_info.value) == "Formação não encontrada."

        # Diretor e coordenador também não acessam relatórios da formação do professor
        for other in (diretor, coordenador):
            with pytest.raises(NotFoundError):
                ContinuingEducationReportService.professionals_report(f_prof["id"], other, reference_date=ref_today)
            with pytest.raises(NotFoundError):
                ContinuingEducationReportService.meetings_report(f_prof["id"], other)

        # tecadm e admin acessam relatórios de qualquer formação da cidade A
        for city_actor in (tecadm, admin):
            assert ContinuingEducationReportService.professionals_report(f_prof["id"], city_actor, reference_date=ref_today)["formation"]["id"] == f_prof["id"]
            assert ContinuingEducationReportService.professionals_report(f_dir["id"], city_actor, reference_date=ref_today)["formation"]["id"] == f_dir["id"]
            assert ContinuingEducationReportService.meetings_report(f_prof["id"], city_actor)["formation"]["id"] == f_prof["id"]
            assert ContinuingEducationReportService.print_report(f_dir["id"], city_actor, reference_date=ref_today)["formation"]["id"] == f_dir["id"]
