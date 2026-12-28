# -*- coding: utf-8 -*-
"""Rotas do AfirmePlay Ao Vivo."""
from flask import Blueprint, jsonify, request, send_file
from flask_jwt_extended import jwt_required
from werkzeug.exceptions import RequestEntityTooLarge

from app import db
from app.ao_vivo import consultas, pacotes, resultados
from app.ao_vivo.pacotes import AoVivoErro
from app.decorators import get_current_tenant_context, requires_city_context
from app.decorators.role_required import get_current_user_from_token, role_required
from app.entitlements.decorators import require_feature

bp = Blueprint("ao_vivo", __name__, url_prefix="/ao-vivo")

_PAPEIS = ("admin", "tecadm", "diretor", "coordenador", "professor")
MAX_RESULTADO = 5 * 1024 * 1024


@bp.errorhandler(AoVivoErro)
def _erro_conhecido(exc):
    db.session.rollback()
    # "erro" é lido pelo programa do professor; "error", pelo frontend.
    return jsonify({"erro": str(exc), "error": str(exc), **exc.extra}), exc.status


@bp.errorhandler(RequestEntityTooLarge)
def _grande_demais(_exc):
    return jsonify({"erro": "O arquivo de resultado é grande demais."}), 413


@bp.route("/turmas", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_PAPEIS)
@require_feature("games")
def turmas():
    return jsonify(consultas.listar_turmas(get_current_user_from_token()))


@bp.route("/questoes", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_PAPEIS)
@require_feature("games")
def questoes():
    """Filtros: disciplina, ano, dificuldade, busca, minhas=1 e pagina."""
    city_id = str(get_current_tenant_context().city_id)
    return jsonify(consultas.listar_questoes(get_current_user_from_token(), city_id, request.args))


@bp.route("/partidas", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_PAPEIS)
@require_feature("games")
def partidas():
    """Filtros: class_id e pagina."""
    return jsonify(consultas.listar_partidas(get_current_user_from_token(), request.args))


@bp.route("/partidas/<string:partida_id>", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_PAPEIS)
@require_feature("games")
def partida(partida_id):
    return jsonify(consultas.ver_partida(get_current_user_from_token(), partida_id))


@bp.route("/pacotes/conferir", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required(*_PAPEIS)
@require_feature("games")
def conferir_pacote():
    """Mostra, antes do download, quais questões podem ser usadas."""
    city_id = str(get_current_tenant_context().city_id)
    return jsonify(pacotes.conferir(get_current_user_from_token(), city_id, request.get_json(silent=True)))


@bp.route("/pacotes", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required(*_PAPEIS)
@require_feature("games")
def baixar_pacote():
    """ZIP com o programa e a turma ou, com somente_dados, apenas o arquivo da turma."""
    city_id = str(get_current_tenant_context().city_id)
    arquivo, tamanho, nome = pacotes.gerar_download(
        get_current_user_from_token(), city_id, request.get_json(silent=True), request.url_root
    )
    tipo = "application/zip" if nome.endswith(".zip") else "application/octet-stream"
    resposta = send_file(arquivo, mimetype=tipo, as_attachment=True, download_name=nome)
    resposta.content_length = tamanho
    resposta.headers["Cache-Control"] = "no-store"  # contém nomes e gabarito
    return resposta


@bp.route("/resultados", methods=["POST"])
def receber_resultado():
    """Chamada pelo programa do professor, com a credencial do pacote em X-Ao-Vivo-Token."""
    request.max_content_length = MAX_RESULTADO
    pacote = resultados.autenticar(request.headers.get("X-Ao-Vivo-Token", ""))
    corpo = resultados.receber(pacote, request.get_json(silent=True))
    return jsonify(corpo), 201 if corpo["status"] == "recebida" else 200
