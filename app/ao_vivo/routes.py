# -*- coding: utf-8 -*-
"""Rotas do AfirmePlay Ao Vivo."""
import logging

from flask import Blueprint, jsonify, request, send_file
from flask_jwt_extended import jwt_required
from redis.exceptions import RedisError
from werkzeug.exceptions import RequestEntityTooLarge

from app import db
from app.ao_vivo import consultas, individual, monitoramento, pacotes, resultados, salas
from app.ao_vivo.pacotes import AoVivoErro
from app.decorators import get_current_tenant_context, requires_city_context
from app.decorators.role_required import get_current_user_from_token, role_required
from app.entitlements.decorators import require_feature

bp = Blueprint("ao_vivo", __name__, url_prefix="/ao-vivo")

logger = logging.getLogger(__name__)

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


@bp.errorhandler(RedisError)
def _sem_redis(exc):
    db.session.rollback()
    logger.error("Ao Vivo: Redis indisponível: %s", exc)
    mensagem = "O jogo está fora do ar no momento. Tente de novo em alguns minutos."
    return jsonify({"erro": mensagem, "error": mensagem}), 503


def _sem_cache(corpo, status=200):
    resposta = jsonify(corpo)
    resposta.status_code = status
    resposta.headers["Cache-Control"] = "no-store"
    return resposta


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


@bp.route("/equipe/questoes", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required(*_PAPEIS)
@require_feature("games")
def questoes_para_equipes():
    """Questões com gabarito para o jogo em equipes ou individual no aparelho do professor."""
    city_id = str(get_current_tenant_context().city_id)
    return _sem_cache(
        pacotes.questoes_para_equipes(get_current_user_from_token(), city_id, request.get_json(silent=True))
    )


@bp.route("/salas", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required(*_PAPEIS)
@require_feature("games")
def criar_sala():
    """Abre a sala online e devolve o código da turma e a credencial do professor."""
    city_id = str(get_current_tenant_context().city_id)
    return _sem_cache(salas.criar(get_current_user_from_token(), city_id, request.get_json(silent=True)), 201)


@bp.route("/salas", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required(*_PAPEIS)
@require_feature("games")
def sala_aberta():
    city_id = str(get_current_tenant_context().city_id)
    return _sem_cache(salas.aberta(get_current_user_from_token(), city_id))


@bp.route("/salas/entrar", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required("aluno")
@require_feature("games")
def entrar_na_sala():
    city_id = str(get_current_tenant_context().city_id)
    return _sem_cache(salas.entrar(get_current_user_from_token(), city_id, request.get_json(silent=True)))


@bp.route("/metricas", methods=["GET"])
@jwt_required()
@role_required("admin")
def metricas_das_salas():
    """Métricas agregadas da sala online, lidas do Redis."""
    pacotes.soltar_conexao()
    return _sem_cache(monitoramento.metricas())


@bp.route("/individual", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required("aluno")
@require_feature("games")
def opcoes_do_individual():
    city_id = str(get_current_tenant_context().city_id)
    return _sem_cache(individual.opcoes(get_current_user_from_token(), city_id))


@bp.route("/individual", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required("aluno")
@require_feature("games")
def iniciar_individual():
    city_id = str(get_current_tenant_context().city_id)
    return _sem_cache(individual.iniciar(get_current_user_from_token(), city_id, request.get_json(silent=True)), 201)


@bp.route("/individual/<string:partida_id>", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required("aluno")
@require_feature("games")
def estado_do_individual(partida_id):
    return _sem_cache(individual.ver_modalidade(get_current_user_from_token(), partida_id))


@bp.route("/individual/<string:partida_id>/questoes/<int:numero>", methods=["GET"])
@jwt_required()
@requires_city_context
@role_required("aluno")
@require_feature("games")
def questao_do_individual(partida_id, numero):
    return _sem_cache(individual.ver_questao(get_current_user_from_token(), partida_id, numero))


@bp.route("/individual/<string:partida_id>/respostas", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required("aluno")
@require_feature("games")
def responder_individual(partida_id):
    return _sem_cache(individual.responder(get_current_user_from_token(), partida_id, request.get_json(silent=True)))


@bp.route("/individual/<string:partida_id>/ajuda", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required("aluno")
@require_feature("games")
def ajuda_do_individual(partida_id):
    return _sem_cache(individual.ajuda_modalidade(get_current_user_from_token(), partida_id, request.get_json(silent=True)))


@bp.route("/individual/<string:partida_id>/avancar", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required("aluno")
@require_feature("games")
def avancar_individual(partida_id):
    return _sem_cache(individual.avancar_modalidade(get_current_user_from_token(), partida_id, request.get_json(silent=True)))


@bp.route("/individual/<string:partida_id>/sortear", methods=["POST"])
@jwt_required()
@requires_city_context
@role_required("aluno")
@require_feature("games")
def sortear_individual(partida_id):
    return _sem_cache(individual.sortear_modalidade(get_current_user_from_token(), partida_id, request.get_json(silent=True)))


@bp.route("/resultados", methods=["POST"])
def receber_resultado():
    """Chamada pelo programa do professor, com a credencial do pacote em X-Ao-Vivo-Token."""
    request.max_content_length = MAX_RESULTADO
    pacote = resultados.autenticar(request.headers.get("X-Ao-Vivo-Token", ""))
    corpo = resultados.receber(pacote, request.get_json(silent=True))
    return jsonify(corpo), 201 if corpo["status"] == "recebida" else 200
