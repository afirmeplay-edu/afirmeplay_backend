# -*- coding: utf-8 -*-
"""Jogo individual do aluno.

O gabarito nunca sai junto com a questão: fica no Redis e só é devolvido depois que o
aluno responde. A partida expira sozinha e nada é gravado no banco.
"""
from __future__ import annotations

import json
import random
import uuid
from typing import Any, Dict, List, Optional

from redis.exceptions import RedisError
from sqlalchemy.orm import joinedload

from app import db
from app.ao_vivo.consultas import imagem_de_exemplo, questoes_do_jogo
from app.ao_vivo.conversor import QuestaoRecusada, ano_da_serie, converter_questao
from app.ao_vivo.pacotes import (
    AoVivoErro, aluno_da_conta, baixador_de_imagens, codigos_de_habilidade, soltar_conexao,
)
from app.models.grades import Grade
from app.models.question import Question
from app.models.studentClass import Class
from app.models.testQuestion import TestQuestion
from app.services.ai_redis_cache import get_redis_client
from app.utils.uuid_helpers import ensure_uuid

DISCIPLINAS = ("Língua Portuguesa", "Matemática")
MAX_QUESTOES = 40
QUANTIDADE_PADRAO = 10
DURACAO = 4 * 60 * 60  # segundos; cabe uma partida de 40 questões com folga
_LOTE = 40
# O que o aluno recebe antes de responder. Lista explícita: campo novo não vaza sem querer.
_PUBLICOS = (
    "ano", "disciplina", "habilidade", "dificuldade", "texto", "enunciado", "alternativas",
    "imagens", "imagensAlternativas",
)


def _redis():
    cliente = get_redis_client()
    if cliente is None:
        raise RedisError("indisponível")
    return cliente


def _chave(partida_id: str) -> str:
    return f"ao_vivo:individual:{partida_id}"


def _ano_do_aluno(user: Dict[str, Any]) -> int:
    aluno = aluno_da_conta(user)
    turma = db.session.get(Class, aluno.class_id) if aluno.class_id else None
    serie = db.session.get(Grade, (turma.grade_id if turma else None) or aluno.grade_id or uuid.UUID(int=0))
    ano = ano_da_serie(serie.name) if serie else None
    if not ano:
        raise AoVivoErro("O jogo é para turmas do 1º ao 9º ano.", 422)
    return ano


def _liberadas(user: Dict[str, Any], city_id: str, ano: int, disciplina: Optional[str] = None):
    """Questões do ano do aluno que não estão em nenhuma avaliação do município."""
    query, disciplinas, _ = questoes_do_jogo(user, city_id, disciplina, ano)
    em_prova = db.session.query(TestQuestion.id).filter(TestQuestion.question_id == Question.id).exists()
    return query.filter(Question.scope_type != "PRIVATE", ~em_prova), disciplinas


def opcoes(user: Dict[str, Any], city_id: str) -> Dict[str, Any]:
    """Quantas questões há para o ano do aluno, para a tela avisar quando faltar."""
    ano = _ano_do_aluno(user)
    query, disciplinas = _liberadas(user, city_id, ano)
    totais = dict.fromkeys(DISCIPLINAS, 0)
    for (materia,) in query.with_entities(Question.subject_id).all():
        totais[disciplinas[materia]] += 1
    return {
        "ano": ano, "maximo": MAX_QUESTOES,
        "disciplinas": [{"nome": nome, "questoes": total} for nome, total in totais.items()],
    }


def _sortear(query, quantidade: int) -> List[Dict[str, str]]:
    """Sorteia só questões que o jogo consegue mostrar. As imagens são lidas depois, uma a uma."""
    ids = [i for (i,) in query.with_entities(Question.id).all()]
    random.SystemRandom().shuffle(ids)
    sorteadas: List[Dict[str, str]] = []
    for inicio in range(0, len(ids), _LOTE):
        lote = ids[inicio:inicio + _LOTE]
        achadas = {
            q.id: q for q in Question.query.options(joinedload(Question.subject), joinedload(Question.grade))
            .filter(Question.id.in_(lote)).all()
        }
        for i in lote:
            try:
                item, _ = converter_questao(achadas[i], "", None, imagem_de_exemplo)
            except (KeyError, QuestaoRecusada):
                continue
            sorteadas.append({"id": str(i), "gabarito": item["gabarito"], "explicacao": item["explicacao"],
                              "letras": "ABCDE"[:len(item["alternativas"])]})
            if len(sorteadas) == quantidade:
                return sorteadas
    return sorteadas


def iniciar(user: Dict[str, Any], city_id: str, dados: Any) -> Dict[str, Any]:
    dados = dados if isinstance(dados, dict) else {}
    disciplina = dados.get("disciplina") or None
    if disciplina is not None and disciplina not in DISCIPLINAS:
        raise AoVivoErro("Escolha Matemática ou Língua Portuguesa.")
    quantidade = dados.get("quantidade", QUANTIDADE_PADRAO)
    if type(quantidade) is not int or not 1 <= quantidade <= MAX_QUESTOES:
        raise AoVivoErro(f"Escolha de 1 a {MAX_QUESTOES} questões.")

    ano = _ano_do_aluno(user)
    sorteadas = _sortear(_liberadas(user, city_id, ano, disciplina)[0], quantidade)
    if not sorteadas:
        raise AoVivoErro("Ainda não há questões para o seu ano. Tente outra disciplina.", 422)
    partida_id = str(uuid.uuid4())
    partida = {"user_id": user["id"], "questoes": sorteadas}
    _redis().set(_chave(partida_id), json.dumps(partida, ensure_ascii=False), ex=DURACAO)
    return {
        "partida_id": partida_id, "ano": ano, "disciplina": disciplina,
        "total": len(sorteadas), "expira_em_segundos": DURACAO,
    }


def _questao_da_partida(user: Dict[str, Any], partida_id: str, numero: Any) -> Dict[str, str]:
    guardada = _redis().get(_chave(partida_id)) if ensure_uuid(partida_id) else None
    partida = json.loads(guardada) if guardada else None
    # Mesma resposta para partida de outro aluno: não confirma que ela existe.
    if not partida or partida["user_id"] != user["id"]:
        raise AoVivoErro("Esta partida terminou. Comece outra.", 404)
    if type(numero) is not int or not 1 <= numero <= len(partida["questoes"]):
        raise AoVivoErro("Questão fora da partida.")
    return partida["questoes"][numero - 1]


def ver_questao(user: Dict[str, Any], partida_id: str, numero: int) -> Dict[str, Any]:
    """Questão sem gabarito, sem explicação e sem o ID do banco."""
    guardada = _questao_da_partida(user, partida_id, numero)
    indisponivel = AoVivoErro("Esta questão não pôde ser aberta. Siga para a próxima.", 422)
    q = (
        Question.query.options(joinedload(Question.subject), joinedload(Question.grade))
        .filter(Question.id == guardada["id"]).first()
    )
    if not q:
        raise indisponivel
    habilidade = codigos_de_habilidade([q])[str(q.id)]
    soltar_conexao()
    try:
        item, _ = converter_questao(q, habilidade, None, baixador_de_imagens())
    except QuestaoRecusada as exc:
        raise indisponivel from exc
    if item["gabarito"] != guardada["gabarito"] or len(item["alternativas"]) != len(guardada["letras"]):
        raise indisponivel  # editada depois do sorteio: a correção guardada não vale mais
    return {"numero": numero, **{campo: item[campo] for campo in _PUBLICOS}}


def responder(user: Dict[str, Any], partida_id: str, dados: Any) -> Dict[str, Any]:
    """Corrige e só então revela o gabarito. Vale a primeira resposta; repetir devolve a mesma correção."""
    dados = dados if isinstance(dados, dict) else {}
    numero, resposta = dados.get("numero"), dados.get("resposta")
    questao = _questao_da_partida(user, partida_id, numero)
    if "resposta" not in dados or not (
        resposta is None or isinstance(resposta, str) and len(resposta) == 1 and resposta in questao["letras"]
    ):
        raise AoVivoErro("Escolha uma das alternativas.")
    chave, cliente = _chave(partida_id) + ":respostas", _redis()
    # HSETNX é atômico: dois envios ao mesmo tempo não viram duas tentativas.
    if not cliente.hsetnx(chave, str(numero), resposta or ""):
        resposta = cliente.hget(chave, str(numero)) or None
    cliente.expire(chave, DURACAO)
    return {
        "numero": numero, "resposta": resposta, "correta": resposta == questao["gabarito"],
        "gabarito": questao["gabarito"], "explicacao": questao["explicacao"],
    }
