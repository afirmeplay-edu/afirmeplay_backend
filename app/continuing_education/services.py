# -*- coding: utf-8 -*-
"""Camada de serviços do módulo Formação Continuada."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from app import db
from app.continuing_education.certificate_storage import delete_objects_best_effort
from app.continuing_education.calendar_sync import (
    delete_meeting_calendar_event,
    sync_formation_calendar_events,
    sync_meeting_calendar_event,
)
from app.continuing_education.models import (
    PRESENT_ATTENDANCE_STATUSES,
    RECORDED_ATTENDANCE_STATUSES,
    VALID_ATTENDANCE_STATUSES,
    VALID_PARTICIPANT_ROLES,
    ContinuingEducationAttendance,
    ContinuingEducationCertificate,
    ContinuingEducationCertificateFile,
    ContinuingEducationFormation,
    ContinuingEducationMeeting,
    ContinuingEducationParticipant,
    format_workload,
)
from app.models.city import City
from app.models.manager import Manager
from app.models.school import School
from app.models.schoolTeacher import SchoolTeacher
from app.models.teacher import Teacher
from app.models.user import RoleEnum, User
from app.utils.tenant_middleware import get_current_tenant_context


ROLE_LABELS = {
    "professor": "Professor(a)",
    "diretor": "Diretor(a)",
    "coordenador": "Coordenador(a)",
}

CITY_SCOPE_ROLES = frozenset({"admin", "tecadm"})
OWNER_SCOPE_ROLES = frozenset({"professor", "diretor", "coordenador"})


class ValidationError(ValueError):
    """Erro de validação de dados (HTTP 400)."""


class NotFoundError(LookupError):
    """Recurso não encontrado no tenant atual (HTTP 404)."""


class ConflictError(Exception):
    """Conflito de regra de negócio (HTTP 409)."""

    def __init__(self, message: str, payload: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.message = message
        self.payload = payload or {}


def _pick(data: Dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in data:
            return data.get(key)
    return default


def _has_any(data: Dict[str, Any], *keys: str) -> bool:
    return any(key in data for key in keys)


def _require_city_id() -> str:
    ctx = get_current_tenant_context()
    city_id = getattr(ctx, "city_id", None) if ctx else None
    if not city_id:
        raise ValidationError("Contexto de município é obrigatório para acessar a Formação Continuada.")
    return str(city_id)


def _city_info(city_id: str) -> Dict[str, Any]:
    city = City.query.get(city_id)
    if not city:
        return {"id": city_id, "name": None, "state": None, "slug": None, "label": None}
    label = f"{city.name}/{city.state}" if city.name and city.state else city.name
    return {
        "id": str(city.id),
        "name": city.name,
        "state": city.state,
        "slug": city.slug,
        "label": label,
    }


def _extract_user_id(user: Dict[str, Any]) -> str:
    uid = (user or {}).get("id") or (user or {}).get("user_id")
    if not uid:
        raise ValidationError("Usuário autenticado inválido.")
    return str(uid)


def _extract_user_role(user_or_dict: Any) -> str:
    if isinstance(user_or_dict, dict):
        return str(user_or_dict.get("role") or "").lower()
    role = getattr(user_or_dict, "role", None)
    if hasattr(role, "value"):
        return str(role.value).lower()
    return str(role or "").lower()


def _is_city_scope_role(user: Any) -> bool:
    """Retorna True para papéis com escopo de cidade (admin, tecadm) e False para escopo de dono."""
    return _extract_user_role(user) in CITY_SCOPE_ROLES


def _owner_filter_user_id(user: Dict[str, Any]) -> Optional[str]:
    """
    Retorna None quando o usuário tem escopo de cidade (admin, tecadm).
    Para papéis de dono (professor, diretor, coordenador) — e fail-closed para qualquer
    outro papel — retorna o user_id que deve coincidir com created_by.
    """
    if user is None:
        raise ValidationError("Usuário autenticado inválido.")
    if _is_city_scope_role(user):
        return None
    return _extract_user_id(user)


def _apply_formation_scope(query, user: Dict[str, Any]):
    """Aplica filtro de created_by na query de formações quando o papel for de dono."""
    owner_uid = _owner_filter_user_id(user)
    if owner_uid is not None:
        query = query.filter(ContinuingEducationFormation.created_by == owner_uid)
    return query


def _parse_int(value: Any, field_name: str, *, min_val: Optional[int] = None, max_val: Optional[int] = None) -> int:
    if value is None or value == "":
        raise ValidationError(f"O campo '{field_name}' é obrigatório.")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"O campo '{field_name}' deve ser um número inteiro.") from exc
    if min_val is not None and parsed < min_val:
        raise ValidationError(f"O campo '{field_name}' deve ser maior ou igual a {min_val}.")
    if max_val is not None and parsed > max_val:
        raise ValidationError(f"O campo '{field_name}' deve ser menor ou igual a {max_val}.")
    return parsed


def _parse_date(value: Any, field_name: str = "meetingDate") -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    raw = str(value or "").strip()
    if not raw:
        raise ValidationError(f"O campo '{field_name}' é obrigatório.")
    try:
        if "T" in raw:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValidationError(f"Data inválida em '{field_name}'. Use o formato YYYY-MM-DD.") from exc


def _parse_workload(data: Dict[str, Any]) -> Tuple[int, int, int]:
    raw_hours = _pick(data, "workloadHours", "workload_hours", default=0)
    raw_minutes = _pick(data, "workloadMinutes", "workload_minutes", default=0)
    hours = _parse_int(0 if raw_hours is None or raw_hours == "" else raw_hours, "workloadHours", min_val=0)
    minutes = _parse_int(0 if raw_minutes is None or raw_minutes == "" else raw_minutes, "workloadMinutes", min_val=0, max_val=59)
    total = hours * 60 + minutes
    if total <= 0:
        raise ValidationError("A carga horária do encontro deve ser maior que zero.")
    return hours, minutes, total


def _clean_required_str(value: Any, field_name: str, max_len: int = 255) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValidationError(f"O campo '{field_name}' é obrigatório.")
    if len(text) > max_len:
        raise ValidationError(f"O campo '{field_name}' excede o limite de {max_len} caracteres.")
    return text


def _clean_optional_str(value: Any, field_name: str, max_len: int = 255) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > max_len:
        raise ValidationError(f"O campo '{field_name}' excede o limite de {max_len} caracteres.")
    return text


def _get_formation_or_404(
    formation_id: str,
    city_id: Optional[str] = None,
    user: Optional[Dict[str, Any]] = None,
) -> ContinuingEducationFormation:
    cid = city_id or _require_city_id()
    query = ContinuingEducationFormation.query.filter_by(
        id=str(formation_id),
        municipality_id=cid,
    )
    query = _apply_formation_scope(query, user)
    formation = query.first()
    if not formation:
        raise NotFoundError("Formação não encontrada.")
    return formation


def _get_meeting_or_404(
    formation_id: str,
    meeting_id: str,
    city_id: Optional[str] = None,
    user: Optional[Dict[str, Any]] = None,
) -> Tuple[ContinuingEducationFormation, ContinuingEducationMeeting]:
    formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)
    meeting = ContinuingEducationMeeting.query.filter_by(
        id=str(meeting_id),
        formation_id=formation.id,
    ).first()
    if not meeting:
        raise NotFoundError("Encontro não encontrado nesta formação.")
    return formation, meeting


def _build_meeting_attendance_summary(
    meeting: ContinuingEducationMeeting,
    participant_ids: Set[str],
    attendances: List[ContinuingEducationAttendance],
) -> Dict[str, Any]:
    by_user = {str(a.user_id): a for a in attendances if str(a.user_id) in participant_ids}
    counts = {"pendente": 0, "falta": 0, "presente": 0, "parcial": 0}
    completed_minutes = 0

    for uid in participant_ids:
        rec = by_user.get(uid)
        status = rec.status if rec else "pendente"
        counts[status] = counts.get(status, 0) + 1
        if rec and status in PRESENT_ATTENDANCE_STATUSES:
            completed_minutes += int(rec.attended_minutes or 0)

    has_recorded = any(
        a.status in RECORDED_ATTENDANCE_STATUSES
        for a in attendances
    )
    linked_count = len(participant_ids)
    present_count = counts["presente"] + counts["parcial"]
    rate = round((present_count / linked_count) * 100, 1) if linked_count > 0 else 0.0

    return {
        "hasAttendance": has_recorded,
        "linkedCount": linked_count,
        "presentCount": present_count,
        "absentCount": counts["falta"],
        "partialCount": counts["parcial"],
        "pendingCount": counts["pendente"],
        "completedMinutes": completed_minutes,
        "expectedMinutes": linked_count * int(meeting.total_minutes or 0),
        "participationRatePercent": rate,
    }


def _collect_municipality_professionals(city_id: str) -> Dict[str, Dict[str, Any]]:
    """
    Retorna todos os professores, diretores e coordenadores cadastrados no município atual,
    indexados por user_id.
    """
    schools = School.query.all()
    school_by_id = {str(s.id): s.name for s in schools if s and s.id}
    tenant_school_ids = set(school_by_id.keys())

    professionals: Dict[str, Dict[str, Any]] = {}

    # 1) Professores do schema tenant
    teachers = Teacher.query.all()
    teacher_user_ids = [str(t.user_id) for t in teachers if t.user_id]
    teacher_school_links = SchoolTeacher.query.all()
    schools_by_teacher: Dict[str, Set[str]] = defaultdict(set)
    for link in teacher_school_links:
        if link.teacher_id and link.school_id:
            sname = school_by_id.get(str(link.school_id))
            if sname:
                schools_by_teacher[str(link.teacher_id)].add(sname)

    teacher_users = (
        {str(u.id): u for u in User.query.filter(User.id.in_(teacher_user_ids)).all()}
        if teacher_user_ids
        else {}
    )
    for teacher in teachers:
        if not teacher.user_id:
            continue
        uid = str(teacher.user_id)
        user = teacher_users.get(uid)
        if not user:
            continue
        role = _extract_user_role(user)
        if role not in VALID_PARTICIPANT_ROLES:
            role = "professor"
        professionals[uid] = {
            "userId": uid,
            "name": (user.name or teacher.name or "").strip(),
            "email": user.email,
            "role": role,
            "roleLabel": ROLE_LABELS.get(role, role),
            "schoolNames": sorted(schools_by_teacher.get(str(teacher.id), set())),
        }

    # 2) Diretores e Coordenadores vinculados ao município (via public.manager e public.users)
    manager_roles = (RoleEnum.DIRETOR, RoleEnum.COORDENADOR)
    manager_users = User.query.filter(User.role.in_(manager_roles)).all()
    manager_user_ids = [str(u.id) for u in manager_users]
    managers_by_uid: Dict[str, Manager] = {}
    if manager_user_ids:
        for m in Manager.query.filter(Manager.user_id.in_(manager_user_ids)).all():
            if m.user_id:
                managers_by_uid[str(m.user_id)] = m

    for user in manager_users:
        uid = str(user.id)
        manager = managers_by_uid.get(uid)
        user_city = str(user.city_id) if getattr(user, "city_id", None) else None
        mgr_city = str(manager.city_id) if manager and getattr(manager, "city_id", None) else None
        mgr_school_id = str(manager.school_id) if manager and getattr(manager, "school_id", None) else None

        belongs_to_city = (
            (mgr_school_id is not None and mgr_school_id in tenant_school_ids)
            or (user_city == city_id)
            or (mgr_city == city_id)
        )
        if not belongs_to_city:
            continue

        role = _extract_user_role(user)
        school_names = []
        if mgr_school_id and mgr_school_id in school_by_id:
            school_names.append(school_by_id[mgr_school_id])

        if uid in professionals:
            merged_schools = sorted(set(professionals[uid]["schoolNames"]) | set(school_names))
            professionals[uid]["schoolNames"] = merged_schools
        else:
            professionals[uid] = {
                "userId": uid,
                "name": (user.name or (manager.name if manager else "") or "").strip(),
                "email": user.email,
                "role": role,
                "roleLabel": ROLE_LABELS.get(role, role),
                "schoolNames": school_names,
            }

    return professionals


class ContinuingEducationService:
    # ------------------------------------------------------------------
    # 1. Formações (Cards 1.1, 1.2, 1.4, 1.5)
    # ------------------------------------------------------------------

    @staticmethod
    def list_formations(user: Dict[str, Any]) -> List[Dict[str, Any]]:
        city_id = _require_city_id()
        city_payload = _city_info(city_id)
        query = ContinuingEducationFormation.query.filter_by(municipality_id=city_id)
        query = _apply_formation_scope(query, user)
        formations = query.order_by(ContinuingEducationFormation.created_at.desc()).all()
        creator_ids = list({str(f.created_by) for f in formations if f.created_by})
        creator_names = (
            {str(u.id): u.name for u in User.query.filter(User.id.in_(creator_ids)).all()}
            if creator_ids
            else {}
        )
        return [
            f.to_dict(
                city_info=city_payload,
                include_counts=True,
                created_by_name=creator_names.get(str(f.created_by)),
            )
            for f in formations
        ]

    @staticmethod
    def get_formation(formation_id: str, user: Dict[str, Any]) -> Dict[str, Any]:
        city_id = _require_city_id()
        formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)
        return formation.to_dict(city_info=_city_info(city_id), include_counts=True)

    @staticmethod
    def create_formation(user: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise ValidationError("Corpo da requisição inválido.")

        city_id = _require_city_id()
        actor_uid = _extract_user_id(user)
        actor_role = _extract_user_role(user)

        title = _clean_required_str(_pick(data, "title", "theme"), "title")
        institution = _clean_required_str(_pick(data, "institution"), "institution")
        trainer_or_team = _clean_required_str(
            _pick(data, "trainerOrTeam", "trainer_or_team", "trainer"),
            "trainerOrTeam",
        )
        raw_min_att = _pick(data, "minAttendancePercent", "min_attendance_percent", default=75)
        min_attendance_percent = _parse_int(raw_min_att, "minAttendancePercent", min_val=0, max_val=100)
        secretary_name = _clean_optional_str(_pick(data, "secretaryName", "secretary_name"), "secretaryName")
        secretary_role = _clean_optional_str(_pick(data, "secretaryRole", "secretary_role"), "secretaryRole")

        first_meeting_data = _pick(data, "firstMeeting", "first_meeting")
        if not isinstance(first_meeting_data, dict):
            raise ValidationError("É obrigatório informar os dados do primeiro encontro ('firstMeeting').")

        meeting_date = _parse_date(
            _pick(first_meeting_data, "meetingDate", "meeting_date", "date"),
            "firstMeeting.meetingDate",
        )
        meeting_topic = _clean_optional_str(
            _pick(first_meeting_data, "topic", "theme"),
            "firstMeeting.topic",
        )
        hours, minutes, total_minutes = _parse_workload(first_meeting_data)

        formation = ContinuingEducationFormation(
            municipality_id=city_id,
            title=title,
            institution=institution,
            min_attendance_percent=min_attendance_percent,
            secretary_name=secretary_name,
            secretary_role=secretary_role,
            trainer_or_team=trainer_or_team,
            created_by=actor_uid,
        )
        db.session.add(formation)
        db.session.flush()

        first_meeting = ContinuingEducationMeeting(
            formation_id=formation.id,
            meeting_date=meeting_date,
            topic=meeting_topic,
            workload_hours=hours,
            workload_minutes=minutes,
            total_minutes=total_minutes,
            created_by=actor_uid,
        )
        db.session.add(first_meeting)
        db.session.flush()

        sync_meeting_calendar_event(
            formation,
            first_meeting,
            actor_user_id=actor_uid,
            actor_role=actor_role,
            participants=[],
        )

        db.session.commit()

        result = formation.to_dict(city_info=_city_info(city_id), include_counts=True)
        result["firstMeeting"] = first_meeting.to_dict(
            attendance_summary=_build_meeting_attendance_summary(first_meeting, set(), [])
        )
        return result

    @staticmethod
    def update_formation(formation_id: str, user: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(data, dict) or not data:
            raise ValidationError("Corpo da requisição inválido.")

        city_id = _require_city_id()
        actor_uid = _extract_user_id(user)
        actor_role = _extract_user_role(user)
        formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)

        calendar_dirty = False
        if _has_any(data, "title", "theme"):
            formation.title = _clean_required_str(_pick(data, "title", "theme"), "title")
            calendar_dirty = True
        if _has_any(data, "institution"):
            formation.institution = _clean_required_str(_pick(data, "institution"), "institution")
            calendar_dirty = True
        if _has_any(data, "trainerOrTeam", "trainer_or_team", "trainer"):
            formation.trainer_or_team = _clean_required_str(
                _pick(data, "trainerOrTeam", "trainer_or_team", "trainer"),
                "trainerOrTeam",
            )
            calendar_dirty = True
        if _has_any(data, "minAttendancePercent", "min_attendance_percent"):
            formation.min_attendance_percent = _parse_int(
                _pick(data, "minAttendancePercent", "min_attendance_percent"),
                "minAttendancePercent",
                min_val=0,
                max_val=100,
            )
        if _has_any(data, "secretaryName", "secretary_name"):
            formation.secretary_name = _clean_optional_str(
                _pick(data, "secretaryName", "secretary_name"),
                "secretaryName",
            )
        if _has_any(data, "secretaryRole", "secretary_role"):
            formation.secretary_role = _clean_optional_str(
                _pick(data, "secretaryRole", "secretary_role"),
                "secretaryRole",
            )

        if calendar_dirty:
            sync_formation_calendar_events(
                formation,
                actor_user_id=actor_uid,
                actor_role=actor_role,
            )

        db.session.commit()
        return formation.to_dict(city_info=_city_info(city_id), include_counts=True)

    @staticmethod
    def delete_formation(formation_id: str, user: Dict[str, Any]) -> None:
        city_id = _require_city_id()
        formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)

        certificate_count = ContinuingEducationCertificate.query.filter_by(
            formation_id=formation.id
        ).count()
        if certificate_count > 0:
            raise ConflictError(
                "Não é possível excluir uma formação que já possui certificados emitidos (inclusive revogados).",
                payload={"hasCertificates": True, "certificateCount": certificate_count},
            )

        meeting_ids = [m.id for m in (formation.meetings or [])]
        if meeting_ids:
            recorded_count = ContinuingEducationAttendance.query.filter(
                ContinuingEducationAttendance.meeting_id.in_(meeting_ids),
                ContinuingEducationAttendance.status.in_(list(RECORDED_ATTENDANCE_STATUSES)),
            ).count()
            if recorded_count > 0:
                raise ConflictError(
                    "Não é possível excluir uma formação que já possui chamadas registradas.",
                    payload={"hasAttendance": True, "attendanceCount": recorded_count},
                )

        for meeting in list(formation.meetings or []):
            delete_meeting_calendar_event(meeting)

        file_objects = [
            (f.minio_bucket, f.minio_object_name)
            for f in ContinuingEducationCertificateFile.query.filter_by(formation_id=formation.id).all()
        ]
        ContinuingEducationCertificateFile.query.filter_by(formation_id=formation.id).delete(
            synchronize_session=False
        )

        db.session.delete(formation)
        db.session.commit()

        # Limpeza best-effort dos arquivos do certificado no storage (após commit bem-sucedido).
        delete_objects_best_effort(file_objects)

    @staticmethod
    def get_dashboard(formation_id: str, user: Dict[str, Any]) -> Dict[str, Any]:
        city_id = _require_city_id()
        formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)

        meetings = (
            ContinuingEducationMeeting.query.filter_by(formation_id=formation.id)
            .order_by(ContinuingEducationMeeting.meeting_date.asc(), ContinuingEducationMeeting.created_at.asc())
            .all()
        )
        participants = ContinuingEducationParticipant.query.filter_by(
            formation_id=formation.id
        ).all()
        participant_ids = {str(p.user_id) for p in participants}
        linked_count = len(participant_ids)

        meeting_ids = [m.id for m in meetings]
        all_attendances = (
            ContinuingEducationAttendance.query.filter(
                ContinuingEducationAttendance.meeting_id.in_(meeting_ids)
            ).all()
            if meeting_ids
            else []
        )
        att_by_meeting: Dict[str, List[ContinuingEducationAttendance]] = defaultdict(list)
        for a in all_attendances:
            att_by_meeting[str(a.meeting_id)].append(a)

        calls_completed = 0
        total_expected_minutes = 0
        total_completed_minutes = 0
        total_pending_attendances = 0
        participation_by_meeting: List[Dict[str, Any]] = []

        for meeting in meetings:
            summary = _build_meeting_attendance_summary(
                meeting,
                participant_ids,
                att_by_meeting.get(str(meeting.id), []),
            )
            if summary["hasAttendance"]:
                calls_completed += 1
            total_expected_minutes += summary["expectedMinutes"]
            total_completed_minutes += summary["completedMinutes"]
            total_pending_attendances += summary["pendingCount"]

            participation_by_meeting.append(
                {
                    "meetingId": meeting.id,
                    "meetingDate": meeting.meeting_date.isoformat() if meeting.meeting_date else None,
                    "topic": meeting.topic,
                    "workloadFormatted": format_workload(meeting.total_minutes),
                    "totalMinutes": meeting.total_minutes,
                    "presentCount": summary["presentCount"],
                    "absentCount": summary["absentCount"],
                    "partialCount": summary["partialCount"],
                    "pendingCount": summary["pendingCount"],
                    "linkedCount": linked_count,
                    "participationRatePercent": summary["participationRatePercent"],
                    "hasAttendance": summary["hasAttendance"],
                }
            )

        total_meetings = len(meetings)
        attendance_rate_percent = (
            round((total_completed_minutes / total_expected_minutes) * 100, 1)
            if total_expected_minutes > 0
            else 0.0
        )

        return {
            "formation": formation.to_dict(city_info=_city_info(city_id), include_counts=True),
            "indicators": {
                "callsCompleted": calls_completed,
                "totalMeetings": total_meetings,
                "linkedProfessionalsCount": linked_count,
                "expectedMinutes": total_expected_minutes,
                "completedMinutes": total_completed_minutes,
                "expectedWorkloadFormatted": format_workload(total_expected_minutes),
                "completedWorkloadFormatted": format_workload(total_completed_minutes),
                "attendanceRatePercent": attendance_rate_percent,
            },
            "participationByMeeting": participation_by_meeting,
            "nextActions": {
                "needsProfessionalsLink": linked_count == 0,
                "pendingMeetingsCount": max(0, total_meetings - calls_completed),
                "pendingAttendancesCount": total_pending_attendances,
                "certificatesEnabled": True,
            },
        }

    # ------------------------------------------------------------------
    # 2. Calendário de Encontros (Card 1.3)
    # ------------------------------------------------------------------

    @staticmethod
    def list_meetings(formation_id: str, user: Dict[str, Any]) -> List[Dict[str, Any]]:
        city_id = _require_city_id()
        formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)

        meetings = (
            ContinuingEducationMeeting.query.filter_by(formation_id=formation.id)
            .order_by(ContinuingEducationMeeting.meeting_date.asc(), ContinuingEducationMeeting.created_at.asc())
            .all()
        )
        participant_ids = {
            str(p.user_id)
            for p in ContinuingEducationParticipant.query.filter_by(formation_id=formation.id).all()
        }
        meeting_ids = [m.id for m in meetings]
        all_attendances = (
            ContinuingEducationAttendance.query.filter(
                ContinuingEducationAttendance.meeting_id.in_(meeting_ids)
            ).all()
            if meeting_ids
            else []
        )
        att_by_meeting: Dict[str, List[ContinuingEducationAttendance]] = defaultdict(list)
        for a in all_attendances:
            att_by_meeting[str(a.meeting_id)].append(a)

        return [
            m.to_dict(
                attendance_summary=_build_meeting_attendance_summary(
                    m, participant_ids, att_by_meeting.get(str(m.id), [])
                )
            )
            for m in meetings
        ]

    @staticmethod
    def create_meeting(formation_id: str, user: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise ValidationError("Corpo da requisição inválido.")

        city_id = _require_city_id()
        actor_uid = _extract_user_id(user)
        actor_role = _extract_user_role(user)
        formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)

        meeting_date = _parse_date(_pick(data, "meetingDate", "meeting_date", "date"), "meetingDate")
        topic = _clean_optional_str(_pick(data, "topic", "theme"), "topic")
        hours, minutes, total_minutes = _parse_workload(data)

        meeting = ContinuingEducationMeeting(
            formation_id=formation.id,
            meeting_date=meeting_date,
            topic=topic,
            workload_hours=hours,
            workload_minutes=minutes,
            total_minutes=total_minutes,
            created_by=actor_uid,
        )
        db.session.add(meeting)
        db.session.flush()

        participants = ContinuingEducationParticipant.query.filter_by(formation_id=formation.id).all()
        sync_meeting_calendar_event(
            formation,
            meeting,
            actor_user_id=actor_uid,
            actor_role=actor_role,
            participants=participants,
        )

        db.session.commit()
        participant_ids = {str(p.user_id) for p in participants}
        return meeting.to_dict(
            attendance_summary=_build_meeting_attendance_summary(meeting, participant_ids, [])
        )

    @staticmethod
    def update_meeting(
        formation_id: str,
        meeting_id: str,
        user: Dict[str, Any],
        data: Dict[str, Any],
    ) -> Dict[str, Any]:
        if not isinstance(data, dict) or not data:
            raise ValidationError("Corpo da requisição inválido.")

        city_id = _require_city_id()
        actor_uid = _extract_user_id(user)
        actor_role = _extract_user_role(user)
        formation, meeting = _get_meeting_or_404(formation_id, meeting_id, city_id=city_id, user=user)

        if _has_any(data, "meetingDate", "meeting_date", "date"):
            meeting.meeting_date = _parse_date(
                _pick(data, "meetingDate", "meeting_date", "date"),
                "meetingDate",
            )
        if _has_any(data, "topic", "theme"):
            meeting.topic = _clean_optional_str(_pick(data, "topic", "theme"), "topic")

        workload_changed = _has_any(
            data, "workloadHours", "workload_hours", "workloadMinutes", "workload_minutes"
        )
        if workload_changed:
            merged_workload = {
                "workloadHours": _pick(data, "workloadHours", "workload_hours", default=meeting.workload_hours),
                "workloadMinutes": _pick(data, "workloadMinutes", "workload_minutes", default=meeting.workload_minutes),
            }
            hours, minutes, total_minutes = _parse_workload(merged_workload)
            meeting.workload_hours = hours
            meeting.workload_minutes = minutes
            meeting.total_minutes = total_minutes

            # Ajustar registros de frequência existentes para manter coerência com nova carga horária
            existing_attendances = ContinuingEducationAttendance.query.filter_by(
                meeting_id=meeting.id
            ).all()
            for att in existing_attendances:
                if att.status == "presente":
                    att.attended_minutes = total_minutes
                elif att.status == "parcial" and int(att.attended_minutes or 0) >= total_minutes:
                    att.status = "presente"
                    att.attended_minutes = total_minutes

        participants = ContinuingEducationParticipant.query.filter_by(formation_id=formation.id).all()
        sync_meeting_calendar_event(
            formation,
            meeting,
            actor_user_id=actor_uid,
            actor_role=actor_role,
            participants=participants,
        )

        db.session.commit()
        attendances = ContinuingEducationAttendance.query.filter_by(meeting_id=meeting.id).all()
        participant_ids = {str(p.user_id) for p in participants}
        return meeting.to_dict(
            attendance_summary=_build_meeting_attendance_summary(meeting, participant_ids, attendances)
        )

    @staticmethod
    def delete_meeting(formation_id: str, meeting_id: str, user: Dict[str, Any]) -> None:
        city_id = _require_city_id()
        _, meeting = _get_meeting_or_404(formation_id, meeting_id, city_id=city_id, user=user)

        recorded_count = ContinuingEducationAttendance.query.filter(
            ContinuingEducationAttendance.meeting_id == meeting.id,
            ContinuingEducationAttendance.status.in_(list(RECORDED_ATTENDANCE_STATUSES)),
        ).count()
        if recorded_count > 0:
            raise ConflictError(
                "Não é possível excluir este encontro pois já existe chamada registrada nele.",
                payload={"hasAttendance": True, "attendanceCount": recorded_count},
            )

        delete_meeting_calendar_event(meeting)
        db.session.delete(meeting)
        db.session.commit()

    # ------------------------------------------------------------------
    # 3. Vínculo de Profissionais (Cards 2.1 e 2.2)
    # ------------------------------------------------------------------

    @staticmethod
    def list_professionals(
        formation_id: str,
        user: Dict[str, Any],
        *,
        search: Optional[str] = None,
        status: str = "all",
    ) -> Dict[str, Any]:
        city_id = _require_city_id()
        formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)

        status_norm = (status or "all").strip().lower()
        if status_norm not in ("all", "linked", "unlinked"):
            raise ValidationError("Filtro 'status' inválido. Use 'all', 'linked' ou 'unlinked'.")

        professionals = _collect_municipality_professionals(city_id)
        linked_rows = ContinuingEducationParticipant.query.filter_by(formation_id=formation.id).all()
        linked_by_uid = {str(p.user_id): p for p in linked_rows}

        meeting_ids = [
            m.id for m in ContinuingEducationMeeting.query.filter_by(formation_id=formation.id).all()
        ]
        attendance_counts: Dict[str, int] = defaultdict(int)
        if meeting_ids:
            recorded_rows = ContinuingEducationAttendance.query.filter(
                ContinuingEducationAttendance.meeting_id.in_(meeting_ids),
                ContinuingEducationAttendance.status.in_(list(RECORDED_ATTENDANCE_STATUSES)),
            ).all()
            for r in recorded_rows:
                attendance_counts[str(r.user_id)] += 1

        search_norm = (search or "").strip().lower()

        items: List[Dict[str, Any]] = []
        total_linked = 0
        total_unlinked = 0

        for uid, info in professionals.items():
            is_linked = uid in linked_by_uid
            if is_linked:
                total_linked += 1
            else:
                total_unlinked += 1

            if status_norm == "linked" and not is_linked:
                continue
            if status_norm == "unlinked" and is_linked:
                continue
            if search_norm:
                name_match = search_norm in (info["name"] or "").lower()
                email_match = search_norm in (info["email"] or "").lower()
                if not name_match and not email_match:
                    continue

            att_count = attendance_counts.get(uid, 0)
            items.append(
                {
                    "userId": uid,
                    "name": info["name"],
                    "email": info["email"],
                    "role": info["role"],
                    "roleLabel": info["roleLabel"],
                    "schoolNames": info["schoolNames"],
                    "linked": is_linked,
                    "linkedAt": linked_by_uid[uid].created_at.isoformat()
                    if is_linked and linked_by_uid[uid].created_at
                    else None,
                    "hasAttendance": att_count > 0,
                    "attendanceCount": att_count,
                }
            )

        items.sort(key=lambda x: ((x["name"] or "").lower(), x["userId"]))

        return {
            "items": items,
            "counts": {
                "total": len(professionals),
                "linked": total_linked,
                "unlinked": total_unlinked,
                "filtered": len(items),
            },
        }

    @staticmethod
    def link_participants(
        formation_id: str,
        user: Dict[str, Any],
        user_ids: List[str],
    ) -> Dict[str, Any]:
        if not isinstance(user_ids, list) or not user_ids:
            raise ValidationError("Informe ao menos um profissional em 'userIds'.")

        city_id = _require_city_id()
        actor_uid = _extract_user_id(user)
        actor_role = _extract_user_role(user)
        formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)

        eligible = _collect_municipality_professionals(city_id)
        requested_uids = []
        seen = set()
        for raw_uid in user_ids:
            uid = str(raw_uid or "").strip()
            if uid and uid not in seen:
                seen.add(uid)
                requested_uids.append(uid)

        invalid = [uid for uid in requested_uids if uid not in eligible]
        if invalid:
            raise ValidationError(
                "Um ou mais profissionais não pertencem ao município atual ou não possuem perfil vinculável (professor, diretor ou coordenador)."
            )

        existing_uids = {
            str(p.user_id)
            for p in ContinuingEducationParticipant.query.filter_by(formation_id=formation.id).all()
        }

        added = 0
        already_linked = 0
        for uid in requested_uids:
            if uid in existing_uids:
                already_linked += 1
                continue
            db.session.add(
                ContinuingEducationParticipant(
                    formation_id=formation.id,
                    user_id=uid,
                    role_snapshot=eligible[uid]["role"],
                    linked_by=actor_uid,
                )
            )
            added += 1

        db.session.flush()
        if added > 0:
            sync_formation_calendar_events(
                formation,
                actor_user_id=actor_uid,
                actor_role=actor_role,
            )

        db.session.commit()
        return {
            "linked": added,
            "alreadyLinked": already_linked,
            "totalParticipants": len(existing_uids) + added,
        }

    @staticmethod
    def link_participants_batch(
        formation_id: str,
        user: Dict[str, Any],
        data: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Ação 'vincular todos os visíveis': aceita 'userIds' explícitos ou filtros ('search', 'status').
        """
        data = data or {}
        explicit_ids = _pick(data, "userIds", "user_ids")
        if isinstance(explicit_ids, list) and explicit_ids:
            return ContinuingEducationService.link_participants(formation_id, user, explicit_ids)

        search = _pick(data, "search")
        status = _pick(data, "status", default="unlinked")
        listing = ContinuingEducationService.list_professionals(
            formation_id,
            user,
            search=search,
            status=status,
        )
        unlinked_ids = [item["userId"] for item in listing["items"] if not item["linked"]]
        if not unlinked_ids:
            return {
                "linked": 0,
                "alreadyLinked": 0,
                "totalParticipants": listing["counts"]["linked"],
            }
        return ContinuingEducationService.link_participants(formation_id, user, unlinked_ids)

    @staticmethod
    def unlink_participant(
        formation_id: str,
        target_user_id: str,
        user: Dict[str, Any],
        *,
        confirm: bool = False,
    ) -> Dict[str, Any]:
        city_id = _require_city_id()
        actor_uid = _extract_user_id(user)
        actor_role = _extract_user_role(user)
        formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)

        participant = ContinuingEducationParticipant.query.filter_by(
            formation_id=formation.id,
            user_id=str(target_user_id),
        ).first()
        if not participant:
            raise NotFoundError("Profissional não está vinculado a esta formação.")

        meeting_ids = [
            m.id for m in ContinuingEducationMeeting.query.filter_by(formation_id=formation.id).all()
        ]
        recorded_count = 0
        if meeting_ids:
            recorded_count = ContinuingEducationAttendance.query.filter(
                ContinuingEducationAttendance.meeting_id.in_(meeting_ids),
                ContinuingEducationAttendance.user_id == str(target_user_id),
                ContinuingEducationAttendance.status.in_(list(RECORDED_ATTENDANCE_STATUSES)),
            ).count()

        issued_certificate_count = ContinuingEducationCertificate.query.filter_by(
            formation_id=formation.id,
            user_id=str(target_user_id),
            status="issued",
        ).count()
        if issued_certificate_count > 0:
            raise ConflictError(
                "Este profissional possui certificado emitido nesta formação e não pode ser desvinculado. "
                "Revogue o certificado antes de desvincular.",
                payload={
                    "hasCertificate": True,
                    "certificateCount": issued_certificate_count,
                },
            )

        if recorded_count > 0 and not confirm:
            raise ConflictError(
                "Este profissional já possui frequência registrada nesta formação. Confirme para desvincular.",
                payload={
                    "requiresConfirmation": True,
                    "hasAttendance": True,
                    "attendanceCount": recorded_count,
                },
            )

        if meeting_ids:
            ContinuingEducationAttendance.query.filter(
                ContinuingEducationAttendance.meeting_id.in_(meeting_ids),
                ContinuingEducationAttendance.user_id == str(target_user_id),
            ).delete(synchronize_session=False)

        db.session.delete(participant)
        db.session.flush()

        sync_formation_calendar_events(
            formation,
            actor_user_id=actor_uid,
            actor_role=actor_role,
        )
        db.session.commit()

        return {
            "unlinked": True,
            "userId": str(target_user_id),
            "removedAttendanceCount": recorded_count,
        }

    # ------------------------------------------------------------------
    # 4. Frequência / Chamada e Lista de Presença (Cards 3.1 e 3.2)
    # ------------------------------------------------------------------

    @staticmethod
    def get_meeting_attendance(
        formation_id: str,
        meeting_id: str,
        user: Dict[str, Any],
        *,
        status: Optional[str] = None,
        search: Optional[str] = None,
    ) -> Dict[str, Any]:
        city_id = _require_city_id()
        formation, meeting = _get_meeting_or_404(formation_id, meeting_id, city_id=city_id, user=user)

        status_filter = (status or "all").strip().lower()
        if status_filter != "all" and status_filter not in VALID_ATTENDANCE_STATUSES:
            raise ValidationError("Filtro de status inválido. Use 'all', 'pendente', 'falta', 'presente' ou 'parcial'.")

        participants = ContinuingEducationParticipant.query.filter_by(
            formation_id=formation.id
        ).all()
        participant_ids = {str(p.user_id) for p in participants}

        professionals = _collect_municipality_professionals(city_id)
        # Fallback caso algum usuário vinculado não tenha retornado no catálogo de profissionais
        missing_uids = [uid for uid in participant_ids if uid not in professionals]
        fallback_users = (
            {str(u.id): u for u in User.query.filter(User.id.in_(missing_uids)).all()}
            if missing_uids
            else {}
        )

        attendances = ContinuingEducationAttendance.query.filter_by(meeting_id=meeting.id).all()
        att_by_uid = {str(a.user_id): a for a in attendances}
        summary = _build_meeting_attendance_summary(meeting, participant_ids, attendances)

        search_norm = (search or "").strip().lower()
        rows: List[Dict[str, Any]] = []

        for p in participants:
            uid = str(p.user_id)
            prof = professionals.get(uid)
            if prof:
                name = prof["name"]
                email = prof["email"]
                role = prof["role"]
                role_label = prof["roleLabel"]
                school_names = prof["schoolNames"]
            else:
                u = fallback_users.get(uid)
                name = (u.name if u else "") or ""
                email = u.email if u else None
                role = p.role_snapshot
                role_label = ROLE_LABELS.get(role, role)
                school_names = []

            rec = att_by_uid.get(uid)
            row_status = rec.status if rec else "pendente"
            attended_minutes = int(rec.attended_minutes or 0) if rec else 0

            if status_filter != "all" and row_status != status_filter:
                continue
            if search_norm:
                if search_norm not in name.lower() and search_norm not in (email or "").lower():
                    continue

            rows.append(
                {
                    "userId": uid,
                    "name": name,
                    "email": email,
                    "role": role,
                    "roleLabel": role_label,
                    "schoolNames": school_names,
                    "status": row_status,
                    "attendedMinutes": attended_minutes,
                    "expectedMinutes": meeting.total_minutes,
                    "updatedAt": rec.updated_at.isoformat() if rec and rec.updated_at else None,
                }
            )

        rows.sort(key=lambda r: ((r["name"] or "").lower(), r["userId"]))

        return {
            "meeting": meeting.to_dict(attendance_summary=summary),
            "items": rows,
            "summary": summary,
        }

    @staticmethod
    def set_attendance(
        formation_id: str,
        meeting_id: str,
        target_user_id: str,
        user: Dict[str, Any],
        data: Dict[str, Any],
    ) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise ValidationError("Corpo da requisição inválido.")

        city_id = _require_city_id()
        actor_uid = _extract_user_id(user)
        formation, meeting = _get_meeting_or_404(formation_id, meeting_id, city_id=city_id, user=user)

        participant = ContinuingEducationParticipant.query.filter_by(
            formation_id=formation.id,
            user_id=str(target_user_id),
        ).first()
        if not participant:
            raise ValidationError("O profissional informado não está vinculado a esta formação.")

        status = str(_pick(data, "status") or "").strip().lower()
        if status not in VALID_ATTENDANCE_STATUSES:
            raise ValidationError("Status inválido. Use 'pendente', 'falta', 'presente' ou 'parcial'.")

        if status == "presente":
            attended_minutes = int(meeting.total_minutes)
        elif status in ("falta", "pendente"):
            attended_minutes = 0
        else:
            raw_minutes = _pick(data, "attendedMinutes", "attended_minutes")
            attended_minutes = _parse_int(raw_minutes, "attendedMinutes", min_val=1)
            if attended_minutes >= int(meeting.total_minutes):
                raise ValidationError(
                    f"Para status 'parcial', os minutos cumpridos devem ser menores que a carga horária do encontro ({meeting.total_minutes} min)."
                )

        rec = ContinuingEducationAttendance.query.filter_by(
            meeting_id=meeting.id,
            user_id=str(target_user_id),
        ).first()
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if rec is None:
            rec = ContinuingEducationAttendance(
                meeting_id=meeting.id,
                user_id=str(target_user_id),
                status=status,
                attended_minutes=attended_minutes,
                recorded_by=actor_uid,
                updated_at=now,
            )
            db.session.add(rec)
        else:
            rec.status = status
            rec.attended_minutes = attended_minutes
            rec.recorded_by = actor_uid
            rec.updated_at = now

        db.session.commit()

        return {
            "meetingId": meeting.id,
            "userId": str(target_user_id),
            "status": rec.status,
            "attendedMinutes": rec.attended_minutes,
            "expectedMinutes": meeting.total_minutes,
            "updatedAt": rec.updated_at.isoformat() if rec.updated_at else None,
        }

    @staticmethod
    def batch_set_attendance(
        formation_id: str,
        meeting_id: str,
        user: Dict[str, Any],
        data: Dict[str, Any],
    ) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise ValidationError("Corpo da requisição inválido.")

        city_id = _require_city_id()
        actor_uid = _extract_user_id(user)
        formation, meeting = _get_meeting_or_404(formation_id, meeting_id, city_id=city_id, user=user)

        target_status = str(_pick(data, "status") or "").strip().lower()
        if target_status not in ("presente", "falta"):
            raise ValidationError("A marcação em lote aceita apenas status 'presente' ou 'falta'.")

        current_status_filter = str(_pick(data, "currentStatus", "current_status", default="pendente") or "pendente").strip().lower()
        if current_status_filter != "all" and current_status_filter not in VALID_ATTENDANCE_STATUSES:
            raise ValidationError("Filtro 'currentStatus' inválido.")

        search = _pick(data, "search")
        explicit_ids = _pick(data, "userIds", "user_ids")
        explicit_set = {str(x) for x in explicit_ids} if isinstance(explicit_ids, list) and explicit_ids else None

        current_view = ContinuingEducationService.get_meeting_attendance(
            formation.id,
            meeting.id,
            user,
            status=current_status_filter,
            search=search,
        )

        target_uids = [
            item["userId"]
            for item in current_view["items"]
            if explicit_set is None or item["userId"] in explicit_set
        ]

        attended_minutes = int(meeting.total_minutes) if target_status == "presente" else 0
        now = datetime.now(timezone.utc).replace(tzinfo=None)

        existing_map = {
            str(a.user_id): a
            for a in ContinuingEducationAttendance.query.filter_by(meeting_id=meeting.id).all()
        }

        updated = 0
        for uid in target_uids:
            rec = existing_map.get(uid)
            if rec is None:
                db.session.add(
                    ContinuingEducationAttendance(
                        meeting_id=meeting.id,
                        user_id=uid,
                        status=target_status,
                        attended_minutes=attended_minutes,
                        recorded_by=actor_uid,
                        updated_at=now,
                    )
                )
            else:
                rec.status = target_status
                rec.attended_minutes = attended_minutes
                rec.recorded_by = actor_uid
                rec.updated_at = now
            updated += 1

        db.session.commit()
        return {
            "meetingId": meeting.id,
            "status": target_status,
            "updatedCount": updated,
            "updatedUserIds": target_uids,
        }

    @staticmethod
    def get_attendance_sheet(formation_id: str, meeting_id: str, user: Dict[str, Any]) -> Dict[str, Any]:
        """Retorna payload JSON estruturado para impressão da lista de presença (Card 3.2)."""
        city_id = _require_city_id()
        formation, meeting = _get_meeting_or_404(formation_id, meeting_id, city_id=city_id, user=user)
        city_payload = _city_info(city_id)

        attendance_data = ContinuingEducationService.get_meeting_attendance(
            formation.id,
            meeting.id,
            user,
            status="all",
        )
        rows = []
        for idx, item in enumerate(attendance_data["items"], start=1):
            rows.append(
                {
                    "order": idx,
                    "userId": item["userId"],
                    "name": item["name"],
                    "role": item["role"],
                    "roleLabel": item["roleLabel"],
                    "schoolNames": item["schoolNames"],
                    "signature": "",
                }
            )

        actor_uid = _extract_user_id(user)
        actor_user = User.query.get(actor_uid)
        actor_name = actor_user.name if actor_user else None

        meeting_date_formatted = (
            meeting.meeting_date.strftime("%d/%m/%Y") if meeting.meeting_date else None
        )

        return {
            "header": {
                "formationId": formation.id,
                "formationTitle": formation.title,
                "institution": formation.institution,
                "municipality": city_payload,
                "trainerOrTeam": formation.trainer_or_team,
                "secretaryName": formation.secretary_name,
                "secretaryRole": formation.secretary_role,
                "minAttendancePercent": formation.min_attendance_percent,
            },
            "meeting": {
                "id": meeting.id,
                "topic": meeting.topic,
                "meetingDate": meeting.meeting_date.isoformat() if meeting.meeting_date else None,
                "meetingDateFormatted": meeting_date_formatted,
                "workloadHours": meeting.workload_hours,
                "workloadMinutes": meeting.workload_minutes,
                "totalMinutes": meeting.total_minutes,
                "workloadFormatted": format_workload(meeting.total_minutes),
            },
            "participants": rows,
            "totalParticipants": len(rows),
            "responsibleSignature": {
                "label": "Assinatura do(a) Responsável pela Chamada",
                "responsibleName": actor_name,
                "trainerOrTeam": formation.trainer_or_team,
            },
            "generatedAt": datetime.now(timezone.utc).isoformat(),
        }
