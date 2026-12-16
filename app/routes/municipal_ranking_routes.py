# -*- coding: utf-8 -*-
"""Endpoint somente leitura: Ranking Municipal por Turma e por Escola."""
from __future__ import annotations

import logging
from typing import List, Optional

from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required

from app.decorators.role_required import get_current_user_from_token, role_required
from app.services.alunos_resultado_filtro import AlunosFiltroInvalido, parse_alunos_filtro
from app.services.municipal_turma_escola_ranking_service import (
    MunicipalTurmaEscolaRankingService,
)
from app.utils.tenant_middleware import (
    city_id_to_schema_name,
    get_current_tenant_context,
    set_search_path,
)

bp = Blueprint(
    "municipal_ranking_routes",
    __name__,
    url_prefix="/ranking/municipal-turma-escola",
)


def _parse_ids(raw: Optional[str]) -> List[str]:
    if not raw:
        return []
    return [p.strip() for p in str(raw).split(",") if p.strip()]


def _effective_city_id(user: dict) -> Optional[str]:
    ctx = get_current_tenant_context()
    if ctx and getattr(ctx, "city_id", None):
        return str(ctx.city_id)
    return str(user.get("city_id") or user.get("tenant_id") or "") or None


@bp.route("", methods=["GET"])
@jwt_required()
@role_required("admin", "tecadm")
def ranking_municipal_turma_escola():
    """
    GET /ranking/municipal-turma-escola

    Query:
      municipio (obrigatório)
      serie (obrigatório) — grade_id
      origem: online (padrão; cartão-resposta indisponível nesta entrega)
      edicao_inicial: IDs CSV dos instrumentos da edição inicial
      edicao_final: IDs CSV dos instrumentos da edição final
      alunos: regular | regular_adap | adap | todos (padrão regular_adap)
    """
    try:
        user = get_current_user_from_token()
        if not user:
            return jsonify({"error": "Usuário não encontrado"}), 401

        municipio = (request.args.get("municipio") or "").strip()
        serie = (request.args.get("serie") or "").strip()
        origem = (request.args.get("origem") or "online").strip().lower()
        edicao_inicial = _parse_ids(request.args.get("edicao_inicial"))
        edicao_final = _parse_ids(request.args.get("edicao_final"))

        if not municipio:
            return jsonify({"error": "municipio é obrigatório"}), 400
        if not serie:
            return jsonify({"error": "serie é obrigatória"}), 400
        if not edicao_inicial or not edicao_final:
            return jsonify(
                {"error": "edicao_inicial e edicao_final são obrigatórias (IDs CSV)"}
            ), 400

        role = (user.get("role") or "").strip().lower()
        if role == "tecadm":
            own = _effective_city_id(user)
            if not own or str(own) != str(municipio):
                return jsonify({"error": "Tecadm só pode consultar o próprio município"}), 403

        try:
            alunos = parse_alunos_filtro(request.args.get("alunos", "regular_adap"))
        except AlunosFiltroInvalido as exc:
            return jsonify({"error": str(exc)}), 400

        set_search_path(city_id_to_schema_name(municipio))

        payload = MunicipalTurmaEscolaRankingService.build(
            municipio_id=municipio,
            serie_id=serie,
            origem=origem,
            edicao_inicial_ids=edicao_inicial,
            edicao_final_ids=edicao_final,
            alunos=alunos,
        )
        return jsonify(payload), 200
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400
    except Exception as exc:
        logging.exception("Erro em /ranking/municipal-turma-escola: %s", exc)
        return jsonify({"error": "Erro ao montar ranking municipal"}), 500
