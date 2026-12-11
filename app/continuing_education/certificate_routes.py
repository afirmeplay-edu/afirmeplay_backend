# -*- coding: utf-8 -*-
"""Rotas REST dos certificados de Formação Continuada (Fase 5)."""
from __future__ import annotations

from io import BytesIO
import logging

from flask import Blueprint, g, jsonify, request, send_file
from flask_jwt_extended import jwt_required

from app.continuing_education.certificate_layout import catalog_payload
from app.continuing_education.certificate_storage import CertificateStorageError
from app.continuing_education.certificate_render import MAX_CERTIFICATE_FILE_BYTES
from app.continuing_education.certificate_service import CertificateService
from app.continuing_education.routes import _ALLOWED_ROLES, _handle_service_error
from app.continuing_education.services import ValidationError
from app.decorators import requires_city_context
from app.decorators.role_required import get_current_user_from_token, role_required
from app.utils.tenant_middleware import (
    TenantContext,
    city_id_to_schema_name,
    get_current_tenant_context,
    set_search_path,
)

certificate_bp = Blueprint("continuing_education_certificates", __name__, url_prefix="/continuing-education")


def _current_user_or_404():
    user = get_current_user_from_token()
    if not user:
        return None
    return user


def _storage_error(exc: Exception):
    logging.error("Falha de armazenamento em certificados de formação: %s", exc, exc_info=True)
    return jsonify({"erro": "Falha ao acessar o armazenamento dos certificados. Tente novamente."}), 503


def _guard(fn):
    """Padroniza erros de storage nas rotas de certificados."""

    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except CertificateStorageError as exc:
            return _storage_error(exc)

    wrapper.__name__ = fn.__name__
    return wrapper


def _json_body() -> dict:
    return request.get_json(silent=True) or {}


# ======================================================================
# A. Catálogo, arquivos do certificado e posições dos campos (Cards 5.1 e 5.2)
# ======================================================================


@certificate_bp.route("/certificate-catalog", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
def get_certificate_catalog():
    return jsonify({"data": catalog_payload()}), 200


@certificate_bp.route("/formations/<string:formation_id>/certificate", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
@_guard
def get_certificate_state(formation_id: str):
    user = _current_user_or_404()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        return jsonify(CertificateService.get_state(formation_id, user)), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao carregar certificado da formação")


@certificate_bp.route("/formations/<string:formation_id>/certificate/files", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
@_guard
def upload_certificate_file(formation_id: str):
    user = _current_user_or_404()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    side = (request.form.get("side") or request.args.get("side") or "front").strip().lower()
    upload = request.files.get("file")
    if upload is None:
        return jsonify({"erro": "Envie o arquivo no campo 'file' (PDF, PNG, JPG ou WebP, até 8 MB)."}), 400
    data = upload.read(MAX_CERTIFICATE_FILE_BYTES + 1)
    if len(data) > MAX_CERTIFICATE_FILE_BYTES:
        return jsonify({"erro": "O arquivo excede o limite de 8 MB."}), 413
    try:
        result = CertificateService.upload_file(formation_id, side, data, upload.filename or "certificado", user)
        return jsonify(result), 201
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao enviar arquivo do certificado")


@certificate_bp.route(
    "/formations/<string:formation_id>/certificate/files/<string:side>/content",
    methods=["GET"],
)
@jwt_required(locations=["headers", "query_string"])
@requires_city_context
@role_required(*_ALLOWED_ROLES)
@_guard
def get_certificate_file_content(formation_id: str, side: str):
    user = _current_user_or_404()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        data, mime, filename = CertificateService.get_file_content(formation_id, side, user)
        return send_file(
            BytesIO(data),
            mimetype=mime,
            as_attachment=False,
            download_name=filename,
            max_age=3600,
        )
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao carregar arquivo do certificado")


@certificate_bp.route(
    "/formations/<string:formation_id>/certificate/files/<string:side>",
    methods=["DELETE"],
)
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
@_guard
def delete_certificate_file(formation_id: str, side: str):
    user = _current_user_or_404()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        return jsonify(CertificateService.delete_file(formation_id, side, user)), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao remover arquivo do certificado")


@certificate_bp.route("/formations/<string:formation_id>/certificate/fields", methods=["PUT"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
@_guard
def save_certificate_fields(formation_id: str):
    user = _current_user_or_404()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        return jsonify(CertificateService.save_fields(formation_id, user, _json_body())), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao salvar posições dos campos")


@certificate_bp.route("/formations/<string:formation_id>/certificate/preview", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
@_guard
def preview_certificate(formation_id: str):
    user = _current_user_or_404()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        data = CertificateService.preview_pdf(formation_id, user, _json_body())
        return send_file(
            BytesIO(data),
            mimetype="application/pdf",
            as_attachment=False,
            download_name="pre-visualizacao-certificado.pdf",
        )
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao gerar pré-visualização do certificado")


# ======================================================================
# B. Emissão (Cards 5.3 e 5.4)
# ======================================================================


@certificate_bp.route("/formations/<string:formation_id>/certificates", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
@_guard
def issue_certificate(formation_id: str):
    user = _current_user_or_404()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    user_id = str(_json_body().get("userId") or "").strip()
    if not user_id:
        return jsonify({"erro": "Informe o profissional (userId)."}), 400
    try:
        return jsonify(CertificateService.issue(formation_id, user_id, user)), 201
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao emitir certificado")


@certificate_bp.route("/formations/<string:formation_id>/certificates/batch", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
@_guard
def issue_certificates_batch(formation_id: str):
    user = _current_user_or_404()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    body = _json_body()
    user_ids = body.get("userIds")
    if not isinstance(user_ids, list):
        return jsonify({"erro": "Envie 'userIds' como lista."}), 400
    try:
        return jsonify(CertificateService.issue_batch(formation_id, user_ids, user)), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao emitir certificados em lote")


# ======================================================================
# C. Histórico, download, lote em ZIP, revogação e validação (Cards 5.5 e 5.6)
# ======================================================================


@certificate_bp.route("/certificates", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
@_guard
def list_certificates():
    user = _current_user_or_404()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        result = CertificateService.list_certificates(
            user,
            search=request.args.get("search"),
            formation_id=request.args.get("formationId"),
            status=request.args.get("status"),
            limit=request.args.get("limit", 100, type=int),
            offset=request.args.get("offset", 0, type=int),
        )
        return jsonify(result), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao listar certificados")


@certificate_bp.route("/certificates/archive", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
@_guard
def download_certificates_archive():
    user = _current_user_or_404()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    raw_ids = request.args.getlist("ids")
    ids = [part for raw in raw_ids for part in raw.split(",") if part.strip()]
    try:
        data, filename = CertificateService.build_archive(ids, user)
        return send_file(
            BytesIO(data),
            mimetype="application/zip",
            as_attachment=True,
            download_name=filename,
        )
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao gerar arquivo de certificados")


@certificate_bp.route("/certificates/validate/<string:code>", methods=["GET"])
def validate_certificate_public(code: str):
    """Validação pública do QR Code (sem JWT). Usa o subdomínio do município ou `cityId`/`city_id` na query."""
    city_id = request.args.get("cityId") or request.args.get("city_id") or request.args.get("city")
    try:
        if city_id:
            schema = city_id_to_schema_name(str(city_id))
            ctx = getattr(g, "tenant_context", None) or TenantContext()
            ctx.city_id = str(city_id)
            ctx.schema = schema
            ctx.has_tenant_context = True
            g.tenant_context = ctx
            set_search_path(schema)
        else:
            ctx = get_current_tenant_context()
            if ctx and ctx.has_tenant_context and ctx.city_id:
                city_id = str(ctx.city_id)
            else:
                raise ValidationError("Município não identificado para validação do certificado.")
        payload = CertificateService.validate_code(code, city_id=city_id)
        return jsonify(payload), 200
    except Exception as exc:
        if isinstance(exc, LookupError):
            return jsonify({"valid": False, "erro": str(exc)}), 404
        if isinstance(exc, ValidationError):
            return jsonify({"valid": False, "erro": str(exc)}), 400
        logging.error("Erro ao validar certificado de formação continuada: %s", exc, exc_info=True)
        return jsonify({"valid": False, "erro": "Erro ao validar certificado"}), 500


@certificate_bp.route("/certificates/<string:certificate_id>", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
@_guard
def get_certificate(certificate_id: str):
    user = _current_user_or_404()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        return jsonify(CertificateService.get_certificate(certificate_id, user)), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao carregar certificado")


@certificate_bp.route("/certificates/<string:certificate_id>/pdf", methods=["GET"])
@jwt_required(locations=["headers", "query_string"])
@requires_city_context
@role_required(*_ALLOWED_ROLES)
@_guard
def download_certificate_pdf(certificate_id: str):
    user = _current_user_or_404()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        data, filename = CertificateService.get_certificate_pdf(certificate_id, user)
        return send_file(
            BytesIO(data),
            mimetype="application/pdf",
            as_attachment=False,
            download_name=filename,
        )
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao baixar certificado")


@certificate_bp.route("/certificates/<string:certificate_id>/revoke", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required(*_ALLOWED_ROLES)
@_guard
def revoke_certificate(certificate_id: str):
    user = _current_user_or_404()
    if not user:
        return jsonify({"erro": "Usuário não encontrado"}), 404
    try:
        return jsonify(CertificateService.revoke(certificate_id, _json_body().get("reason"), user)), 200
    except Exception as exc:
        return _handle_service_error(exc, "Erro ao revogar certificado")
