# -*- coding: utf-8 -*-
"""Estado das salas online no Redis, compartilhado pelos workers.

Cada sala tem um hash com a parte mutável (`dados`) e uma versão, uma chave com a parte fixa
(questões e turma) e um hash com as respostas da questão aberta. As respostas entram por um
script atômico; as demais mudanças são gravadas só se a versão lida ainda for a atual.
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import threading
import time
import zlib
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional, Tuple

import redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry

from app.ao_vivo import monitoramento, seguranca
from app.ao_vivo.modalidades import abrir, nova_sala
from app.ao_vivo.motor import LETRAS, Sala, nomes_de_exibicao, relogio
from app.ao_vivo.rodadas import RegraErro, inteiro

HORA = 3_600_000
PREFIXO = "ao_vivo:online:"
CANAL = PREFIXO + "eventos"
INDICE = PREFIXO + "salas"
BYTES = PREFIXO + "bytes"
LIMITES = {
    "salas": 300, "bytes": 300_000_000, "duracao": 4 * HORA, "semProfessor": HORA,
    "prorrogacao": HORA, "conexoes": 6, "presenca": 30_000,
}
_IMAGEM = re.compile(r"data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/=]+)")
_EM_ANDAMENTO = ("pergunta", "correcao", "jogo", "sorteio")


class SalaErro(Exception):
    def __init__(self, mensagem: str, status: int = 400, **extra):
        super().__init__(mensagem)
        self.status = status
        self.extra = extra


class Conflito(Exception):
    """Muitas mudanças simultâneas na mesma sala."""


def fechada() -> SalaErro:
    return SalaErro("Esta sala não está mais aberta.", 404)


def _json(valor: Any) -> bytes:
    return json.dumps(valor, ensure_ascii=False, separators=(",", ":")).encode()


def chave(codigo: str, parte: str = "") -> str:
    return f"{PREFIXO}sala:{codigo}{':' + parte if parte else ''}"


def _chaves(codigo: str) -> List[str]:
    return [chave(codigo, p) for p in ("", "fixo", "respostas", "jogadores", "conexoes", "vistos", "pessoas",
                                       "destaques")]


def _do_professor(cidade: str, professor: str) -> str:
    return f"{PREFIXO}professor:{cidade}:{professor}"


def _imagem(ident: str) -> str:
    return f"{PREFIXO}imagem:{ident}"


# ---------------------------------------------------------------- Redis

_cliente: Optional[redis.Redis] = None
_trava_cliente = threading.Lock()


def url_do_redis() -> str:
    url = os.getenv("REDIS_URL") or os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0")
    senha = os.getenv("REDIS_PASSWORD")
    if senha and "@" not in url and url.startswith("redis://"):
        partes = url[len("redis://"):].split("/")
        url = f"redis://:{senha}@{partes[0]}/{partes[1] if len(partes) > 1 else '0'}"
    return url


def criar_cliente(url: str, espera: float = 2.0) -> redis.Redis:
    pool = redis.BlockingConnectionPool.from_url(
        url, max_connections=32, timeout=espera, socket_timeout=espera, socket_connect_timeout=espera,
        health_check_interval=30, retry=Retry(NoBackoff(), 0),
    )
    return redis.Redis(connection_pool=pool)


def cliente() -> redis.Redis:
    global _cliente
    if _cliente is None:
        with _trava_cliente:
            if _cliente is None:
                _cliente = criar_cliente(url_do_redis())
    return _cliente


# Relógio do Redis, para que todos os workers usem a mesma hora.
_desvio = {"ms": 0, "medido": 0.0}


def agora() -> int:
    if time.monotonic() - _desvio["medido"] > 30:
        _desvio["medido"] = time.monotonic()
        try:
            antes = relogio()
            s, us = cliente().time()
            depois = relogio()
            _desvio["ms"] = int(s * 1000 + us // 1000 - (antes + depois) // 2)
        except RedisError:
            _desvio["medido"] = time.monotonic() - 25
    return relogio() + _desvio["ms"]


def _medir(funcao: Callable, *args, **kwargs):
    inicio = time.perf_counter()
    try:
        return funcao(*args, **kwargs)
    finally:
        monitoramento.redis_ms((time.perf_counter() - inicio) * 1000)


_scripts: Dict[str, Any] = {}


def _script(nome: str, chaves: List[str], args: List[Any]):
    r = cliente()
    atual = _scripts.get(nome)
    if atual is None or atual[0] is not r:
        atual = _scripts[nome] = (r, r.register_script(_LUA[nome]))
    return _medir(atual[1], keys=chaves, args=args)


_LUA = {
    # Grava a resposta uma única vez, com a hora do Redis.
    "responder": """
local s = redis.call('HMGET', KEYS[1], 'id', 'fase', 'indice', 'inicio', 'prazo', 'opcoes')
if s[1] ~= ARGV[1] then return {'sala'} end
if redis.call('SISMEMBER', KEYS[3], ARGV[2]) == 0 then return {'jogador'} end
if s[2] ~= 'pergunta' then return {'fase'} end
if s[3] ~= ARGV[3] then return {'indice'} end
local t = redis.call('TIME')
local agora = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
if agora >= tonumber(s[5]) then return {'tempo'} end
if redis.call('HEXISTS', KEYS[2], ARGV[2]) == 1 then return {'repetida'} end
local letra = tonumber(ARGV[4])
if letra < 0 or letra >= tonumber(s[6]) then return {'letra'} end
local ms = math.max(0, agora - tonumber(s[4]))
redis.call('HSET', KEYS[2], ARGV[2], letra .. ':' .. string.format('%d', ms))
redis.call('PEXPIREAT', KEYS[2], redis.call('PEXPIRETIME', KEYS[1]))
local n = redis.call('HINCRBY', KEYS[1], 'respostas', 1)
redis.call('PUBLISH', KEYS[4], cjson.encode({c=ARGV[5], id=ARGV[1], k='resposta', j=ARGV[2], n=n,
  i=tonumber(s[3]), t=agora}))
return {'ok', n}
""",
    # Jogada de um aluno: só grava se a rodada e a revisão dele continuarem as mesmas.
    "jogar": """
local s = redis.call('HMGET', KEYS[1], 'id', 'fase', 'indice', 'prazo', 'fechado', 'concluidos', 'habilitados', 'prioridade')
if s[1] ~= ARGV[1] then return -1 end
if s[2] ~= 'jogo' or s[5] == '1' or s[3] ~= ARGV[2] then return 0 end
local t = redis.call('TIME')
local agora = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
if s[8] and tonumber(s[8]) > agora then return 0 end
if agora >= tonumber(s[4]) then return 0 end
if redis.call('HGET', KEYS[2], ARGV[3]) ~= ARGV[4] then return 0 end
redis.call('HSET', KEYS[2], ARGV[3], ARGV[5])
local v = redis.call('HINCRBY', KEYS[1], 'versao', 1)
if ARGV[6] == '1' then
  local n = redis.call('HINCRBY', KEYS[1], 'concluidos', 1)
  redis.call('RPUSH', KEYS[3], ARGV[3])
  redis.call('PEXPIREAT', KEYS[3], redis.call('PEXPIRETIME', KEYS[1]))
  if n >= tonumber(s[7]) then redis.call('HSET', KEYS[1], 'fechado', 1) end
  redis.call('PUBLISH', KEYS[4], cjson.encode({c=ARGV[7], id=ARGV[1], k='lote', v=v, t=agora}))
else
  redis.call('PUBLISH', KEYS[4], cjson.encode({c=ARGV[7], id=ARGV[1], k='jogador', j=ARGV[3], v=v, t=agora}))
end
return 1
""",
    "prioridade": """
if redis.call('HGET', KEYS[1], 'id') == ARGV[1] then redis.call('HSET', KEYS[1], 'prioridade', ARGV[2]) end
return 0
""",
    # Grava a mudança só se ninguém mexeu na sala desde a leitura.
    "gravar": """
local s = redis.call('HMGET', KEYS[1], 'id', 'versao', 'respostas')
if s[1] ~= ARGV[1] then return -1 end
if s[2] ~= ARGV[2] or s[3] ~= ARGV[3] then return 0 end
redis.call('HSET', KEYS[1], 'versao', ARGV[4], 'dados', ARGV[5], 'fase', ARGV[6], 'indice', ARGV[7],
  'inicio', ARGV[8], 'prazo', ARGV[9], 'opcoes', ARGV[10], 'respostas', ARGV[14],
  'fechado', ARGV[15], 'concluidos', ARGV[16], 'habilitados', ARGV[17])
redis.call('HDEL', KEYS[1], 'prioridade')
redis.call('DEL', KEYS[2])
redis.call('DEL', KEYS[5])
redis.call('DEL', KEYS[6])
if #ARGV > 17 then
  redis.call('HSET', KEYS[5], unpack(ARGV, 18))
  redis.call('PEXPIREAT', KEYS[5], redis.call('PEXPIRETIME', KEYS[1]))
end
if ARGV[11] ~= '' then
  redis.call('SADD', KEYS[3], ARGV[11])
  redis.call('PEXPIREAT', KEYS[3], redis.call('PEXPIRETIME', KEYS[1]))
end
if ARGV[12] ~= '' then redis.call('SREM', KEYS[3], ARGV[12]) end
redis.call('PUBLISH', KEYS[4], ARGV[13])
return 1
""",
    # Reserva o código e o lugar do professor de uma vez.
    "criar": """
redis.call('ZREMRANGEBYSCORE', KEYS[9], '-inf', ARGV[1])
local atual = redis.call('GET', KEYS[11])
if (atual or '') ~= ARGV[2] then return 'professor' end
if redis.call('EXISTS', KEYS[1]) == 1 then return 'codigo' end
if redis.call('ZCARD', KEYS[9]) >= tonumber(ARGV[3]) then return 'cheio' end
local total = 0
local b = redis.call('HGETALL', KEYS[10])
for i = 1, #b, 2 do
  if redis.call('ZSCORE', KEYS[9], b[i]) then total = total + tonumber(b[i+1])
  else redis.call('HDEL', KEYS[10], b[i]) end
end
if total + tonumber(ARGV[4]) > tonumber(ARGV[5]) then return 'cheio' end
local expira = ARGV[6]
redis.call('HSET', KEYS[1], unpack(ARGV, 11))
redis.call('SET', KEYS[2], ARGV[9])
redis.call('PEXPIREAT', KEYS[1], expira)
redis.call('PEXPIREAT', KEYS[2], expira)
redis.call('ZADD', KEYS[9], expira, ARGV[7])
redis.call('HSET', KEYS[10], ARGV[7], ARGV[4])
redis.call('SET', KEYS[11], ARGV[7])
redis.call('PEXPIREAT', KEYS[11], expira)
return 'ok'
""",
    "apagar": """
if redis.call('HGET', KEYS[1], 'id') ~= ARGV[1] then return 0 end
for i = 1, 8 do redis.call('DEL', KEYS[i]) end
redis.call('ZREM', KEYS[9], ARGV[2])
redis.call('HDEL', KEYS[10], ARGV[2])
if redis.call('GET', KEYS[11]) == ARGV[2] then redis.call('DEL', KEYS[11]) end
redis.call('PUBLISH', KEYS[12], ARGV[3])
return 1
""",
    "visto": """
if redis.call('HGET', KEYS[1], 'id') == ARGV[1] then redis.call('HSET', KEYS[1], 'visto', ARGV[2]) end
return 0
""",
    "prorrogar": """
if redis.call('HGET', KEYS[1], 'id') ~= ARGV[1] then return 0 end
redis.call('HSET', KEYS[1], 'limite', ARGV[2])
for i = 1, 8 do redis.call('PEXPIREAT', KEYS[i], ARGV[3]) end
redis.call('ZADD', KEYS[9], ARGV[3], ARGV[4])
if redis.call('GET', KEYS[10]) == ARGV[4] then redis.call('PEXPIREAT', KEYS[10], ARGV[3]) end
for i = 11, #KEYS do redis.call('PEXPIREAT', KEYS[i], ARGV[3]) end
return 1
""",
    "conectar": """
if redis.call('HGET', KEYS[1], 'id') ~= ARGV[1] then return -1 end
local agora = tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE', KEYS[2], '-inf', agora - tonumber(ARGV[3]))
local n = 0
for _, m in ipairs(redis.call('ZRANGE', KEYS[2], 0, -1)) do
  if string.sub(m, 1, #ARGV[4]) == ARGV[4] then n = n + 1 end
end
if n >= tonumber(ARGV[5]) then return 0 end
redis.call('ZADD', KEYS[2], agora, ARGV[6])
local voltou = redis.call('SADD', KEYS[3], ARGV[4]) == 0
local fim = redis.call('PEXPIRETIME', KEYS[1])
redis.call('PEXPIREAT', KEYS[2], fim)
redis.call('PEXPIREAT', KEYS[3], fim)
return voltou and 2 or 1
""",
}

# ---------------------------------------------------------------- leitura

# Cache da parte imutável de cada sala. A fonte de verdade continua no Redis.
_fixos: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_trava_fixos = threading.Lock()


def _fixo(codigo: str, sala_id: str) -> Dict[str, Any]:
    with _trava_fixos:
        fixo = _fixos.get(sala_id)
        if fixo:
            _fixos.move_to_end(sala_id)
            return fixo
    bruto = _medir(cliente().get, chave(codigo, "fixo"))
    if not bruto:
        raise fechada()
    fixo = json.loads(zlib.decompress(bruto))
    if fixo["id"] != sala_id:
        raise fechada()
    with _trava_fixos:
        _fixos[sala_id] = fixo
        while len(_fixos) > 100:
            _fixos.popitem(last=False)
    return fixo


class Registro:
    """Uma leitura consistente de uma sala."""

    def __init__(self, codigo: str, campos: Dict[bytes, bytes], respostas: Dict[bytes, bytes],
                 pessoas: Dict[bytes, bytes], destaques: List[bytes]):
        self.codigo = codigo
        self.id = campos[b"id"].decode()
        self.versao = int(campos[b"versao"])
        self.n_respostas = int(campos[b"respostas"])
        self.criada = int(campos[b"criada"])
        self.visto = int(campos[b"visto"])
        self.limite = int(campos[b"limite"])
        self.fixo = _fixo(codigo, self.id)
        dados = json.loads(campos[b"dados"])
        dados["jogadores"] = {i: json.loads(pessoas[i.encode()]) for i in dados["jogadores"]}
        dados["destaques"] = dados["destaques"] + [d.decode() for d in destaques]
        dados["fechado"] = campos[b"fechado"] == b"1"
        self.sala = abrir(dados, self.fixo["questoes"], agora)
        if self.sala.fase == "pergunta" and dados.get("jogo", -1) < 11:
            for jogador, valor in respostas.items():
                letra, ms = valor.decode().split(":")
                self.sala.registrar(jogador.decode(), self.sala.indice, LETRAS[int(letra)], int(ms))

    def acesso(self) -> Dict[str, Any]:
        return {
            "codigo": self.codigo, "token": seguranca.token_do_painel(self.id), "titulo": self.sala.dados["titulo"],
            "fase": self.sala.fase, "expira_em_segundos": max(0, round((self.limite - agora()) / 1000)),
        }


def _ler(codigo: str) -> Optional[Registro]:
    p = cliente().pipeline()
    p.hgetall(chave(codigo))
    p.hgetall(chave(codigo, "respostas"))
    p.hgetall(chave(codigo, "pessoas"))
    p.lrange(chave(codigo, "destaques"), 0, -1)
    campos, respostas, pessoas, destaques = _medir(p.execute)
    return Registro(codigo, campos, respostas, pessoas, destaques) if campos else None


def ler(codigo: Any, sala_id: Optional[str] = None) -> Registro:
    if not seguranca.codigo_valido(codigo):
        raise fechada()
    reg = _ler(codigo)
    if reg is None or (sala_id and reg.id != sala_id):
        raise fechada()
    if not _manter(reg):
        raise fechada()
    return reg


def _manter(reg: Registro) -> bool:
    """Aplica os prazos da sala. Partida em andamento ganha uma prorrogação limitada."""
    t = agora()
    if t - reg.visto > LIMITES["semProfessor"]:
        apagar(reg)
        return False
    if t < reg.limite:
        return True
    teto = reg.criada + LIMITES["duracao"] + LIMITES["prorrogacao"]
    if reg.sala.fase in _EM_ANDAMENTO and t < teto:
        reg.limite = min(teto, t + 15 * 60_000)
        _script("prorrogar", _chaves(reg.codigo) + [INDICE, _do_professor(reg.fixo["cidade"], reg.fixo["professor"])]
                + [_imagem(i) for i in reg.fixo["imagens"]],
                [reg.id, reg.limite, reg.limite + _FOLGA, reg.codigo])
        return True
    apagar(reg)
    return False


# O Redis guarda a sala um pouco além do prazo, para que o encerramento avise os aparelhos.
_FOLGA = 120_000


def _campos(sala: Sala, versao: int) -> List[Any]:
    d = sala.dados
    resumo = {**d, "jogadores": list(d["jogadores"])}
    return [versao, _json(resumo), d["fase"], d["indice"], d["inicio"], d["prazo"], len(d["contagens"])]


def _evento(reg_codigo: str, sala_id: str, tipo: str, **extra) -> bytes:
    return _json({"c": reg_codigo, "id": sala_id, "k": tipo, "t": agora(), **extra})


# ---------------------------------------------------------------- escrita

_locais = [threading.Lock() for _ in range(64)]


def alterar(codigo: str, sala_id: str, funcao: Callable[[Registro], Any],
            evento: Callable[[Registro, Any], Tuple[str, Dict[str, Any]]] = lambda r, x: ("todos", {}),
            esperar: bool = True) -> Tuple[Registro, Any]:
    """Aplica `funcao` sobre o estado mais recente e grava de forma atômica."""
    trava = _locais[int(codigo) % len(_locais)]
    inicio = time.perf_counter()
    if not trava.acquire(timeout=3 if esperar else 0):
        if not esperar:
            return ler(codigo, sala_id), None
        raise Conflito("fila local")
    try:
        monitoramento.fila_ms((time.perf_counter() - inicio) * 1000, codigo)
        for tentativa in range(20):
            reg = ler(codigo, sala_id)
            antes = set(reg.sala.jogadores)
            # Respostas pendentes passam para `dados`; o hash de respostas é esvaziado na gravação.
            resultado = funcao(reg)
            if resultado is _NADA:
                return reg, None
            depois = set(reg.sala.jogadores)
            novo = next(iter(depois - antes), "")
            saiu = next(iter(antes - depois), "")
            tipo, extra = evento(reg, resultado)
            versao = reg.versao + 1
            d = reg.sala.dados
            pessoas = [x for i, pessoa in reg.sala.jogadores.items() for x in (i, _json(pessoa))]
            ok = _script("gravar", [chave(codigo), chave(codigo, "respostas"), chave(codigo, "jogadores"), CANAL,
                                    chave(codigo, "pessoas"), chave(codigo, "destaques")],
                         [sala_id, reg.versao, reg.n_respostas, *_campos(reg.sala, versao), novo, saiu,
                          _evento(codigo, sala_id, tipo, v=versao, **extra), d["respondidas"],
                          1 if d["fechado"] else 0, len(d["destaques"]), d["habilitados"], *pessoas])
            if ok == -1:
                raise fechada()
            if ok == 1:
                reg.versao, reg.n_respostas = versao, reg.sala.dados["respondidas"]
                return reg, resultado
            # Segura as jogadas por um instante para que o comando consiga gravar.
            _script("prioridade", [chave(codigo)], [sala_id, agora() + 200])
            time.sleep(0.002 + secrets.randbelow(8) / 1000 * min(tentativa + 1, 5))
        raise Conflito("versao")
    finally:
        trava.release()


_NADA = object()


def expirar(codigo: str, sala_id: str, esperar: bool = True) -> Registro:
    def aplicar(reg: Registro):
        return True if reg.sala.expirar() else _NADA
    return alterar(codigo, sala_id, aplicar, esperar=esperar)[0]


def comandar(codigo: str, sala_id: str, funcao: Callable[[Sala], Any],
             evento: Callable[[Registro, Any], Tuple[str, Dict[str, Any]]] = lambda r, x: ("todos", {})):
    """Encerra a etapa vencida e executa o comando. A expiração é gravada mesmo se o comando falhar."""
    erro: List[Exception] = []

    def aplicar(reg: Registro):
        erro.clear()
        venceu = reg.sala.expirar()
        try:
            return funcao(reg.sala)
        except (RegraErro, SalaErro) as exc:
            if not venceu:
                raise
            erro.append(exc)
            return _VENCEU

    def aviso(reg: Registro, resultado):
        return ("todos", {}) if resultado is _VENCEU else evento(reg, resultado)

    reg, resultado = alterar(codigo, sala_id, aplicar, aviso)
    if erro:
        raise erro[0]
    return reg, resultado


_VENCEU = object()

_RECUSAS = {
    "jogador": "Participante não encontrado nesta sala.",
    "fase": "Aguarde uma questão aberta.",
    "indice": "A questão mudou. Confira a tela e tente novamente.",
    "tempo": "O tempo desta questão terminou.",
    "repetida": "Sua resposta já foi registrada.",
    "letra": "Selecione uma alternativa válida.",
}


def _jogo(codigo: str) -> int:
    bruto = _medir(cliente().hget, chave(codigo), "dados")
    if not bruto:
        raise fechada()
    return json.loads(bruto).get("jogo", -1)


def responder(codigo: str, sala_id: str, jogador: str, indice: Any, letra: Any, rota: Any = None) -> int:
    # As modalidades novas gravam a resposta no estado da sala: turno, ajuda, rota e o tempo do bingo.
    if _jogo(codigo) >= 11:
        def aplicar(sala):
            sala.responder(jogador, indice, letra, rota)
            return sala.dados["respondidas"]
        return comandar(codigo, sala_id, aplicar)[1]
    posicao = LETRAS.index(letra) if isinstance(letra, str) and len(letra) == 1 and letra in LETRAS else -1
    alvo = str(int(indice)) if inteiro(indice) else "x"
    chaves = [chave(codigo), chave(codigo, "respostas"), chave(codigo, "jogadores"), CANAL]
    args = [sala_id, jogador, alvo, posicao, codigo]
    r = _script("responder", chaves, args)
    motivo = r[0].decode()
    if motivo == "tempo":
        expirar(codigo, sala_id)
        motivo = "fase"
    if motivo == "sala":
        raise fechada()
    if motivo != "ok":
        raise RegraErro(_RECUSAS[motivo])
    return int(r[1])


def ajuda(codigo: str, sala_id: str, jogador: str, indice: Any) -> List[str]:
    def aplicar(sala):
        if not hasattr(sala, "ajuda"):
            raise RegraErro("A ajuda pertence ao Rumo ao Milhão.")
        return sala.ajuda(jogador, indice)
    return comandar(codigo, sala_id, aplicar)[1]


def jogar(codigo: str, sala_id: str, jogador: str, corpo: Dict[str, Any]) -> None:
    """Cada aluno grava só a própria jogada, sem disputar o estado inteiro da sala."""
    if _jogo(codigo) >= 11:
        raise RegraErro("Esta modalidade não tem uma jogada separada.")
    for tentativa in range(40):
        p = cliente().pipeline()
        p.hmget(chave(codigo), "id", "dados", "fechado")
        p.hget(chave(codigo, "pessoas"), jogador)
        (ident, bruto, fechado), pessoa = _medir(p.execute)
        if ident is None or ident.decode() != sala_id:
            raise fechada()
        dados = json.loads(bruto)
        dados["jogadores"] = {jogador: json.loads(pessoa)} if pessoa else {}
        dados["fechado"] = fechado == b"1"
        sala = Sala(dados, [], agora)
        prazo = sala.prazo_ativo()
        if prazo is not None and agora() >= prazo:
            expirar(codigo, sala_id)
            raise RegraErro("As jogadas estão encerradas.")
        pronto = sala.jogar(jogador, corpo)
        ok = _script("jogar", [chave(codigo), chave(codigo, "pessoas"), chave(codigo, "destaques"), CANAL],
                     [sala_id, sala.indice, jogador, pessoa, _json(sala.jogadores[jogador]), 1 if pronto else 0,
                      codigo])
        if ok == 1:
            return
        if ok == -1:
            raise fechada()
        time.sleep(0.005 + secrets.randbelow(10) / 1000)
    raise Conflito("jogada")


def visto(codigo: str, sala_id: str) -> None:
    _script("visto", [chave(codigo)], [sala_id, agora()])


# ---------------------------------------------------------------- ciclo de vida

def do_professor(cidade: str, professor: str) -> Optional[Registro]:
    codigo = _medir(cliente().get, _do_professor(cidade, professor))
    if not codigo:
        return None
    try:
        reg = ler(codigo.decode())
    except SalaErro:
        return None
    return reg if (reg.fixo["cidade"], reg.fixo["professor"]) == (cidade, professor) else None


def _separar_imagens(questoes: List[Dict[str, Any]], base: str):
    imagens: Dict[str, bytes] = {}

    def trocar(uri):
        if not uri:
            return ""
        m = _IMAGEM.fullmatch(uri) if isinstance(uri, str) else None
        if not m:
            raise SalaErro("Há uma imagem em formato desconhecido.")
        try:
            dados = base64.b64decode(m[2])
        except ValueError:
            raise SalaErro("Há uma imagem em formato desconhecido.") from None
        ident = seguranca.novo_id()
        imagens[ident] = m[1].encode() + b"\n" + dados
        return f"{base}/api/imagem/{ident}"

    prontas = [{**q, "imagens": [trocar(i) for i in q.get("imagens") or []],
                "imagensAlternativas": [trocar(i) for i in q.get("imagensAlternativas") or []]} for q in questoes]
    return prontas, imagens


def criar(cidade: str, professor: str, base: str, alunos: List[Dict[str, Any]], questoes: List[Dict[str, Any]],
          titulo: Any = "", segundos: Any = 30, jogo: Any = -1, duracao_jogo: Any = 25, valor_estrela: Any = 10,
          escola: str = "", turma: str = "", por_pessoa: Any = None) -> Dict[str, Any]:
    if not alunos or not isinstance(questoes, list):
        raise SalaErro("Dados inválidos.")
    if not all(isinstance(q, dict) for q in questoes):
        raise SalaErro("Confira as alternativas e o gabarito das questões.")
    prontas, imagens = _separar_imagens(questoes, base)
    sala = nova_sala("000000", prontas, segundos, str(titulo or "").strip()[:72], jogo, duracao_jogo,
                     valor_estrela, agora, por_pessoa)
    prontas = sala.questoes
    tamanho = sum(len(v) for v in imagens.values())
    sala_id = seguranca.novo_id()
    fixo = zlib.compress(_json({
        "id": sala_id, "cidade": cidade, "professor": professor, "escola": escola, "turma": turma,
        "nomes": nomes_de_exibicao(alunos), "questoes": prontas, "imagens": list(imagens), "bytes": tamanho,
    }), 6)
    dono = _do_professor(cidade, professor)
    for _ in range(10):
        anterior = do_professor(cidade, professor)
        if anterior and anterior.sala.fase != "final":
            raise SalaErro("Você já tem uma sala aberta. Volte para ela ou encerre antes de criar outra.", 409,
                           codigo=anterior.codigo)
        if anterior:
            apagar(anterior)
        codigo = str(100000 + secrets.randbelow(900000))
        sala.dados["codigo"] = codigo
        t = agora()
        limite = t + LIMITES["duracao"]
        expira = limite + _FOLGA
        versao, dados, fase, indice, inicio, prazo, opcoes = _campos(sala, 1)
        campos = ["id", sala_id, "versao", versao, "dados", dados, "fase", fase, "indice", indice, "inicio", inicio,
                  "prazo", prazo, "opcoes", opcoes, "respostas", 0, "criada", t, "visto", t, "limite", limite, "fechado", 0, "concluidos", 0,
                  "habilitados", 0]
        r = cliente()
        if imagens:
            p = r.pipeline(transaction=False)
            for ident, conteudo in imagens.items():
                p.set(_imagem(ident), conteudo, pxat=expira)
            _medir(p.execute)
        try:
            status = _script("criar", _chaves(codigo) + [INDICE, BYTES, dono],
                             [t, "", LIMITES["salas"], tamanho, LIMITES["bytes"], expira, codigo, "", fixo, "",
                              *campos]).decode()
        except RedisError:
            _apagar_imagens(imagens)
            raise
        if status == "ok":
            return ler(codigo, sala_id).acesso()
        if status == "cheio":
            _apagar_imagens(imagens)
            raise SalaErro("Há muitas salas abertas agora. Tente de novo em alguns minutos.", 503)
        if status == "professor":
            # Referência antiga a uma sala que já não existe.
            velho = r.get(dono)
            if velho and not r.exists(chave(velho.decode())):
                r.delete(dono)
    _apagar_imagens(imagens)
    raise Conflito("criacao")


def _apagar_imagens(imagens) -> None:
    if imagens:
        try:
            cliente().delete(*[_imagem(i) for i in imagens])
        except RedisError:
            pass  # expiram sozinhas


def apagar(reg: Registro) -> None:
    dono = _do_professor(reg.fixo["cidade"], reg.fixo["professor"])
    if _script("apagar", _chaves(reg.codigo) + [INDICE, BYTES, dono, CANAL],
               [reg.id, reg.codigo, _evento(reg.codigo, reg.id, "fim")]):
        _apagar_imagens(reg.fixo["imagens"])
    with _trava_fixos:
        _fixos.pop(reg.id, None)


def entrar(codigo: str, cidade: str, aluno: str) -> Dict[str, Any]:
    invalido = SalaErro("Confira o código da sala com o professor.", 404)
    try:
        reg = ler(codigo)
    except SalaErro:
        raise invalido from None
    # Mesma resposta para código errado e para sala de outra turma.
    nome = seguranca.aluno_da_sala(reg.fixo, cidade, aluno)
    if not nome:
        raise invalido

    def aplicar(r: Registro):
        antes = len(r.sala.jogadores)
        ident = r.sala.entrar(nome, aluno)
        return ident if len(r.sala.jogadores) != antes else _NADA

    reg, ident = alterar(codigo, reg.id, aplicar, lambda r, x: ("painel", {}))
    if ident is None:
        ident = reg.sala.entrar(nome, aluno)
    return {"codigo": codigo, "token": seguranca.token_do_jogador(reg.id, ident), "nome": nome,
            "titulo": reg.sala.dados["titulo"]}


def imagem(ident: str) -> Optional[Tuple[str, bytes]]:
    if not seguranca.id_valido(ident):
        return None
    bruto = _medir(cliente().get, _imagem(ident))
    if not bruto:
        return None
    tipo, dados = bruto.split(b"\n", 1)
    return tipo.decode(), dados


def identificar(codigo: Any, painel: Any, jogador: Any) -> Tuple[Registro, Optional[str]]:
    reg = ler(codigo)
    quem = seguranca.identificar(reg.id, reg.sala.jogadores, painel, jogador)
    if not quem:
        raise SalaErro("Entre novamente na sala.", 403)
    if quem["painel"]:
        visto(reg.codigo, reg.id)
    return reg, quem["jogador"]


class Acesso:
    """Leitura leve para autenticar uma ação."""

    def __init__(self, codigo: str, sala_id: str, jogador: Optional[str], prazo: Optional[int]):
        self.codigo, self.id, self.jogador, self.prazo = codigo, sala_id, jogador, prazo


def acesso(codigo: Any, painel: Any, jogador: Any) -> Acesso:
    if not seguranca.codigo_valido(codigo):
        raise fechada()
    p = cliente().pipeline()
    p.hmget(chave(codigo), "id", "fase", "prazo", "fechado", "limite", "visto")
    p.smembers(chave(codigo, "jogadores"))
    (ident, fase, prazo, fechado, limite, visto_em), membros = _medir(p.execute)
    if ident is None:
        raise fechada()
    t = agora()
    if t >= int(limite) or t - int(visto_em) > LIMITES["semProfessor"]:
        ler(codigo)
    sala_id = ident.decode()
    quem = seguranca.identificar(sala_id, (m.decode() for m in membros), painel, jogador)
    if not quem:
        raise SalaErro("Entre novamente na sala.", 403)
    if quem["painel"]:
        visto(codigo, sala_id)
    ativo = fase == b"pergunta" or (fase == b"jogo" and fechado != b"1")
    return Acesso(codigo, sala_id, quem["jogador"], int(prazo) if ativo else None)


# ---------------------------------------------------------------- presença

def conectar(reg: Registro, jogador: Optional[str]) -> Tuple[str, bool]:
    credencial = (jogador or "painel") + "|"
    membro = credencial + secrets.token_hex(6)
    r = _script("conectar", [chave(reg.codigo), chave(reg.codigo, "conexoes"), chave(reg.codigo, "vistos")],
                [reg.id, agora(), LIMITES["presenca"], credencial, LIMITES["conexoes"], membro])
    if r == -1:
        raise fechada()
    if r == 0:
        raise SalaErro("Feche as outras abas desta sala.", 429)
    return membro, r == 2


def presenca(conexoes: List[Tuple[str, str, str]]) -> None:
    """Renova a presença das conexões deste worker e marca o professor como presente."""
    if not conexoes:
        return
    t = agora()
    p = cliente().pipeline(transaction=False)
    for codigo, sala_id, membro in conexoes:
        p.zadd(chave(codigo, "conexoes"), {membro: t}, xx=True)
        if membro.startswith("painel|"):
            p.eval(_LUA["visto"], 1, chave(codigo), sala_id, t)
    _medir(p.execute)


def desconectar(codigo: str, membro: str) -> None:
    try:
        cliente().zrem(chave(codigo, "conexoes"), membro)
    except RedisError:
        pass


def conectados(codigo: str) -> int:
    membros = cliente().zrangebyscore(chave(codigo, "conexoes"), agora() - LIMITES["presenca"], "+inf")
    return len({m.split(b"|")[0] for m in membros if not m.startswith(b"painel|")})


def resumo() -> Dict[str, int]:
    r = cliente()
    t = agora()
    codigos = [c.decode() for c in r.zrangebyscore(INDICE, t, "+inf")]
    p = r.pipeline(transaction=False)
    for c in codigos:
        p.hget(chave(c), "fase")
        p.zrangebyscore(chave(c, "conexoes"), t - LIMITES["presenca"], "+inf")
    valores = p.execute()
    salas = andamento = conexoes = jogadores = 0
    for i in range(0, len(valores), 2):
        fase, membros = valores[i], valores[i + 1]
        if not fase:
            continue
        salas += 1
        andamento += fase.decode() in _EM_ANDAMENTO
        conexoes += len(membros)
        jogadores += len({m.split(b"|")[0] for m in membros if not m.startswith(b"painel|")})
    return {"salas_ativas": salas, "partidas_em_andamento": andamento, "conexoes_simultaneas": conexoes,
            "jogadores_conectados": jogadores}
