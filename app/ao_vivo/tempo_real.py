# -*- coding: utf-8 -*-
"""Comunicação em tempo real da sala online.

Cada aparelho mantém um GET aberto que recebe um JSON por linha e envia as ações por POST.
Estas rotas usam só a credencial da sala e o Redis; não consultam o banco.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Set

import redis
from flask import Blueprint, Response, request
from redis.exceptions import RedisError
from werkzeug.exceptions import HTTPException

from app.ao_vivo import estado, monitoramento, seguranca
from app.ao_vivo.estado import Conflito, Registro, SalaErro
from app.ao_vivo.rodadas import RegraErro, inteiro

logger = logging.getLogger(__name__)

PREFIXO = "/ao-vivo/sala"
bp = Blueprint("ao_vivo_sala", __name__, url_prefix=PREFIXO)

PULSO = 7.0
LOTE = 0.4
MAX_CORPO = 4096


def _config(nome: str, padrao: int) -> int:
    try:
        return max(1, int(os.getenv(nome) or padrao))
    except ValueError:
        return padrao


class _Vagas:
    def __init__(self, total: int):
        self.total, self.usadas = total, 0
        self.trava = threading.Lock()

    def pegar(self) -> bool:
        with self.trava:
            if self.usadas >= self.total:
                return False
            self.usadas += 1
            return True

    def soltar(self) -> None:
        with self.trava:
            self.usadas -= 1


# ---------------------------------------------------------------- distribuição dos eventos

class Conexao:
    def __init__(self, reg: Registro, jogador: Optional[str], membro: str):
        self.codigo, self.sala_id, self.jogador, self.membro = reg.codigo, reg.id, jogador, membro
        self.cond = threading.Condition()
        self.eventos: Deque[Dict[str, Any]] = deque(maxlen=64)
        self.encerrada = False

    def avisar(self, evento: Dict[str, Any]) -> None:
        with self.cond:
            if len(self.eventos) == self.eventos.maxlen:
                self.eventos.clear()
                evento = {"k": "todos", "t": evento.get("t", 0)}
            self.eventos.append(evento)
            self.cond.notify()

    def esperar(self, segundos: float) -> List[Dict[str, Any]]:
        with self.cond:
            if not self.eventos:
                self.cond.wait(max(0.0, segundos))
            eventos = list(self.eventos)
            self.eventos.clear()
            return eventos


class _SalaLocal:
    """Última leitura da sala neste worker, compartilhada pelas conexões locais."""

    def __init__(self):
        self.conexoes: Set[Conexao] = set()
        self.trava = threading.Lock()
        self.reg: Optional[Registro] = None
        self.geracao = 0
        self.lida = -1
        self.expirando = False


class Central:
    def __init__(self):
        self.trava = threading.Lock()
        self.salas: Dict[str, _SalaLocal] = {}
        self.thread: Optional[threading.Thread] = None
        self.pronta = threading.Event()
        self.parar = threading.Event()
        self.desligando = False

    def entrar(self, c: Conexao) -> _SalaLocal:
        with self.trava:
            local = self.salas.setdefault(c.sala_id, _SalaLocal())
            local.conexoes.add(c)
            if self.thread is None or not self.thread.is_alive():
                self.pronta.clear()
                self.thread = threading.Thread(target=self._ouvir, name="ao-vivo-eventos", daemon=True)
                self.thread.start()
        # Assina antes de ler o estado, para não perder mudanças.
        self.pronta.wait(2)
        return local

    def sair(self, c: Conexao) -> None:
        with self.trava:
            local = self.salas.get(c.sala_id)
            if local:
                local.conexoes.discard(c)
                if not local.conexoes:
                    del self.salas[c.sala_id]

    def _ouvir(self) -> None:
        while not self.parar.is_set():
            pubsub = None
            try:
                r = redis.Redis(connection_pool=estado.cliente().connection_pool)
                pubsub = r.pubsub(ignore_subscribe_messages=True)
                pubsub.subscribe(estado.CANAL)
                self.pronta.set()
                self._todos({"k": "todos", "t": 0})
                proximo = time.monotonic() + PULSO
                while not self.parar.is_set():
                    if self.desligando:
                        self.encerrar()
                        return
                    msg = pubsub.get_message(timeout=1.0)
                    if msg and msg["type"] == "message":
                        self.distribuir(json.loads(msg["data"]))
                    if time.monotonic() >= proximo:
                        proximo = time.monotonic() + PULSO
                        self._presenca()
            except Exception as exc:
                self.pronta.clear()
                monitoramento.erro("redis_fora" if isinstance(exc, RedisError) else "partida", exc)
                logger.warning("Ao Vivo: eventos interrompidos: %s", type(exc).__name__)
                self.parar.wait(1)
            finally:
                if pubsub is not None:
                    try:
                        pubsub.close()
                    except Exception:
                        pass

    def _presenca(self) -> None:
        with self.trava:
            conexoes = [(c.codigo, c.sala_id, c.membro) for s in self.salas.values() for c in s.conexoes]
        estado.presenca(conexoes)

    def _todos(self, evento: Dict[str, Any]) -> None:
        with self.trava:
            locais = list(self.salas.values())
        for local in locais:
            self._entregar(local, evento)

    def distribuir(self, evento: Dict[str, Any]) -> None:
        with self.trava:
            local = self.salas.get(evento.get("id"))
        if local:
            self._entregar(local, evento)

    def _entregar(self, local: _SalaLocal, evento: Dict[str, Any]) -> None:
        with self.trava:
            local.geracao += 1
            conexoes = list(local.conexoes)
        tipo, alvo = evento.get("k"), evento.get("j")
        for c in conexoes:
            if tipo == "painel" and c.jogador is not None:
                continue
            if tipo == "jogador" and c.jogador != alvo:
                continue
            if tipo == "resposta" and c.jogador not in (None, alvo):
                continue
            c.avisar(evento)

    def leitura(self, local: _SalaLocal, c: Conexao) -> Registro:
        with local.trava:
            geracao = local.geracao
            if local.reg is None or local.lida != geracao:
                local.reg = estado.ler(c.codigo, c.sala_id)
                local.lida = geracao
            return local.reg

    def encerrar(self) -> None:
        """Fecha as conexões deste worker; os aparelhos reconectam em outro."""
        self.parar.set()
        self._todos({"k": "desligar", "t": 0})


central = Central()
conexoes = _Vagas(_config("AO_VIVO_CONEXOES_POR_WORKER", 200))
acoes = threading.BoundedSemaphore(_config("AO_VIVO_ACOES_POR_WORKER", 16))
monitoramento.monitor.uso = lambda: (conexoes.usadas, conexoes.total)


# ---------------------------------------------------------------- respostas HTTP

def _linha(dados: Any) -> bytes:
    return json.dumps(dados, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def _json(dados: Any, status: int = 200, **cabecalhos) -> Response:
    r = Response(_linha(dados)[:-1], status=status, content_type="application/json; charset=utf-8")
    for k, v in cabecalhos.items():
        r.headers[k.replace("_", "-")] = v
    return r


@bp.after_request
def _cabecalhos(r: Response) -> Response:
    r.headers.setdefault("Cache-Control", "no-store")
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["Cross-Origin-Resource-Policy"] = "cross-origin"
    return r


def _corpo() -> Dict[str, Any]:
    if request.mimetype != "application/json":
        raise SalaErro("Envie um pedido em JSON.")
    if (request.content_length or 0) > MAX_CORPO:
        raise SalaErro("O conteúdo excede o tamanho permitido.", 413)
    bruto = request.stream.read(MAX_CORPO + 1)
    if len(bruto) > MAX_CORPO:
        raise SalaErro("O conteúdo excede o tamanho permitido.", 413)
    try:
        dados = json.loads(bruto)
    except (ValueError, RecursionError):
        dados = None
    if not isinstance(dados, dict):
        raise SalaErro("Dados inválidos.")
    return dados


def _quem(codigo: Any):
    return estado.identificar(codigo, request.headers.get("X-Painel"), request.headers.get("X-Jogador"))


def _ocupado(sala: Optional[str] = None) -> Response:
    monitoramento.contar("recusadas")
    monitoramento.monitor.ocorrencia("sobrecarga", sala)
    return _json({"erro": "O servidor está ocupado. Tentando de novo em instantes."}, 503, Retry_After="2")


def _rota(nome: str, falha: str = "partida"):
    def decorar(funcao):
        def executar(**kwargs):
            inicio = time.perf_counter()
            sala = request.args.get("sala")
            sala = sala if seguranca.codigo_valido(sala) else None
            if not acoes.acquire(timeout=5):
                return _ocupado(sala)
            monitoramento.fila_ms((time.perf_counter() - inicio) * 1000, sala)
            try:
                corpo = _corpo() if request.method == "POST" else {}
                if seguranca.codigo_valido(corpo.get("codigo")):
                    sala = corpo["codigo"]
                resposta = funcao(corpo, **kwargs)
                if nome != "acompanhamento":
                    monitoramento.operacao(nome, (time.perf_counter() - inicio) * 1000, sala)
                return resposta
            except SalaErro as exc:
                if nome == "acompanhamento" and exc.status == 403:
                    monitoramento.monitor.ocorrencia("reconexao", sala, detalhe="credencial recusada")
                return _json({"erro": str(exc), **exc.extra}, exc.status)
            except RegraErro as exc:
                return _json({"erro": str(exc)}, 400)
            except Conflito as exc:
                monitoramento.erro("concorrencia", exc, sala)
                return _json({"erro": "A sala está recebendo muitas ações. Tente de novo."}, 409)
            except RedisError as exc:
                monitoramento.erro(falha, exc, sala, (time.perf_counter() - inicio) * 1000)
                if nome == "acompanhamento":
                    monitoramento.monitor.ocorrencia("reconexao", sala, detalhe=monitoramento.descrever(exc))
                return _json({"erro": "A sala online está fora do ar no momento. Tente de novo em instantes."}, 503,
                             Retry_After="3")
            except HTTPException:
                raise
            except Exception as exc:
                logger.exception("Ao Vivo: erro em %s", nome)
                monitoramento.erro(falha, exc, sala, (time.perf_counter() - inicio) * 1000)
                return _json({"erro": "Não foi possível concluir esta ação."}, 500)
            finally:
                acoes.release()
        executar.__name__ = funcao.__name__
        return executar
    return decorar


# ---------------------------------------------------------------- acompanhamento

@bp.route("/api/acompanhamento", methods=["GET"])
@_rota("acompanhamento")
def acompanhamento(_corpo):
    reg, jogador = _quem(request.args.get("sala"))
    if central.desligando or central.parar.is_set() or not conexoes.pegar():
        return _ocupado(reg.codigo)
    try:
        membro, voltou = estado.conectar(reg, jogador)
    except BaseException:
        conexoes.soltar()
        raise
    if voltou:
        monitoramento.contar("reconexoes")
    c = Conexao(reg, jogador, membro)
    sock = request.environ.get("gunicorn.socket")
    if sock is not None:
        # Aparelho que parou de receber não pode prender a thread para sempre.
        sock.settimeout(20)
    liberada = threading.Event()

    def liberar():
        if liberada.is_set():
            return
        liberada.set()
        if sock is not None:
            try:
                sock.settimeout(None)
            except OSError:
                pass
        central.sair(c)
        conexoes.soltar()
        estado.desconectar(c.codigo, c.membro)

    try:
        local = central.entrar(c)
    except BaseException:
        liberar()
        raise
    r = Response(_fluxo(c, local, liberar), content_type="application/x-ndjson; charset=utf-8")
    r.headers["X-Accel-Buffering"] = "no"
    r.headers["Cache-Control"] = "no-store, no-transform"
    r.call_on_close(liberar)
    return r


def _fluxo(c: Conexao, local: _SalaLocal, liberar):
    try:
        reg = central.leitura(local, c)
        if c.jogador is not None and c.jogador not in reg.sala.jogadores:
            yield _linha({"saiu": True})
            return
        yield _linha(reg.sala.estado(c.jogador))
        enviado = reg.versao
        proximo_pulso = time.monotonic() + PULSO
        lote: Optional[float] = None
        lote_t = 0
        while True:
            agora_m = time.monotonic()
            espera = proximo_pulso - agora_m
            if lote is not None:
                espera = min(espera, lote - agora_m)
            prazo = reg.sala.prazo_ativo()
            if prazo is not None:
                espera = min(espera, (prazo - estado.agora()) / 1000 + 0.02)
            eventos = c.esperar(espera)
            agora_m = time.monotonic()

            enviar, contador, origem = False, None, 0
            for e in eventos:
                tipo = e.get("k")
                if tipo == "desligar":
                    return
                if tipo == "fim":
                    yield _linha({"saiu": True})
                    return
                if tipo == "resposta" and c.jogador is None:
                    if e.get("i") == reg.sala.indice and reg.sala.fase == "pergunta":
                        contador = max(contador or 0, int(e["n"]))
                        origem = origem or e.get("t", 0)
                    continue
                if tipo == "lote":
                    if lote is None:
                        lote, lote_t = agora_m + LOTE, e.get("t", 0)
                    continue
                enviar = True
                origem = origem or e.get("t", 0)

            if lote is not None and agora_m >= lote:
                enviar, origem, lote = True, origem or lote_t, None

            prazo = reg.sala.prazo_ativo()
            if prazo is not None and estado.agora() >= prazo:
                _expirar(c, local)
                enviar = True

            if agora_m >= proximo_pulso:
                proximo_pulso = agora_m + PULSO
                # Confere o estado periodicamente, caso algum aviso tenha se perdido.
                atual = _conferir(c, local)
                if atual.versao != enviado and lote is None:
                    enviar = True
                elif not enviar and contador is None:
                    yield _linha({"pulso": estado.agora()})

            if enviar:
                reg = central.leitura(local, c)
                if c.jogador is not None and c.jogador not in reg.sala.jogadores:
                    yield _linha({"saiu": True})
                    return
                if reg.versao != enviado or eventos:
                    lote = None
                    enviado = reg.versao
                    yield _linha(reg.sala.estado(c.jogador))
                    if origem:
                        monitoramento.latencia(max(0, estado.agora() - origem), c.codigo)
            elif contador is not None:
                yield _linha({"contador": contador})
                if origem:
                    monitoramento.latencia(max(0, estado.agora() - origem), c.codigo)
    except SalaErro:
        yield _linha({"saiu": True})
    except RedisError as exc:
        # Fecha sem "saiu": o aparelho reconecta quando o Redis voltar.
        monitoramento.erro("partida", exc, c.codigo)
    except Exception as exc:
        logger.exception("Ao Vivo: erro no acompanhamento")
        monitoramento.erro("partida", exc, c.codigo)
    finally:
        liberar()


def _conferir(c: Conexao, local: _SalaLocal) -> Registro:
    with local.trava:
        t = time.monotonic()
        if local.reg is None or t - getattr(local, "conferida", 0) > PULSO / 2:
            local.geracao += 1
            local.conferida = t
    return central.leitura(local, c)


def _expirar(c: Conexao, local: _SalaLocal) -> None:
    with central.trava:
        if local.expirando:
            dono = False
        else:
            local.expirando = dono = True
    if not dono:
        time.sleep(0.05)
        return
    try:
        atual = estado.expirar(c.codigo, c.sala_id, esperar=False)
        prazo = atual.sala.prazo_ativo()
        if prazo is not None and estado.agora() >= prazo:
            time.sleep(0.05)
    except (RedisError, Conflito) as exc:
        monitoramento.erro("encerrar", exc, c.codigo)
        time.sleep(0.5)
    except SalaErro:
        raise
    except Exception as exc:
        logger.exception("Ao Vivo: erro ao encerrar questão")
        monitoramento.erro("encerrar", exc, c.codigo)
        time.sleep(0.5)
    finally:
        with central.trava:
            local.expirando = False
            local.geracao += 1


# ---------------------------------------------------------------- ações

def _aluno(corpo: Dict[str, Any]) -> estado.Acesso:
    quem = estado.acesso(corpo.get("codigo"), request.headers.get("X-Painel"), request.headers.get("X-Jogador"))
    if quem.prazo is not None and estado.agora() >= quem.prazo:
        estado.expirar(quem.codigo, quem.id)
    if quem.jogador is None:
        raise SalaErro("Esta ação pertence aos alunos.", 403)
    return quem


@bp.route("/api/responder", methods=["POST"])
@_rota("responder", "resposta")
def responder(corpo):
    quem = _aluno(corpo)
    estado.responder(quem.codigo, quem.id, quem.jogador, corpo.get("indice"), corpo.get("letra"), corpo.get("rota"))
    monitoramento.contar("respostas")
    return _json({"ok": True})


@bp.route("/api/ajuda", methods=["POST"])
@_rota("ajuda", "resposta")
def ajuda(corpo):
    quem = _aluno(corpo)
    return _json({"ok": True, "eliminadas": estado.ajuda(quem.codigo, quem.id, quem.jogador, corpo.get("indice"))})


@bp.route("/api/jogar", methods=["POST"])
@_rota("jogar")
def jogar(corpo):
    quem = _aluno(corpo)
    estado.jogar(quem.codigo, quem.id, quem.jogador, corpo)
    return _json({"ok": True})


def _avancar(sala, corpo):
    if sala.dados.get("jogo", -1) >= 11:
        sala.avancar(corpo.get("porPessoa"))
    else:
        sala.avancar()


def _nova(sala, nome):
    if not hasattr(sala, nome):
        raise SalaErro("Ação desconhecida.")
    return getattr(sala, nome)


_ACOES = {
    "avancar": _avancar,
    "fechar": lambda s, b: s.fechar(),
    "jogo": lambda s, b: s.abrir_jogo(),
    "encerrarJogo": lambda s, b: s.encerrar_jogo(),
    "finalizar": lambda s, b: s.finalizar(),
    "remover": lambda s, b: s.remover(b.get("token")),
    "maisTempo": lambda s, b: _nova(s, "mais_tempo")(),
    "sortear": lambda s, b: _nova(s, "sortear")(b.get("n")),
}


@bp.route("/api/controle", methods=["POST"])
@_rota("controle")
def controle(corpo):
    reg, jogador = _quem(corpo.get("codigo"))
    if jogador is not None:
        estado.expirar(reg.codigo, reg.id)
        raise SalaErro("Esta ação pertence ao professor.", 403)
    acao = corpo.get("acao")
    if acao == "descartar":
        estado.apagar(reg)
        return _json({"ok": True})

    def aplicar(sala):
        indice = corpo.get("indice")
        # Dois cliques, ou um clique junto com o fim do tempo, não pulam etapa.
        if not inteiro(indice) or indice != sala.indice or corpo.get("fase") != sala.fase:
            raise SalaErro("A sala mudou. Confira o painel.", 409)
        funcao = _ACOES.get(acao) if isinstance(acao, str) else None
        if funcao is None:
            raise SalaErro("Ação desconhecida.")
        funcao(sala, corpo)
        return sala.fase

    reg, fase = estado.comandar(reg.codigo, reg.id, aplicar)
    if fase == "final" and reg.sala.dados["comecou"]:
        monitoramento.contar("partidas")
        monitoramento.contar("partidas_s", (estado.agora() - reg.sala.dados["comecou"]) / 1000)
    return _json({"ok": True})


@bp.route("/api/relatorio", methods=["GET"])
@_rota("relatorio")
def relatorio(_corpo):
    reg, jogador = _quem(request.args.get("sala"))
    if jogador is not None:
        raise SalaErro("Esta ação pertence ao professor.", 403)
    r = Response(reg.sala.csv().encode(), content_type="text/csv; charset=utf-8")
    r.headers["Content-Disposition"] = f"attachment; filename=AfirmePlay_Sala_{reg.codigo}.csv"
    return r


@bp.route("/api/imagem/<string:ident>", methods=["GET"])
@_rota("imagem")
def imagem(_corpo, ident):
    achada = estado.imagem(ident)
    if not achada:
        raise SalaErro("Imagem não encontrada.", 404)
    tipo, dados = achada
    return Response(dados, content_type=tipo, headers={"Cache-Control": "private, max-age=14400, immutable"})


@bp.route("/<path:_resto>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def inexistente(_resto):
    if request.method not in ("GET", "POST"):
        return _json({"erro": "Operação não permitida."}, 405)
    return _json({"erro": "Endereço inexistente."}, 404)


def registrar(app) -> None:
    app.register_blueprint(bp)
