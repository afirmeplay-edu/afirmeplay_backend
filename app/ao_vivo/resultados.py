# -*- coding: utf-8 -*-
"""Recebe o arquivo de resultado de uma partida, confere com o pacote e grava."""
from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from typing import Any, Dict

from sqlalchemy.exc import IntegrityError

from app import db
from app.ao_vivo.models import AoVivoPacote, AoVivoParticipante, AoVivoPartida, AoVivoResposta
from app.ao_vivo.pacotes import AoVivoErro, agora
from app.models.city import City
from app.services.mobile.offline_pack_service import bind_tenant_context_for_redeem
from app.utils.uuid_helpers import ensure_uuid

FORMATO = "afirmeplay-ao-vivo-resultado"
VERSAO = 1
# A partida pode acontecer no último dia e só ser enviada quando houver internet.
PRAZO_DE_ENVIO = timedelta(days=30)
ESTRELAS_POR_RODADA = 5
_SITUACOES = {"em_andamento": 0, "interrompida": 1, "finalizada": 2}


def autenticar(token: str) -> AoVivoPacote:
    """Resolve município e pacote pela credencial gravada no arquivo da turma."""
    recusado = AoVivoErro("Credencial de envio inválida.", 401)
    partes = (token or "").split(".")
    if len(partes) != 3 or not all(partes):
        raise recusado
    city_id, pacote_id, segredo = partes
    if not ensure_uuid(city_id) or not db.session.get(City, city_id):
        raise recusado
    bind_tenant_context_for_redeem(city_id)
    # A trava faz envios repetidos do mesmo pacote esperarem um pelo outro.
    pacote = AoVivoPacote.query.filter_by(id=pacote_id).with_for_update().first()
    if not pacote or not hmac.compare_digest(pacote.token_hash, hashlib.sha256(segredo.encode()).hexdigest()):
        raise recusado
    if agora() > pacote.valido_ate + PRAZO_DE_ENVIO:
        raise AoVivoErro("O prazo para enviar resultados deste pacote terminou.", 410)
    return pacote


def _exigir(condicao: Any, campo: str) -> None:
    if not condicao:
        raise AoVivoErro(f"Resultado inválido: {campo}.", 422)


def _inteiro(valor: Any, minimo: int, maximo: int, campo: str) -> int:
    _exigir(type(valor) is int and minimo <= valor <= maximo, campo)
    return valor


def _data(valor: Any, campo: str) -> datetime:
    try:
        lida = datetime.fromisoformat(str(valor).replace("Z", "+00:00"))
        return lida.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError):
        raise AoVivoErro(f"Resultado inválido: {campo}.", 422) from None


def _texto(valor: Any, limite: int, campo: str) -> str:
    _exigir(isinstance(valor, str) and len(valor) <= limite and "\x00" not in valor, campo)
    return valor


def _participante(p: Any, pacote: AoVivoPacote, ordem_das_questoes: Dict[int, str], partida: dict) -> AoVivoParticipante:
    _exigir(isinstance(p, dict), "participante")
    student_id = p.get("student_id")
    _exigir(isinstance(student_id, str) and student_id in pacote.alunos, "aluno fora da turma do pacote")
    respostas = p.get("respostas")
    _exigir(isinstance(respostas, list) and len(respostas) == partida["corrigidas"], "quantidade de respostas")

    linhas = []
    for ordem, r in enumerate(respostas, 1):
        _exigir(isinstance(r, dict) and r.get("ordem") == ordem, "ordem das respostas")
        question_id, letra = r.get("question_id"), r.get("resposta")
        _exigir(isinstance(question_id, str) and question_id in pacote.gabarito, "questão fora do pacote")
        _exigir(ordem_das_questoes.setdefault(ordem, question_id) == question_id, "ordem das questões")
        _exigir(letra is None or isinstance(letra, str) and len(letra) == 1 and letra in "ABCDE", "resposta")
        # O acerto é conferido com o gabarito guardado aqui, não com o do arquivo.
        correta = letra == pacote.gabarito[question_id]
        _exigir(r.get("correta") is correta, "correção diferente do gabarito")
        tempo = r.get("tempo_ms")
        _exigir((tempo is None) == (letra is None), "tempo")
        if tempo is not None:
            _inteiro(tempo, 0, partida["segundos"] * 1000, "tempo")
        pontos = _inteiro(r.get("pontos"), 500 if correta else 0, 1000 if correta else 0, "pontos")
        bonus = _inteiro(r.get("bonus"), 0, ESTRELAS_POR_RODADA * partida["valor_estrela"] if correta else 0, "bônus")
        _exigir(bonus % partida["valor_estrela"] == 0, "bônus")
        linhas.append(
            AoVivoResposta(
                question_id=question_id, ordem=ordem, resposta=letra, correta=correta,
                tempo_ms=tempo, pontos=pontos, bonus=bonus,
            )
        )
    bonus = sum(x.bonus for x in linhas)
    return AoVivoParticipante(
        student_id=student_id,
        nome=str(pacote.alunos[student_id])[:120],
        pontos=sum(x.pontos for x in linhas) + bonus,
        acertos=sum(x.correta for x in linhas),
        bonus=bonus,
        estrelas=bonus // partida["valor_estrela"],
        respostas=linhas,
    )


def receber(pacote: AoVivoPacote, dados: Any) -> Dict[str, Any]:
    """Grava ou atualiza a partida. Repetir o envio não duplica nem volta no tempo."""
    _exigir(isinstance(dados, dict) and dados.get("formato") == FORMATO and dados.get("versao") == VERSAO, "formato")
    _exigir(dados.get("pacote_id") == pacote.id, "pacote")
    partida_id = str(ensure_uuid(dados.get("partida_id")) or "")
    _exigir(partida_id, "partida")
    situacao = dados.get("situacao")
    _exigir(isinstance(situacao, str) and situacao in _SITUACOES, "situação")
    segundos = _inteiro(dados.get("segundos"), 5, 300, "segundos")
    valor_estrela = _inteiro(dados.get("valor_estrela"), 5, 20, "valor da estrela")
    previstas = _inteiro(dados.get("questoes_previstas"), 1, len(pacote.gabarito), "questões previstas")
    corrigidas = _inteiro(dados.get("questoes_corrigidas"), 1, previstas, "questões corrigidas")
    atualizado_em = _data(dados.get("atualizado_em"), "atualizado_em")
    campos = {
        "titulo": _texto(dados.get("titulo") or "", 120, "título"),
        "jogo": _texto(dados.get("jogo") or "", 80, "jogo"),
        "segundos": segundos,
        "valor_estrela": valor_estrela,
        "questoes_previstas": previstas,
        "questoes_corrigidas": corrigidas,
        "situacao": situacao,
        "criada_em": _data(dados.get("criada_em"), "criada_em"),
        "atualizado_em": atualizado_em,
        "recebido_em": agora(),
    }

    lista = dados.get("participantes")
    _exigir(isinstance(lista, list) and 1 <= len(lista) <= len(pacote.alunos), "participantes")
    ordem: Dict[int, str] = {}
    contexto = {"segundos": segundos, "valor_estrela": valor_estrela, "corrigidas": corrigidas}
    participantes = [_participante(p, pacote, ordem, contexto) for p in lista]
    _exigir(len({p.student_id for p in participantes}) == len(participantes), "aluno repetido")
    _exigir(len(set(ordem.values())) == len(ordem), "questão repetida")

    # Mesmo desempate do programa: pontos, depois estrelas; iguais dividem a posição.
    participantes.sort(key=lambda p: (-p.pontos, -p.estrelas))
    for i, p in enumerate(participantes):
        anterior = participantes[i - 1] if i else None
        empate = anterior and (anterior.pontos, anterior.estrelas) == (p.pontos, p.estrelas)
        p.posicao = anterior.posicao if empate else i + 1

    partida = db.session.get(AoVivoPartida, partida_id)
    if partida and partida.pacote_id != pacote.id:
        raise AoVivoErro("Esta partida pertence a outro pacote.", 409)
    if partida:
        def avanco(corrigidas_, situacao_, quando):
            return corrigidas_, _SITUACOES[situacao_], quando

        atual = avanco(partida.questoes_corrigidas, partida.situacao, partida.atualizado_em)
        if partida.situacao == "finalizada" or avanco(corrigidas, situacao, atualizado_em) <= atual:
            db.session.rollback()  # solta a trava
            return {"partida_id": partida_id, "status": "ja_recebida"}
        partida.participantes = []
        db.session.flush()  # apaga antes de inserir, por causa das chaves únicas
        for campo, valor in campos.items():
            setattr(partida, campo, valor)
        status = "atualizada"
    else:
        partida = AoVivoPartida(id=partida_id, pacote_id=pacote.id, **campos)
        db.session.add(partida)
        status = "recebida"
    partida.participantes = participantes
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise AoVivoErro("Não foi possível gravar a partida. Envie novamente.", 409) from None
    return {"partida_id": partida_id, "status": status}
