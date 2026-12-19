from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required
from sqlalchemy import func

from app import db
from app.decorators.role_required import role_required
from app.models.matriz import Matriz
from app.models.skill import Skill
from app.utils.skill_matriz import normalize_matriz_name
from app.utils.uuid_helpers import ensure_uuid

import logging

matriz_bp = Blueprint("matriz_bp", __name__)

_WRITE_ROLES = ("admin", "professor", "coordenador", "diretor", "tecadm")


def _matriz_to_dict(matriz):
    return {
        "id": str(matriz.id),
        "name": matriz.name,
        "system": bool(matriz.system),
    }


def _find_matriz_by_name(name):
    return Matriz.query.filter(func.lower(Matriz.name) == name.lower()).first()


def _skill_ids_from_payload(data):
    raw = data.get("skill_ids") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        return None, "skill_ids deve ser uma lista"
    ids = []
    seen = set()
    for item in raw:
        skill_uuid = ensure_uuid(item)
        if skill_uuid is None:
            return None, f"skill_id inválido: {item}"
        key = str(skill_uuid)
        if key not in seen:
            seen.add(key)
            ids.append(skill_uuid)
    return ids, None


@matriz_bp.route("/matrizes", methods=["GET"])
def list_matrizes():
    """Lista as matrizes cadastradas, para o select do frontend."""
    try:
        rows = Matriz.query.order_by(Matriz.system.desc(), Matriz.name.asc()).all()
        return jsonify([_matriz_to_dict(row) for row in rows]), 200
    except Exception as e:
        logging.error(f"Erro ao listar matrizes: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@matriz_bp.route("/matrizes", methods=["POST"])
@jwt_required()
@role_required(*_WRITE_ROLES)
def create_matriz():
    """Cria uma matriz. Body: { "name": "SPAECE" }."""
    try:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Corpo JSON obrigatório"}), 400
        name, err = normalize_matriz_name(data.get("name"))
        if err:
            return jsonify({"error": err}), 400
        existing = _find_matriz_by_name(name)
        if existing:
            return jsonify({
                "error": "Já existe uma matriz com este nome",
                "id": str(existing.id),
                "name": existing.name,
            }), 409
        matriz = Matriz(name=name, system=False)
        db.session.add(matriz)
        db.session.commit()
        return jsonify(_matriz_to_dict(matriz)), 201
    except Exception as e:
        db.session.rollback()
        logging.error(f"Erro ao criar matriz: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@matriz_bp.route("/matrizes/<matriz_id>", methods=["GET"])
def get_matriz(matriz_id):
    try:
        matriz_uuid = ensure_uuid(matriz_id)
        if not matriz_uuid:
            return jsonify({"error": "ID da matriz inválido"}), 400
        matriz = Matriz.query.get(matriz_uuid)
        if not matriz:
            return jsonify({"error": "Matriz não encontrada"}), 404
        return jsonify(_matriz_to_dict(matriz)), 200
    except Exception as e:
        logging.error(f"Erro ao buscar matriz {matriz_id}: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@matriz_bp.route("/matrizes/<matriz_id>", methods=["PATCH"])
@jwt_required()
@role_required(*_WRITE_ROLES)
def update_matriz(matriz_id):
    """Renomeia uma matriz. Body: { "name": "..." }."""
    try:
        matriz_uuid = ensure_uuid(matriz_id)
        if not matriz_uuid:
            return jsonify({"error": "ID da matriz inválido"}), 400
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or "name" not in data:
            return jsonify({"error": "name é obrigatório"}), 400
        name, err = normalize_matriz_name(data.get("name"))
        if err:
            return jsonify({"error": err}), 400
        matriz = Matriz.query.get(matriz_uuid)
        if not matriz:
            return jsonify({"error": "Matriz não encontrada"}), 404
        existing = _find_matriz_by_name(name)
        if existing and existing.id != matriz.id:
            return jsonify({
                "error": "Já existe uma matriz com este nome",
                "id": str(existing.id),
                "name": existing.name,
            }), 409
        matriz.name = name
        db.session.commit()
        return jsonify(_matriz_to_dict(matriz)), 200
    except Exception as e:
        db.session.rollback()
        logging.error(f"Erro ao atualizar matriz {matriz_id}: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@matriz_bp.route("/matrizes/<matriz_id>", methods=["DELETE"])
@jwt_required()
@role_required(*_WRITE_ROLES)
def delete_matriz(matriz_id):
    """Remove uma matriz criada pelo usuário. As cinco iniciais não podem ser apagadas."""
    try:
        matriz_uuid = ensure_uuid(matriz_id)
        if not matriz_uuid:
            return jsonify({"error": "ID da matriz inválido"}), 400
        matriz = Matriz.query.get(matriz_uuid)
        if not matriz:
            return jsonify({"error": "Matriz não encontrada"}), 404
        if matriz.system:
            return jsonify({"error": "Matriz inicial não pode ser removida"}), 400
        db.session.delete(matriz)
        db.session.commit()
        return jsonify({"message": "Matriz removida com sucesso"}), 200
    except Exception as e:
        db.session.rollback()
        logging.error(f"Erro ao deletar matriz {matriz_id}: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@matriz_bp.route("/matrizes/<matriz_id>/skills", methods=["GET"])
def list_matriz_skills(matriz_id):
    """Habilidades ligadas a esta matriz."""
    try:
        from app.routes.skill_routes import _skill_to_dict

        matriz_uuid = ensure_uuid(matriz_id)
        if not matriz_uuid:
            return jsonify({"error": "ID da matriz inválido"}), 400
        matriz = Matriz.query.get(matriz_uuid)
        if not matriz:
            return jsonify({"error": "Matriz não encontrada"}), 404
        skills = Skill.query.filter(Skill.matrizes.any(Matriz.id == matriz.id)).all()
        return jsonify([_skill_to_dict(skill) for skill in skills]), 200
    except Exception as e:
        logging.error(f"Erro ao listar habilidades da matriz {matriz_id}: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@matriz_bp.route("/matrizes/<matriz_id>/skills", methods=["PUT"])
@jwt_required()
@role_required(*_WRITE_ROLES)
def replace_matriz_skills(matriz_id):
    """
    Substitui as habilidades desta matriz.
    Body: { "skill_ids": ["...", "..."] }.
    Não desfaz vínculos da mesma habilidade com outras matrizes.
    """
    try:
        from app.routes.skill_routes import _skill_to_dict

        matriz_uuid = ensure_uuid(matriz_id)
        if not matriz_uuid:
            return jsonify({"error": "ID da matriz inválido"}), 400
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Corpo JSON obrigatório"}), 400
        skill_ids, err = _skill_ids_from_payload(data)
        if err:
            return jsonify({"error": err}), 400

        matriz = Matriz.query.get(matriz_uuid)
        if not matriz:
            return jsonify({"error": "Matriz não encontrada"}), 404

        skills = []
        if skill_ids:
            skills = Skill.query.filter(Skill.id.in_(skill_ids)).all()
            found = {skill.id for skill in skills}
            missing = [str(sid) for sid in skill_ids if sid not in found]
            if missing:
                return jsonify({"error": "Habilidade não encontrada", "skill_ids": missing}), 404

        current = Skill.query.filter(Skill.matrizes.any(Matriz.id == matriz.id)).all()
        wanted = {skill.id for skill in skills}
        for skill in current:
            if skill.id not in wanted:
                skill.matrizes = [m for m in (skill.matrizes or []) if m.id != matriz.id]
        for skill in skills:
            if all(m.id != matriz.id for m in (skill.matrizes or [])):
                skill.matrizes.append(matriz)

        db.session.commit()
        linked = Skill.query.filter(Skill.matrizes.any(Matriz.id == matriz.id)).all()
        return jsonify({
            "matriz": _matriz_to_dict(matriz),
            "skills": [_skill_to_dict(skill) for skill in linked],
            "count": len(linked),
        }), 200
    except Exception as e:
        db.session.rollback()
        logging.error(f"Erro ao ligar habilidades da matriz {matriz_id}: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@matriz_bp.route("/matrizes/<matriz_id>/skills", methods=["POST"])
@jwt_required()
@role_required(*_WRITE_ROLES)
def add_matriz_skills(matriz_id):
    """Acrescenta habilidades a esta matriz, sem tirar as que já estão ligadas."""
    try:
        from app.routes.skill_routes import _skill_to_dict

        matriz_uuid = ensure_uuid(matriz_id)
        if not matriz_uuid:
            return jsonify({"error": "ID da matriz inválido"}), 400
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Corpo JSON obrigatório"}), 400
        skill_ids, err = _skill_ids_from_payload(data)
        if err:
            return jsonify({"error": err}), 400
        if not skill_ids:
            return jsonify({"error": "skill_ids não pode ser vazio"}), 400

        matriz = Matriz.query.get(matriz_uuid)
        if not matriz:
            return jsonify({"error": "Matriz não encontrada"}), 404

        skills = Skill.query.filter(Skill.id.in_(skill_ids)).all()
        found = {skill.id for skill in skills}
        missing = [str(sid) for sid in skill_ids if sid not in found]
        if missing:
            return jsonify({"error": "Habilidade não encontrada", "skill_ids": missing}), 404

        for skill in skills:
            if all(m.id != matriz.id for m in (skill.matrizes or [])):
                skill.matrizes.append(matriz)
        db.session.commit()
        linked = Skill.query.filter(Skill.matrizes.any(Matriz.id == matriz.id)).all()
        return jsonify({
            "matriz": _matriz_to_dict(matriz),
            "skills": [_skill_to_dict(skill) for skill in linked],
            "count": len(linked),
        }), 200
    except Exception as e:
        db.session.rollback()
        logging.error(f"Erro ao acrescentar habilidades da matriz {matriz_id}: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@matriz_bp.route("/matrizes/<matriz_id>/skills/<skill_id>", methods=["DELETE"])
@jwt_required()
@role_required(*_WRITE_ROLES)
def unlink_matriz_skill(matriz_id, skill_id):
    """Tira a habilidade desta matriz. A habilidade e as outras matrizes permanecem."""
    try:
        matriz_uuid = ensure_uuid(matriz_id)
        skill_uuid = ensure_uuid(skill_id)
        if not matriz_uuid:
            return jsonify({"error": "ID da matriz inválido"}), 400
        if not skill_uuid:
            return jsonify({"error": "ID da habilidade inválido"}), 400
        matriz = Matriz.query.get(matriz_uuid)
        if not matriz:
            return jsonify({"error": "Matriz não encontrada"}), 404
        skill = Skill.query.get(skill_uuid)
        if not skill:
            return jsonify({"error": "Habilidade não encontrada"}), 404
        skill.matrizes = [m for m in (skill.matrizes or []) if m.id != matriz.id]
        db.session.commit()
        return jsonify({"message": "Habilidade desligada da matriz"}), 200
    except Exception as e:
        db.session.rollback()
        logging.error(
            f"Erro ao desligar habilidade {skill_id} da matriz {matriz_id}: {str(e)}",
            exc_info=True,
        )
        return jsonify({"error": str(e)}), 500
