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
            assert ContinuingEducationService.list_formations(actor) == []
            with pytest.raises(NotFoundError):
                ContinuingEducationService.get_formation(formation_id, actor)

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
        meetings = ContinuingEducationService.list_meetings(formation_id, actor)
        assert [m["id"] for m in meetings] == [m2["id"], first_meeting_id]

        # 4. Listagem de profissionais vinculáveis (somente professor/diretor/coordenador do city-a)
        profs = ContinuingEducationService.list_professionals(formation_id, actor, status="all")
        prof_ids = {p["userId"] for p in profs["items"]}
        assert prof_ids == {"user-prof-1", "user-dir-1", "user-coord-1"}
        assert "user-dir-other" not in prof_ids
        assert "user-aluno-1" not in prof_ids

        # Busca por nome
        filtered = ContinuingEducationService.list_professionals(formation_id, actor, search="bruno")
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
            ContinuingEducationService.delete_meeting(formation_id, first_meeting_id, actor)
        assert exc_info.value.payload["hasAttendance"] is True

        # Encontro sem chamada pode ser excluído e remove o CalendarEvent associado
        m2_cal_id = m2["calendarEventId"]
        ContinuingEducationService.delete_meeting(formation_id, m2["id"], actor)
        assert CalendarEvent.query.get(m2_cal_id) is None

        # 8. Painel (home) da formação
        dashboard = ContinuingEducationService.get_dashboard(formation_id, actor)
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


def _formation_payload(title: str, meeting_date: str = "2026-05-10"):
    return {
        "title": title,
        "institution": "SEMED Limoeiro",
        "minAttendancePercent": 75,
        "trainerOrTeam": "Equipe Pedagógica",
        "firstMeeting": {
            "meetingDate": meeting_date,
            "topic": f"Encontro inicial - {title}",
            "workloadHours": 2,
            "workloadMinutes": 0,
        },
    }


def test_owner_scope_isolation_and_city_scope_roles(ce_app):
    _seed_municipality_data()
    db.session.add_all(
        [
            User(
                id="user-prof-2",
                name="Carlos Professor B",
                email="carlos@escola.gov.br",
                role=RoleEnum.PROFESSOR,
                city_id="city-a",
            ),
            User(
                id="user-super-admin",
                name="Super Admin",
                email="super@afirme.com.br",
                role=RoleEnum.ADMIN,
                city_id=None,
            ),
        ]
    )
    db.session.commit()

    prof_a = {"id": "user-prof-1", "role": "professor"}
    prof_b = {"id": "user-prof-2", "role": "professor"}
    diretor = {"id": "user-dir-1", "role": "diretor"}
    coordenador = {"id": "user-coord-1", "role": "coordenador"}
    tecadm = {"id": "user-admin", "role": "tecadm"}
    admin = {"id": "user-super-admin", "role": "admin"}
    dir_city_b = {"id": "user-dir-other", "role": "diretor"}

    with patch(
        "app.continuing_education.services.get_current_tenant_context",
        return_value=_tenant_ctx("city-a"),
    ):
        f_prof_a = ContinuingEducationService.create_formation(prof_a, _formation_payload("Formação Prof A"))
        f_prof_b = ContinuingEducationService.create_formation(prof_b, _formation_payload("Formação Prof B"))
        f_dir = ContinuingEducationService.create_formation(diretor, _formation_payload("Formação Diretor"))
        f_coord = ContinuingEducationService.create_formation(coordenador, _formation_payload("Formação Coord"))

        # createdByName preenchido no to_dict
        assert f_prof_a["createdBy"] == "user-prof-1"
        assert f_prof_a["createdByName"] == "Ana Paula Professora"
        assert f_dir["createdByName"] == "Bruno Diretor"

    # Formação na cidade B
    with patch(
        "app.continuing_education.services.get_current_tenant_context",
        return_value=_tenant_ctx("city-b"),
    ):
        f_city_b = ContinuingEducationService.create_formation(
            dir_city_b, _formation_payload("Formação Cidade B")
        )

    with patch(
        "app.continuing_education.services.get_current_tenant_context",
        return_value=_tenant_ctx("city-a"),
    ):
        # Escopo do dono: cada papel de dono lista somente as formações que criou
        list_prof_a = ContinuingEducationService.list_formations(prof_a)
        assert [f["id"] for f in list_prof_a] == [f_prof_a["id"]]
        assert list_prof_a[0]["createdByName"] == "Ana Paula Professora"

        assert [f["id"] for f in ContinuingEducationService.list_formations(prof_b)] == [f_prof_b["id"]]
        assert [f["id"] for f in ContinuingEducationService.list_formations(diretor)] == [f_dir["id"]]
        assert [f["id"] for f in ContinuingEducationService.list_formations(coordenador)] == [f_coord["id"]]

        # Escopo de cidade: tecadm e admin veem todas da cidade A, mas nunca a da cidade B
        expected_city_a_ids = {f_prof_a["id"], f_prof_b["id"], f_dir["id"], f_coord["id"]}
        tecadm_list = ContinuingEducationService.list_formations(tecadm)
        assert {f["id"] for f in tecadm_list} == expected_city_a_ids
        assert f_city_b["id"] not in {f["id"] for f in tecadm_list}
        assert {f["createdByName"] for f in tecadm_list} == {
            "Ana Paula Professora",
            "Carlos Professor B",
            "Bruno Diretor",
            "Carla Coordenadora",
        }

        admin_list = ContinuingEducationService.list_formations(admin)
        assert {f["id"] for f in admin_list} == expected_city_a_ids

        # Professor A opera completamente a própria formação
        fid_a = f_prof_a["id"]
        m_a = f_prof_a["firstMeeting"]["id"]
        updated_a = ContinuingEducationService.update_formation(fid_a, prof_a, {"title": "Formação Prof A Editada"})
        assert updated_a["title"] == "Formação Prof A Editada"
        assert ContinuingEducationService.get_formation(fid_a, prof_a)["title"] == "Formação Prof A Editada"
        assert ContinuingEducationService.get_dashboard(fid_a, prof_a)["formation"]["id"] == fid_a
        m_extra = ContinuingEducationService.create_meeting(
            fid_a,
            prof_a,
            {"meetingDate": "2026-05-12", "topic": "Extra", "workloadHours": 1, "workloadMinutes": 0},
        )
        assert len(ContinuingEducationService.list_meetings(fid_a, prof_a)) == 2
        ContinuingEducationService.update_meeting(fid_a, m_extra["id"], prof_a, {"topic": "Extra Editado"})
        ContinuingEducationService.delete_meeting(fid_a, m_extra["id"], prof_a)
        ContinuingEducationService.link_participants(fid_a, prof_a, ["user-prof-1"])
        ContinuingEducationService.set_attendance(fid_a, m_a, "user-prof-1", prof_a, {"status": "presente"})
        assert len(ContinuingEducationService.get_meeting_attendance(fid_a, m_a, prof_a)["items"]) == 1
        assert ContinuingEducationService.get_attendance_sheet(fid_a, m_a, prof_a)["totalParticipants"] == 1

        # Professor A NÃO pode acessar nem operar formação de outro usuário (ex.: Diretor) na mesma cidade
        fid_dir = f_dir["id"]
        m_dir = f_dir["firstMeeting"]["id"]
        for fn in [
            lambda: ContinuingEducationService.get_formation(fid_dir, prof_a),
            lambda: ContinuingEducationService.update_formation(fid_dir, prof_a, {"title": "Hack"}),
            lambda: ContinuingEducationService.delete_formation(fid_dir, prof_a),
            lambda: ContinuingEducationService.get_dashboard(fid_dir, prof_a),
            lambda: ContinuingEducationService.list_meetings(fid_dir, prof_a),
            lambda: ContinuingEducationService.create_meeting(
                fid_dir, prof_a, {"meetingDate": "2026-05-20", "workloadHours": 1}
            ),
            lambda: ContinuingEducationService.update_meeting(fid_dir, m_dir, prof_a, {"topic": "Hack"}),
            lambda: ContinuingEducationService.delete_meeting(fid_dir, m_dir, prof_a),
            lambda: ContinuingEducationService.list_professionals(fid_dir, prof_a),
            lambda: ContinuingEducationService.link_participants(fid_dir, prof_a, ["user-prof-1"]),
            lambda: ContinuingEducationService.link_participants_batch(fid_dir, prof_a, {"status": "unlinked"}),
            lambda: ContinuingEducationService.unlink_participant(fid_dir, "user-prof-1", prof_a),
            lambda: ContinuingEducationService.get_meeting_attendance(fid_dir, m_dir, prof_a),
            lambda: ContinuingEducationService.set_attendance(
                fid_dir, m_dir, "user-prof-1", prof_a, {"status": "presente"}
            ),
            lambda: ContinuingEducationService.batch_set_attendance(
                fid_dir, m_dir, prof_a, {"status": "presente"}
            ),
            lambda: ContinuingEducationService.get_attendance_sheet(fid_dir, m_dir, prof_a),
        ]:
            with pytest.raises(NotFoundError) as exc_info:
                fn()
            assert str(exc_info.value) == "Formação não encontrada."

        # Diretor e coordenador também não acessam formação de outro usuário
        for other_actor in (diretor, coordenador):
            with pytest.raises(NotFoundError) as exc_info:
                ContinuingEducationService.get_formation(fid_a, other_actor)
            assert str(exc_info.value) == "Formação não encontrada."

        # tecadm e admin conseguem acessar e excluir formação de outro usuário na cidade A
        assert ContinuingEducationService.get_formation(fid_dir, tecadm)["id"] == fid_dir
        assert ContinuingEducationService.get_formation(fid_dir, admin)["id"] == fid_dir
        # Professor A exclui formação sem chamada que ele próprio criou
        f_prof_a_deletable = ContinuingEducationService.create_formation(
            prof_a, _formation_payload("Deletável Prof A")
        )
        ContinuingEducationService.delete_formation(f_prof_a_deletable["id"], prof_a)
        with pytest.raises(NotFoundError):
            ContinuingEducationService.get_formation(f_prof_a_deletable["id"], prof_a)


def test_http_routes_isolation_and_role_guards(ce_app):
    from flask import g
    from flask_jwt_extended import JWTManager, create_access_token
    import jwt as pyjwt
    from app.continuing_education.certificate_routes import certificate_bp
    from app.continuing_education.routes import bp

    ce_app.config["JWT_SECRET_KEY"] = "test-secret-key"
    JWTManager(ce_app)
    ce_app.register_blueprint(bp)
    ce_app.register_blueprint(certificate_bp)

    _seed_municipality_data()
    db.session.add(
        User(
            id="user-super-admin",
            name="Super Admin",
            email="super@afirme.com.br",
            role=RoleEnum.ADMIN,
            city_id=None,
        )
    )
    db.session.commit()

    def _headers_for(user_id: str) -> dict:
        token = create_access_token(identity=user_id)
        return {"Authorization": f"Bearer {token}"}

    # Criar formação como Diretor na cidade A
    diretor = {"id": "user-dir-1", "role": "diretor"}
    with patch(
        "app.continuing_education.services.get_current_tenant_context",
        return_value=_tenant_ctx("city-a"),
    ):
        f_dir = ContinuingEducationService.create_formation(diretor, _formation_payload("Formação Diretor HTTP"))
        fid = f_dir["id"]
        mid = f_dir["firstMeeting"]["id"]

    active_ctx = {"value": SimpleNamespace(city_id="city-a", has_tenant_context=True, is_admin=False, user_id="u", user_role="professor", schema="city_city-a")}

    @ce_app.before_request
    def _inject_tenant_ctx():
        g.tenant_context = active_ctx["value"]

    client = ce_app.test_client()

    with patch("app.decorators.role_required.SECRET_KEY", "test-secret-key"):
        # 1. Professor A acessando formação do Diretor recebe 404 em todas as rotas/sub-rotas
        prof_headers = _headers_for("user-prof-1")
        checks = [
            ("GET", f"/continuing-education/formations/{fid}", None),
            ("PATCH", f"/continuing-education/formations/{fid}", {"title": "Hack"}),
            ("DELETE", f"/continuing-education/formations/{fid}", None),
            ("GET", f"/continuing-education/formations/{fid}/dashboard", None),
            ("GET", f"/continuing-education/formations/{fid}/meetings", None),
            ("POST", f"/continuing-education/formations/{fid}/meetings", {"meetingDate": "2026-06-01", "workloadHours": 1}),
            ("PATCH", f"/continuing-education/formations/{fid}/meetings/{mid}", {"topic": "Hack"}),
            ("DELETE", f"/continuing-education/formations/{fid}/meetings/{mid}", None),
            ("GET", f"/continuing-education/formations/{fid}/professionals", None),
            ("POST", f"/continuing-education/formations/{fid}/participants", {"userIds": ["user-prof-1"]}),
            ("POST", f"/continuing-education/formations/{fid}/participants/batch", {"status": "unlinked"}),
            ("DELETE", f"/continuing-education/formations/{fid}/participants/user-prof-1", None),
            ("GET", f"/continuing-education/formations/{fid}/meetings/{mid}/attendance", None),
            ("PUT", f"/continuing-education/formations/{fid}/meetings/{mid}/attendance/user-prof-1", {"status": "presente"}),
            ("POST", f"/continuing-education/formations/{fid}/meetings/{mid}/attendance/batch", {"status": "presente"}),
            ("GET", f"/continuing-education/formations/{fid}/meetings/{mid}/attendance-sheet", None),
            ("GET", f"/continuing-education/formations/{fid}/reports/professionals", None),
            ("GET", f"/continuing-education/formations/{fid}/reports/meetings", None),
            ("GET", f"/continuing-education/formations/{fid}/reports/print", None),
            ("GET", f"/continuing-education/formations/{fid}/reports/export.xlsx", None),
            ("GET", f"/continuing-education/formations/{fid}/certificate", None),
            ("GET", f"/continuing-education/formations/{fid}/certificate/files/front/content", None),
            ("DELETE", f"/continuing-education/formations/{fid}/certificate/files/front", None),
            ("PUT", f"/continuing-education/formations/{fid}/certificate/fields", {"fields": {"front": []}}),
            ("POST", f"/continuing-education/formations/{fid}/certificate/preview", {}),
            ("POST", f"/continuing-education/formations/{fid}/certificates", {"userId": "user-prof-1"}),
            ("POST", f"/continuing-education/formations/{fid}/certificates/batch", {"userIds": ["user-prof-1"]}),
        ]
        for method, url, body in checks:
            resp = client.open(url, method=method, headers=prof_headers, json=body)
            assert resp.status_code == 404, f"{method} {url} retornou {resp.status_code}: {resp.get_data(as_text=True)}"
            assert resp.get_json()["erro"] == "Formação não encontrada."

        # 2. Admin COM contexto da cidade A vê todas as formações da cidade A
        active_ctx["value"] = SimpleNamespace(
            city_id="city-a",
            has_tenant_context=True,
            is_admin=True,
            user_id="user-super-admin",
            user_role="admin",
            schema="city_city-a",
        )
        admin_headers = _headers_for("user-super-admin")
        resp_admin_ok = client.get("/continuing-education/formations", headers=admin_headers)
        assert resp_admin_ok.status_code == 200
        assert [f["id"] for f in resp_admin_ok.get_json()["data"]] == [fid]

        # 3. Admin SEM contexto de cidade continua recebendo 403 pelo requires_city_context
        active_ctx["value"] = SimpleNamespace(
            city_id=None,
            has_tenant_context=False,
            is_admin=True,
            user_id="user-super-admin",
            user_role="admin",
            schema="public",
        )
        resp_admin_no_city = client.get("/continuing-education/formations", headers=admin_headers)
        assert resp_admin_no_city.status_code == 403

        # 4. Aluno continua recebendo 403 pelo role_required
        active_ctx["value"] = SimpleNamespace(
            city_id="city-a",
            has_tenant_context=True,
            is_admin=False,
            user_id="user-aluno-1",
            user_role="aluno",
            schema="city_city-a",
        )
        aluno_headers = _headers_for("user-aluno-1")
        resp_aluno = client.get("/continuing-education/formations", headers=aluno_headers)
        assert resp_aluno.status_code == 403
