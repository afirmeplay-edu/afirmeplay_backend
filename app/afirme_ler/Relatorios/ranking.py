# -*- coding: utf-8 -*-
"""Relatório de Ranking do Afirme Alfabetização."""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from app.afirme_ler.Relatorios.comum import (
    agrupar_fluencia,
    agrupar_ica,
    aluno_fluencia,
    aluno_ica,
    faixas_ica,
    identificacao_fluencia,
    identificacao_ica,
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
from app.afirme_ler.Relatorios.fontes import alunos_ica, carregar_fluencia, carregar_ica
from app.afirme_ler.services.fluency_results_service import (
    TURNO_CANON,
    FluencyResultsService,
    normalize_turno,
)

NIVEL_ESCOLA = "escola"
NIVEL_TURMA = "turma"
NIVEL_ALUNO = "aluno"
NIVEIS = (NIVEL_ESCOLA, NIVEL_TURMA, NIVEL_ALUNO)


def _ler_nivel(args: Mapping[str, Any]) -> str:
    nivel = str(args.get("nivel") or "").strip().lower()
    if not nivel:
        raise ValueError("nivel é obrigatório. Valores permitidos: escola, turma, aluno.")
    if nivel not in NIVEIS:
        raise ValueError("nivel inválido. Valores permitidos: escola, turma, aluno.")
    return nivel


def _ler_turno(args: Mapping[str, Any]) -> Optional[str]:
    bruto = str(args.get("turno") or "").strip()
    if not bruto:
        return None
    turno = normalize_turno(bruto)
    if turno not in TURNO_CANON:
        raise ValueError(f"turno inválido. Valores permitidos: {', '.join(TURNO_CANON)}.")
    return turno


def _item_grupo(linha: Dict[str, Any], fonte: str) -> Dict[str, Any]:
    item = {chave: valor for chave, valor in linha.items() if chave != "indicadores"}
    indicadores = linha["indicadores"]
    item.update({chave: valor for chave, valor in indicadores.items() if chave != "distribuicao"})
    if fonte != FONTE_FLUENCIA:
        item.update(faixas_ica(indicadores))
    return item


def _item_aluno(identificacao: Dict[str, Any], aluno: Dict[str, Any]) -> Dict[str, Any]:
    item = dict(identificacao)
    item.update({chave: valor for chave, valor in aluno.items() if chave != "questoes"})
    return item


def _fluencia(user: Dict[str, Any], filtros: FiltrosRelatorio, nivel: str, turno: Optional[str]) -> Dict[str, Any]:
    carga = carregar_fluencia(user, filtros, turno=turno)
    bundle = carga["bundle"]
    rows = bundle["rows"]

    if nivel == NIVEL_ALUNO:
        por_id = {row["payload"]["id"]: row["payload"] for row in rows}
        alunos = ordenar_alunos([aluno_fluencia(p) for p in por_id.values()], filtros.fonte)
        itens = [_item_aluno(identificacao_fluencia(por_id[a["alunoId"]]), a) for a in alunos]
    else:
        chave = "escola_id" if nivel == NIVEL_ESCOLA else "turma_id"
        grupos, amostras = agrupar_fluencia(rows, chave)
        linhas = []
        for grupo_id, agg in grupos.items():
            amostra = amostras[grupo_id]
            if nivel == NIVEL_ESCOLA:
                linha = {"escolaId": grupo_id, "escolaNome": amostra.get("escolaNome")}
            else:
                linha = identificacao_fluencia(amostra)
            linha["indicadores"] = indicadores_fluencia(agg)
            linhas.append(linha)
        itens = [_item_grupo(l, filtros.fonte) for l in ordenar_grupos(linhas, filtros.fonte, nivel)]

    city = carga["municipio"]
    return {
        "municipio": {"id": str(city.id), "nome": city.name},
        "avaliacao": carga["avaliacao"],
        "referencia": indicadores_fluencia(bundle["aggregate"]),
        "itens": itens,
    }


def _ica(user: Dict[str, Any], filtros: FiltrosRelatorio, nivel: str, turno: Optional[str]) -> Dict[str, Any]:
    carga = carregar_ica(user, filtros, turno=turno)
    loaded = carga["loaded"]
    people = loaded["people"]

    if nivel == NIVEL_ALUNO:
        por_id = {person["student_id"]: person for person in people}
        turno_por_turma = turnos(list({p["class_id"] for p in people if p.get("class_id")}))
        alunos = ordenar_alunos([aluno_ica(d) for d in alunos_ica(loaded)], filtros.fonte)
        itens = [_item_aluno(identificacao_ica(por_id[a["alunoId"]], turno_por_turma), a) for a in alunos]
    else:
        chave = "school_id" if nivel == NIVEL_ESCOLA else "class_id"
        grupos = agrupar_ica(people, chave)
        turno_por_turma = turnos(list(grupos)) if nivel == NIVEL_TURMA else {}
        linhas = []
        for grupo_id, grupo in grupos.items():
            amostra = grupo[0]
            if nivel == NIVEL_ESCOLA:
                linha = {"escolaId": grupo_id, "escolaNome": amostra.get("school_name")}
                nome = amostra.get("school_name") or ""
            else:
                linha = identificacao_ica(amostra, turno_por_turma)
                nome = linha["turmaNome"]
            linha["indicadores"] = indicadores_ica(grupo, grupo_id, nome)
            linhas.append(linha)
        itens = [_item_grupo(l, filtros.fonte) for l in ordenar_grupos(linhas, filtros.fonte, nivel)]

    city = FluencyResultsService._city()
    return {
        "municipio": {"id": str(city.id), "nome": city.name},
        "avaliacao": carga["avaliacao"],
        "referencia": indicadores_ica(people, "total", "Total"),
        "itens": itens,
    }


def relatorio_ranking(user: Dict[str, Any], args: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    args = args or {}
    filtros = ler_filtros(args)
    if not filtros.avaliacao_id:
        raise ValueError("avaliacaoId é obrigatório.")
    nivel = _ler_nivel(args)
    turno = _ler_turno(args)
    page, per_page = ler_paginacao(args)
    escopo = resolver_escopo(user)

    montar = _fluencia if filtros.fonte == FONTE_FLUENCIA else _ica
    corpo = montar(user, filtros, nivel, turno)
    todos: List[Dict[str, Any]] = corpo["itens"]
    ranqueadas = sum(1 for item in todos if item["posicao"] is not None)
    itens, paginacao = paginar(todos, page, per_page)

    filtros_aplicados = filtros.to_dict()
    filtros_aplicados["turno"] = turno
    return {
        "fonte": filtros.fonte,
        "municipio": corpo["municipio"],
        "avaliacao": corpo["avaliacao"],
        "escopo": escopo.to_dict(),
        "filtrosAplicados": filtros_aplicados,
        "nivel": nivel,
        "referencia": corpo["referencia"],
        "itens": itens,
        "resumo": {
            "totalLinhas": len(todos),
            "totalRanqueadas": ranqueadas,
            "totalSemAvaliados": len(todos) - ranqueadas,
        },
        "paginacao": paginacao,
    }
