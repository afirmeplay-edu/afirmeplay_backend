# -*- coding: utf-8 -*-
"""Relatório por Turma do Afirme Alfabetização."""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from app.afirme_ler.Relatorios.comum import (
    agrupar_fluencia,
    agrupar_ica,
    habilidades,
    identificacao_turma,
    indicadores_fluencia,
    indicadores_ica,
    turnos,
)
from app.afirme_ler.Relatorios.escopo import (
    FONTE_FLUENCIA,
    FiltrosRelatorio,
    ler_filtros,
    resolver_escopo,
)
from app.afirme_ler.Relatorios.fontes import carregar_fluencia, carregar_ica, habilidades_ica
from app.afirme_ler.services.fluency_results_service import FluencyResultsService, _turma_nome


def _ordenar(turmas: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(
        turmas,
        key=lambda t: (
            (t["escolaNome"] or "").lower(),
            (t["serieNome"] or "").lower(),
            (t["turmaNome"] or "").lower(),
            t["turmaId"],
        ),
    )


def _fluencia(user: Dict[str, Any], filtros: FiltrosRelatorio) -> Dict[str, Any]:
    carga = carregar_fluencia(user, filtros)
    bundle = carga["bundle"]
    grupos, amostras = agrupar_fluencia(bundle["rows"], "turma_id")

    turmas = []
    for turma_id, agg in grupos.items():
        amostra = amostras[turma_id]
        bloco = identificacao_turma(
            amostra.get("escolaId"),
            amostra.get("escolaNome"),
            amostra.get("serieId"),
            amostra.get("serieNome"),
            turma_id,
            amostra.get("turmaNome"),
            amostra.get("turno"),
        )
        bloco["indicadores"] = indicadores_fluencia(agg)
        turmas.append(bloco)

    city = carga["municipio"]
    return {
        "avaliacao": carga["avaliacao"],
        "municipio": {"id": str(city.id), "nome": city.name},
        "turmas": _ordenar(turmas),
        "total": {"indicadores": indicadores_fluencia(bundle["aggregate"])},
    }


def _ica(user: Dict[str, Any], filtros: FiltrosRelatorio) -> Dict[str, Any]:
    carga = carregar_ica(user, filtros)
    loaded = carga["loaded"]
    grupos = agrupar_ica(loaded["people"], "class_id")
    turno_por_turma = turnos(list(grupos))

    turmas = []
    for turma_id, people in grupos.items():
        amostra = people[0]
        turma_nome = _turma_nome(amostra.get("serie_name"), amostra.get("class_name"))
        bloco = identificacao_turma(
            amostra.get("school_id"),
            amostra.get("school_name"),
            amostra.get("serie_id"),
            amostra.get("serie_name"),
            turma_id,
            turma_nome,
            turno_por_turma.get(turma_id),
        )
        bloco["indicadores"] = indicadores_ica(people, turma_id, turma_nome)
        bloco["habilidades"] = habilidades(habilidades_ica(loaded, people))
        turmas.append(bloco)

    city = FluencyResultsService._city()
    return {
        "avaliacao": carga["avaliacao"],
        "municipio": {"id": str(city.id), "nome": city.name},
        "turmas": _ordenar(turmas),
        "total": {
            "indicadores": indicadores_ica(loaded["people"], "total", "Total"),
            "habilidades": habilidades(carga["habilidades"]),
        },
    }


def relatorio_turma(
    user: Dict[str, Any], avaliacao_id: str, args: Optional[Mapping[str, Any]]
) -> Dict[str, Any]:
    parametros = dict(args or {})
    parametros["avaliacaoId"] = avaliacao_id
    filtros = ler_filtros(parametros)
    escopo = resolver_escopo(user)
    corpo = _fluencia(user, filtros) if filtros.fonte == FONTE_FLUENCIA else _ica(user, filtros)
    return {
        "fonte": filtros.fonte,
        "municipio": corpo["municipio"],
        "avaliacao": corpo["avaliacao"],
        "escopo": escopo.to_dict(),
        "filtrosAplicados": filtros.to_dict(),
        "turmas": corpo["turmas"],
        "total": corpo["total"],
    }
