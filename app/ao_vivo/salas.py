# -*- coding: utf-8 -*-
"""Sala online: o professor conduz e cada aluno joga no próprio aparelho.

Aqui ficam o login, a turma e as questões. Cada pessoa recebe uma credencial que vale apenas
para aquela sala e é usada nas rotas de tempo_real.py.
"""
from __future__ import annotations

import logging
import re
import time
from contextlib import contextmanager
from typing import Any, Dict, Optional

from flask import request
from redis.exceptions import RedisError

from app.ao_vivo import estado, monitoramento
from app.ao_vivo.pacotes import (
    AoVivoErro, aluno_da_conta, endereco_da_api, endereco_local, montar_pacote, soltar_conexao, validar_tamanho,
)
from app.ao_vivo.rodadas import RegraErro

logger = logging.getLogger(__name__)

MAX_QUESTOES = 40
_FORA_DO_AR = "A sala online está fora do ar no momento. Tente de novo em alguns minutos."


def _endereco_publico() -> str:
    """Endereço das rotas de tempo real visto pelo navegador."""
    raiz = request.url_root.rstrip("/")
    base = endereco_da_api(raiz)
    if (base == raiz and base.startswith("http://") and not endereco_local(base)
            and request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip() == "https"):
        base = "https://" + base[len("http://"):]
    return base + "/ao-vivo/sala"


@contextmanager
def _operacao(nome: str, falha: str, sala: Optional[str] = None, fator: float = 1):
    inicio = time.perf_counter()
    try:
        yield
    except estado.SalaErro as exc:
        raise AoVivoErro(str(exc), exc.status, **exc.extra) from None
    except RegraErro as exc:
        raise AoVivoErro(str(exc)) from None
    except AoVivoErro:
        raise
    except estado.Conflito as exc:
        monitoramento.erro("concorrencia", exc, sala)
        raise AoVivoErro("A sala está recebendo muitas ações. Tente de novo.", 409) from None
    except RedisError as exc:
        logger.error("Ao Vivo: Redis indisponível em %s: %s", nome, type(exc).__name__)
        monitoramento.erro(falha, exc, sala, (time.perf_counter() - inicio) * 1000)
        raise AoVivoErro(_FORA_DO_AR, 503) from None
    except Exception as exc:
        logger.exception("Ao Vivo: erro em %s", nome)
        monitoramento.erro(falha, exc, sala, (time.perf_counter() - inicio) * 1000)
        raise AoVivoErro("Não foi possível concluir esta ação. Tente de novo.", 500) from None
    monitoramento.operacao(nome, (time.perf_counter() - inicio) * 1000, sala, fator)


def criar(user: Dict[str, Any], city_id: str, dados: Any) -> Dict[str, Any]:
    dados = dados if isinstance(dados, dict) else {}
    url = _endereco_publico()
    ids = dados.get("question_ids")
    if isinstance(ids, list) and len(ids) > MAX_QUESTOES:
        raise AoVivoErro(f"Escolha até {MAX_QUESTOES} questões.")
    with _operacao("criar", "criar_sala", fator=10):
        pacote, recusadas, avisos = montar_pacote(user, city_id, {"class_id": dados.get("class_id"), "question_ids": ids})
        if recusadas:
            raise AoVivoErro("Algumas questões não podem ser usadas no jogo.", 422, recusadas=recusadas)
        validar_tamanho(pacote)
        sala = estado.criar(
            str(city_id), str(user["id"]), url, pacote["alunos"], pacote["questoes"],
            titulo=dados.get("titulo") or pacote["turma"]["nome"],
            segundos=dados.get("segundos", 30), jogo=dados.get("jogo", -1),
            duracao_jogo=dados.get("duracao_jogo", 25), valor_estrela=dados.get("valor_estrela", 10),
            escola=pacote["escola"]["id"], turma=pacote["turma"]["id"],
            por_pessoa=dados.get("por_pessoa", dados.get("porPessoa")),
        )
    return {
        **sala, "url": url, "turma": pacote["turma"], "alunos": len(pacote["alunos"]),
        "questoes": len(pacote["questoes"]), "avisos": avisos,
    }


def aberta(user: Dict[str, Any], city_id: str) -> Dict[str, Optional[Dict[str, Any]]]:
    """Sala aberta do professor, para voltar a ela depois de atualizar a página."""
    url = _endereco_publico()
    soltar_conexao()
    with _operacao("consultar", "partida"):
        reg = estado.do_professor(str(city_id), str(user["id"]))
        sala = reg.acesso() if reg else None
    return {"sala": sala and {**sala, "url": url}}


def entrar(user: Dict[str, Any], city_id: str, dados: Any) -> Dict[str, Any]:
    """Só entra quem é da turma. Entrar de novo devolve o mesmo lugar, com os mesmos pontos."""
    url = _endereco_publico()
    codigo = re.sub(r"\s", "", str((dados if isinstance(dados, dict) else {}).get("codigo") or ""))
    if not re.fullmatch(r"[0-9]{6}", codigo):
        raise AoVivoErro("O código da sala tem 6 números.")
    with _operacao("entrar", "entrar_sala", codigo):
        aluno_id = str(aluno_da_conta(user).id)
        soltar_conexao()
        acesso = estado.entrar(codigo, str(city_id), aluno_id)
    return {**acesso, "url": url}
