# -*- coding: utf-8 -*-
"""Limita quantos pedidos REST rodam ao mesmo tempo em cada worker do Gunicorn com threads.

As conexões da sala online ficam de fora e têm limite próprio. Assim o pool do PostgreSQL não
se esgota e as rotas REST mantêm vagas reservadas.
"""
from __future__ import annotations

import logging
import os
import threading

logger = logging.getLogger(__name__)
_OCUPADO = "afirmeplay.rest_ocupado"


def _inteiro(nome: str, padrao: int) -> int:
    try:
        return max(1, int(os.getenv(nome) or padrao))
    except ValueError:
        return padrao


class LimiteRest:
    def __init__(self, app, prefixos_livres, vagas: int, espera: float):
        self.app = app
        self.prefixos_livres = tuple(prefixos_livres)
        self.vagas = threading.BoundedSemaphore(vagas)
        self.espera = espera

    def __call__(self, environ, start_response):
        caminho = environ.get("PATH_INFO", "")
        if environ.get("REQUEST_METHOD") == "OPTIONS" or caminho.startswith(self.prefixos_livres):
            return self.app(environ, start_response)
        if not self.vagas.acquire(timeout=self.espera):
            logger.warning("Limite de pedidos REST atingido após %.0f s: %s", self.espera, caminho)
            environ[_OCUPADO] = True
            return self.app(environ, start_response)
        try:
            return self.app(environ, start_response)
        finally:
            self.vagas.release()


def registrar_limite_rest(app, prefixos_livres) -> None:
    """Só atua quando o Gunicorn com threads informa REST_CONCORRENCIA_POR_WORKER."""
    if not os.getenv("REST_CONCORRENCIA_POR_WORKER"):
        return
    from flask import jsonify, request

    def recusar():
        if request.environ.get(_OCUPADO):
            mensagem = "Servidor ocupado. Tente de novo em instantes."
            return jsonify({"error": mensagem, "erro": mensagem}), 503, {"Retry-After": "5"}
        return None

    app.before_request_funcs.setdefault(None, []).insert(0, recusar)
    app.wsgi_app = LimiteRest(app.wsgi_app, prefixos_livres, _inteiro("REST_CONCORRENCIA_POR_WORKER", 3),
                              _inteiro("REST_ESPERA_S", 120))
