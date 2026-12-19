from flask import Blueprint, jsonify, request, send_file
from app.models.skill import Skill
from app.models.matriz import Matriz
from app.models.grades import Grade
from app.models.subject import Subject
from app.models.question import Question
from app.models.test import Test
from app.models.classTest import ClassTest
from app import db
from flask_jwt_extended import jwt_required
from app.decorators.role_required import role_required, get_current_user_from_token
from app.permissions.utils import get_teacher_classes
from app.utils.question_helpers import get_questions_from_test
from app.utils.uuid_helpers import ensure_uuid, ensure_uuid_list
from app.utils.tenant_middleware import set_search_path, city_id_to_schema_name
from app.routes.answer_sheet_evaluation_listing import (
    collect_skill_ids_for_answer_sheet_gabarito,
    fetch_answer_sheet_gabarito_for_detail,
    is_answer_sheet_report_entity,
)
from app.permissions.rules import get_user_permission_scope
from app.utils.eja_grade_mapping import get_effective_grade_id_for_skills
from sqlalchemy import and_, func, or_

from app.utils.skill_matriz import (
    MATRIZES_COM_DX_PROVISORIO,
    infer_matriz_from_code,
    parse_matriz_filter,
)
from app.utils.skill_sheet import (
    build_skill_template,
    fold_text,
    read_skill_sheet,
    split_cell_list,
)

import logging

skill_bp = Blueprint('skill_bp', __name__)


def _matrizes_payload(skill):
    rows = sorted(skill.matrizes or [], key=lambda m: (m.name or "").lower())
    return [{"id": str(m.id), "name": m.name} for m in rows]


def _skill_to_dict(skill):
    """Retorna dicionário padrão de uma skill para resposta JSON. grade_ids: lista de IDs das turmas."""
    grade_ids = [str(g.id) for g in (skill.grades or [])]
    matrizes = _matrizes_payload(skill)
    return {
        "id": str(skill.id),
        "code": skill.code,
        "description": skill.description,
        "subject_id": skill.subject_id,
        "grade_ids": grade_ids,
        "grade_id": grade_ids[0] if grade_ids else None,  # compatibilidade: primeiro da lista
        "matrizes": matrizes,
        "matriz_ids": [item["id"] for item in matrizes],
        # compatibilidade: primeiro nome, ou null se a habilidade não tiver matriz
        "matriz": matrizes[0]["name"] if matrizes else None,
    }


def _find_matriz(token):
    """Localiza matriz por id ou por nome. Retorna (matriz, erro)."""
    if token is None:
        return None, None
    text = str(token).strip()
    if not text:
        return None, None
    matriz_uuid = ensure_uuid(text)
    if matriz_uuid:
        matriz = Matriz.query.get(matriz_uuid)
        if not matriz:
            return None, "Matriz não encontrada"
        return matriz, None
    matriz = Matriz.query.filter(func.lower(Matriz.name) == text.lower()).first()
    if not matriz:
        return None, "Matriz não encontrada"
    return matriz, None


def _resolve_filter_matriz(matriz_raw, matriz_id_raw):
    """Resolve matriz ou matriz_id da query. Retorna (matriz, erro). matriz None = sem filtro."""
    matriz_id = (matriz_id_raw or "").strip() or None
    if matriz_id:
        matriz_uuid = ensure_uuid(matriz_id)
        if not matriz_uuid:
            return None, "matriz_id inválido"
        matriz = Matriz.query.get(matriz_uuid)
        if not matriz:
            return None, "Matriz não encontrada"
        return matriz, None
    token, err = parse_matriz_filter(matriz_raw)
    if err:
        return None, err
    if not token:
        return None, None
    return _find_matriz(token)


def _matrizes_from_payload(data, code=None, infer_if_absent=False):
    """
    Lê matriz_ids, matrizes ou matriz do body.

    Retorna (informado, lista de Matriz, erro).
    Lista vazia com informado True limpa os vínculos.
    """
    if not isinstance(data, dict):
        return False, [], None

    if "matriz_ids" in data:
        raw = data.get("matriz_ids")
        if raw is None:
            return True, [], None
        if not isinstance(raw, list):
            return True, [], "matriz_ids deve ser uma lista"
        found = []
        seen = set()
        for item in raw:
            if item in (None, ""):
                continue
            matriz, err = _find_matriz(item)
            if err:
                return True, [], err
            if matriz.id not in seen:
                seen.add(matriz.id)
                found.append(matriz)
        return True, found, None

    if "matrizes" in data:
        raw = data.get("matrizes")
        if raw is None:
            return True, [], None
        if not isinstance(raw, list):
            return True, [], "matrizes deve ser uma lista"
        found = []
        seen = set()
        for item in raw:
            name = item.get("name") if isinstance(item, dict) else item
            if name in (None, ""):
                continue
            matriz, err = _find_matriz(name if not isinstance(item, dict) or not item.get("id") else item.get("id"))
            if err:
                return True, [], err
            if matriz.id not in seen:
                seen.add(matriz.id)
                found.append(matriz)
        return True, found, None

    if "matriz" in data:
        raw = data.get("matriz")
        if raw is None or (isinstance(raw, str) and not str(raw).strip()):
            return True, [], None
        matriz, err = _find_matriz(raw)
        if err:
            return True, [], err
        return True, [matriz], None

    if infer_if_absent and code:
        inferred = infer_matriz_from_code(code)
        if inferred:
            matriz, err = _find_matriz(inferred)
            if err:
                return False, [], None
            return True, [matriz], None
    return False, [], None


def _attach_matrizes(skill, matrizes):
    skill.matrizes = list(matrizes or [])


def _filtered_skills(subject_id, grade_id, matriz_raw, matriz_id_raw=None):
    """
    Aplica só os filtros que vieram preenchidos.
    matriz ausente, vazia, todos ou todas não restringe por matriz.
    Retorna (lista, mensagem_erro).
    """
    matriz, err = _resolve_filter_matriz(matriz_raw, matriz_id_raw)
    if err:
        return None, err

    query = Skill.query
    if subject_id:
        query = query.filter(Skill.subject_id == str(subject_id).strip())
    if grade_id:
        effective_grade_id = get_effective_grade_id_for_skills(grade_id)
        grade_uuid = ensure_uuid(effective_grade_id)
        if not grade_uuid:
            return None, "grade_id inválido"
        query = query.filter(Skill.grades.any(Grade.id == grade_uuid))
    if matriz:
        linked = Skill.matrizes.any(Matriz.id == matriz.id)
        system_name = (matriz.name or "").upper()
        if system_name in MATRIZES_COM_DX_PROVISORIO:
            # D1/D2 ainda sem nenhuma matriz aparecem em SAEB e em SAVEAL.
            query = query.filter(
                or_(
                    linked,
                    and_(
                        ~Skill.matrizes.any(),
                        Skill.code.op("~*")(r"^D[0-9]+$"),
                    ),
                )
            )
        else:
            query = query.filter(linked)
    return query.all(), None


def _grade_uuids_from_payload(data):
    """Extrai grade_ids / grade_id. Retorna (lista, erro). Lista vazia se não veio série."""
    grade_ids = data.get("grade_ids")
    if not grade_ids and data.get("grade_id") not in (None, ""):
        grade_ids = [data.get("grade_id")]
    if not isinstance(grade_ids, list):
        grade_ids = []
    grade_uuids = []
    for gid in grade_ids:
        if gid in (None, ""):
            continue
        gu = ensure_uuid(gid)
        if gu is None:
            return None, f"grade_id inválido: {gid}"
        grade_uuids.append(gu)
    return grade_uuids, None


def _attach_grades(skill, grade_uuids):
    for gu in grade_uuids:
        grade = Grade.query.get(gu)
        if grade:
            skill.grades.append(grade)

@skill_bp.route('/skills', methods=['GET'])
def get_all_skills():
    """
    Lista habilidades. Cada filtro da query só entra se vier preenchido:
    subject_id (disciplina), grade_id (série, com de-para de EJA) e matriz.
    matriz=todos ou todas (ou ausente) não filtra por matriz: entram também
    as habilidades sem matriz.
    ---
    tags:
      - Skills
    parameters:
      - name: subject_id
        in: query
        type: string
        required: false
      - name: grade_id
        in: query
        type: string
        required: false
      - name: matriz
        in: query
        type: string
        required: false
        description: Nome ou id da matriz, todos ou todas.
    responses:
      200:
        description: Lista de skills retornada com sucesso.
        schema:
          type: array
          items:
            $ref: '#/definitions/Skill'
      400:
        description: Filtro inválido.
      500:
        description: Erro interno no servidor.
    """
    try:
        subject_id = (request.args.get("subject_id") or "").strip() or None
        grade_id = (request.args.get("grade_id") or "").strip() or None
        skills, err = _filtered_skills(
            subject_id,
            grade_id,
            request.args.get("matriz"),
            request.args.get("matriz_id"),
        )
        if err:
            return jsonify({"error": err}), 400
        return jsonify([_skill_to_dict(skill) for skill in skills]), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@skill_bp.route('/skills', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def create_skill():
    """
    Cria uma nova habilidade (skill) no banco.
    Body JSON: code (obrigatório), description (obrigatório), subject_id (opcional),
    grade_id (opcional, uma turma) ou grade_ids (opcional, lista de turmas),
    matriz, matrizes ou matriz_ids (opcional). Uma habilidade pode ter várias matrizes.
    """
    try:
        data = request.get_json(silent=True)
        if not data:
            return jsonify({"error": "Corpo JSON obrigatório"}), 400

        code = (data.get("code") or "").strip()
        description = (data.get("description") or "").strip()
        if not code:
            return jsonify({"error": "code é obrigatório"}), 400
        if not description:
            return jsonify({"error": "description é obrigatório"}), 400

        _, matrizes, matriz_err = _matrizes_from_payload(data, code=code, infer_if_absent=True)
        if matriz_err:
            return jsonify({"error": matriz_err}), 400

        subject_id = data.get("subject_id")
        if subject_id is not None and subject_id != "":
            subject_id = str(subject_id).strip() or None
        else:
            subject_id = None

        grade_uuids, grade_err = _grade_uuids_from_payload(data)
        if grade_err:
            return jsonify({"error": grade_err}), 400

        skill = Skill(
            code=code,
            description=description,
            subject_id=subject_id,
        )
        db.session.add(skill)
        db.session.flush()
        _attach_grades(skill, grade_uuids)
        _attach_matrizes(skill, matrizes)
        db.session.commit()
        return jsonify(_skill_to_dict(skill)), 201
    except Exception as e:
        db.session.rollback()
        logging.error(f"Erro ao criar skill: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


def _parse_skill_item(data, index):
    """
    Valida e extrai campos de um item de skill para criação.
    Retorna (skill_kwargs, None) em sucesso ou (None, mensagem_erro) em falha.
    """
    if not isinstance(data, dict):
        return None, "item deve ser um objeto"
    code = (data.get("code") or "").strip()
    description = (data.get("description") or "").strip()
    if not code:
        return None, "code é obrigatório"
    if not description:
        return None, "description é obrigatório"
    _, matrizes, matriz_err = _matrizes_from_payload(data, code=code, infer_if_absent=True)
    if matriz_err:
        return None, matriz_err
    subject_id = data.get("subject_id")
    if subject_id is not None and subject_id != "":
        subject_id = str(subject_id).strip() or None
    else:
        subject_id = None
    grade_uuids, grade_err = _grade_uuids_from_payload(data)
    if grade_err:
        return None, "grade_id inválido"
    return {
        "code": code,
        "description": description,
        "subject_id": subject_id,
        "matrizes": matrizes,
        "grade_ids": grade_uuids,
    }, None


def _grade_sheet_label(grade):
    """Nome da série exatamente como está cadastrado no sistema."""
    return (grade.name or "").strip()


def _lookup_by_name(rows, token, label):
    """
    rows: lista de objetos com id e um texto de busca.
    token pode ser UUID ou nome.
    Retorna (objeto, erro).
    """
    text = (token or "").strip()
    if not text:
        return None, None
    wanted_uuid = ensure_uuid(text)
    if wanted_uuid:
        for row in rows:
            if str(row.id) == str(wanted_uuid) or str(row.id) == text:
                return row, None
        return None, f"{label} não encontrada: {text}"

    folded = fold_text(text)
    matches = [row for row in rows if fold_text(row._sheet_name) == folded]
    if not matches and label == "Série":
        matches = [row for row in rows if fold_text(row.name) == folded]
    if not matches:
        return None, f"{label} não encontrada: {text}"
    if len(matches) > 1:
        return None, f"{label} ambígua: {text}. Use o nome da lista da planilha"
    return matches[0], None


def _resolve_sheet_matrizes(cell):
    names = split_cell_list(cell)
    found = []
    seen = set()
    all_matrizes = Matriz.query.all()
    for row in all_matrizes:
        row._sheet_name = row.name
    for name in names:
        matriz, err = _lookup_by_name(all_matrizes, name, "Matriz")
        if err:
            return None, err
        if matriz.id not in seen:
            seen.add(matriz.id)
            found.append(matriz)
    return found, None


def _find_existing_skill(code, subject_id):
    query = Skill.query.filter(func.lower(Skill.code) == code.lower())
    if subject_id:
        query = query.filter(Skill.subject_id == str(subject_id))
    else:
        query = query.filter(or_(Skill.subject_id.is_(None), Skill.subject_id == ""))
    matches = query.all()
    if len(matches) > 1:
        return None, "Há mais de uma habilidade com este código e disciplina"
    if not matches:
        return None, None
    return matches[0], None


def _import_skill_rows(rows):
    """Aplica as linhas da planilha. Retorna o dicionário de resposta."""
    subjects = Subject.query.all()
    for subject in subjects:
        subject._sheet_name = (subject.name or "").strip()
    grades = Grade.query.all()
    for grade in grades:
        grade._sheet_name = _grade_sheet_label(grade)

    created = []
    updated = []
    warnings = []
    errors = []

    for item in rows:
        row_no = item["row"]
        code = item.get("codigo") or ""
        description = item.get("descricao") or ""
        if not code:
            errors.append({"row": row_no, "error": "codigo é obrigatório"})
            continue
        if not description:
            errors.append({"row": row_no, "error": "descricao é obrigatória"})
            continue

        subject = None
        if item.get("disciplina"):
            subject, err = _lookup_by_name(subjects, item["disciplina"], "Disciplina")
            if err:
                errors.append({"row": row_no, "error": err})
                continue
        subject_id = str(subject.id) if subject else None

        grade_uuids = []
        grade_error = None
        for grade_token in split_cell_list(item.get("serie")):
            grade, err = _lookup_by_name(grades, grade_token, "Série")
            if err:
                grade_error = err
                break
            grade_uuids.append(grade.id)
        if grade_error:
            errors.append({"row": row_no, "error": grade_error})
            continue

        matrizes, matriz_err = _resolve_sheet_matrizes(item.get("matriz"))
        if matriz_err:
            errors.append({"row": row_no, "error": matriz_err})
            continue

        existing, find_err = _find_existing_skill(code, subject_id)
        if find_err:
            errors.append({"row": row_no, "error": find_err})
            continue

        if existing:
            if not matrizes:
                warnings.append({
                    "row": row_no,
                    "warning": f"Habilidade {code} já existe e a linha não trouxe matriz",
                })
                continue
            current_ids = {m.id for m in (existing.matrizes or [])}
            already = [m.name for m in matrizes if m.id in current_ids]
            missing = [m for m in matrizes if m.id not in current_ids]
            if not missing:
                warnings.append({
                    "row": row_no,
                    "warning": (
                        f"Habilidade {code} já possui a matriz "
                        + ", ".join(already)
                    ),
                })
                continue
            for matriz in missing:
                existing.matrizes.append(matriz)
            updated.append(_skill_to_dict(existing))
            if already:
                warnings.append({
                    "row": row_no,
                    "warning": (
                        f"Habilidade {code} já possuía a matriz "
                        + ", ".join(already)
                        + ". As demais foram acrescentadas"
                    ),
                })
            continue

        skill = Skill(code=code, description=description, subject_id=subject_id)
        db.session.add(skill)
        db.session.flush()
        _attach_grades(skill, grade_uuids)
        _attach_matrizes(skill, matrizes)
        created.append(_skill_to_dict(skill))

    return created, updated, warnings, errors


@skill_bp.route('/skills/batch/template', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def download_skills_batch_template():
    """Gera a planilha base para o usuário preencher e enviar no lote."""
    try:
        # Mesma fonte de GET /subjects: só disciplinas cadastradas em public.subject.
        subjects = [
            ((subject.name or "").strip(), str(subject.id))
            for subject in Subject.query.order_by(Subject.name.asc()).all()
            if (subject.name or "").strip()
        ]
        grades = [
            (_grade_sheet_label(grade), str(grade.id))
            for grade in Grade.query.order_by(Grade.name.asc()).all()
            if _grade_sheet_label(grade)
        ]
        matrizes = [
            ((matriz.name or "").strip(), str(matriz.id))
            for matriz in Matriz.query.order_by(Matriz.name.asc()).all()
            if (matriz.name or "").strip()
        ]
        output = build_skill_template(subjects, grades, matrizes)
        return send_file(
            output,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name="modelo_habilidades.xlsx",
        )
    except Exception as e:
        logging.error(f"Erro ao gerar planilha de habilidades: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@skill_bp.route('/skills/batch', methods=['POST'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def create_skills_batch():
    """
    Cria várias habilidades em lote via JSON ou planilha .xlsx.
    JSON: { "skills": [ { "code", "description", "subject_id?", "grade_id?", "matriz_ids?" }, ... ] }
    Planilha: multipart com o campo file. A coluna matriz é obrigatória; célula vazia entra sem matriz.
    Retorna lista de habilidades criadas e lista de erros por índice (itens inválidos são ignorados).
    """
    try:
        upload = request.files.get("file") if request.files else None
        if upload and upload.filename:
            rows, sheet_err = read_skill_sheet(upload)
            if sheet_err:
                return jsonify({"error": sheet_err}), 400
            created, updated, warnings, errors = _import_skill_rows(rows)
            if not created and not updated:
                db.session.rollback()
                return jsonify({
                    "error": "Nenhuma habilidade foi gravada",
                    "errors": errors,
                    "warnings": warnings,
                }), 400
            db.session.commit()
            response = {
                "created": created,
                "updated": updated,
                "count": len(created),
                "updated_count": len(updated),
            }
            if errors:
                response["errors"] = errors
            if warnings:
                response["warnings"] = warnings
            return jsonify(response), 201

        data = request.get_json(silent=True)
        if not data:
            return jsonify({"error": "Corpo JSON obrigatório"}), 400

        raw = data.get("skills") if isinstance(data, dict) else None
        if not isinstance(raw, list):
            return jsonify({"error": "Campo 'skills' deve ser um array"}), 400

        created = []
        errors = []
        to_insert = []

        for index, item in enumerate(raw):
            kwargs, err = _parse_skill_item(item, index)
            if err:
                errors.append({"index": index, "error": err})
                continue
            to_insert.append(kwargs)

        if not to_insert:
            return jsonify({
                "error": "Nenhum item válido para criar",
                "errors": errors,
            }), 400

        for kwargs in to_insert:
            grade_ids = kwargs.pop("grade_ids", [])
            matrizes = kwargs.pop("matrizes", [])
            skill = Skill(**kwargs)
            db.session.add(skill)
            db.session.flush()
            _attach_grades(skill, grade_ids)
            _attach_matrizes(skill, matrizes)
            created.append(_skill_to_dict(skill))

        db.session.commit()
        response = {"created": created, "count": len(created)}
        if errors:
            response["errors"] = errors
        return jsonify(response), 201
    except Exception as e:
        db.session.rollback()
        logging.error(f"Erro ao criar skills em lote: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@skill_bp.route('/skills/<skill_id>', methods=['PATCH'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def update_skill(skill_id):
    """
    Atualiza uma habilidade.
    Campos opcionais: code, description, subject_id, grade_id, grade_ids,
    matriz, matrizes, matriz_ids.
    matriz null, lista vazia ou string vazia remove os vínculos. Séries e matrizes
    enviadas substituem as atuais.
    """
    try:
        skill_uuid = ensure_uuid(skill_id)
        if not skill_uuid:
            return jsonify({"error": "ID da habilidade inválido"}), 400

        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not data:
            return jsonify({"error": "Corpo JSON obrigatório"}), 400

        editable = {
            "code", "description", "subject_id", "grade_id", "grade_ids",
            "matriz", "matrizes", "matriz_ids",
        }
        if not editable.intersection(data):
            return jsonify({"error": "Nenhum campo para atualizar"}), 400

        code = None
        if "code" in data:
            code = (data.get("code") or "").strip()
            if not code:
                return jsonify({"error": "code é obrigatório"}), 400

        description = None
        if "description" in data:
            description = (data.get("description") or "").strip()
            if not description:
                return jsonify({"error": "description é obrigatório"}), 400

        subject_id = None
        if "subject_id" in data:
            raw_subject = data.get("subject_id")
            if raw_subject is not None and raw_subject != "":
                subject_id = str(raw_subject).strip() or None

        matrizes = None
        if {"matriz", "matrizes", "matriz_ids"} & set(data):
            _, matrizes, matriz_err = _matrizes_from_payload(data)
            if matriz_err:
                return jsonify({"error": matriz_err}), 400

        grade_uuids = None
        if "grade_ids" in data or "grade_id" in data:
            grade_uuids, grade_err = _grade_uuids_from_payload(data)
            if grade_err:
                return jsonify({"error": grade_err}), 400

        skill = Skill.query.get(skill_uuid)
        if not skill:
            return jsonify({"error": "Habilidade não encontrada"}), 404

        if "code" in data:
            skill.code = code
        if "description" in data:
            skill.description = description
        if "subject_id" in data:
            skill.subject_id = subject_id
        if matrizes is not None:
            _attach_matrizes(skill, matrizes)
        if grade_uuids is not None:
            skill.grades = []
            _attach_grades(skill, grade_uuids)

        db.session.commit()
        return jsonify(_skill_to_dict(skill)), 200
    except Exception as e:
        db.session.rollback()
        logging.error(f"Erro ao atualizar skill {skill_id}: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@skill_bp.route('/skills/<skill_id>', methods=['DELETE'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def delete_skill(skill_id):
    """
    Remove uma habilidade (skill) do banco pelo id.
    Retorna 404 se não existir, 200 com mensagem em caso de sucesso.
    """
    try:
        skill_uuid = ensure_uuid(skill_id)
        if not skill_uuid:
            return jsonify({"error": "ID da habilidade inválido"}), 400

        skill = Skill.query.get(skill_uuid)
        if not skill:
            return jsonify({"error": "Habilidade não encontrada"}), 404

        db.session.delete(skill)
        db.session.commit()
        return jsonify({"message": "Habilidade removida com sucesso"}), 200
    except Exception as e:
        db.session.rollback()
        logging.error(f"Erro ao deletar skill {skill_id}: {str(e)}", exc_info=True)
        return jsonify({"error": str(e)}), 500


@skill_bp.route('/skills/subject/<subject_id>', methods=['GET'])
def get_skills_by_subject(subject_id):
    """
    Busca skills por ID do subject.
    ---
    tags:
      - Skills
    parameters:
      - name: subject_id
        in: path
        type: string
        required: true
        description: ID do subject para buscar as skills.
    responses:
      200:
        description: Lista de skills para o subject especificado.
        schema:
          type: array
          items:
            $ref: '#/definitions/Skill'
      404:
        description: Nenhuma skill encontrada para este subject.
      500:
        description: Erro interno no servidor.
    """
    try:
        skills = Skill.query.filter_by(subject_id=subject_id).all()
        if not skills:
            return jsonify({"message": "Nenhuma skill encontrada para este subject."}), 404
        return jsonify([_skill_to_dict(skill) for skill in skills]), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@skill_bp.route('/skills/grade/<grade_id>', methods=['GET'])
def get_skills_by_grade(grade_id):
    """
    Busca skills por ID do grade.

    EJA: 1º período equivale a 1º ano, 2º período a 2º ano, até 9º período a 9º ano.
    Para grades de EJA (períodos), as skills do ano correspondente são retornadas.
    ---
    tags:
      - Skills
    parameters:
      - name: grade_id
        in: path
        type: string
        required: true
        description: ID do grade para buscar as skills.
    responses:
      200:
        description: Lista de skills para o grade especificado.
        schema:
          type: array
          items:
            $ref: '#/definitions/Skill'
      404:
        description: Nenhuma skill encontrada para este grade.
      500:
        description: Erro interno no servidor.
    """
    try:
        effective_grade_id = get_effective_grade_id_for_skills(grade_id)
        grade_uuid = ensure_uuid(effective_grade_id)
        if grade_uuid:
            skills = Skill.query.filter(Skill.grades.any(Grade.id == grade_uuid)).all()
        else:
            skills = []
        if not skills:
            return jsonify({"message": "Nenhuma skill encontrada para este grade."}), 404
        return jsonify([_skill_to_dict(skill) for skill in skills]), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@skill_bp.route('/skills/evaluation/<test_id>', methods=['GET'])
@jwt_required()
@role_required("admin", "professor", "coordenador", "diretor", "tecadm")
def get_skills_by_evaluation(test_id):
    """
    Busca skills utilizadas em uma avaliação específica.
    Extrai as skills das questões da avaliação.
    ---
    tags:
      - Skills
    parameters:
      - name: test_id
        in: path
        type: string
        required: true
        description: ID da avaliação para buscar as skills.
    responses:
      200:
        description: Lista de skills utilizadas na avaliação.
        schema:
          type: array
          items:
            $ref: '#/definitions/Skill'
      404:
        description: Avaliação não encontrada ou sem skills.
      500:
        description: Erro interno no servidor.
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        if is_answer_sheet_report_entity():
            permissao = get_user_permission_scope(user)
            gab, _results, err, _city_id = fetch_answer_sheet_gabarito_for_detail(
                user, permissao, test_id
            )
            if err:
                resp, code = err
                return resp, code
            skill_ids = collect_skill_ids_for_answer_sheet_gabarito(gab)
            if not skill_ids:
                return jsonify([]), 200
            skills_objs = Skill.query.filter(Skill.id.in_(skill_ids)).all()
            by_id = {str(s.id): s for s in skills_objs}
            skills_data = []
            for sid in skill_ids:
                sk = by_id.get(sid)
                if sk:
                    skills_data.append(_skill_to_dict(sk))
                else:
                    skills_data.append(
                        {
                            "id": sid,
                            "code": sid,
                            "description": f"Habilidade {sid} (não cadastrada)",
                            "subject_id": None,
                            "grade_ids": [],
                            "grade_id": None,
                            "matriz": None,
                            "matrizes": [],
                            "matriz_ids": [],
                            "source": "topology",
                        }
                    )
            skills_data.sort(key=lambda x: str(x.get("code") or ""))
            return jsonify(skills_data), 200

        # Professor: garantir schema do município para encontrar Test e ClassTest (multi-tenant)
        if user['role'] == 'professor' and user.get('city_id'):
            schema = city_id_to_schema_name(user['city_id'])
            if schema and schema != 'public':
                set_search_path(schema)

        # Verificar se a avaliação existe
        test = Test.query.get(test_id)
        if not test:
            return jsonify({"error": "Avaliação não encontrada"}), 404

        # Professor: pode ver se criou a avaliação OU se ela foi aplicada em alguma de suas turmas
        if user['role'] == 'professor':
            criou_avaliacao = str(test.created_by or '') == str(user.get('id') or '')
            if not criou_avaliacao:
                teacher_class_ids = get_teacher_classes(user['id'])
                if not teacher_class_ids:
                    return jsonify({"error": "Acesso negado"}), 403
                # ClassTest.class_id é UUID; teacher_class_ids pode ser UUID ou str
                class_ids_norm = ensure_uuid_list(teacher_class_ids)
                aplicada_na_turma = ClassTest.query.filter(
                    ClassTest.test_id == str(test_id),
                    ClassTest.class_id.in_(class_ids_norm)
                ).first()
                if not aplicada_na_turma:
                    return jsonify({"error": "Acesso negado"}), 403

        # Buscar questões da avaliação usando helper multitenant
        questions = get_questions_from_test(test_id, order_by_test_question=True)

        if not questions:
            return jsonify({"message": "Avaliação não possui questões."}), 404

        # Extrair todos os códigos/ids de skill únicos (uma passagem)
        skills_set = set()
        skill_to_subject = {}
        for question in questions:
            if question.skill:
                for s in question.skill.split(','):
                    code = s.strip()
                    if code:
                        skills_set.add(code)
                        if code not in skill_to_subject:
                            skill_to_subject[code] = (question.subject_id, question.grade_level)

        # Buscar todas as skills em 2 queries (por ID e por code) em vez de N
        import uuid as _uuid
        skill_ids_to_try = []
        skill_codes_to_try = []
        for skill_code in skills_set:
            try:
                clean = skill_code.strip('{}')
                _uuid.UUID(clean)
                skill_ids_to_try.append(clean)
            except (ValueError, AttributeError):
                skill_codes_to_try.append(skill_code)

        skills_by_id = {}
        skills_by_code = {}
        if skill_ids_to_try:
            for sk in Skill.query.filter(Skill.id.in_(skill_ids_to_try)).all():
                skills_by_id[str(sk.id)] = sk
                skills_by_code[sk.code] = sk
        if skill_codes_to_try:
            for sk in Skill.query.filter(Skill.code.in_(skill_codes_to_try)).all():
                if sk.code not in skills_by_code:
                    skills_by_code[sk.code] = sk
                if str(sk.id) not in skills_by_id:
                    skills_by_id[str(sk.id)] = sk

        skills_data = []
        for skill_code in skills_set:
            skill_obj = skills_by_id.get(skill_code.strip('{}')) or skills_by_code.get(skill_code)
            subject_id, grade_id = skill_to_subject.get(skill_code, (None, None))
            if skill_obj:
                item = _skill_to_dict(skill_obj)
                item["source"] = "database"
                skills_data.append(item)
            else:
                skills_data.append({
                    "id": None,
                    "code": skill_code,
                    "description": f"Skill {skill_code} (não cadastrada)",
                    "subject_id": subject_id,
                    "grade_id": grade_id,
                    "matriz": None,
                    "matrizes": [],
                    "matriz_ids": [],
                    "source": "question"
                })

        if not skills_data:
            return jsonify({"message": "Nenhuma skill encontrada na avaliação."}), 404

        # Ordenar por código da skill
        skills_data.sort(key=lambda x: x['code'])

        return jsonify(skills_data), 200

    except Exception as e:
        logging.error(f"Erro ao buscar skills da avaliação {test_id}: {str(e)}", exc_info=True)
        return jsonify({"error": "Erro interno no servidor", "details": str(e)}), 500 