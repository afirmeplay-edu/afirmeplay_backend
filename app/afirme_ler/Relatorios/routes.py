# -*- coding: utf-8 -*-
"""Rotas dos relatórios do Afirme Alfabetização (/afirme-reading/relatorios)."""
from __future__ import annotations

import logging

from flask import jsonify, request
from flask_jwt_extended import jwt_required

from app.decorators.tenant_required import requires_city_context
from app.entitlements import require_feature
from app.permissions import get_current_user_from_token, role_required
from app.permissions.roles import Roles
from app.afirme_ler.routes import bp
from app.afirme_ler.Relatorios.escopo import RELATORIOS_ROLES
from app.afirme_ler.Relatorios.filtros import catalogo
from app.afirme_ler.Relatorios.ranking import relatorio_ranking
from app.afirme_ler.Relatorios.relatorio_escolar import relatorio_escolar
from app.afirme_ler.Relatorios.relatorio_turma import relatorio_turma

_PREFIXO = "/relatorios"


def _error_response(message: str, status: int):
    return jsonify({"error": message}), status


def _handle_service_error(error: Exception):
    if isinstance(error, LookupError):
        return _error_response(str(error), 404)
    if isinstance(error, PermissionError):
        return _error_response(str(error), 403)
    if isinstance(error, ValueError):
        return _error_response(str(error), 400)
    logging.error("Erro Afirme Ler (relatorios): %s", error, exc_info=True)
    return _error_response("Erro interno ao processar a solicitação.", 500)


@bp.route(f"{_PREFIXO}/filtros", methods=["GET"])
@jwt_required()
@require_feature("afirme_reading")
@role_required(*RELATORIOS_ROLES)
@requires_city_context
def get_relatorios_filtros():
    user = get_current_user_from_token()
    if not user:
        return _error_response("Usuário não encontrado.", 401)
    # role_required inclui aplicador automaticamente nas leituras municipais.
    if Roles.normalize(user.get("role", "")) not in RELATORIOS_ROLES:
        return _error_response("Perfil sem acesso aos relatórios.", 403)
    try:
        return jsonify(catalogo(user, request.args.to_dict())), 200
    except Exception as error:
        return _handle_service_error(error)


@bp.route(f"{_PREFIXO}/turma/<avaliacao_id>", methods=["GET"])
@jwt_required()
@require_feature("afirme_reading")
@role_required(*RELATORIOS_ROLES)
@requires_city_context
def get_relatorio_turma(avaliacao_id):
    user = get_current_user_from_token()
    if not user:
        return _error_response("Usuário não encontrado.", 401)
    # role_required inclui aplicador automaticamente nas leituras municipais.
    if Roles.normalize(user.get("role", "")) not in RELATORIOS_ROLES:
        return _error_response("Perfil sem acesso aos relatórios.", 403)
    try:
        return jsonify(relatorio_turma(user, avaliacao_id, request.args.to_dict())), 200
    except Exception as error:
        return _handle_service_error(error)


@bp.route(f"{_PREFIXO}/escolar", methods=["GET"])
@jwt_required()
@require_feature("afirme_reading")
@role_required(*RELATORIOS_ROLES)
@requires_city_context
def get_relatorio_escolar():
    user = get_current_user_from_token()
    if not user:
        return _error_response("Usuário não encontrado.", 401)
    # role_required inclui aplicador automaticamente nas leituras municipais.
    if Roles.normalize(user.get("role", "")) not in RELATORIOS_ROLES:
        return _error_response("Perfil sem acesso aos relatórios.", 403)
    try:
        return jsonify(relatorio_escolar(user, request.args.to_dict())), 200
    except Exception as error:
        return _handle_service_error(error)


@bp.route(f"{_PREFIXO}/ranking", methods=["GET"])
@jwt_required()
@require_feature("afirme_reading")
@role_required(*RELATORIOS_ROLES)
@requires_city_context
def get_relatorio_ranking():
    user = get_current_user_from_token()
    if not user:
        return _error_response("Usuário não encontrado.", 401)
    # role_required inclui aplicador automaticamente nas leituras municipais.
    if Roles.normalize(user.get("role", "")) not in RELATORIOS_ROLES:
        return _error_response("Perfil sem acesso aos relatórios.", 403)
    try:
        return jsonify(relatorio_ranking(user, request.args.to_dict())), 200
    except Exception as error:
        return _handle_service_error(error)

