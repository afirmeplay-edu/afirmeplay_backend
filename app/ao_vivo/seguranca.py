# -*- coding: utf-8 -*-
"""Credenciais da sala online.

O token é um HMAC do identificador da sala e do participante, com a chave do backend. O Redis
guarda só os identificadores, então quem lê o Redis não obtém acesso a nenhuma sala.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
from functools import lru_cache
from typing import Any, Dict, Iterable, Optional

from flask import current_app, has_app_context

_FORMATO = re.compile(r"[A-Za-z0-9_-]{32}")
_CODIGO = re.compile(r"[0-9]{6}")


def novo_id() -> str:
    return secrets.token_urlsafe(24)


def codigo_valido(codigo: Any) -> bool:
    return isinstance(codigo, str) and bool(_CODIGO.fullmatch(codigo))


def id_valido(valor: Any) -> bool:
    return isinstance(valor, str) and bool(_FORMATO.fullmatch(valor))


def _chave() -> bytes:
    segredo = (current_app.config.get("JWT_SECRET_KEY") if has_app_context() else None) or os.getenv("JWT_SECRET_KEY")
    if not segredo:
        raise RuntimeError("JWT_SECRET_KEY ausente.")
    return hmac.new(str(segredo).encode(), b"ao-vivo-sala", hashlib.sha256).digest()


@lru_cache(maxsize=20000)
def _assinar(chave: bytes, sala_id: str, papel: str, ident: str) -> str:
    resumo = hmac.new(chave, f"{sala_id}:{papel}:{ident}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(resumo[:24]).decode()


def token_do_painel(sala_id: str) -> str:
    return _assinar(_chave(), sala_id, "painel", "")


def token_do_jogador(sala_id: str, jogador_id: str) -> str:
    return _assinar(_chave(), sala_id, "jogador", jogador_id)


def identificar(sala_id: str, jogadores: Iterable[str], painel: Any, jogador: Any) -> Optional[Dict[str, Any]]:
    """Devolve {"painel": bool, "jogador": id | None} ou None se a credencial não for desta sala."""
    chave = _chave()
    if id_valido(painel) and hmac.compare_digest(painel, _assinar(chave, sala_id, "painel", "")):
        return {"painel": True, "jogador": None}
    if id_valido(jogador):
        for ident in jogadores:
            if hmac.compare_digest(jogador, _assinar(chave, sala_id, "jogador", ident)):
                return {"painel": False, "jogador": ident}
    return None


def aluno_da_sala(fixo: Dict[str, Any], cidade: str, aluno: str) -> Optional[str]:
    """Nome de exibição só para aluno da turma e do município da sala."""
    if not hmac.compare_digest(str(fixo["cidade"]).encode(), str(cidade).encode()):
        return None
    return fixo["nomes"].get(str(aluno))
