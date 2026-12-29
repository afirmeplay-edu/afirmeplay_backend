# -*- coding: utf-8 -*-
"""Métricas e alertas da sala online.

As rotas só anotam números na memória do worker. Uma thread de fundo envia os totais ao Redis,
confere os limites e manda os alertas pelo bot do Telegram já usado pelo projeto.
"""
from __future__ import annotations

import html
import logging
import os
import queue
import socket
import threading
import time
import traceback
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import RedisError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.utils.telegram_alert import send_telegram_alert

logger = logging.getLogger(__name__)

_METRICAS = "ao_vivo:online:metricas"
_ALERTA = "ao_vivo:online:alerta:"
_FUSO = timezone(timedelta(hours=-3))

# nome da variável: padrão
PADROES = {
    "AO_VIVO_ALERTA_OPERACAO_MS": 1500,
    "AO_VIVO_ALERTA_LATENCIA_MS": 2000,
    "AO_VIVO_ALERTA_REDIS_MS": 250,
    "AO_VIVO_ALERTA_FILA_MS": 1000,
    "AO_VIVO_ALERTA_CONEXOES": 1000,
    "AO_VIVO_ALERTA_THREADS_PCT": 85,
    "AO_VIVO_ALERTA_CPU_PCT": 90,
    "AO_VIVO_ALERTA_MEMORIA_MB": 1500,
    "AO_VIVO_ALERTA_OCORRENCIAS": 5,
    "AO_VIVO_ALERTA_ERROS": 1,
    "AO_VIVO_ALERTA_RECUSAS": 20,
    "AO_VIVO_ALERTA_RECONEXOES": 10,
    "AO_VIVO_ALERTA_JANELA_S": 60,
    "AO_VIVO_ALERTA_INTERVALO_S": 600,
}

# tipo: (título, descrição, limite de ocorrências na janela)
TIPOS = {
    "operacao_lenta": ("Tempo de resposta elevado na sala online.",
                       "Uma operação da sala demorou mais que o limite configurado.", "AO_VIVO_ALERTA_OCORRENCIAS"),
    "latencia": ("Latência elevada na sala online.",
                 "A comunicação da sala apresentou latência acima do limite configurado.", "AO_VIVO_ALERTA_OCORRENCIAS"),
    "conexoes": ("Muitas conexões simultâneas na sala online.",
                 "O total de conexões abertas passou do limite configurado.", None),
    "threads": ("Threads do worker próximas do limite.",
                "As conexões da sala estão perto do máximo deste worker.", None),
    "fila": ("Fila de processamento acumulando na sala online.",
             "As operações estão esperando demais para serem processadas.", "AO_VIVO_ALERTA_OCORRENCIAS"),
    "cpu": ("Alto consumo de CPU com salas abertas.", "O worker ficou com CPU alta enquanto atendia salas.", None),
    "memoria": ("Alto consumo de memória com salas abertas.",
                "O worker passou do limite de memória enquanto atendia salas.", None),
    "redis_lento": ("Lentidão no Redis da sala online.", "O Redis respondeu acima do limite configurado.",
                    "AO_VIVO_ALERTA_OCORRENCIAS"),
    "criar_sala": ("Falha ao criar uma sala online.", "Ocorreu um erro inesperado ao criar a sala.", "AO_VIVO_ALERTA_ERROS"),
    "entrar_sala": ("Falha ao entrar em uma sala online.", "Ocorreu um erro inesperado na entrada de um aluno.",
                    "AO_VIVO_ALERTA_ERROS"),
    "partida": ("Erro inesperado durante uma partida.", "Uma ação da sala falhou de forma inesperada.",
                "AO_VIVO_ALERTA_ERROS"),
    "resposta": ("Falha ao registrar respostas.", "A resposta de um aluno não pôde ser registrada.", "AO_VIVO_ALERTA_ERROS"),
    "concorrencia": ("Problema de concorrência na sala online.",
                     "Mudanças simultâneas na mesma sala impediram a gravação.", "AO_VIVO_ALERTA_ERROS"),
    "encerrar": ("Falha ao encerrar uma questão.", "A questão não foi encerrada no fim do tempo.", "AO_VIVO_ALERTA_ERROS"),
    "reconexao": ("Falhas de reconexão na sala online.", "Vários aparelhos não conseguiram voltar para a sala.",
                  "AO_VIVO_ALERTA_RECONEXOES"),
    "redis_fora": ("Redis indisponível para a sala online.", "As salas online não conseguem acessar o Redis.",
                   "AO_VIVO_ALERTA_ERROS"),
    "sobrecarga": ("Excesso de conexões recusadas por sobrecarga.",
                   "Os workers estão recusando conexões da sala online por falta de vagas.", "AO_VIVO_ALERTA_RECUSAS"),
}


def limite(nome: str) -> float:
    try:
        valor = float(os.getenv(nome) or PADROES[nome])
    except ValueError:
        return PADROES[nome]
    return valor if valor > 0 else PADROES[nome]


def ambiente() -> str:
    nome = (os.getenv("AO_VIVO_AMBIENTE") or os.getenv("APP_ENV") or "dev").strip().lower()
    return "PROD" if nome in ("prod", "production", "producao") else "DEV"


_worker = {"id": f"pid {os.getpid()}"}


def definir_worker(numero: int) -> None:
    _worker["id"] = str(numero)


def descrever(exc: BaseException) -> str:
    """Só o tipo e o local do erro: a mensagem de uma exceção pode conter dados da sala."""
    quadros = traceback.extract_tb(exc.__traceback__)
    local = f" em {os.path.basename(quadros[-1].filename)}:{quadros[-1].lineno}" if quadros else ""
    return f"{type(exc).__name__}{local}"


def _numero(valor: float) -> str:
    return f"{valor:,.0f}".replace(",", ".")


def formatar(tipo: str, sala: Optional[str] = None, jogadores: Optional[int] = None, ms: Optional[float] = None,
             detalhe: str = "", ocorrencias: int = 1, quando: Optional[datetime] = None) -> str:
    titulo, descricao, _ = TIPOS[tipo]
    e = lambda v: html.escape(str(v), quote=False)  # noqa: E731
    quando = quando or datetime.now(_FUSO)
    linhas = [f"🚨 <b>ALERTA — AFIRMEPLAY {ambiente()}</b>", "", f"<b>Problema:</b> {e(titulo)}", ""]
    if sala:
        linhas.append(f"Sala: {e(sala)}")
    if jogadores is not None:
        linhas.append(f"Jogadores conectados: {e(jogadores)}")
    if ms is not None:
        rotulo = "Latência" if tipo in ("latencia", "redis_lento") else "Tempo de processamento"
        linhas.append(f"{rotulo}: {_numero(ms)} ms")
    linhas.append(f"Worker: {e(_worker['id'])}")
    linhas.append(f"Horário: {quando:%d/%m/%Y %H:%M:%S}")
    if ocorrencias > 1:
        linhas.append(f"Ocorrências: {_numero(ocorrencias)}")
    linhas += ["", e(descricao)]
    if detalhe:
        linhas.append(f"Detalhe: {e(detalhe[:200])}")
    return "\n".join(linhas)


class Monitor:
    def __init__(self):
        self.trava = threading.Lock()
        self.totais: Dict[str, float] = defaultdict(float)
        self.janelas: Dict[str, Tuple[float, int]] = {}
        self.ultimo: Dict[str, float] = {}
        self.suprimidos: Dict[str, int] = defaultdict(int)
        self.fila: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=50)
        self.thread: Optional[threading.Thread] = None
        self.uso = lambda: (0, 0)  # (conexões do worker, limite)
        self.cpu = (time.monotonic(), time.process_time())
        self.cpu_alta = 0

    # ------------------------------------------------------------ anotações (rápidas)

    def iniciar(self) -> None:
        if self.thread is None or not self.thread.is_alive():
            with self.trava:
                if self.thread is None or not self.thread.is_alive():
                    self.thread = threading.Thread(target=self._laco, name="ao-vivo-monitor", daemon=True)
                    self.thread.start()

    def somar(self, **valores: float) -> None:
        with self.trava:
            for k, v in valores.items():
                self.totais[k] += v

    def ocorrencia(self, tipo: str, sala: Optional[str] = None, ms: Optional[float] = None, detalhe: str = "") -> None:
        self.iniciar()
        _, _, regra = TIPOS[tipo]
        agora = time.monotonic()
        with self.trava:
            self.totais[f"erro:{tipo}"] += 1
            inicio, n = self.janelas.get(tipo, (agora, 0))
            if agora - inicio > limite("AO_VIVO_ALERTA_JANELA_S"):
                inicio, n = agora, 0
            n += 1
            self.janelas[tipo] = (inicio, n)
            if regra and n < limite(regra):
                return
            ultimo = self.ultimo.get(tipo)
            if ultimo is not None and agora - ultimo < limite("AO_VIVO_ALERTA_INTERVALO_S"):
                self.suprimidos[tipo] += 1
                return
            self.ultimo[tipo] = agora
            total = n + self.suprimidos.pop(tipo, 0)
            self.janelas[tipo] = (agora, 0)
        try:
            self.fila.put_nowait({"tipo": tipo, "sala": sala, "ms": ms, "detalhe": detalhe, "ocorrencias": total})
        except queue.Full:
            pass

    # ------------------------------------------------------------ fundo

    def _laco(self) -> None:
        proximo = time.monotonic() + 10
        while True:
            try:
                try:
                    alerta = self.fila.get(timeout=max(0.1, proximo - time.monotonic()))
                    self.enviar(alerta)
                except queue.Empty:
                    pass
                if time.monotonic() >= proximo:
                    proximo = time.monotonic() + 10
                    self.ciclo()
            except Exception as exc:  # o monitoramento nunca derruba o jogo
                logger.warning("Ao Vivo: falha no monitoramento: %s", type(exc).__name__)
                time.sleep(1)

    def ciclo(self) -> None:
        from app.ao_vivo import estado

        conexoes, maximo = self.uso()
        agora, cpu = time.monotonic(), time.process_time()
        antes, cpu_antes = self.cpu
        self.cpu = (agora, cpu)
        pct = 100 * (cpu - cpu_antes) / max(agora - antes, 0.001)
        if conexoes:
            if maximo and 100 * conexoes / maximo >= limite("AO_VIVO_ALERTA_THREADS_PCT"):
                self.ocorrencia("threads", detalhe=f"{conexoes} de {maximo} conexões")
            self.cpu_alta = self.cpu_alta + 1 if pct >= limite("AO_VIVO_ALERTA_CPU_PCT") else 0
            if self.cpu_alta >= 3:
                self.ocorrencia("cpu", detalhe=f"{pct:.0f}% de um núcleo, {conexoes} conexões")
            memoria = _memoria_mb()
            if memoria >= limite("AO_VIVO_ALERTA_MEMORIA_MB"):
                self.ocorrencia("memoria", detalhe=f"{memoria:.0f} MB, {conexoes} conexões")
        self.descarregar()
        if conexoes:
            try:
                total = estado.resumo()["conexoes_simultaneas"]
                if total >= limite("AO_VIVO_ALERTA_CONEXOES"):
                    self.ocorrencia("conexoes", detalhe=f"{total} conexões abertas")
            except RedisError:
                pass

    def descarregar(self) -> None:
        from app.ao_vivo import estado

        with self.trava:
            totais, self.totais = self.totais, defaultdict(float)
        if not totais:
            return
        try:
            p = estado.cliente().pipeline(transaction=False)
            for k, v in totais.items():
                p.hincrbyfloat(_METRICAS, k, v)
            p.expire(_METRICAS, 7 * 86400)
            p.execute()
        except RedisError:
            self.somar(**totais)

    def enviar(self, alerta: Dict[str, Any]) -> bool:
        from app.ao_vivo import estado

        tipo, sala = alerta["tipo"], alerta["sala"]
        ocorrencias = alerta["ocorrencias"]
        jogadores = None
        intervalo = int(limite("AO_VIVO_ALERTA_INTERVALO_S"))
        try:
            r = estado.cliente()
            # Um alerta por tipo em todo o ambiente, somando os workers.
            if not r.set(_ALERTA + tipo, socket.gethostname(), nx=True, ex=intervalo):
                r.incrby(_ALERTA + tipo + ":n", ocorrencias)
                r.expire(_ALERTA + tipo + ":n", 86400)
                return False
            anteriores = r.getdel(_ALERTA + tipo + ":n")
            ocorrencias += int(anteriores or 0)
            if sala:
                jogadores = estado.conectados(sala)
        except RedisError:
            pass
        texto = formatar(tipo, sala, jogadores, alerta["ms"], alerta["detalhe"], ocorrencias)
        logger.warning("Ao Vivo: alerta %s sala=%s ocorrencias=%s %s", tipo, sala or "-", ocorrencias, alerta["detalhe"])
        try:
            return bool(send_telegram_alert(TIPOS[tipo][0], source="Ao Vivo", rate_limit_key=f"ao_vivo:{tipo}",
                                            cooldown=intervalo, html_text=texto))
        except Exception as exc:
            logger.warning("Ao Vivo: alerta não enviado: %s", type(exc).__name__)
            return False


def _memoria_mb() -> float:
    try:
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6
    except (OSError, ValueError, IndexError):
        return 0.0


monitor = Monitor()


# ---------------------------------------------------------------- uso pelas rotas

def redis_ms(ms: float) -> None:
    monitor.somar(redis_n=1, redis_ms=ms)
    if ms > limite("AO_VIVO_ALERTA_REDIS_MS"):
        monitor.ocorrencia("redis_lento", ms=ms)


def fila_ms(ms: float, sala: Optional[str] = None) -> None:
    if ms > limite("AO_VIVO_ALERTA_FILA_MS"):
        monitor.ocorrencia("fila", sala, ms)


def operacao(nome: str, ms: float, sala: Optional[str] = None, fator: float = 1) -> None:
    monitor.iniciar()
    monitor.somar(**{f"op:{nome}:n": 1, f"op:{nome}:ms": ms})
    if ms > limite("AO_VIVO_ALERTA_OPERACAO_MS") * fator:
        monitor.ocorrencia("operacao_lenta", sala, ms, nome)


def latencia(ms: float, sala: str) -> None:
    monitor.somar(entrega_n=1, entrega_ms=ms)
    if ms > limite("AO_VIVO_ALERTA_LATENCIA_MS"):
        monitor.ocorrencia("latencia", sala, ms)


def erro(tipo: str, exc: Optional[BaseException] = None, sala: Optional[str] = None,
         ms: Optional[float] = None) -> None:
    if isinstance(exc, (RedisConnectionError, RedisTimeoutError)):
        tipo = "redis_fora"
    monitor.ocorrencia(tipo, sala, ms, descrever(exc) if exc is not None else "")


def contar(nome: str, valor: float = 1) -> None:
    monitor.iniciar()
    monitor.somar(**{nome: valor})


def metricas() -> Dict[str, Any]:
    from app.ao_vivo import estado

    monitor.descarregar()
    bruto = {k.decode(): float(v) for k, v in estado.cliente().hgetall(_METRICAS).items()}

    def media(n: str, total: str) -> Optional[float]:
        return round(bruto.get(total, 0) / bruto[n], 1) if bruto.get(n) else None

    operacoes = {
        k[3:-2]: {"total": int(v), "media_ms": media(k, k[:-2] + ":ms")}
        for k, v in bruto.items() if k.startswith("op:") and k.endswith(":n")
    }
    return {
        **estado.resumo(),
        "respostas_recebidas": int(bruto.get("respostas", 0)),
        "tempo_medio_resposta_ms": media("op:responder:n", "op:responder:ms"),
        "latencia_media_entrega_ms": media("entrega_n", "entrega_ms"),
        "redis_media_ms": media("redis_n", "redis_ms"),
        "operacoes": operacoes,
        "erros": {k[5:]: int(v) for k, v in bruto.items() if k.startswith("erro:")},
        "conexoes_recusadas": int(bruto.get("recusadas", 0)),
        "reconexoes": int(bruto.get("reconexoes", 0)),
        "partidas_finalizadas": int(bruto.get("partidas", 0)),
        "duracao_media_partida_s": media("partidas", "partidas_s"),
    }
