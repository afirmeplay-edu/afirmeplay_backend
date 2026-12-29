# -*- coding: utf-8 -*-
"""Carregamento dos dados já calculados pelos services oficiais do afirme_ler."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Set

from sqlalchemy.orm import selectinload

from app import db
from app.afirme_ler.models.reading_written_test import (
    WRITTEN_TEST_STATUS_PUBLISHED,
    ReadingWrittenTest,
)
from app.afirme_ler.Relatorios.escopo import (
    ESCOPO_ESCOLA,
    FONTE_FLUENCIA,
    FONTE_ICA,
    EscopoUsuario,
    FiltrosRelatorio,
    normalizar_id,
    resolver_escopo,
    turma_no_recorte,
)
from app.afirme_ler.scoring import FluencyScoring
from app.afirme_ler.services import acertos_niveis_service, written_test_ica_service
from app.afirme_ler.services.fluency_results_service import (
    FluencyResultsService,
    _class_uuids,
    evaluation_year,
    normalize_turno,
)
from app.afirme_ler.services.written_test_ica_service import _class_ids as _ica_class_ids
from app.afirme_ler.services.written_test_service import WrittenTestService
from app.afirme_ler.services.written_test_subject_rules import (
    SUBJECT_KEY_PORTUGUES,
    is_matematica,
    subject_key_from_name,
)
from app.models.studentClass import Class

STATUS_RASCUNHO = "rascunho"

@dataclass(frozen=True)
class TurmaFonte:
    id: str
    nome: Optional[str]
    escola_id: Optional[str]
    serie_id: Optional[str]
    turno: Optional[str]


@dataclass
class AvaliacaoFonte:
    id: str
    dados: Dict[str, Any]
    turmas: List[TurmaFonte]


def _ids(valores: Optional[Iterable[Any]]) -> Set[str]:
    return {item for item in map(normalizar_id, valores or []) if item}


def _carregar_turmas(turma_ids: Iterable[str]) -> Dict[str, TurmaFonte]:
    uuids = _class_uuids(set(turma_ids))
    if not uuids:
        return {}
    turmas: Dict[str, TurmaFonte] = {}
    for row in Class.query.filter(Class.id.in_(uuids)).all():
        turma = TurmaFonte(
            id=str(row.id),
            nome=row.name,
            escola_id=normalizar_id(row.school_id),
            serie_id=normalizar_id(row.grade_id),
            turno=row.shift,
        )
        turmas[turma.id] = turma
    return turmas


def _montar_avaliacao(
    escopo: EscopoUsuario,
    dados: Dict[str, Any],
    turma_ids: Set[str],
    turmas_por_id: Dict[str, TurmaFonte],
    escolas_permitidas: Optional[Set[str]] = None,
    series_permitidas: Optional[Set[str]] = None,
) -> Optional[AvaliacaoFonte]:
    turmas = []
    for turma_id in turma_ids:
        turma = turmas_por_id.get(turma_id)
        if turma is None or not escopo.permite(turma.escola_id, turma.id):
            continue
        if escolas_permitidas and turma.escola_id not in escolas_permitidas:
            continue
        if series_permitidas and turma.serie_id not in series_permitidas:
            continue
        turmas.append(turma)
    if not turmas and not escopo.municipio_inteiro:
        return None
    payload = dict(dados)
    payload["escolaIds"] = sorted({t.escola_id for t in turmas if t.escola_id})
    payload["serieIds"] = sorted({t.serie_id for t in turmas if t.serie_id})
    payload["turmaIds"] = sorted(t.id for t in turmas)
    return AvaliacaoFonte(id=str(payload["id"]), dados=payload, turmas=turmas)


def listar_avaliacoes_fluencia(
    user: Dict[str, Any], escopo: EscopoUsuario
) -> List[AvaliacaoFonte]:
    catalogo = FluencyResultsService.catalog(user)
    itens = [
        item for item in catalogo.get("avaliacoes") or []
        if item.get("status") != STATUS_RASCUNHO
    ]
    turmas_por_id = _carregar_turmas(
        tid for item in itens for tid in _ids(item.get("turmaIds"))
    )
    avaliacoes = []
    for item in itens:
        avaliacao = _montar_avaliacao(
            escopo,
            item,
            _ids(item.get("turmaIds")),
            turmas_por_id,
            escolas_permitidas=_ids(item.get("escolaIds")),
            series_permitidas=_ids(item.get("serieIds")),
        )
        if avaliacao is not None:
            avaliacoes.append(avaliacao)
    return avaliacoes


def _catalogo_ica() -> List[Dict[str, Any]]:
    catalogo = acertos_niveis_service.catalog({"fonte": "escrita"})
    itens = list(catalogo.get("avaliacoes") or [])
    paginacao = catalogo.get("pagination") or {}
    pagina = paginacao.get("next_num")
    while pagina:
        listagem = WrittenTestService.list_tests({
            "status": WRITTEN_TEST_STATUS_PUBLISHED,
            "page": str(pagina),
            "per_page": str(paginacao.get("per_page") or 100),
        })
        for item in listagem.get("data") or []:
            if subject_key_from_name(item.get("subjectName")) != SUBJECT_KEY_PORTUGUES:
                continue
            itens.append({
                "id": item.get("id"),
                "titulo": item.get("title") or item.get("titulo"),
                "status": item.get("status"),
                "subjectId": item.get("subjectId"),
                "subjectName": item.get("subjectName"),
            })
        pagina = (listagem.get("pagination") or {}).get("next_num")
    return [item for item in itens if item.get("status") == WRITTEN_TEST_STATUS_PUBLISHED]


def listar_avaliacoes_ica(escopo: EscopoUsuario) -> List[AvaliacaoFonte]:
    itens = _catalogo_ica()
    if not itens:
        return []
    provas = {
        str(row.id): row
        for row in ReadingWrittenTest.query.options(
            selectinload(ReadingWrittenTest.applications)
        ).filter(ReadingWrittenTest.id.in_([str(item["id"]) for item in itens])).all()
    }
    turmas_por_prova = {
        prova_id: _ids(_ica_class_ids(prova)) for prova_id, prova in provas.items()
    }
    turmas_por_id = _carregar_turmas(
        tid for ids in turmas_por_prova.values() for tid in ids
    )
    avaliacoes = []
    for item in itens:
        prova_id = str(item["id"])
        if prova_id not in provas:
            continue
        dados = {chave: valor for chave, valor in item.items() if chave != "fonte"}
        avaliacao = _montar_avaliacao(
            escopo, dados, turmas_por_prova[prova_id], turmas_por_id
        )
        if avaliacao is not None:
            avaliacoes.append(avaliacao)
    return avaliacoes


def listar_avaliacoes(
    user: Dict[str, Any], fonte: str, escopo: EscopoUsuario
) -> List[AvaliacaoFonte]:
    if fonte == FONTE_FLUENCIA:
        return listar_avaliacoes_fluencia(user, escopo)
    if fonte == FONTE_ICA:
        return listar_avaliacoes_ica(escopo)
    raise ValueError("fonte inválida. Valores permitidos: fluencia, ica.")


def obter_avaliacao(
    avaliacoes: List[AvaliacaoFonte], avaliacao_id: str
) -> AvaliacaoFonte:
    for avaliacao in avaliacoes:
        if avaliacao.id == str(avaliacao_id):
            return avaliacao
    raise LookupError("Avaliação não encontrada.")


def carregar_fluencia(
    user: Dict[str, Any], filtros: FiltrosRelatorio, turno: Optional[str] = None
) -> Dict[str, Any]:
    """Recorte de fluência já pontuado por FluencyResultsService._build_bundle."""
    if not filtros.avaliacao_id:
        raise ValueError("avaliacaoId é obrigatório.")
    escopo = resolver_escopo(user)
    avaliacao = obter_avaliacao(
        listar_avaliacoes_fluencia(user, escopo), filtros.avaliacao_id
    )
    city = FluencyResultsService._city()
    evaluation, _ = FluencyResultsService._require_evaluation(
        user, {"avaliacaoId": avaliacao.id}
    )
    ano = evaluation_year(evaluation)
    if not ano:
        raise ValueError("Não foi possível determinar o ano da avaliação.")

    escola_id = filtros.escola_id
    if escopo.nivel == ESCOPO_ESCOLA and not escola_id:
        escola_id = escopo.escola_id
    cut = FluencyResultsService._parse_cut(
        {
            "escolaId": escola_id,
            "serieId": filtros.serie_id,
            "turmaId": filtros.turma_id,
            "turno": turno,
        },
        city,
    )
    bundle = FluencyResultsService._build_bundle(
        user, city, ano, evaluation.evaluation_kind, [evaluation], cut
    )

    # _apply_permission_roster também libera quem criou a avaliação.
    rows = [
        row for row in bundle["rows"]
        if turma_no_recorte(
            escopo,
            filtros,
            row["payload"].get("escolaId"),
            row["payload"].get("serieId"),
            row["payload"].get("turmaId"),
        )
    ]
    if len(rows) != len(bundle["rows"]):
        scores = [row["score"] for row in rows]
        bundle = dict(bundle)
        bundle["rows"] = rows
        bundle["scores"] = scores
        bundle["aggregate"] = FluencyScoring.agregar(scores, previstos=len(rows))

    return {
        "fonte": FONTE_FLUENCIA,
        "avaliacao": avaliacao.dados,
        "municipio": city,
        "ano": ano,
        "bundle": bundle,
    }


def _recorte_ica(
    scope: Dict[str, Any],
    people: List[Dict[str, Any]],
    escola_id: Optional[str],
    serie_id: Optional[str],
    turma_id: Optional[str],
) -> Dict[str, Any]:
    amostra = people[0] if people else {}
    recorte = dict(scope)
    recorte.update({
        "level": written_test_ica_service._scope_level(escola_id, serie_id, turma_id, None),
        "escolaId": escola_id,
        "escolaName": amostra.get("school_name") if escola_id else None,
        "serieId": serie_id,
        "serieName": amostra.get("serie_name") if serie_id else None,
        "turmaId": turma_id,
        "turmaName": amostra.get("class_name") if turma_id else None,
    })
    return recorte


def _recusar_matematica(avaliacao_id: str, escopo: EscopoUsuario) -> None:
    prova = db.session.get(ReadingWrittenTest, str(avaliacao_id))
    if prova is None or prova.status != WRITTEN_TEST_STATUS_PUBLISHED:
        return
    if not is_matematica(prova):
        return
    if not escopo.municipio_inteiro:
        turmas = _carregar_turmas(_ids(_ica_class_ids(prova))).values()
        if not any(escopo.permite(t.escola_id, t.id) for t in turmas):
            return
    raise ValueError(
        "Avaliações de Matemática não são suportadas nos relatórios ICA. "
        "Selecione uma avaliação de Português."
    )


def habilidades_ica(loaded: Dict[str, Any], people: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Acertos por habilidade de um subconjunto da carga somente leitura."""
    recorte = dict(loaded)
    recorte["people"] = people
    return written_test_ica_service._skill_map_from_loaded(
        str(loaded["written_test"].id), recorte
    )


def detalhes_alunos_ica(loaded: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Detalhe de cada aluno da carga somente leitura, como no painel ICA."""
    catalogo = written_test_ica_service._question_catalog(str(loaded["written_test"].id))
    return [written_test_ica_service._student_detail(person, catalogo) for person in loaded["people"]]


def alunos_ica(loaded: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Dados individuais de cada aluno da carga somente leitura, sem as questões."""
    return [written_test_ica_service._student_public(person) for person in loaded["people"]]


def carregar_ica(
    user: Dict[str, Any], filtros: FiltrosRelatorio, turno: Optional[str] = None
) -> Dict[str, Any]:
    """Recorte ICA calculado por written_test_ica_service, sem gravar no banco."""
    if not filtros.avaliacao_id:
        raise ValueError("avaliacaoId é obrigatório.")
    escopo = resolver_escopo(user)
    _recusar_matematica(filtros.avaliacao_id, escopo)
    avaliacao = obter_avaliacao(listar_avaliacoes_ica(escopo), filtros.avaliacao_id)

    # _load recusa filtros fora da prova; o recorte é aplicado sobre as pessoas.
    loaded = dict(written_test_ica_service._load(avaliacao.id, {}, persist=False))
    people = [
        person for person in loaded["people"]
        if turma_no_recorte(
            escopo,
            filtros,
            person.get("school_id"),
            person.get("serie_id"),
            person.get("class_id"),
        )
    ]
    if turno:
        turmas = _carregar_turmas({p["class_id"] for p in people if p.get("class_id")})
        no_turno = {tid for tid, t in turmas.items() if normalize_turno(t.turno) == turno}
        people = [person for person in people if person.get("class_id") in no_turno]
    escola_id = filtros.escola_id
    if escopo.nivel == ESCOPO_ESCOLA and not escola_id:
        escola_id = escopo.escola_id
    loaded["people"] = people
    loaded["scope"] = _recorte_ica(
        loaded["scope"], people, escola_id, filtros.serie_id, filtros.turma_id
    )

    return {
        "fonte": FONTE_ICA,
        "avaliacao": avaliacao.dados,
        "loaded": loaded,
        "cards": written_test_ica_service._cards(people),
        "habilidades": written_test_ica_service._skill_map_from_loaded(avaliacao.id, loaded),
    }


def carregar_fonte(user: Dict[str, Any], filtros: FiltrosRelatorio) -> Dict[str, Any]:
    if filtros.fonte == FONTE_FLUENCIA:
        return carregar_fluencia(user, filtros)
    if filtros.fonte == FONTE_ICA:
        return carregar_ica(user, filtros)
    raise ValueError("fonte inválida. Valores permitidos: fluencia, ica.")
