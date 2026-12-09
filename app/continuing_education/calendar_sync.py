# -*- coding: utf-8 -*-
"""Sincronização automática de encontros de Formação Continuada com a Agenda do sistema."""
from __future__ import annotations

from datetime import datetime, time, timezone
from typing import Iterable, Optional

from app import db
from app.continuing_education.models import (
    ContinuingEducationFormation,
    ContinuingEducationMeeting,
    ContinuingEducationParticipant,
    format_workload,
)
from app.models.calendar_event import CalendarEvent, CalendarVisibilityScope
from app.models.calendar_event_target import CalendarEventTarget, CalendarTargetType
from app.models.calendar_event_user import CalendarEventUser

CALENDAR_EVENT_KIND = "continuing_education_meeting"
DEFAULT_TIMEZONE = "America/Sao_Paulo"


def _build_event_title(
    formation: ContinuingEducationFormation,
    meeting: ContinuingEducationMeeting,
) -> str:
    topic = (meeting.topic or "").strip()
    if topic:
        raw = f"{formation.title} — {topic}"
    else:
        raw = formation.title
    return raw[:200]


def _build_event_description(
    formation: ContinuingEducationFormation,
    meeting: ContinuingEducationMeeting,
) -> str:
    parts = [
        f"Formação Continuada: {formation.title}",
        f"Instituição: {formation.institution}",
        f"Formador(a)/Equipe: {formation.trainer_or_team}",
        f"Carga horária: {format_workload(meeting.total_minutes)}",
    ]
    topic = (meeting.topic or "").strip()
    if topic:
        parts.insert(1, f"Temática: {topic}")
    return "\n".join(parts)


def _build_event_metadata(
    formation: ContinuingEducationFormation,
    meeting: ContinuingEducationMeeting,
) -> dict:
    return {
        "kind": CALENDAR_EVENT_KIND,
        "formation_id": formation.id,
        "formation_title": formation.title,
        "meeting_id": meeting.id,
        "topic": meeting.topic,
        "workload_hours": meeting.workload_hours,
        "workload_minutes": meeting.workload_minutes,
        "total_minutes": meeting.total_minutes,
        "workload_formatted": format_workload(meeting.total_minutes),
        "institution": formation.institution,
        "trainer_or_team": formation.trainer_or_team,
    }


def _meeting_date_bounds(meeting: ContinuingEducationMeeting) -> tuple[datetime, datetime]:
    start_at = datetime.combine(meeting.meeting_date, time(0, 0, 0), tzinfo=timezone.utc)
    end_at = datetime.combine(meeting.meeting_date, time(23, 59, 59), tzinfo=timezone.utc)
    return start_at, end_at


def sync_meeting_recipients(
    event_id: str,
    participants: Iterable[ContinuingEducationParticipant],
) -> None:
    """
    Sincroniza CalendarEventTarget(USER) e CalendarEventUser de um evento
    para refletir exatamente os participantes vinculados à formação.
    Preserva read_at/dismissed_at de usuários que continuam vinculados.
    """
    desired = {str(p.user_id): p.role_snapshot for p in participants if p.user_id}

    existing_targets = CalendarEventTarget.query.filter_by(event_id=event_id).all()
    existing_target_by_uid = {
        str(t.target_id): t
        for t in existing_targets
        if t.target_type == CalendarTargetType.USER and t.target_id
    }
    for t in existing_targets:
        if t.target_type != CalendarTargetType.USER or str(t.target_id) not in desired:
            db.session.delete(t)
    for uid in desired:
        if uid not in existing_target_by_uid:
            db.session.add(
                CalendarEventTarget(
                    event_id=event_id,
                    target_type=CalendarTargetType.USER,
                    target_id=uid,
                    target_filters={"school_ids": [], "grade_ids": [], "class_ids": []},
                )
            )

    existing_users = CalendarEventUser.query.filter_by(event_id=event_id).all()
    existing_user_by_uid = {str(u.user_id): u for u in existing_users if u.user_id}
    for rec in existing_users:
        if str(rec.user_id) not in desired:
            db.session.delete(rec)
    for uid, role_snapshot in desired.items():
        if uid not in existing_user_by_uid:
            db.session.add(
                CalendarEventUser(
                    event_id=event_id,
                    user_id=uid,
                    role_snapshot=role_snapshot,
                )
            )
        else:
            existing_user_by_uid[uid].role_snapshot = role_snapshot


def sync_meeting_calendar_event(
    formation: ContinuingEducationFormation,
    meeting: ContinuingEducationMeeting,
    *,
    actor_user_id: str,
    actor_role: str,
    participants: Optional[Iterable[ContinuingEducationParticipant]] = None,
) -> CalendarEvent:
    """
    Cria ou atualiza o CalendarEvent vinculado ao encontro e sincroniza seus destinatários.
    Não executa commit — a transação é controlada pelo serviço chamador.
    """
    start_at, end_at = _meeting_date_bounds(meeting)
    title = _build_event_title(formation, meeting)
    description = _build_event_description(formation, meeting)
    metadata = _build_event_metadata(formation, meeting)

    event = None
    if meeting.calendar_event_id:
        event = CalendarEvent.query.get(meeting.calendar_event_id)

    if event is None:
        event = CalendarEvent(
            title=title,
            description=description,
            location=formation.institution,
            start_at=start_at,
            end_at=end_at,
            all_day=True,
            timezone=DEFAULT_TIMEZONE,
            is_published=True,
            created_by_user_id=str(actor_user_id),
            created_by_role=str(actor_role or "admin"),
            visibility_scope=CalendarVisibilityScope.USERS,
            municipality_id=formation.municipality_id,
            metadata_json=metadata,
        )
        db.session.add(event)
        db.session.flush()
        meeting.calendar_event_id = event.id
    else:
        event.title = title
        event.description = description
        event.location = formation.institution
        event.start_at = start_at
        event.end_at = end_at
        event.all_day = True
        event.timezone = DEFAULT_TIMEZONE
        event.is_published = True
        event.visibility_scope = CalendarVisibilityScope.USERS
        event.municipality_id = formation.municipality_id
        event.metadata_json = metadata

    if participants is None:
        participants = ContinuingEducationParticipant.query.filter_by(
            formation_id=formation.id
        ).all()

    sync_meeting_recipients(event.id, participants)
    return event


def sync_formation_calendar_events(
    formation: ContinuingEducationFormation,
    *,
    actor_user_id: str,
    actor_role: str,
) -> None:
    """Atualiza metadados e destinatários de todos os encontros da formação na Agenda."""
    participants = ContinuingEducationParticipant.query.filter_by(
        formation_id=formation.id
    ).all()
    meetings = ContinuingEducationMeeting.query.filter_by(
        formation_id=formation.id
    ).all()
    for meeting in meetings:
        sync_meeting_calendar_event(
            formation,
            meeting,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            participants=participants,
        )


def delete_meeting_calendar_event(meeting: ContinuingEducationMeeting) -> None:
    """Remove o CalendarEvent vinculado a um encontro, se existir."""
    if not meeting or not meeting.calendar_event_id:
        return
    event = CalendarEvent.query.get(meeting.calendar_event_id)
    meeting.calendar_event_id = None
    if event is not None:
        db.session.delete(event)
