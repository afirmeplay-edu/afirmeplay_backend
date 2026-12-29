# -*- coding: utf-8 -*-
"""Montagem compartilhada dos indicadores dos relatórios do Afirme Alfabetização."""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Any, Dict, List, Mapping, Optional, Tuple

from app.afirme_ler.Relatorios.escopo import FONTE_FLUENCIA
from app.afirme_ler.scoring import FluencyScoring
from app.afirme_ler.scoring.aggregate import AggregateIndicators
from app.afirme_ler.scoring.levels import LEVEL_RANK, STATUS_NAO_AVALIADO
from app.afirme_ler.services import written_test_ica_service as ica_service
from app.afirme_ler.services.acertos_niveis_contract import compute_indicadores
from app.afirme_ler.services.fluency_results_service import _class_uuids, _turma_nome, normalize_turno
from app.afirme_ler.services.written_test_ica_service import STATUS_ALFABETIZADO
from app.models.studentClass import Class

_PARTICIPACAO = ("previstos", "avaliados", "participacao")

PER_PAGE_PADRAO = 20
PER_PAGE_MAXIMO = 100

_ORDEM_GRUPO = {
    "fluencia": ("leitoresFluentesPct", "ifl", "participacao"),
    "ica": ("proficienciaMedia", "notaProfMedia", "participacao"),
}


def anular_metricas(indicadores: Dict[str, Any]) -> Dict[str, Any]:
    if indicadores["avaliados"]:
        return indicadores
    for chave in indicadores:
        if chave in _PARTICIPACAO:
            continue
        if chave == "distribuicao":
            for faixa in indicadores[chave]:
                faixa["estudantes"] = None
                faixa["percentual"] = None
            continue
        indicadores[chave] = None
    return indicadores


def indicadores_fluencia(agg: AggregateIndicators) -> Dict[str, Any]:
    dados = agg.to_dict()
    return anular_metricas({
        "previstos": dados["previstos"],
        "avaliados": dados["avaliados"],
        "participacao": dados["participacao"],
        "ifl": dados["ifl"],
        "leitoresFluentesPct": dados["leitoresFluentesPct"],
        "preLeitoresPct": dados["preLeitoresPct"],
        "ppmMedio": dados["ppmMedio"],
        "precisaoMedia": dados["precisaoMedia"],
        "distribuicao": [
            {
                "code": faixa["code"],
                "label": faixa["label"],
                "estudantes": faixa["estudantes"],
                "percentual": faixa["percentual"],
            }
            for faixa in dados["distribuicao"]
        ],
    })


def indicadores_ica(people: List[Dict[str, Any]], grupo_id: str, nome: str) -> Dict[str, Any]:
    linha = ica_service._group_row(people, grupo_id, nome, "turma")
    niveis = ica_service._levels_payload(ica_service._stats(people))
    return anular_metricas({
        "previstos": linha["previstos"],
        "avaliados": linha["avaliados"],
        "participacao": linha["participacao_percentual"],
        "alfabetizados": linha["alfabetizados"],
        "percentualGe743": linha["percentual_ge_743"],
        "proficienciaMedia": linha["proficiencia_media"],
        "notaTctMedia": linha["nota_tct_media"],
        "notaProfMedia": linha["nota_prof_media"],
        "nota100Media": linha["score"],
        "distribuicao": [
            {
                "code": item["name"],
                "label": item["name"],
                "estudantes": linha["niveis"].get(item["name"], 0),
                "percentual": item["percentage"],
            }
            for item in niveis["items"]
        ],
    })


def faixas_ica(indicadores: Dict[str, Any]) -> Dict[str, Any]:
    """Adequado + Avançado e Abaixo do Básico pela regra do Acertos e Níveis."""
    if not indicadores["avaliados"]:
        vazio = {"quantidade": None, "percentual": None}
        return {"adequadoAvancado": dict(vazio), "abaixoDoBasico": dict(vazio)}
    alunos = [
        {"nivel": faixa["code"]}
        for faixa in indicadores["distribuicao"]
        for _ in range(faixa["estudantes"] or 0)
    ]
    resultado = compute_indicadores(alunos)
    return {
        "adequadoAvancado": resultado["adequado_avancado"],
        "abaixoDoBasico": resultado["abaixo_do_basico"],
    }


def habilidades(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "pontosMaximos": payload["max_points"],
        "tentativasValidas": payload["valid_attempts"],
        "itens": [
            {
                "codigo": item["skill_code"],
                "descricao": item["skill_label"],
                "questoes": item["items"],
                "pontosMaximosPorEstudante": item["max_points_student"],
                "pesoRelativoPct": item["relative_weight_percentage"],
                "desempenhoPct": item["performance_percentage"],
            }
            for item in payload["skills"]
        ],
    }


def identificacao_turma(
    escola_id: Optional[str],
    escola_nome: Optional[str],
    serie_id: Optional[str],
    serie_nome: Optional[str],
    turma_id: str,
    turma_nome: Optional[str],
    turno: Optional[str],
) -> Dict[str, Any]:
    return {
        "escolaId": escola_id,
        "escolaNome": escola_nome,
        "serieId": serie_id,
        "serieNome": serie_nome,
        "turmaId": turma_id,
        "turmaNome": turma_nome,
        "turno": turno or "",
    }


def agrupar_fluencia(rows: List[Dict[str, Any]], chave: str):
    """Agrupa linhas do bundle por id e agrega com FluencyScoring.agregar_por."""
    pares = []
    previstos: Dict[str, int] = defaultdict(int)
    amostras: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        grupo_id = row[chave]
        if not grupo_id:
            continue
        pares.append((grupo_id, row["score"]))
        previstos[grupo_id] += 1
        amostras.setdefault(grupo_id, row["payload"])
    return FluencyScoring.agregar_por(pares, previstos), amostras


def agrupar_ica(people: List[Dict[str, Any]], chave: str) -> Dict[str, List[Dict[str, Any]]]:
    grupos: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for person in people:
        if person.get(chave):
            grupos[person[chave]].append(person)
    return grupos


def turnos(turma_ids: List[str]) -> Dict[str, Optional[str]]:
    uuids = _class_uuids(turma_ids)
    if not uuids:
        return {}
    rows = Class.query.with_entities(Class.id, Class.shift).filter(Class.id.in_(uuids)).all()
    return {str(row[0]): normalize_turno(row[1]) for row in rows}


def _inteiro(args: Mapping[str, Any], chave: str, padrao: int) -> int:
    bruto = args.get(chave)
    if bruto is None or str(bruto).strip() == "":
        return padrao
    try:
        valor = int(str(bruto).strip())
    except ValueError as exc:
        raise ValueError(f"{chave} deve ser um inteiro.") from exc
    if valor < 1:
        raise ValueError(f"{chave} deve ser maior ou igual a 1.")
    return valor


def ler_paginacao(args: Mapping[str, Any]) -> Tuple[int, int]:
    page = _inteiro(args, "page", 1)
    per_page = min(_inteiro(args, "perPage", PER_PAGE_PADRAO), PER_PAGE_MAXIMO)
    return page, per_page


def _desc(valor: Any) -> float:
    return -float(valor) if valor is not None else math.inf


def _nome(valor: Optional[str]) -> str:
    return (valor or "").lower()


def ordenar_grupos(linhas: List[Dict[str, Any]], fonte: str, nivel: str) -> List[Dict[str, Any]]:
    campos = _ORDEM_GRUPO[fonte]
    id_campo, nome_campo = ("escolaId", "escolaNome") if nivel == "escola" else ("turmaId", "turmaNome")

    def chave(linha: Dict[str, Any]):
        ind = linha["indicadores"]
        return tuple(_desc(ind.get(campo)) for campo in campos) + (_nome(linha[nome_campo]), linha[id_campo])

    avaliadas = sorted((l for l in linhas if l["indicadores"]["avaliados"]), key=chave)
    sem_avaliados = sorted(
        (l for l in linhas if not l["indicadores"]["avaliados"]),
        key=lambda l: (_nome(l[nome_campo]), l[id_campo]),
    )
    return posicionar(avaliadas, sem_avaliados)


def posicionar(avaliadas: List[Dict[str, Any]], sem_avaliados: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    for posicao, linha in enumerate(avaliadas, start=1):
        linha["posicao"] = posicao
    for linha in sem_avaliados:
        linha["posicao"] = None
    return avaliadas + sem_avaliados


def ordenar_alunos(alunos: List[Dict[str, Any]], fonte: str) -> List[Dict[str, Any]]:
    def desempate(aluno: Dict[str, Any]):
        return (_nome(aluno["nome"]), aluno["alunoId"])

    if fonte == FONTE_FLUENCIA:
        def chave(aluno: Dict[str, Any]):
            return (
                -LEVEL_RANK.get(aluno["nivel"], -1),
                _desc(aluno["ppm"]),
                _desc(aluno["precisao"]),
            ) + desempate(aluno)
    else:
        def chave(aluno: Dict[str, Any]):
            return (_desc(aluno["proficiencia"]),) + desempate(aluno)

    avaliados = sorted((a for a in alunos if a["avaliado"]), key=chave)
    nao_avaliados = sorted((a for a in alunos if not a["avaliado"]), key=desempate)
    return posicionar(avaliados, nao_avaliados)


def aluno_fluencia(payload: Dict[str, Any]) -> Dict[str, Any]:
    avaliado = bool(payload.get("avaliado"))

    def metrica(campo: str) -> Any:
        return payload.get(campo) if avaliado else None

    return {
        "alunoId": payload["id"],
        "nome": payload.get("nome"),
        "avaliado": avaliado,
        "status": payload.get("status") if avaliado else STATUS_NAO_AVALIADO,
        "nivel": metrica("nivel"),
        "nivelLabel": metrica("nivelLabel"),
        "ppm": metrica("ppm"),
        "precisao": metrica("precisao"),
        "prosodiaAdequada": metrica("prosodiaAdequada"),
        "prosodiaLabel": metrica("prosodiaLabel"),
        "compreensaoAcertos": metrica("compreensaoAcertos"),
        "compreensaoValidas": metrica("compreensaoValidas"),
        "compreensaoPct": metrica("compreensaoPct"),
    }


def aluno_ica(detalhe: Dict[str, Any]) -> Dict[str, Any]:
    avaliado = bool(detalhe.get("avaliado"))
    return {
        "alunoId": detalhe["student_id"],
        "nome": detalhe.get("student_name"),
        "avaliado": avaliado,
        "status": detalhe.get("status") if avaliado else STATUS_NAO_AVALIADO,
        "pontos": detalhe.get("pontos_34"),
        "leitura": detalhe.get("leitura_16"),
        "palavras": detalhe.get("palavras_4"),
        "texto": detalhe.get("texto_14"),
        "proficiencia": detalhe.get("proficiencia"),
        "notaTct": detalhe.get("nota_tct_0_10"),
        "notaProf": detalhe.get("nota_prof_0_10"),
        "nota100": detalhe.get("nota_100"),
        "nivel": detalhe.get("nivel_aprendizagem") if avaliado else None,
        "alfabetizado": (detalhe.get("status") == STATUS_ALFABETIZADO) if avaliado else None,
        "questoes": [
            {
                "numero": item["number"],
                "codigo": item["code"],
                "pontos": item["points"],
                "pontosMaximos": item["max_points"],
                "habilidadeCodigo": item["skill_code"],
                "habilidadeDescricao": item["skill_label"],
            }
            for item in detalhe.get("items") or []
        ],
    }


def identificacao_fluencia(payload: Dict[str, Any]) -> Dict[str, Any]:
    return identificacao_turma(
        payload.get("escolaId"),
        payload.get("escolaNome"),
        payload.get("serieId"),
        payload.get("serieNome"),
        payload.get("turmaId"),
        payload.get("turmaNome"),
        payload.get("turno"),
    )


def identificacao_ica(person: Dict[str, Any], turno_por_turma: Dict[str, Optional[str]]) -> Dict[str, Any]:
    turma_id = person.get("class_id")
    return identificacao_turma(
        person.get("school_id"),
        person.get("school_name"),
        person.get("serie_id"),
        person.get("serie_name"),
        turma_id,
        _turma_nome(person.get("serie_name"), person.get("class_name")),
        turno_por_turma.get(turma_id),
    )


def paginar(linhas: List[Dict[str, Any]], page: int, per_page: int) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    total = len(linhas)
    inicio = (page - 1) * per_page
    return linhas[inicio:inicio + per_page], {
        "page": page,
        "perPage": per_page,
        "total": total,
        "totalPages": math.ceil(total / per_page) if total else 0,
    }
