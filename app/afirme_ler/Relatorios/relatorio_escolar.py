# -*- coding: utf-8 -*-
"""Relatório Escolar do Afirme Alfabetização."""
from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

from app.afirme_ler.Relatorios.comum import (
    agrupar_fluencia,
    agrupar_ica,
    aluno_fluencia,
    aluno_ica,
    habilidades,
    identificacao_ica,
    identificacao_turma,
    indicadores_fluencia,
    indicadores_ica,
    ler_paginacao,
    ordenar_alunos,
    ordenar_grupos,
    paginar,
    turnos,
)
from app.afirme_ler.Relatorios.escopo import (
    FONTE_FLUENCIA,
    FiltrosRelatorio,
    ler_filtros,
    resolver_escopo,
)
from app.afirme_ler.Relatorios.fontes import (
    carregar_fluencia,
    carregar_ica,
    detalhes_alunos_ica,
    habilidades_ica,
)
from app.afirme_ler.scoring import FluencyScoring
from app.afirme_ler.services.fluency_results_service import FluencyResultsService

NIVEL_ESCOLA = "escola"
NIVEL_TURMA = "turma"
NIVEL_ALUNO = "aluno"


def _granularidade(filtros: FiltrosRelatorio) -> str:
    if filtros.turma_id:
        return NIVEL_ALUNO
    if filtros.escola_id:
        return NIVEL_TURMA
    return NIVEL_ESCOLA


def _linha_aluno(identificacao: Dict[str, Any], aluno: Dict[str, Any], indicadores: Dict[str, Any]) -> Dict[str, Any]:
    linha = dict(identificacao)
    linha.update({
        "posicao": aluno["posicao"],
        "alunoId": aluno["alunoId"],
        "nome": aluno["nome"],
        "status": aluno["status"],
        "indicadores": indicadores,
    })
    return linha


def _fluencia(user: Dict[str, Any], filtros: FiltrosRelatorio, nivel: str) -> Dict[str, Any]:
    carga = carregar_fluencia(user, filtros)
    bundle = carga["bundle"]
    rows = bundle["rows"]
    alunos = None

    if nivel == NIVEL_ALUNO:
        por_id = {row["payload"]["id"]: row for row in rows}
        alunos = ordenar_alunos([aluno_fluencia(row["payload"]) for row in rows], filtros.fonte)
        linhas = []
        for aluno in alunos:
            row = por_id[aluno["alunoId"]]
            p = row["payload"]
            ident = identificacao_turma(
                p.get("escolaId"), p.get("escolaNome"), p.get("serieId"), p.get("serieNome"),
                p.get("turmaId"), p.get("turmaNome"), p.get("turno"),
            )
            ind = indicadores_fluencia(FluencyScoring.agregar([row["score"]], previstos=1))
            linhas.append(_linha_aluno(ident, aluno, ind))
    else:
        chave = "escola_id" if nivel == NIVEL_ESCOLA else "turma_id"
        grupos, amostras = agrupar_fluencia(rows, chave)
        linhas = []
        for grupo_id, agg in grupos.items():
            a = amostras[grupo_id]
            if nivel == NIVEL_ESCOLA:
                linha = {"escolaId": grupo_id, "escolaNome": a.get("escolaNome")}
            else:
                linha = identificacao_turma(
                    a.get("escolaId"), a.get("escolaNome"), a.get("serieId"), a.get("serieNome"),
                    grupo_id, a.get("turmaNome"), a.get("turno"),
                )
            linha["indicadores"] = indicadores_fluencia(agg)
            linhas.append(linha)
        linhas = ordenar_grupos(linhas, filtros.fonte, nivel)

    city = carga["municipio"]
    return {
        "municipio": {"id": str(city.id), "nome": city.name},
        "avaliacao": carga["avaliacao"],
        "estatisticas": indicadores_fluencia(bundle["aggregate"]),
        "linhas": linhas,
        "alunos": alunos,
    }


def _ica(user: Dict[str, Any], filtros: FiltrosRelatorio, nivel: str) -> Dict[str, Any]:
    carga = carregar_ica(user, filtros)
    loaded = carga["loaded"]
    people = loaded["people"]
    alunos = None

    if nivel == NIVEL_ALUNO:
        por_id = {person["student_id"]: person for person in people}
        turno_por_turma = turnos(list({p["class_id"] for p in people if p.get("class_id")}))
        alunos = ordenar_alunos([aluno_ica(d) for d in detalhes_alunos_ica(loaded)], filtros.fonte)
        linhas = []
        for aluno in alunos:
            person = por_id[aluno["alunoId"]]
            ind = indicadores_ica([person], aluno["alunoId"], aluno["nome"] or "")
            linhas.append(_linha_aluno(identificacao_ica(person, turno_por_turma), aluno, ind))
    else:
        chave = "school_id" if nivel == NIVEL_ESCOLA else "class_id"
        grupos = agrupar_ica(people, chave)
        turno_por_turma = turnos(list(grupos)) if nivel == NIVEL_TURMA else {}
        linhas = []
        for grupo_id, grupo in grupos.items():
            a = grupo[0]
            if nivel == NIVEL_ESCOLA:
                linha = {"escolaId": grupo_id, "escolaNome": a.get("school_name")}
                nome = a.get("school_name") or ""
            else:
                linha = identificacao_ica(a, turno_por_turma)
                nome = linha["turmaNome"]
            linha["indicadores"] = indicadores_ica(grupo, grupo_id, nome)
            linhas.append(linha)
        linhas = ordenar_grupos(linhas, filtros.fonte, nivel)

    city = FluencyResultsService._city()
    return {
        "municipio": {"id": str(city.id), "nome": city.name},
        "avaliacao": carga["avaliacao"],
        "estatisticas": indicadores_ica(people, "total", "Total"),
        "linhas": linhas,
        "alunos": alunos,
        "habilidades": habilidades(habilidades_ica(loaded, people)),
    }


def relatorio_escolar(user: Dict[str, Any], args: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    args = args or {}
    filtros = ler_filtros(args)
    if not filtros.avaliacao_id:
        raise ValueError("avaliacaoId é obrigatório.")
    page, per_page = ler_paginacao(args)
    escopo = resolver_escopo(user)
    nivel = _granularidade(filtros)
    corpo = _fluencia(user, filtros, nivel) if filtros.fonte == FONTE_FLUENCIA else _ica(user, filtros, nivel)

    linhas, paginacao = paginar(corpo["linhas"], page, per_page)
    resposta = {
        "fonte": filtros.fonte,
        "municipio": corpo["municipio"],
        "avaliacao": corpo["avaliacao"],
        "escopo": escopo.to_dict(),
        "filtrosAplicados": filtros.to_dict(),
        "nivelGranularidade": nivel,
        "estatisticasGerais": corpo["estatisticas"],
        "resultadosDetalhados": {
            "linhas": linhas,
            "paginacao": paginacao,
        },
    }
    if corpo["alunos"] is not None:
        resposta["alunos"] = corpo["alunos"]
    if "habilidades" in corpo:
        resposta["habilidades"] = corpo["habilidades"]
    return resposta
