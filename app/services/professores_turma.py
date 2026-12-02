# -*- coding: utf-8 -*-
"""
Professores vinculados às turmas (``TeacherClass`` → ``Teacher``).

O vínculo não tem histórico: devolve os professores atuais de cada turma.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List
from uuid import UUID

logger = logging.getLogger(__name__)


def professores_por_turma(class_ids: Iterable[Any]) -> Dict[str, List[Dict[str, str]]]:
    """Mapeia ``str(class_id)`` → ``[{"id", "name"}]``, ordenado por nome."""
    from app import db
    from app.models.teacher import Teacher
    from app.models.teacherClass import TeacherClass

    uuids: List[UUID] = []
    for class_id in class_ids or []:
        if not class_id:
            continue
        try:
            uuids.append(class_id if isinstance(class_id, UUID) else UUID(str(class_id)))
        except ValueError:
            continue
    if not uuids:
        return {}

    try:
        rows = (
            db.session.query(TeacherClass.class_id, Teacher.id, Teacher.name)
            .join(Teacher, Teacher.id == TeacherClass.teacher_id)
            .filter(TeacherClass.class_id.in_(uuids))
            .all()
        )
    except Exception as exc:
        logger.warning("professores_por_turma: %s", exc)
        return {}

    out: Dict[str, List[Dict[str, str]]] = {}
    seen = set()
    for class_id, teacher_id, teacher_name in rows:
        key = (str(class_id), str(teacher_id))
        if key in seen:
            continue
        seen.add(key)
        out.setdefault(str(class_id), []).append(
            {"id": str(teacher_id), "name": teacher_name or ""}
        )
    for teachers in out.values():
        teachers.sort(key=lambda item: item["name"].lower())
    return out
