# -*- coding: utf-8 -*-
"""Teste de carga da sala online.

Sobe um Redis temporário e o Gunicorn com a configuração do projeto, conecta alunos e mede
respostas, entrega em tempo real e uma rota REST concorrente.

    python tests/carga/carga_ao_vivo.py --jogadores 100 300 600 --threads 256
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import time

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(os.path.dirname(AQUI))
sys.path.insert(0, RAIZ)


def criar_app():
    """App usado pelo Gunicorn no teste: rotas reais da sala e uma rota REST com espera de banco."""
    from flask import Flask, jsonify

    from app.ao_vivo import tempo_real
    from app.utils.limite_concorrencia import registrar_limite_rest

    app = Flask("carga")
    app.config["JWT_SECRET_KEY"] = os.environ["JWT_SECRET_KEY"]
    tempo_real.registrar(app)

    @app.route("/rest")
    def rest():
        time.sleep(0.02)
        return jsonify(ok=True, pid=os.getpid())

    @app.route("/cpu")
    def cpu():
        fim = time.perf_counter() + 0.5
        n = 0
        while time.perf_counter() < fim:
            n += 1
        return jsonify(n=n)

    registrar_limite_rest(app, [tempo_real.PREFIXO + "/"])
    return app


def _porta():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _ler_resposta(leitor):
    cabecalho = await leitor.readuntil(b"\r\n\r\n")
    linhas = cabecalho.decode().split("\r\n")
    status = int(linhas[0].split()[1])
    h = {k.lower(): v.strip() for k, v in (x.split(":", 1) for x in linhas[1:] if ":" in x)}
    return status, h


async def _corpo(leitor, h):
    if "content-length" in h:
        return await leitor.readexactly(int(h["content-length"]))
    partes = []
    while True:
        n = int((await leitor.readline()).strip(), 16)
        if not n:
            await leitor.readline()
            return b"".join(partes)
        partes.append(await leitor.readexactly(n))
        await leitor.readline()


async def pedir(porta, caminho, cab=None, dados=None):
    leitor, escritor = await asyncio.open_connection("127.0.0.1", porta)
    corpo = json.dumps(dados).encode() if dados is not None else b""
    linhas = [f"{'POST' if dados is not None else 'GET'} {caminho} HTTP/1.1", "Host: x", "Connection: close"]
    linhas += [f"{k}: {v}" for k, v in (cab or {}).items()]
    if dados is not None:
        linhas += ["Content-Type: application/json", f"Content-Length: {len(corpo)}"]
    inicio = time.perf_counter()
    escritor.write(("\r\n".join(linhas) + "\r\n\r\n").encode() + corpo)
    status, h = await _ler_resposta(leitor)
    resposta = await _corpo(leitor, h)
    escritor.close()
    return status, resposta, (time.perf_counter() - inicio) * 1000


class Fluxo:
    def __init__(self, porta, codigo, cab):
        self.porta, self.codigo, self.cab = porta, codigo, cab
        self.estado, self.mudou = {}, asyncio.Event()
        self.status = None
        self.pronto = asyncio.Event()
        self.tarefa = asyncio.create_task(self._rodar())

    async def _rodar(self):
        leitor, self.escritor = await asyncio.open_connection("127.0.0.1", self.porta, limit=2 ** 22)
        cab = "".join(f"{k}: {v}\r\n" for k, v in self.cab.items())
        self.escritor.write(f"GET /ao-vivo/sala/api/acompanhamento?sala={self.codigo} HTTP/1.1\r\nHost: x\r\n{cab}\r\n".encode())
        self.status, _ = await _ler_resposta(leitor)
        self.pronto.set()
        if self.status != 200:
            return
        resto = b""
        try:
            while True:
                n = int((await leitor.readline()).strip(), 16)
                if not n:
                    break
                resto += await leitor.readexactly(n)
                await leitor.readline()
                *linhas, resto = resto.split(b"\n")
                for linha in linhas:
                    e = json.loads(linha)
                    if "fase" in e:
                        self.estado = e
                        self.mudou.set()
        except (asyncio.IncompleteReadError, ConnectionError, ValueError):
            pass

    async def ate(self, cond, espera=20):
        fim = time.monotonic() + espera
        while not cond(self.estado):
            self.mudou.clear()
            await asyncio.wait_for(self.mudou.wait(), max(0.01, fim - time.monotonic()))
        return time.perf_counter()

    def fechar(self):
        self.tarefa.cancel()
        if hasattr(self, "escritor"):
            self.escritor.close()


def _p(valores, q):
    if not valores:
        return 0
    v = sorted(valores)
    return round(v[min(len(v) - 1, int(len(v) * q))])


def _recursos(pid):
    filhos = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split()
    memoria = threads = 0
    for f in filhos:
        try:
            with open(f"/proc/{f}/status") as s:
                for linha in s:
                    if linha.startswith("VmRSS"):
                        memoria += int(linha.split()[1]) / 1024
                    if linha.startswith("Threads"):
                        threads = max(threads, int(linha.split()[1]))
        except OSError:
            pass
    return round(memoria), threads


async def cenario(porta, jogadores, por_sala, pid, espalhar=0.0):
    from app.ao_vivo import estado

    questoes = [{"id": str(i), "ano": 5, "disciplina": "Matemática", "habilidade": "EF05MA07", "texto": "Texto " * 40,
                 "enunciado": f"Questão {i}", "alternativas": ["1", "2", "3", "4"], "gabarito": "B",
                 "explicacao": "x"} for i in range(10)]
    salas = []
    restante = jogadores
    while restante > 0:
        n = min(por_sala, restante)
        restante -= n
        alunos = [{"student_id": f"a{i}", "nome": f"Aluno {i}", "matricula": str(i)} for i in range(n)]
        s = estado.criar("carga", f"p{len(salas)}", "/ao-vivo/sala", alunos, questoes, segundos=120, jogo=2,
                         duracao_jogo=120)
        hs = [{"X-Jogador": estado.entrar(s["codigo"], "carga", a["student_id"])["token"]} for a in alunos]
        salas.append((s["codigo"], {"X-Painel": s["token"]}, hs))

    fluxos = []
    for codigo, painel, hs in salas:
        prof = Fluxo(porta, codigo, painel)
        alunos = [Fluxo(porta, codigo, h) for h in hs]
        fluxos.append((prof, alunos))
        await asyncio.sleep(0.05)
    todos = [f for p, a in fluxos for f in (p, *a)]
    await asyncio.gather(*(f.pronto.wait() for f in todos))
    recusados = sum(f.status != 200 for f in todos)
    vivos = [f for f in todos if f.status == 200]
    await asyncio.gather(*(f.ate(lambda e: e.get("fase") == "espera") for f in vivos))
    memoria, threads = _recursos(pid)

    rest, parar = [], asyncio.Event()

    async def sondar():
        while not parar.is_set():
            st, _, ms = await pedir(porta, "/rest")
            rest.append(ms if st == 200 else 99999)
            await asyncio.sleep(0.05)

    sondas = [asyncio.create_task(sondar()) for _ in range(2)]
    respostas, entregas, jogadas, erros = [], [], [], 0

    async def sala(codigo, painel, hs, alunos):
        nonlocal erros
        async def agir(rota, h, dados):
            if espalhar:
                await asyncio.sleep(random.uniform(0, espalhar))
            return await pedir(porta, rota, h, dados)

        async def ctl(acao, i, fase):
            st, _, _ = await pedir(porta, "/ao-vivo/sala/api/controle", painel,
                                   {"codigo": codigo, "acao": acao, "indice": i, "fase": fase})
            return st
        for i in range(2):
            t0 = time.perf_counter()
            await ctl("avancar", i - 1, "espera" if i == 0 else "jogo")
            tempos = await asyncio.gather(*(f.ate(lambda e, i=i: e.get("fase") == "pergunta" and e["indice"] == i)
                                            for f in alunos if f.status == 200))
            entregas.extend((t - t0) * 1000 for t in tempos)
            res = await asyncio.gather(*(agir("/ao-vivo/sala/api/responder", h,
                                               {"codigo": codigo, "indice": i, "letra": "B"}) for h in hs))
            erros += sum(st != 200 for st, _, _ in res)
            respostas.extend(ms for _, _, ms in res)
            await ctl("fechar", i, "pergunta")
            await ctl("jogo", i, "correcao")
            res = await asyncio.gather(*(agir("/ao-vivo/sala/api/jogar", h,
                                               {"codigo": codigo, "indice": i, "rev": 0, "a": "safe"}) for h in hs))
            erros += sum(st != 200 for st, _, _ in res)
            jogadas.extend(ms for _, _, ms in res)

    await asyncio.gather(*(sala(c, p, hs, a) for (c, p, hs), (_, a) in zip(salas, fluxos)))
    parar.set()
    await asyncio.gather(*sondas)
    for f in todos:
        f.fechar()
    for codigo, _, _ in salas:
        estado.apagar(estado.ler(codigo))
    return {"jogadores": jogadores, "salas": len(salas), "recusados": recusados, "erros": erros,
            "resposta_p50": _p(respostas, .5), "resposta_p95": _p(respostas, .95),
            "jogada_p95": _p(jogadas, .95), "entrega_p50": _p(entregas, .5), "entrega_p95": _p(entregas, .95),
            "rest_p50": _p(rest, .5), "rest_p95": _p(rest, .95), "memoria_mb": memoria, "threads_max": threads}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--jogadores", type=int, nargs="+", default=[100, 300, 600])
    ap.add_argument("--por-sala", type=int, default=35)
    ap.add_argument("--threads", type=int, default=320)
    ap.add_argument("--espalhar", type=float, default=0.0, help="segundos em que as ações se distribuem")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    if not shutil.which("redis-server"):
        sys.exit("redis-server não encontrado.")
    rp, gp = _porta(), _porta()
    pasta = tempfile.mkdtemp()
    redis_proc = subprocess.Popen(["redis-server", "--port", str(rp), "--bind", "127.0.0.1", "--save", "",
                                   "--appendonly", "no", "--dir", pasta], stdout=subprocess.DEVNULL)
    env = {**os.environ, "REDIS_URL": f"redis://127.0.0.1:{rp}/0", "REDIS_PASSWORD": "",
           "JWT_SECRET_KEY": "carga", "TELEGRAM_ALERT_ENABLED": "false", "GUNICORN_THREADS": str(a.threads),
           "GUNICORN_WORKERS": str(a.workers), "PYTHONPATH": f"{RAIZ}:{AQUI}"}
    os.environ.update({k: env[k] for k in ("REDIS_URL", "REDIS_PASSWORD", "JWT_SECRET_KEY", "TELEGRAM_ALERT_ENABLED")})
    log = open(os.path.join(pasta, "gunicorn.log"), "w")
    g = subprocess.Popen([sys.executable, "-m", "gunicorn", "-c", os.path.join(RAIZ, "gunicorn.conf.py"),
                          "--bind", f"127.0.0.1:{gp}", "carga_ao_vivo:criar_app()"], cwd=RAIZ, env=env,
                         stdout=log, stderr=log)
    try:
        for _ in range(100):
            try:
                if asyncio.run(pedir(gp, "/rest"))[0] == 200:
                    break
            except OSError:
                time.sleep(0.2)
        time.sleep(2)
        for n in a.jogadores:
            print(json.dumps({"threads": a.threads, **asyncio.run(cenario(gp, n, a.por_sala, g.pid, a.espalhar))}), flush=True)
            time.sleep(8)
    finally:
        g.terminate()
        try:
            g.wait(15)
        except subprocess.TimeoutExpired:
            g.kill()
        redis_proc.terminate()
        print("log:", log.name)


if __name__ == "__main__":
    main()
