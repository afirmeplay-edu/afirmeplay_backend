# -*- coding: utf-8 -*-
"""Rotas REST do módulo Formação Continuada."""
from __future__ import annotations

from io import BytesIO
import logging

from flask import Blueprint, jsonify, request, send_file
from flask_jwt_extended import jwt_required

from app import db
from app.continuing_education.reports import ContinuingEducationReportService
from app.continuing_education.services import (
    ConflictError,
    ContinuingEducationService,
    NotFoundError,
    ValidationError,
)
from app.decorators import requires_city_context
from app.decorators.role_required import get_current_user_from_token, role_required

bp = Blueprint("continuing_education", __name__, url_prefix="/continuing-education")

_ALLOWED_ROLES = ("admin", "tecadm", "diretor", "coordenador", "professor")


def _parse_bool_arg(name: str, default: bool = False) -> bool:
    raw = request.args.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "sim", "on")


def _handle_service_error(exc: Exception, fallback_msg: str):
    if isinstance(exc, ValidationError):
        return jsonify({"erro": str(exc)}), 400
    if isinstance(exc, NotFoundError):
        return jsonify({"erro": str(exc)}), 404
    if isinstance(exc, ConflictError):
        body = {"erro": exc.message}
        body.update(exc.payload or {})
        return jsonify(body), 409
    db.session.rollback()
    logging.error("%s: %s", fallback_msg, str(exc), exc_info=True)
    return jsonify({"erro": fallback_msg, "detalhes": str(exc)}), 500


# ======================================================================
# 1. Formações e Painel (Cards 1.1, 1.2, 1.4, 1.5)
# ======================================================================


@bp.route("/formations", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def list_formations():
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        items = ContinuingEducationService.list_formations(user)
        return jsonify({"data": items}), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao listar formações continuadas")


@bp.route("/formations", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def create_formation():
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    data = request.get_json(silent=True) or {}
    try:
        result = ContinuingEducationService.create_formation(user, data)
        return jsonify(result), 201
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao criar formação continuada")


@bp.route("/formations/<string:formation_id>", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def get_formation(formation_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        result = ContinuingEducationService.get_formation(formation_id, user)
        return jsonify(result), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao buscar formação continuada")


@bp.route("/formations/<string:formation_id>", methods=["PATCH"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def update_formation(formation_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    data = request.get_json(silent=True) or {}
    try:
        result = ContinuingEducationService.update_formation(formation_id, user, data)
        return jsonify(result), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao atualizar formação continuada")


@bp.route("/formations/<string:formation_id>", methods=["DELETE"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def delete_formation(formation_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        ContinuingEducationService.delete_formation(formation_id, user)
        return jsonify({"deleted": True}), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao excluir formação continuada")


@bp.route("/formations/<string:formation_id>/dashboard", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def get_formation_dashboard(formation_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        result = ContinuingEducationService.get_dashboard(formation_id, user)
        return jsonify(result), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao carregar painel da formação")


# ======================================================================
# 2. Calendário de Encontros (Card 1.3)
# ======================================================================


@bp.route("/formations/<string:formation_id>/meetings", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def list_meetings(formation_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        items = ContinuingEducationService.list_meetings(formation_id, user)
        return jsonify({"data": items}), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao listar encontros da formação")


@bp.route("/formations/<string:formation_id>/meetings", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def create_meeting(formation_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    data = request.get_json(silent=True) or {}
    try:
        result = ContinuingEducationService.create_meeting(formation_id, user, data)
        return jsonify(result), 201
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao criar encontro da formação")


@bp.route("/formations/<string:formation_id>/meetings/<string:meeting_id>", methods=["PATCH"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def update_meeting(formation_id: str, meeting_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    data = request.get_json(silent=True) or {}
    try:
        result = ContinuingEducationService.update_meeting(formation_id, meeting_id, user, data)
        return jsonify(result), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao atualizar encontro da formação")


@bp.route("/formations/<string:formation_id>/meetings/<string:meeting_id>", methods=["DELETE"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def delete_meeting(formation_id: str, meeting_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        ContinuingEducationService.delete_meeting(formation_id, meeting_id, user)
        return jsonify({"deleted": True}), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao excluir encontro da formação")


# ======================================================================
# 3. Vínculo de Profissionais (Cards 2.1 e 2.2)
# ======================================================================


@bp.route("/formations/<string:formation_id>/professionals", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def list_professionals(formation_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    search = request.args.get("search")
    status = request.args.get("status", "all")
    try:
        result = ContinuingEducationService.list_professionals(
            formation_id,
            user,
            search=search,
            status=status,
        )
        return jsonify(result), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao listar profissionais do município")


@bp.route("/formations/<string:formation_id>/participants", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def link_participants(formation_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    data = request.get_json(silent=True) or {}
    raw_ids = data.get("userIds") if "userIds" in data else data.get("user_ids")
    if raw_ids is None and (data.get("userId") or data.get("user_id")):
        raw_ids = [data.get("userId") or data.get("user_id")]
    try:
        result = ContinuingEducationService.link_participants(formation_id, user, raw_ids)
        return jsonify(result), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao vincular profissionais à formação")


@bp.route("/formations/<string:formation_id>/participants/batch", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def link_participants_batch(formation_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    data = request.get_json(silent=True) or {}
    try:
        result = ContinuingEducationService.link_participants_batch(formation_id, user, data)
        return jsonify(result), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao vincular profissionais em lote")


@bp.route("/formations/<string:formation_id>/participants/<string:target_user_id>", methods=["DELETE"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def unlink_participant(formation_id: str, target_user_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    confirm = _parse_bool_arg("confirm", default=False)
    try:
        result = ContinuingEducationService.unlink_participant(
            formation_id,
            target_user_id,
            user,
            confirm=confirm,
        )
        return jsonify(result), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao desvincular profissional da formação")


# ======================================================================
# 4. Frequência / Chamada e Lista de Presença (Cards 3.1 e 3.2)
# ======================================================================


@bp.route(
    "/formations/<string:formation_id>/meetings/<string:meeting_id>/attendance",
    methods=["GET"],
)
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def get_meeting_attendance(formation_id: str, meeting_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    status = request.args.get("status", "all")
    search = request.args.get("search")
    try:
        result = ContinuingEducationService.get_meeting_attendance(
            formation_id,
            meeting_id,
            user,
            status=status,
            search=search,
        )
        return jsonify(result), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao carregar chamada do encontro")


@bp.route(
    "/formations/<string:formation_id>/meetings/<string:meeting_id>/attendance/<string:target_user_id>",
    methods=["PUT", "PATCH"],
)
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def set_meeting_attendance(formation_id: str, meeting_id: str, target_user_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    data = request.get_json(silent=True) or {}
    try:
        result = ContinuingEducationService.set_attendance(
            formation_id,
            meeting_id,
            target_user_id,
            user,
            data,
        )
        return jsonify(result), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao salvar frequência do profissional")


@bp.route(
    "/formations/<string:formation_id>/meetings/<string:meeting_id>/attendance/batch",
    methods=["POST"],
)
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def batch_set_meeting_attendance(formation_id: str, meeting_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    data = request.get_json(silent=True) or {}
    try:
        result = ContinuingEducationService.batch_set_attendance(
            formation_id,
            meeting_id,
            user,
            data,
        )
        return jsonify(result), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao aplicar marcação em lote na chamada")


@bp.route(
    "/formations/<string:formation_id>/meetings/<string:meeting_id>/attendance-sheet",
    methods=["GET"],
)
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def get_attendance_sheet(formation_id: str, meeting_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        result = ContinuingEducationService.get_attendance_sheet(formation_id, meeting_id, user)
        return jsonify(result), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao gerar lista de presença")


# ======================================================================
# 5. Relatórios e Exportação (Cards 4.1, 4.2 e 4.3)
# ======================================================================


@bp.route("/formations/<string:formation_id>/reports/professionals", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def report_by_professional(formation_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    situation = request.args.get("situation", "all")
    search = request.args.get("search")
    try:
        result = ContinuingEducationReportService.professionals_report(
            formation_id,
            user,
            situation=situation,
            search=search,
        )
        return jsonify(result), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao gerar relatório por profissional")


@bp.route("/formations/<string:formation_id>/reports/meetings", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def report_by_meeting(formation_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        result = ContinuingEducationReportService.meetings_report(formation_id, user)
        return jsonify(result), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao gerar relatório por encontro")


@bp.route("/formations/<string:formation_id>/reports/print", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def report_print(formation_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        result = ContinuingEducationReportService.print_report(formation_id, user)
        return jsonify(result), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao gerar dados para impressão do relatório")


@bp.route("/formations/<string:formation_id>/reports/export.xlsx", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def report_export_excel(formation_id: str):
    user = get_current_user_from_token()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    situation = request.args.get("situation", "all")
    search = request.args.get("search")
    try:
        xlsx_bytes, filename = ContinuingEducationReportService.export_excel(
            formation_id,
            user,
            situation=situation,
            search=search,
        )
        return send_file(
            BytesIO(xlsx_bytes),
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name=filename,
            max_age=0,
        )
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao exportar relatório em Excel")

