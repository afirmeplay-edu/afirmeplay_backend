# -*- coding: utf-8 -*-
"""Catálogo em cascata dos filtros dos relatórios do Afirme Alfabetização."""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from app.afirme_ler.Relatorios.escopo import (
    FONTE_FLUENCIA,
    FONTE_ICA,
    ler_filtros,
    resolver_escopo,
)
from app.afirme_ler.Relatorios.fontes import TurmaFonte, listar_avaliacoes, obter_avaliacao
from app.afirme_ler.services.fluency_results_service import (
    FluencyResultsService,
    _class_uuids,
    _turma_nome,
    normalize_turno,
)
from app.models.grades import Grade
from app.models.school import School

FONTES_DISPONIVEIS = (
    {"id": FONTE_FLUENCIA, "label": "Fluência leitora"},
    {"id": FONTE_ICA, "label": "Avaliação escrita (ICA)"},
)


def _por_nome(itens: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(itens, key=lambda item: ((item.get("nome") or "").lower(), item["id"]))


def catalogo(user: Dict[str, Any], args: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Cascata: avaliação → escola → série → turma."""
    filtros = ler_filtros(args)
    escopo = resolver_escopo(user)
    city = FluencyResultsService._city()
    avaliacoes = listar_avaliacoes(user, filtros.fonte, escopo)

    selecionadas = avaliacoes
    if filtros.avaliacao_id:
        selecionadas = [obter_avaliacao(avaliacoes, filtros.avaliacao_id)]

    turmas: Dict[str, TurmaFonte] = {
        turma.id: turma for avaliacao in selecionadas for turma in avaliacao.turmas
    }

    escola_ids = {t.escola_id for t in turmas.values() if t.escola_id}
    escolas = School.query.filter(School.id.in_(list(escola_ids))).all() if escola_ids else []

    na_escola = [
        t for t in turmas.values()
        if not filtros.escola_id or t.escola_id == filtros.escola_id
    ]
    serie_ids = _class_uuids({t.serie_id for t in na_escola if t.serie_id})
    series = Grade.query.filter(Grade.id.in_(serie_ids)).all() if serie_ids else []
    nome_serie = {str(serie.id): serie.name for serie in series}

    na_serie = [
        t for t in na_escola
        if not filtros.serie_id or t.serie_id == filtros.serie_id
    ]

    municipio_id = str(city.id)
    return {
        "fonte": filtros.fonte,
        "fontes": [dict(item) for item in FONTES_DISPONIVEIS],
        "municipio": {"id": municipio_id, "nome": city.name},
        "escopo": escopo.to_dict(),
        "filtrosAplicados": filtros.to_dict(),
        "avaliacoes": [avaliacao.dados for avaliacao in avaliacoes],
        "escolas": _por_nome([
            {"id": str(escola.id), "municipioId": municipio_id, "nome": escola.name}
            for escola in escolas
        ]),
        "series": _por_nome([
            {"id": str(serie.id), "nome": serie.name} for serie in series
        ]),
        "turmas": _por_nome([
            {
                "id": turma.id,
                "escolaId": turma.escola_id,
                "serieId": turma.serie_id,
                "nome": _turma_nome(nome_serie.get(turma.serie_id or ""), turma.nome),
                "turno": normalize_turno(turma.turno) or "",
            }
            for turma in na_serie
        ]),
    }
