# -*- coding: utf-8 -*-
"""Relatórios e exportação Excel do módulo Formação Continuada (Fase 4)."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timezone
from io import BytesIO
import re
from typing import Any, Dict, List, Optional, Tuple

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.continuing_education.models import (
    PRESENT_ATTENDANCE_STATUSES,
    RECORDED_ATTENDANCE_STATUSES,
    ContinuingEducationAttendance,
    ContinuingEducationFormation,
    ContinuingEducationMeeting,
    ContinuingEducationParticipant,
    format_workload,
)
from app.continuing_education.services import (
    ROLE_LABELS,
    ValidationError,
    _city_info,
    _collect_municipality_professionals,
    _get_formation_or_404,
    _require_city_id,
)
from app.models.user import User

SITUATION_LABELS = {
    "apto": "Apto",
    "abaixo_do_minimo": "Abaixo do mínimo",
    "chamada_pendente": "Chamada pendente",
    "em_andamento": "Em andamento",
    "sem_encontros": "Sem encontros",
}
VALID_SITUATIONS = frozenset(SITUATION_LABELS.keys())


def _safe_filename(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", (text or "formacao").strip())
    cleaned = cleaned.strip("_") or "formacao"
    return cleaned[:60].lower()


def _compute_situation(
    *,
    total_meetings: int,
    pending_count: int,
    launched_minutes: int,
    attendance_percent: float,
    min_attendance_percent: int,
) -> str:
    """
    Ordem de prioridade aprovada:
    1. sem_encontros
    2. chamada_pendente (encontros com data <= hoje sem chamada para o profissional)
    3. abaixo_do_minimo (horas lançadas > 0 e % < mínimo da formação)
    4. apto (horas lançadas > 0 e % >= mínimo da formação e sem pendências)
    5. em_andamento (restante, ex.: apenas encontros futuros ainda sem chamada)
    """
    if total_meetings == 0:
        return "sem_encontros"
    if pending_count > 0:
        return "chamada_pendente"
    if launched_minutes > 0 and attendance_percent < float(min_attendance_percent):
        return "abaixo_do_minimo"
    if launched_minutes > 0 and attendance_percent >= float(min_attendance_percent):
        return "apto"
    return "em_andamento"


def _load_formation_report_context(formation_id: str, user: Dict[str, Any]):
    city_id = _require_city_id()
    formation = _get_formation_or_404(formation_id, city_id=city_id, user=user)
    city_payload = _city_info(city_id)

    meetings = (
        ContinuingEducationMeeting.query.filter_by(formation_id=formation.id)
        .order_by(
            ContinuingEducationMeeting.meeting_date.asc(),
            ContinuingEducationMeeting.created_at.asc(),
        )
        .all()
    )
    participants = ContinuingEducationParticipant.query.filter_by(
        formation_id=formation.id
    ).all()

    meeting_ids = [m.id for m in meetings]
    attendances = (
        ContinuingEducationAttendance.query.filter(
            ContinuingEducationAttendance.meeting_id.in_(meeting_ids)
        ).all()
        if meeting_ids
        else []
    )
    professionals_catalog = _collect_municipality_professionals(city_id)
    participant_ids = {str(p.user_id) for p in participants}
    missing_uids = [uid for uid in participant_ids if uid not in professionals_catalog]
    fallback_users = (
        {str(u.id): u for u in User.query.filter(User.id.in_(missing_uids)).all()}
        if missing_uids
        else {}
    )

    return (
        formation,
        city_payload,
        meetings,
        participants,
        attendances,
        professionals_catalog,
        fallback_users,
    )


class ContinuingEducationReportService:
    @staticmethod
    def professionals_report(
        formation_id: str,
        user: Dict[str, Any],
        *,
        situation: Optional[str] = None,
        search: Optional[str] = None,
        reference_date: Optional[date] = None,
    ) -> Dict[str, Any]:
        situation_filter = (situation or "all").strip().lower()
        if situation_filter != "all" and situation_filter not in VALID_SITUATIONS:
            raise ValidationError(
                "Filtro 'situation' inválido. Use 'all', 'apto', 'abaixo_do_minimo', "
                "'chamada_pendente', 'em_andamento' ou 'sem_encontros'."
            )

        (
            formation,
            city_payload,
            meetings,
            participants,
            attendances,
            professionals_catalog,
            fallback_users,
        ) = _load_formation_report_context(formation_id, user)

        today = reference_date or date.today()
        total_meetings = len(meetings)
        total_expected_minutes = sum(int(m.total_minutes or 0) for m in meetings)

        att_by_user_meeting: Dict[Tuple[str, str], ContinuingEducationAttendance] = {
            (str(a.user_id), str(a.meeting_id)): a for a in attendances
        }

        summary_counts = {key: 0 for key in SITUATION_LABELS}
        all_rows: List[Dict[str, Any]] = []

        for p in participants:
            uid = str(p.user_id)
            prof = professionals_catalog.get(uid)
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

            completed_minutes = 0
            launched_minutes = 0
            pending_count = 0
            present_count = 0
            partial_count = 0
            absent_count = 0

            for m in meetings:
                rec = att_by_user_meeting.get((uid, str(m.id)))
                status = rec.status if rec else "pendente"
                if status in RECORDED_ATTENDANCE_STATUSES:
                    launched_minutes += int(m.total_minutes or 0)
                    if status in PRESENT_ATTENDANCE_STATUSES:
                        completed_minutes += int(rec.attended_minutes or 0)
                    if status == "presente":
                        present_count += 1
                    elif status == "parcial":
                        partial_count += 1
                    elif status == "falta":
                        absent_count += 1
                else:
                    if m.meeting_date and m.meeting_date <= today:
                        pending_count += 1

            attendance_percent = (
                round((completed_minutes / launched_minutes) * 100, 1)
                if launched_minutes > 0
                else 0.0
            )
            sit_code = _compute_situation(
                total_meetings=total_meetings,
                pending_count=pending_count,
                launched_minutes=launched_minutes,
                attendance_percent=attendance_percent,
                min_attendance_percent=formation.min_attendance_percent,
            )
            summary_counts[sit_code] += 1

            all_rows.append(
                {
                    "userId": uid,
                    "name": name,
                    "email": email,
                    "role": role,
                    "roleLabel": role_label,
                    "schoolNames": school_names,
                    "completedMinutes": completed_minutes,
                    "completedWorkloadFormatted": format_workload(completed_minutes),
                    "launchedMinutes": launched_minutes,
                    "launchedWorkloadFormatted": format_workload(launched_minutes),
                    "expectedMinutes": total_expected_minutes,
                    "expectedWorkloadFormatted": format_workload(total_expected_minutes),
                    "attendancePercent": attendance_percent,
                    "pendingCount": pending_count,
                    "presentCount": present_count,
                    "partialCount": partial_count,
                    "absentCount": absent_count,
                    "situation": sit_code,
                    "situationLabel": SITUATION_LABELS[sit_code],
                }
            )

        all_rows.sort(key=lambda r: ((r["name"] or "").lower(), r["userId"]))

        search_norm = (search or "").strip().lower()
        filtered_rows = []
        for row in all_rows:
            if situation_filter != "all" and row["situation"] != situation_filter:
                continue
            if search_norm:
                if (
                    search_norm not in (row["name"] or "").lower()
                    and search_norm not in (row["email"] or "").lower()
                ):
                    continue
            filtered_rows.append(row)

        return {
            "formation": formation.to_dict(city_info=city_payload, include_counts=True),
            "minAttendancePercent": formation.min_attendance_percent,
            "filters": {
                "situation": situation_filter,
                "search": search or "",
            },
            "summary": {
                "total": len(all_rows),
                "filtered": len(filtered_rows),
                "bySituation": summary_counts,
            },
            "items": filtered_rows,
        }

    @staticmethod
    def meetings_report(formation_id: str, user: Dict[str, Any]) -> Dict[str, Any]:
        (
            formation,
            city_payload,
            meetings,
            participants,
            attendances,
            _,
            _,
        ) = _load_formation_report_context(formation_id, user)

        participant_ids = {str(p.user_id) for p in participants}
        linked_count = len(participant_ids)

        att_by_meeting: Dict[str, List[ContinuingEducationAttendance]] = defaultdict(list)
        for a in attendances:
            if str(a.user_id) in participant_ids:
                att_by_meeting[str(a.meeting_id)].append(a)

        items: List[Dict[str, Any]] = []
        total_participations = 0
        total_slots = linked_count * len(meetings)

        for m in meetings:
            m_atts = att_by_meeting.get(str(m.id), [])
            by_uid = {str(a.user_id): a for a in m_atts}
            present_full = 0
            partial = 0
            absent = 0
            pending = 0
            completed_minutes = 0

            for uid in participant_ids:
                rec = by_uid.get(uid)
                st = rec.status if rec else "pendente"
                if st == "presente":
                    present_full += 1
                    completed_minutes += int(rec.attended_minutes or 0)
                elif st == "parcial":
                    partial += 1
                    completed_minutes += int(rec.attended_minutes or 0)
                elif st == "falta":
                    absent += 1
                else:
                    pending += 1

            participated = present_full + partial
            total_participations += participated
            participation_rate = (
                round((participated / linked_count) * 100, 1) if linked_count > 0 else 0.0
            )
            has_attendance = any(
                a.status in RECORDED_ATTENDANCE_STATUSES for a in m_atts
            )

            items.append(
                {
                    "meetingId": m.id,
                    "meetingDate": m.meeting_date.isoformat() if m.meeting_date else None,
                    "meetingDateFormatted": m.meeting_date.strftime("%d/%m/%Y") if m.meeting_date else None,
                    "topic": m.topic,
                    "workloadHours": m.workload_hours,
                    "workloadMinutes": m.workload_minutes,
                    "totalMinutes": m.total_minutes,
                    "workloadFormatted": format_workload(m.total_minutes),
                    "linkedCount": linked_count,
                    "presentCount": present_full,
                    "partialCount": partial,
                    "participatedCount": participated,
                    "absentCount": absent,
                    "pendingCount": pending,
                    "participationRatePercent": participation_rate,
                    "completedMinutes": completed_minutes,
                    "expectedMinutes": linked_count * int(m.total_minutes or 0),
                    "hasAttendance": has_attendance,
                }
            )

        avg_participation = (
            round((total_participations / total_slots) * 100, 1) if total_slots > 0 else 0.0
        )

        return {
            "formation": formation.to_dict(city_info=city_payload, include_counts=True),
            "minAttendancePercent": formation.min_attendance_percent,
            "summary": {
                "totalMeetings": len(meetings),
                "linkedProfessionalsCount": linked_count,
                "averageParticipationRatePercent": avg_participation,
            },
            "items": items,
        }

    @staticmethod
    def print_report(
        formation_id: str,
        user: Dict[str, Any],
        *,
        reference_date: Optional[date] = None,
    ) -> Dict[str, Any]:
        """
        Payload estruturado para impressão do relatório (Card 4.3).
        Sempre inclui a turma inteira, independentemente de filtros aplicados na tela.
        """
        prof_data = ContinuingEducationReportService.professionals_report(
            formation_id,
            user,
            situation="all",
            search=None,
            reference_date=reference_date,
        )
        meetings_data = ContinuingEducationReportService.meetings_report(formation_id, user)

        return {
            "formation": prof_data["formation"],
            "minAttendancePercent": prof_data["minAttendancePercent"],
            "professionalsSummary": prof_data["summary"],
            "professionals": prof_data["items"],
            "meetingsSummary": meetings_data["summary"],
            "meetings": meetings_data["items"],
            "generatedAt": datetime.now(timezone.utc).isoformat(),
        }

    @staticmethod
    def export_excel(
        formation_id: str,
        user: Dict[str, Any],
        *,
        situation: Optional[str] = None,
        search: Optional[str] = None,
        reference_date: Optional[date] = None,
    ) -> Tuple[bytes, str]:
        """
        Gera arquivo Excel (.xlsx) respeitando o filtro de situação/busca na aba
        'Por Profissional' e trazendo a aba 'Por Encontro'.
        """
        prof_data = ContinuingEducationReportService.professionals_report(
            formation_id,
            user,
            situation=situation,
            search=search,
            reference_date=reference_date,
        )
        meetings_data = ContinuingEducationReportService.meetings_report(formation_id, user)

        formation = prof_data["formation"]
        municipality_label = (formation.get("municipality") or {}).get("label") or ""
        situation_filter = prof_data["filters"]["situation"]
        filter_label = (
            "Todas as situações"
            if situation_filter == "all"
            else SITUATION_LABELS.get(situation_filter, situation_filter)
        )

        wb = Workbook()

        header_fill = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
        header_font = Font(bold=True, color="FFFFFF", size=11)
        title_font = Font(bold=True, size=13, color="1E3A5F")
        meta_font = Font(size=10, color="333333")
        thin_side = Side(border_style="thin", color="D1D5DB")
        cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

        # ---- Aba 1: Por Profissional ----
        ws_prof = wb.active
        ws_prof.title = "Por Profissional"

        ws_prof["A1"] = f"Relatório de Participação — {formation['title']}"
        ws_prof["A1"].font = title_font
        ws_prof["A2"] = (
            f"Município: {municipality_label} | Instituição: {formation['institution']} | "
            f"Frequência mínima exigida: {formation['minAttendancePercent']}%"
        )
        ws_prof["A2"].font = meta_font
        ws_prof["A3"] = f"Filtro aplicado: {filter_label}"
        ws_prof["A3"].font = meta_font

        prof_headers = [
            "Profissional",
            "Função",
            "Escola(s)",
            "Carga Cumprida",
            "Horas Lançadas",
            "% Frequência",
            "Pendências",
            "Situação",
        ]
        header_row_idx = 5
        for col_idx, col_title in enumerate(prof_headers, start=1):
            cell = ws_prof.cell(row=header_row_idx, column=col_idx, value=col_title)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = cell_border

        for idx, item in enumerate(prof_data["items"], start=header_row_idx + 1):
            values = [
                item["name"],
                item["roleLabel"],
                ", ".join(item["schoolNames"] or []),
                item["completedWorkloadFormatted"],
                item["launchedWorkloadFormatted"],
                f"{item['attendancePercent']:.1f}%",
                item["pendingCount"],
                item["situationLabel"],
            ]
            for col_idx, val in enumerate(values, start=1):
                c = ws_prof.cell(row=idx, column=col_idx, value=val)
                c.border = cell_border
                if col_idx in (4, 5, 6, 7):
                    c.alignment = Alignment(horizontal="center")

        prof_widths = [34, 18, 30, 16, 16, 15, 13, 20]
        for col_idx, width in enumerate(prof_widths, start=1):
            ws_prof.column_dimensions[get_column_letter(col_idx)].width = width

        # ---- Aba 2: Por Encontro ----
        ws_meet = wb.create_sheet(title="Por Encontro")
        ws_meet["A1"] = f"Participação por Encontro — {formation['title']}"
        ws_meet["A1"].font = title_font
        ws_meet["A2"] = (
            f"Município: {municipality_label} | Total de inscritos: "
            f"{meetings_data['summary']['linkedProfessionalsCount']}"
        )
        ws_meet["A2"].font = meta_font

        meet_headers = [
            "Data",
            "Temática",
            "Carga Horária",
            "Presentes",
            "Parciais",
            "Faltas",
            "Pendentes",
            "Participação (%)",
        ]
        meet_header_row = 4
        for col_idx, col_title in enumerate(meet_headers, start=1):
            cell = ws_meet.cell(row=meet_header_row, column=col_idx, value=col_title)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = cell_border

        for idx, m in enumerate(meetings_data["items"], start=meet_header_row + 1):
            values = [
                m["meetingDateFormatted"] or m["meetingDate"] or "",
                m["topic"] or "",
                m["workloadFormatted"],
                m["presentCount"],
                m["partialCount"],
                m["absentCount"],
                m["pendingCount"],
                f"{m['participationRatePercent']:.1f}%",
            ]
            for col_idx, val in enumerate(values, start=1):
                c = ws_meet.cell(row=idx, column=col_idx, value=val)
                c.border = cell_border
                if col_idx in (1, 3, 4, 5, 6, 7, 8):
                    c.alignment = Alignment(horizontal="center")

        meet_widths = [14, 38, 16, 12, 12, 12, 12, 18]
        for col_idx, width in enumerate(meet_widths, start=1):
            ws_meet.column_dimensions[get_column_letter(col_idx)].width = width

        buf = BytesIO()
        wb.save(buf)
        filename = f"relatorio_participacao_{_safe_filename(formation['title'])}.xlsx"
        return buf.getvalue(), filename
