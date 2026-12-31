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
from app.mapa_questoes.helpers import parse_alternatives
from app.ao_vivo.modalidades import SalaNova
from app.ao_vivo.motor import relogio
from app.ao_vivo.pacotes import (
    MAX_BYTES, AoVivoErro, aluno_da_conta, baixador_de_imagens, codigos_de_habilidade, soltar_conexao,
)
from app.ao_vivo.rodadas import RegraErro, inteiro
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
    bingo = 0
    for materia, alternativas in query.with_entities(Question.subject_id, Question.alternatives).all():
        totais[disciplinas[materia]] += 1
        if len(parse_alternatives(alternativas)) == 4:
            bingo += 1
    return {
        "ano": ano, "maximo": MAX_QUESTOES, "bingo": bingo,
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
    jogo = dados.get("jogo")
    if jogo is not None and not (inteiro(jogo) and 11 <= jogo <= 15):
        raise AoVivoErro("Selecione um jogo disponível.")
    if inteiro(jogo) and jogo >= 11:
        return _iniciar_modalidade(user, city_id, dados, int(jogo))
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


def _modalidade(partida_id: str, user: Dict[str, Any]) -> Dict[str, Any]:
    guardada = _redis().get(_chave(partida_id)) if ensure_uuid(partida_id) else None
    partida = json.loads(guardada) if guardada else None
    if not partida or partida.get("user_id") != user["id"] or not inteiro(partida.get("jogo")) or partida["jogo"] < 11:
        raise AoVivoErro("Esta partida terminou. Comece outra.", 404)
    return partida


def _sala(partida: Dict[str, Any]) -> SalaNova:
    return SalaNova(partida["dados"], partida["questoes"], relogio)


def _publica(partida: Dict[str, Any], sala: SalaNova) -> Dict[str, Any]:
    visao = sala.estado(partida["jogador"])
    visao["partida_id"] = partida["id"]
    return visao


def _gravar(partida: Dict[str, Any], sala: SalaNova) -> None:
    partida["dados"] = sala.dados
    partida["questoes"] = sala.questoes
    bruto = json.dumps(partida, ensure_ascii=False)
    if len(bruto.encode()) > MAX_BYTES:
        raise AoVivoErro("As imagens deixaram a partida grande demais. Escolha menos questões.", 422)
    _redis().set(_chave(partida["id"]), bruto, ex=DURACAO)


def _agir(user: Dict[str, Any], partida_id: str, acao) -> Dict[str, Any]:
    partida = _modalidade(partida_id, user)
    sala = _sala(partida)
    sala.expirar()
    try:
        acao(sala, partida)
    except RegraErro as exc:
        _gravar(partida, sala)
        raise AoVivoErro(str(exc)) from exc
    _gravar(partida, sala)
    return _publica(partida, sala)


def ver_modalidade(user: Dict[str, Any], partida_id: str) -> Dict[str, Any]:
    return _agir(user, partida_id, lambda sala, partida: None)


def _iniciar_modalidade(user: Dict[str, Any], city_id: str, dados: Dict[str, Any], jogo: int) -> Dict[str, Any]:
    disciplina = dados.get("disciplina") or None
    if disciplina is not None and disciplina not in DISCIPLINAS:
        raise AoVivoErro("Escolha Matemática ou Língua Portuguesa.")
    segundos = dados.get("segundos", 60 if jogo == 11 else 20 if jogo == 12 else 40)
    if not inteiro(segundos) or not 5 <= segundos <= 300:
        raise AoVivoErro("O tempo por questão deve ser um número inteiro de 5 a 300 segundos.")
    quantidade = 9 if jogo == 11 else dados.get("quantidade", QUANTIDADE_PADRAO)
    if jogo == 11 and dados.get("quantidade") not in (None, 9):
        raise AoVivoErro("O bingo usa exatamente 9 questões.")
    if not inteiro(quantidade) or not 1 <= quantidade <= MAX_QUESTOES:
        raise AoVivoErro(f"Escolha de 1 a {MAX_QUESTOES} questões.")

    ano = _ano_do_aluno(user)
    aluno = aluno_da_conta(user)
    nome = " ".join(str(aluno.name or "").split())[:30] or "Aluno"
    questoes = _sortear_modalidade(_liberadas(user, city_id, ano, disciplina)[0], quantidade, jogo == 11)
    if jogo == 11 and len(questoes) < 9:
        raise AoVivoErro("O bingo precisa de nove questões com quatro alternativas. Tente outra disciplina.", 422)
    if not questoes:
        raise AoVivoErro("Ainda não há questões para o seu ano. Tente outra disciplina.", 422)

    partida_id = str(uuid.uuid4())
    try:
        sala = SalaNova.nova(partida_id[:6], questoes, segundos, nome, jogo, por_pessoa=len(questoes) if jogo == 14 else None)
        jogador = sala.entrar(nome, str(aluno.id))
        sala.avancar(len(sala.questoes) if jogo == 14 else None)
    except RegraErro as exc:
        raise AoVivoErro(str(exc)) from exc
    partida = {"id": partida_id, "user_id": user["id"], "jogo": jogo, "jogador": jogador,
               "dados": sala.dados, "questoes": sala.questoes}
    _gravar(partida, sala)
    return {"partida_id": partida_id, "ano": ano, "disciplina": disciplina, "jogo": jogo,
            "total": len(sala.questoes), "expira_em_segundos": DURACAO, "estado": _publica(partida, sala)}


def _sortear_modalidade(query, quantidade: int, bingo: bool) -> List[Dict[str, Any]]:
    """Sorteia e já converte, com imagem, porque a partida nova mostra a questão inteira."""
    ids = [i for (i,) in query.with_entities(Question.id).all()]
    random.SystemRandom().shuffle(ids)
    baixar = baixador_de_imagens()
    escolhidas: List[Dict[str, Any]] = []
    for inicio in range(0, len(ids), _LOTE):
        lote = ids[inicio:inicio + _LOTE]
        achadas = {
            q.id: q for q in Question.query.options(joinedload(Question.subject), joinedload(Question.grade))
            .filter(Question.id.in_(lote)).all()
        }
        habilidades = codigos_de_habilidade(achadas.values())
        soltar_conexao()
        for i in lote:
            q = achadas.get(i)
            if not q:
                continue
            try:
                item, _ = converter_questao(q, habilidades.get(str(i), ""), None, baixar)
            except (KeyError, QuestaoRecusada):
                continue
            if bingo and len(item["alternativas"]) != 4:
                continue
            escolhidas.append(item)
            if len(escolhidas) == quantidade:
                return escolhidas
    return escolhidas


def responder_modalidade(user: Dict[str, Any], partida_id: str, dados: Any) -> Dict[str, Any]:
    dados = dados if isinstance(dados, dict) else {}

    def acao(sala: SalaNova, partida: Dict[str, Any]) -> None:
        sala.responder(partida["jogador"], dados.get("indice"), dados.get("letra"), dados.get("rota"))
        # Sozinho, a correção sai assim que a resposta entra. No bingo ela espera o sorteio.
        if sala.dados["jogo"] != 11 and sala.fase == "pergunta":
            sala.fechar()

    return _agir(user, partida_id, acao)


def ajuda_modalidade(user: Dict[str, Any], partida_id: str, dados: Any) -> Dict[str, Any]:
    dados = dados if isinstance(dados, dict) else {}
    return _agir(user, partida_id, lambda sala, partida: sala.ajuda(partida["jogador"], dados.get("indice")))


def avancar_modalidade(user: Dict[str, Any], partida_id: str, dados: Any) -> Dict[str, Any]:
    dados = dados if isinstance(dados, dict) else {}

    def acao(sala: SalaNova, partida: Dict[str, Any]) -> None:
        if sala.fase == "pergunta" and sala.dados["jogo"] == 11:
            sala.fechar()
            return
        if sala.fase == "correcao" and sala.indice + 1 == len(sala.questoes):
            sala.finalizar()
            return
        sala.avancar()

    if dados.get("indice") is not None and dados.get("fase"):
        partida = _modalidade(partida_id, user)
        sala = _sala(partida)
        if dados.get("indice") != sala.indice or dados.get("fase") != sala.fase:
            raise AoVivoErro("A partida mudou. Confira a tela.", 409)
    return _agir(user, partida_id, acao)


def sortear_modalidade(user: Dict[str, Any], partida_id: str, dados: Any) -> Dict[str, Any]:
    dados = dados if isinstance(dados, dict) else {}
    return _agir(user, partida_id, lambda sala, partida: sala.sortear(dados.get("n")))


def responder(user: Dict[str, Any], partida_id: str, dados: Any) -> Dict[str, Any]:
    """Corrige e só então revela o gabarito. Vale a primeira resposta; repetir devolve a mesma correção."""
    guardada = _redis().get(_chave(partida_id)) if ensure_uuid(partida_id) else None
    atual = json.loads(guardada) if guardada else None
    if atual and inteiro(atual.get("jogo")) and atual["jogo"] >= 11:
        return responder_modalidade(user, partida_id, dados)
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
