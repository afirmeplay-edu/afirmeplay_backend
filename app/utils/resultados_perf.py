# -*- coding: utf-8 -*-
"""
Diagnóstico de desempenho por requisição (Fase 0 da auditoria de /avaliacoes).

Mede consultas SQL, tempo SQL, tempo total e tempo por bloco das rotas marcadas
com ``@instrumentar_resultados_perf``, e grava um único resumo por requisição no
logger ``innovaplay.resultados_perf``.

Configuração (variáveis de ambiente):

- ``RESULTADOS_PERF_DIAG``: ``1``/``true``/``yes``/``on`` liga. Padrão: desligado.
  Lida na subida do app (registro do listener SQL) e a cada requisição.
- ``RESULTADOS_PERF_SAMPLE``: fração de requisições medidas (0.0–1.0). Padrão: 1.0.
- ``RESULTADOS_PERF_MIN_MS``: só registra o resumo quando o total atinge esse
  valor. Padrão: 0 (registra todas as requisições medidas).

O estado fica em ``flask.g`` e só existe durante a requisição medida. Os logs
não incluem parâmetros SQL nem dados de alunos: as consultas aparecem como hash
e um trecho do SQL com literais substituídos por ``?``.
"""
from __future__ import annotations

import functools
import hashlib
import logging
import os
import random
import re
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Tuple

logger = logging.getLogger("innovaplay.resultados_perf")

_G_ATTR = "_resultados_perf"
_VIEW_ATTR = "_resultados_perf_instrumentado"
_CTX_T0_ATTR = "_resultados_perf_t0"
_APP_EXT_KEY = "resultados_perf"

MAX_CONSULTAS_DISTINTAS = 20000
TOP_REPETIDAS = 10
TOP_MESMO_SQL = 5
PREVIA_SQL_CHARS = 160

_TRUE = ("1", "true", "yes", "on")


def diagnostico_ativo() -> bool:
    return os.getenv("RESULTADOS_PERF_DIAG", "").strip().lower() in _TRUE


def taxa_amostragem() -> float:
    raw = os.getenv("RESULTADOS_PERF_SAMPLE", "").strip()
    if not raw:
        return 1.0
    try:
        valor = float(raw)
    except ValueError:
        return 1.0
    return min(max(valor, 0.0), 1.0)


def minimo_ms() -> float:
    raw = os.getenv("RESULTADOS_PERF_MIN_MS", "").strip()
    if not raw:
        return 0.0
    try:
        return max(float(raw), 0.0)
    except ValueError:
        return 0.0


def _amostrada(taxa: float) -> bool:
    if taxa >= 1.0:
        return True
    if taxa <= 0.0:
        return False
    return random.random() < taxa


class _Consulta:
    __slots__ = ("sql_hash", "params_hash", "previa", "count", "total_s")

    def __init__(self, sql_hash: str, params_hash: str, previa: str):
        self.sql_hash = sql_hash
        self.params_hash = params_hash
        self.previa = previa
        self.count = 0
        self.total_s = 0.0


class _Bloco:
    __slots__ = ("nome", "nivel", "chamadas", "total_s", "queries", "sql_s", "ordem")

    def __init__(self, nome: str, nivel: int, ordem: int):
        self.nome = nome
        self.nivel = nivel
        self.chamadas = 0
        self.total_s = 0.0
        self.queries = 0
        self.sql_s = 0.0
        self.ordem = ordem


class EstadoPerf:
    """Métricas de uma requisição. Vive só em ``flask.g``."""

    def __init__(self, endpoint: str, method: str):
        self.endpoint = endpoint
        self.method = method
        self.status: Optional[int] = None
        self.inicio = time.perf_counter()
        self.queries = 0
        self.sql_s = 0.0
        self.consultas: Dict[str, _Consulta] = {}
        self.consultas_descartadas = 0
        self.blocos: Dict[Tuple[str, int], _Bloco] = {}
        self.blocos_abertos = 0
        self.etapa: Optional[Tuple[str, float, int, float]] = None

    def registrar_sql(self, statement: str, parameters: Any, duracao_s: float) -> None:
        self.queries += 1
        self.sql_s += duracao_s
        norm = _normalizar_sql(statement)
        sql_hash = _hash(norm)
        params_hash = _hash(_repr_parametros(parameters))
        chave = sql_hash + ":" + params_hash
        consulta = self.consultas.get(chave)
        if consulta is None:
            if len(self.consultas) >= MAX_CONSULTAS_DISTINTAS:
                self.consultas_descartadas += 1
                return
            consulta = _Consulta(sql_hash, params_hash[:8], _previa_segura(norm))
            self.consultas[chave] = consulta
        consulta.count += 1
        consulta.total_s += duracao_s

    def reservar_bloco(self, nome: str, nivel: int) -> None:
        """Fixa a posição do bloco no resumo pela ordem de início."""
        chave = (nome, nivel)
        if chave not in self.blocos:
            self.blocos[chave] = _Bloco(nome, nivel, len(self.blocos))

    def _acumular_bloco(
        self, nome: str, nivel: int, inicio: float, q0: int, sql0: float
    ) -> None:
        self.reservar_bloco(nome, nivel)
        bloco = self.blocos[(nome, nivel)]
        bloco.chamadas += 1
        bloco.total_s += time.perf_counter() - inicio
        bloco.queries += self.queries - q0
        bloco.sql_s += self.sql_s - sql0

    def iniciar_etapa(self, nome: str) -> None:
        self.encerrar_etapa()
        self.reservar_bloco(nome, 0)
        self.etapa = (nome, time.perf_counter(), self.queries, self.sql_s)

    def encerrar_etapa(self) -> None:
        if self.etapa is None:
            return
        nome, inicio, q0, sql0 = self.etapa
        self.etapa = None
        self._acumular_bloco(nome, 0, inicio, q0, sql0)

    def nivel_aninhado(self) -> int:
        return self.blocos_abertos + (1 if self.etapa is not None else 0)


def _normalizar_sql(statement: Any) -> str:
    return " ".join(str(statement or "").split())


def _hash(texto: str) -> str:
    return hashlib.sha1(texto.encode("utf-8", "replace")).hexdigest()[:12]


def _repr_parametros(parameters: Any) -> str:
    try:
        return repr(parameters)
    except Exception:
        return "<unrepr>"


_RE_LITERAL_TEXTO = re.compile(r"'(?:[^']|'')*'")
_RE_LITERAL_NUM = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])")


def _previa_segura(sql_normalizado: str) -> str:
    previa = _RE_LITERAL_TEXTO.sub("?", sql_normalizado)
    previa = _RE_LITERAL_NUM.sub("?", previa)
    if len(previa) > PREVIA_SQL_CHARS:
        previa = previa[:PREVIA_SQL_CHARS] + "…"
    return previa


def estado_atual() -> Optional[EstadoPerf]:
    try:
        from flask import g, has_request_context

        if not has_request_context():
            return None
        return getattr(g, _G_ATTR, None)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Hooks do listener SQL (chamados por tenant_query_logging)
# ---------------------------------------------------------------------------

def antes_sql(context: Any) -> None:
    if context is None or estado_atual() is None:
        return
    try:
        setattr(context, _CTX_T0_ATTR, time.perf_counter())
    except Exception:
        pass


def depois_sql(statement: Any, parameters: Any, context: Any) -> None:
    estado = estado_atual()
    if estado is None:
        return
    t0 = getattr(context, _CTX_T0_ATTR, None) if context is not None else None
    duracao = (time.perf_counter() - t0) if t0 is not None else 0.0
    try:
        estado.registrar_sql(statement, parameters, duracao)
    except Exception:
        logger.debug("Falha ao registrar SQL no diagnóstico", exc_info=True)


# ---------------------------------------------------------------------------
# API para rotas
# ---------------------------------------------------------------------------

def instrumentar_resultados_perf(view):
    """Marca a view para ser medida quando o diagnóstico estiver ligado."""
    setattr(view, _VIEW_ATTR, True)
    return view


def etapa_resultados_perf(nome: str) -> None:
    """Encerra a etapa em andamento e inicia ``nome``.

    Etapas são sequenciais: não exigem reindentar o código medido, e a última é
    encerrada no fim da requisição (inclusive em ``return`` antecipado ou erro).
    """
    estado = estado_atual()
    if estado is not None:
        estado.iniciar_etapa(nome)


@contextmanager
def medir_bloco(nome: str) -> Iterator[None]:
    """Mede um trecho aninhado: tempo, consultas e tempo SQL durante sua execução."""
    estado = estado_atual()
    if estado is None:
        yield
        return
    nivel = estado.nivel_aninhado()
    estado.reservar_bloco(nome, nivel)
    inicio = time.perf_counter()
    q0, sql0 = estado.queries, estado.sql_s
    estado.blocos_abertos += 1
    try:
        yield
    finally:
        estado.blocos_abertos -= 1
        estado._acumular_bloco(nome, nivel, inicio, q0, sql0)


# ---------------------------------------------------------------------------
# Ciclo da requisição
# ---------------------------------------------------------------------------

def _view_instrumentada(app, endpoint: Optional[str]) -> bool:
    if not endpoint:
        return False
    view = app.view_functions.get(endpoint)
    while view is not None:
        if getattr(view, _VIEW_ATTR, False):
            return True
        view = getattr(view, "__wrapped__", None)
    return False


def iniciar_requisicao(app) -> None:
    from flask import g, request

    if not diagnostico_ativo():
        return
    if not _view_instrumentada(app, request.endpoint):
        return
    if not _amostrada(taxa_amostragem()):
        return
    estado = EstadoPerf(request.path, request.method)
    estado.iniciar_etapa("middleware_autenticacao")
    setattr(g, _G_ATTR, estado)


def registrar_status(response):
    estado = estado_atual()
    if estado is not None:
        try:
            estado.status = int(response.status_code)
        except Exception:
            pass
    return response


def finalizar_requisicao(exception: Optional[BaseException] = None) -> None:
    from flask import g, has_request_context

    if not has_request_context():
        return
    estado = getattr(g, _G_ATTR, None)
    if estado is None:
        return
    try:
        delattr(g, _G_ATTR)
    except Exception:
        pass
    try:
        estado.encerrar_etapa()
        total_ms = (time.perf_counter() - estado.inicio) * 1000.0
        if exception is not None and estado.status is None:
            estado.status = 500
        if total_ms < minimo_ms():
            return
        logger.info(formatar_resumo(estado, total_ms, _tenant_atual()))
    except Exception:
        logger.debug("Falha ao gerar resumo do diagnóstico", exc_info=True)


def _tenant_atual() -> str:
    try:
        from flask import g

        rc = getattr(g, "request_context", None)
        return getattr(rc, "tenant_schema", None) or "public"
    except Exception:
        return "-"


def formatar_resumo(estado: EstadoPerf, total_ms: float, tenant: str = "-") -> str:
    sql_ms = estado.sql_s * 1000.0
    linhas: List[str] = [
        "[RESULTADOS_PERF]",
        f"endpoint={estado.endpoint} method={estado.method} "
        f"status={estado.status if estado.status is not None else '-'} tenant={tenant}",
        f"total_ms={total_ms:.0f} sql_queries={estado.queries} sql_time_ms={sql_ms:.0f} "
        f"processing_time_ms={max(total_ms - sql_ms, 0.0):.0f}",
    ]

    repetidas = [c for c in estado.consultas.values() if c.count > 1]
    extras = sum(c.count - 1 for c in repetidas)
    linhas.append(
        f"distinct_queries={len(estado.consultas)} repeated_query_groups={len(repetidas)} "
        f"repeated_executions={extras}"
        + (f" untracked_queries={estado.consultas_descartadas}" if estado.consultas_descartadas else "")
    )

    if estado.blocos:
        linhas.append("blocks:")
        for bloco in sorted(estado.blocos.values(), key=lambda b: b.ordem):
            recuo = "  " * (bloco.nivel + 1)
            chamadas = f" x{bloco.chamadas}" if bloco.chamadas > 1 else ""
            linhas.append(
                f"{recuo}{bloco.nome}{chamadas}: {bloco.total_s * 1000.0:.0f}ms | "
                f"{bloco.queries} queries | {bloco.sql_s * 1000.0:.0f}ms SQL"
            )

    if repetidas:
        linhas.append("repeated_queries (mesmo SQL e mesmos parâmetros):")
        for c in sorted(repetidas, key=lambda c: (c.total_s, c.count), reverse=True)[:TOP_REPETIDAS]:
            linhas.append(
                f"  query_hash={c.sql_hash} params_hash={c.params_hash} | count={c.count} "
                f"| total_ms={c.total_s * 1000.0:.1f} | sql={c.previa}"
            )

    por_sql: Dict[str, List[_Consulta]] = {}
    for c in estado.consultas.values():
        por_sql.setdefault(c.sql_hash, []).append(c)
    variadas = [grupo for grupo in por_sql.values() if len(grupo) > 1]
    if variadas:
        linhas.append("same_sql_varied_params (possível N+1):")
        variadas.sort(key=lambda g: sum(c.count for c in g), reverse=True)
        for grupo in variadas[:TOP_MESMO_SQL]:
            total = sum(c.count for c in grupo)
            tempo = sum(c.total_s for c in grupo) * 1000.0
            linhas.append(
                f"  query_hash={grupo[0].sql_hash} | count={total} | distinct_params={len(grupo)} "
                f"| total_ms={tempo:.1f} | sql={grupo[0].previa}"
            )
    return "\n".join(linhas)


def register_resultados_perf(app) -> None:
    """Registra os hooks de requisição (uma vez por app)."""
    if app.extensions.get(_APP_EXT_KEY):
        return
    app.extensions[_APP_EXT_KEY] = True
    app.before_request(functools.partial(iniciar_requisicao, app))
    app.after_request(registrar_status)
    app.teardown_request(finalizar_requisicao)
