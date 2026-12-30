# -*- coding: utf-8 -*-
"""AfirmePlay Ao Vivo: sala online com Redis real.

Usa um redis-server temporário ou AO_VIVO_TESTE_REDIS_URL. Execução: python -m pytest tests/test_ao_vivo_salas.py
"""
import base64
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
import redis
import requests
from flask import Flask
from redis.exceptions import ConnectionError as RedisForaDoAr
from werkzeug.serving import make_server

from app import db
from app.ao_vivo import estado, monitoramento, seguranca, tempo_real
from app.ao_vivo.models import AoVivoPacote
from app.ao_vivo.rodadas import JOGOS, RegraErro
from app.models.student import Student
from app.utils import telegram_alert
from app.utils.limite_concorrencia import LimiteRest
from tests.test_ao_vivo import (  # noqa: F401  (app é fixture)
    ANA, BIA, CIDADE, INATIVO, OUTRA_TURMA, Q1, Q2, Q_CIENCIAS, TURMA, app,
)
from tests.test_ao_vivo_jogos import chamar

PNG = "data:image/png;base64," + base64.b64encode(b"figura").decode()
ALUNOS = [{"student_id": "ana", "nome": "Ana", "matricula": "001"},
          {"student_id": "bia", "nome": "Bia", "matricula": "002"}]


def questao(n, **extra):
    return {"id": f"id-secreto-{n}", "ano": 5, "disciplina": "Matemática", "habilidade": "EF05MA07", "texto": "",
            "enunciado": f"Questão {n}", "alternativas": ["1", "2", "3"], "gabarito": "B",
            "explicacao": "Porque sim.", **extra}


@pytest.fixture(scope="session")
def redis_url(tmp_path_factory):
    if os.getenv("AO_VIVO_TESTE_REDIS_URL"):
        yield os.environ["AO_VIVO_TESTE_REDIS_URL"]
        return
    binario = shutil.which("redis-server")
    if not binario:
        pytest.skip("redis-server indisponível")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        porta = s.getsockname()[1]
    proc = subprocess.Popen([binario, "--port", str(porta), "--bind", "127.0.0.1", "--save", "",
                             "--appendonly", "no", "--dir", str(tmp_path_factory.mktemp("redis"))],
                            stdout=subprocess.DEVNULL)
    url = f"redis://127.0.0.1:{porta}/0"
    for _ in range(100):
        try:
            redis.Redis.from_url(url).ping()
            break
        except RedisForaDoAr:
            time.sleep(0.05)
    yield url
    proc.terminate()
    proc.wait()


@pytest.fixture
def r(redis_url, monkeypatch):
    cliente = estado.criar_cliente(redis_url)
    cliente.flushdb()
    monkeypatch.setattr(estado, "_cliente", cliente)
    monkeypatch.setenv("JWT_SECRET_KEY", "chave-de-teste")
    monkeypatch.setenv("TELEGRAM_ALERT_ENABLED", "false")
    monkeypatch.setenv("PUBLIC_API_BASE_URL", "http://localhost:5002")
    monitor = monitoramento.Monitor()
    monkeypatch.setattr(monitor, "iniciar", lambda: None)  # os alertas são enviados à mão nos testes
    monkeypatch.setattr(monitoramento, "monitor", monitor)
    estado._fixos.clear()
    yield cliente
    cliente.close()


def nova(**extra):
    args = {"cidade": "c1", "professor": "p1", "base": "/ao-vivo/sala", "alunos": ALUNOS,
            "questoes": [questao(1, imagens=[PNG]), questao(2)], "titulo": "5º A", "segundos": 30, "jogo": 0,
            **extra}
    return estado.criar(**args)


def app_da_sala():
    a = Flask("sala")
    a.config["JWT_SECRET_KEY"] = "chave-de-teste"
    tempo_real.registrar(a)
    return a


@pytest.fixture
def sala_http(r):
    return app_da_sala().test_client()


def post(http, rota, cabecalho, **corpo):
    return http.post(f"/ao-vivo/sala/api/{rota}", json=corpo, headers=cabecalho)


def controle(http, s, acao, indice, fase, **extra):
    return post(http, "controle", {"X-Painel": s["token"]}, codigo=s["codigo"], acao=acao, indice=indice,
                fase=fase, **extra)


def jogador(s, aluno="ana"):
    return {"X-Jogador": estado.entrar(s["codigo"], "c1", aluno)["token"]}


# ---------------------------------------------------------------- servidor real para o fluxo

@pytest.fixture
def servidor(r, monkeypatch):
    central = tempo_real.Central()
    monkeypatch.setattr(tempo_real, "central", central)
    srv = make_server("127.0.0.1", 0, app_da_sala(), threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/ao-vivo/sala"
    central.encerrar()
    srv.shutdown()


class Fluxo:
    def __init__(self, base, codigo, cabecalho):
        self.resp = requests.get(f"{base}/api/acompanhamento?sala={codigo}", headers=cabecalho, stream=True,
                                 timeout=15)
        assert self.resp.status_code == 200
        self.recebidos, self.fim = [], threading.Event()
        threading.Thread(target=self._ler, daemon=True).start()

    def _ler(self):
        try:
            for linha in self.resp.iter_lines(chunk_size=1):
                if linha:
                    self.recebidos.append(json.loads(linha))
        except Exception:
            pass
        self.fim.set()

    def ate(self, condicao, espera=5):
        limite = time.time() + espera
        while time.time() < limite:
            for e in reversed(self.recebidos):
                if condicao(e):
                    return e
            time.sleep(0.01)
        pytest.fail(f"mensagem não chegou: {self.recebidos[-1:]}")

    def fechar(self):
        self.resp.close()


def enviar(base, rota, cabecalho, **corpo):
    return requests.post(f"{base}/api/{rota}", json=corpo, headers=cabecalho, timeout=10)


# ---------------------------------------------------------------- API com login

@pytest.fixture
def jogo(app, r):  # noqa: F811
    db.session.get(Student, ANA).user_id = "aluno"
    db.session.commit()
    tempo_real.registrar(app)
    return SimpleNamespace(http=app.test_client(), app=app)


def criar(cliente, /, **corpo):
    return chamar(cliente, "POST", "salas", {"class_id": TURMA, "question_ids": [Q1, Q2], **corpo}, "prof", "professor")


def test_professor_cria_sala(jogo, r):
    resp = criar(jogo, titulo="Desafio", segundos=20, jogo=3)
    corpo = resp.get_json()
    assert resp.status_code == 201 and resp.headers["Cache-Control"] == "no-store"
    assert re.fullmatch(r"[1-9][0-9]{5}", corpo["codigo"]) and corpo["url"] == "http://localhost/ao-vivo/sala"
    assert corpo["questoes"] == 2 and "gabarito" not in resp.get_data(as_text=True)
    reg = estado.ler(corpo["codigo"])
    ids = set(reg.fixo["nomes"])
    assert {ANA, BIA} <= ids and INATIVO not in ids and corpo["alunos"] == len(ids)
    assert (reg.fixo["cidade"], reg.fixo["professor"], reg.fixo["turma"]) == (CIDADE, "prof", TURMA)
    d = reg.sala.dados
    assert (d["titulo"], d["segundos"], d["jogo"], d["duracaoJogo"], d["valorEstrela"]) == ("Desafio", 20, 3, 25, 10)
    assert AoVivoPacote.query.count() == 0
    # O token não fica guardado no Redis.
    for k in r.keys("*"):
        tipo = r.type(k)
        bruto = r.hgetall(k) if tipo == b"hash" else r.get(k) if tipo == b"string" else b""
        assert corpo["token"].encode() not in str(bruto).encode()


def test_sala_usa_o_endereco_publico_da_api(jogo, monkeypatch):
    monkeypatch.setenv("PUBLIC_API_BASE_URL", "https://api.exemplo.test/")
    assert criar(jogo).get_json()["url"] == "https://api.exemplo.test/ao-vivo/sala"


@pytest.mark.parametrize("corpo, status", [
    ({"class_id": OUTRA_TURMA}, 404), ({"class_id": None}, 400), ({"question_ids": []}, 400),
    ({"question_ids": [str(i) for i in range(41)]}, 400), ({"question_ids": [Q1, Q_CIENCIAS]}, 422),
    ({"segundos": 2}, 400), ({"jogo": 99}, 400),
])
def test_pedido_recusado_nao_cria_sala(jogo, r, corpo, status):
    assert criar(jogo, **corpo).status_code == status and not r.keys("ao_vivo:online:sala:*")


def test_professor_volta_para_a_sala(jogo):
    assert chamar(jogo, "GET", "salas", None, "prof", "professor").get_json() == {"sala": None}
    s = criar(jogo).get_json()
    repetida = criar(jogo)
    assert repetida.status_code == 409 and repetida.get_json()["codigo"] == s["codigo"]
    aberta = chamar(jogo, "GET", "salas", None, "prof", "professor").get_json()["sala"]
    assert (aberta["codigo"], aberta["token"], aberta["url"]) == (s["codigo"], s["token"], s["url"])


def test_aluno_entra_com_a_propria_identidade(jogo):
    s = criar(jogo).get_json()
    resp = chamar(jogo, "POST", "salas/entrar", {"codigo": f"{s['codigo'][:3]} {s['codigo'][3:]}", "aluno": BIA})
    assert resp.status_code == 200 and resp.get_json()["url"] == s["url"]
    (pessoa,) = estado.ler(s["codigo"]).sala.jogadores.values()
    assert pessoa["alunoId"] == ANA
    for codigo in (None, "12345", "abcdef", "１２３４５６", {"a": 1}):
        assert chamar(jogo, "POST", "salas/entrar", {"codigo": codigo}).status_code == 400
    assert chamar(jogo, "POST", "salas/entrar", {"codigo": s["codigo"]}, "sem-cadastro").status_code in (401, 403, 404)


def test_papeis(jogo):
    assert chamar(jogo, "POST", "salas", {}).status_code == 403
    assert chamar(jogo, "GET", "salas").status_code == 403
    assert chamar(jogo, "POST", "salas/entrar", {"codigo": "123456"}, "prof", "professor").status_code == 403
    assert chamar(jogo, "GET", "metricas", None, "prof", "professor").status_code == 403


def test_redis_fora_do_ar_na_api(jogo, monkeypatch):
    monkeypatch.setattr(estado, "_cliente", estado.criar_cliente("redis://127.0.0.1:1/0", 0.2))
    for resp in (criar(jogo), chamar(jogo, "GET", "salas", None, "prof", "professor"),
                 chamar(jogo, "POST", "salas/entrar", {"codigo": "123456"})):
        assert resp.status_code == 503 and "fora do ar" in resp.get_json()["erro"]
    assert monitoramento.monitor.fila.get_nowait()["tipo"] == "redis_fora"


# ---------------------------------------------------------------- sala

def test_so_entra_aluno_da_turma_e_da_cidade(sala_http):
    s = nova()
    ana = estado.entrar(s["codigo"], "c1", "ana")
    for codigo, cidade, aluno in ((s["codigo"], "c1", "intruso"), (s["codigo"], "c2", "bia"), ("000000", "c1", "bia")):
        with pytest.raises(estado.SalaErro) as exc:
            estado.entrar(codigo, cidade, aluno)
        assert exc.value.status == 404
    assert controle(sala_http, s, "avancar", -1, "espera").status_code == 200
    assert estado.entrar(s["codigo"], "c1", "ana")["token"] == ana["token"]
    with pytest.raises(RegraErro):
        estado.entrar(s["codigo"], "c1", "bia")


def test_autorizacao_entre_salas_e_papeis(sala_http):
    a, b = nova(), nova(professor="p2")
    h = jogador(a)
    assert post(sala_http, "controle", {"X-Painel": a["token"]}, codigo=b["codigo"], acao="descartar").status_code == 403
    assert sala_http.get(f"/ao-vivo/sala/api/acompanhamento?sala={b['codigo']}", headers=h).status_code == 403
    assert sala_http.get(f"/ao-vivo/sala/api/acompanhamento?sala={a['codigo']}").status_code == 403
    assert post(sala_http, "controle", h, codigo=a["codigo"], acao="avancar", indice=-1, fase="espera").status_code == 403
    assert post(sala_http, "responder", {"X-Painel": a["token"]}, codigo=a["codigo"], indice=0, letra="B").status_code == 403
    assert sala_http.get(f"/ao-vivo/sala/api/relatorio?sala={a['codigo']}", headers=h).status_code == 403
    # O identificador mostrado ao professor não serve de credencial.
    (ident,) = estado.ler(a["codigo"]).sala.jogadores
    assert sala_http.get(f"/ao-vivo/sala/api/acompanhamento?sala={a['codigo']}",
                         headers={"X-Jogador": ident}).status_code == 403
    assert post(sala_http, "responder", h, codigo="000000").status_code == 404
    assert sala_http.post("/ao-vivo/sala/api/responder", data="x", headers=h).status_code == 400
    assert post(sala_http, "responder", h, codigo=a["codigo"], lixo="x" * 5000).status_code == 413


def test_uma_sala_por_professor(sala_http):
    a = nova()
    with pytest.raises(estado.SalaErro) as exc:
        nova()
    assert exc.value.status == 409 and exc.value.extra["codigo"] == a["codigo"]
    assert estado.do_professor("c1", "p1").acesso()["token"] == a["token"]
    assert estado.do_professor("c2", "p1") is None
    jogador(a)
    for acao, i, fase in (("avancar", -1, "espera"), ("fechar", 0, "pergunta"), ("finalizar", 0, "correcao")):
        assert controle(sala_http, a, acao, i, fase).status_code == 200
    b = nova()
    assert b["codigo"] != a["codigo"] and estado.resumo()["salas_ativas"] == 1


def test_criacao_simultanea_do_mesmo_professor(r):
    def tentar(_):
        try:
            return nova()["codigo"]
        except estado.SalaErro as exc:
            return exc.status
    with ThreadPoolExecutor(8) as ex:
        resultados = list(ex.map(tentar, range(8)))
    assert sum(isinstance(x, str) for x in resultados) == 1 and resultados.count(409) == 7


def test_limites_de_criacao(r, monkeypatch):
    monkeypatch.setitem(estado.LIMITES, "bytes", 30)
    for extra in ({"segundos": 2}, {"jogo": 99}, {"questoes": []}, {"alunos": []},
                  {"questoes": [questao(1, imagens=[PNG, "data:image/svg+xml;base64,AAAA"])]}):
        with pytest.raises((estado.SalaErro, RegraErro)):
            nova(**extra)
    assert not r.keys("ao_vivo:online:imagem:*")
    nova()
    with pytest.raises(estado.SalaErro) as exc:
        nova(professor="p2")
    assert exc.value.status == 503 and len(r.keys("ao_vivo:online:imagem:*")) == 1


def test_partida_completa(servidor, r):
    s = nova()
    P = {"X-Painel": s["token"]}
    ctl = lambda acao, i, fase: enviar(servidor, "controle", P, codigo=s["codigo"], acao=acao, indice=i, fase=fase)  # noqa: E731
    prof = Fluxo(servidor, s["codigo"], P)
    assert prof.resp.headers["X-Accel-Buffering"] == "no"
    ha, hb = jogador(s, "ana"), jogador(s, "bia")
    prof.ate(lambda e: e.get("quantidade") == 2 and len(e["participantes"]) == 2)
    ana, bia = Fluxo(servidor, s["codigo"], ha), Fluxo(servidor, s["codigo"], hb)
    assert ctl("avancar", -1, "espera").status_code == 200
    assert ctl("avancar", -1, "espera").status_code == 409
    q = ana.ate(lambda e: e.get("fase") == "pergunta")
    assert q["gabarito"] is None and q["explicacao"] is None
    assert re.fullmatch(r"/ao-vivo/sala/api/imagem/[\w-]{32}", q["questao"]["imagens"][0])
    img = requests.get(servidor.replace("/ao-vivo/sala", "") + q["questao"]["imagens"][0], timeout=5)
    assert img.headers["Content-Type"] == "image/png" and img.content == b"figura"
    responder = lambda h, letra: enviar(servidor, "responder", h, codigo=s["codigo"], indice=0, letra=letra)  # noqa: E731
    assert responder(ha, "B").status_code == 200
    assert responder(ha, "A").status_code == 400
    assert responder(hb, "A").status_code == 200
    prof.ate(lambda e: e.get("contador") == 2)
    assert ana.ate(lambda e: (e.get("eu") or {}).get("resposta") == "B")["gabarito"] is None
    assert not any("id-secreto" in json.dumps(e) or e.get("gabarito") or e.get("explicacao")
                   for e in ana.recebidos + bia.recebidos)
    ctl("fechar", 0, "pergunta")
    cor = ana.ate(lambda e: e.get("fase") == "correcao")
    assert cor["gabarito"] == "B" and cor["eu"]["acertos"] == 1
    ctl("jogo", 0, "correcao")
    vez = ana.ate(lambda e: e.get("fase") == "jogo")
    assert bia.ate(lambda e: e.get("fase") == "jogo")["minhaVez"] is None
    assert "hidden" not in vez["minhaVez"]
    assert enviar(servidor, "jogar", ha, codigo=s["codigo"], indice=0, rev=vez["minhaVez"]["revisao"],
                  a="chutar", i=1).status_code == 200
    prof.ate(lambda e: e.get("fase") == "jogo" and e["fechado"] and len(e["destaques"]) == 1)
    ctl("finalizar", 0, "jogo")
    assert prof.ate(lambda e: e.get("fase") == "final")["balanco"]
    assert "balanco" not in ana.ate(lambda e: e.get("fase") == "final")
    rel = requests.get(f"{servidor}/api/relatorio?sala={s['codigo']}", headers=P, timeout=5)
    assert "id-secreto-1" in rel.text
    m = monitoramento.metricas()
    assert m["respostas_recebidas"] == 2 and m["partidas_finalizadas"] == 1 and m["jogadores_conectados"] == 2
    ctl("descartar", 0, "final")
    for f in (prof, ana, bia):
        assert f.fim.wait(5) and f.recebidos[-1] == {"saiu": True}
    assert not r.keys("ao_vivo:online:sala:*") and not r.keys("ao_vivo:online:imagem:*")


def test_remocao_derruba_acesso(servidor):
    s = nova()
    h = jogador(s)
    ana = Fluxo(servidor, s["codigo"], h)
    ana.ate(lambda e: e.get("fase") == "espera")
    (ident,) = estado.ler(s["codigo"]).sala.jogadores
    enviar(servidor, "controle", {"X-Painel": s["token"]}, codigo=s["codigo"], acao="remover", token=ident,
           indice=-1, fase="espera")
    assert ana.fim.wait(5) and ana.recebidos[-1] == {"saiu": True}
    assert requests.get(f"{servidor}/api/acompanhamento?sala={s['codigo']}", headers=h, timeout=5).status_code == 403


def test_questao_encerra_sozinha(servidor, r):
    s = nova(segundos=5)
    h = jogador(s)
    ana = Fluxo(servidor, s["codigo"], h)
    enviar(servidor, "controle", {"X-Painel": s["token"]}, codigo=s["codigo"], acao="avancar", indice=-1, fase="espera")
    ana.ate(lambda e: e.get("fase") == "pergunta")
    enviar(servidor, "responder", h, codigo=s["codigo"], indice=0, letra="B")
    reg = estado.ler(s["codigo"])
    estado.alterar(reg.codigo, reg.id, lambda x: x.sala.dados.update(prazo=estado.agora() + 300))
    cor = ana.ate(lambda e: e.get("fase") == "correcao")
    assert cor["eu"]["acertos"] == 1 and cor["respondidas"] == 1
    assert enviar(servidor, "responder", h, codigo=s["codigo"], indice=0, letra="A").status_code == 400


def _turma(n):
    return [{"student_id": f"a{i}", "nome": f"Aluno {i}", "matricula": str(i)} for i in range(n)]


def test_respostas_simultaneas_e_duplicadas(r):
    s = nova(alunos=_turma(60))
    hs = [jogador(s, f"a{i}") for i in range(60)]
    a = app_da_sala()
    controle(a.test_client(), s, "avancar", -1, "espera")
    barreira = threading.Barrier(120)

    def responder(i):
        http = a.test_client()
        barreira.wait()
        return post(http, "responder", hs[i % 60], codigo=s["codigo"], indice=0, letra="B").status_code

    with ThreadPoolExecutor(120) as ex:
        status = list(ex.map(responder, range(120)))
    assert status.count(200) == 60 and status.count(400) == 60
    controle(a.test_client(), s, "fechar", 0, "pergunta")
    e = estado.ler(s["codigo"]).sala.estado()
    assert e["respondidas"] == 60 and e["contagens"] == [0, 60, 0] and e["habilitados"] == 60


def test_respostas_concorrem_com_o_encerramento(r):
    s = nova(alunos=_turma(40))
    hs = [jogador(s, f"a{i}") for i in range(40)]
    a = app_da_sala()
    controle(a.test_client(), s, "avancar", -1, "espera")

    def acao(i):
        http = a.test_client()
        if i == 20:
            return controle(http, s, "fechar", 0, "pergunta").status_code
        return post(http, "responder", hs[i], codigo=s["codigo"], indice=0, letra="B").status_code

    with ThreadPoolExecutor(40) as ex:
        status = list(ex.map(acao, range(40)))
    assert status[20] == 200
    e = estado.ler(s["codigo"]).sala.estado()
    assert e["fase"] == "correcao" and e["respondidas"] == status.count(200) - 1
    assert not r.exists(estado.chave(s["codigo"], "respostas"))


def test_encerramento_unico_com_varios_workers(r):
    s = nova()
    jogador(s)
    http = app_da_sala().test_client()
    controle(http, s, "avancar", -1, "espera")
    reg = estado.ler(s["codigo"])
    estado.alterar(reg.codigo, reg.id, lambda x: x.sala.dados.update(prazo=estado.agora() - 1))
    antes = estado.ler(s["codigo"]).versao
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda _: estado.expirar(reg.codigo, reg.id), range(8)))
    assert estado.ler(s["codigo"]).versao == antes + 1


@pytest.mark.parametrize("g", range(len(JOGOS)), ids=JOGOS)
def test_jogos_pelo_redis(sala_http, g):
    s = nova(jogo=g)
    h = jogador(s)
    controle(sala_http, s, "avancar", -1, "espera")
    post(sala_http, "responder", h, codigo=s["codigo"], indice=0, letra="B")
    controle(sala_http, s, "fechar", 0, "pergunta")
    assert controle(sala_http, s, "jogo", 0, "correcao").status_code == 200
    (ident,) = estado.ler(s["codigo"]).sala.jogadores
    vez = lambda: estado.ler(s["codigo"]).sala.estado(ident)["minhaVez"]  # noqa: E731
    inicial = vez()
    jogadas = {
        0: [{"a": "chutar", "i": 0}], 1: [{"a": "gift", "i": 0}], 2: [{"a": "turbo", "i": 0}],
        3: [{"a": "fuel", "pos": 50}], 4: [{"a": "chest", "i": 0}, {"a": "chest", "i": 1}],
        5: [{"a": "flip"}, {"a": "pair", "i": 0}, {"a": "pair", "i": 1}], 6: [], 7: [{"a": "roleta"}],
        8: [{"a": "alvo", "x": 50, "y": 50, "cx": 50, "w": 20, "h": 40}], 9: [{"a": "navDisparo", "i": 3}],
        10: [{"a": "minaAbrir", "i": 3}],
    }[g]
    assert inicial is not None
    for j in jogadas:
        resp = post(sala_http, "jogar", h, codigo=s["codigo"], indice=0, rev=vez()["revisao"], **j)
        assert resp.status_code == 200, resp.get_json()
    e = estado.ler(s["codigo"]).sala.estado(ident)
    assert e["fechado"] and e["minhaVez"]["pronto"] and e["eu"]["bonus"] == e["minhaVez"]["estrelas"] * 10


def _quatro(n, **extra):
    return {**questao(n, **extra), "alternativas": ["1", "2", "3", "4"], "gabarito": "B"}


def test_quiz_relampago_pelo_redis(sala_http):
    s = nova(jogo=12, questoes=[_quatro(1), _quatro(2)])
    h = jogador(s)
    assert controle(sala_http, s, "avancar", -1, "espera").status_code == 200
    visao = estado.ler(s["codigo"]).sala.estado()
    assert visao["jogo"] == 12 and visao["gabarito"] is None and visao["nomeJogo"] == "Quiz Relâmpago"
    assert post(sala_http, "responder", h, codigo=s["codigo"], indice=0, letra="B").status_code == 200
    assert controle(sala_http, s, "fechar", 0, "pergunta").status_code == 200
    e = estado.ler(s["codigo"]).sala.estado()
    assert e["fase"] == "correcao" and e["gabarito"] == "B" and e["ranking"][0]["acertos"] == 1
    assert controle(sala_http, s, "jogo", 0, "correcao").status_code == 400
    assert post(sala_http, "ajuda", h, codigo=s["codigo"], indice=0).status_code == 400


def test_bingo_e_milhao_pelo_redis(sala_http):
    bingo = [_quatro(i, gabarito="ABCD"[i % 4]) for i in range(9)]
    with pytest.raises(RegraErro):
        nova(jogo=11, questoes=bingo[:8])
    s = nova(jogo=11, questoes=bingo)
    h = jogador(s)
    controle(sala_http, s, "avancar", -1, "espera")
    post(sala_http, "responder", h, codigo=s["codigo"], indice=0, letra="A")
    assert controle(sala_http, s, "fechar", 0, "pergunta").status_code == 200
    e = estado.ler(s["codigo"]).sala.estado()
    assert (e["fase"], e["indice"], e["gabarito"]) == ("pergunta", 1, None)
    estado.alterar(s["codigo"], estado.ler(s["codigo"]).id, lambda r: r.sala.dados.update(prazo=estado.agora() - 1))
    estado.expirar(s["codigo"], estado.ler(s["codigo"]).id)
    assert estado.ler(s["codigo"]).sala.estado()["tempoEsgotado"]
    assert controle(sala_http, s, "maisTempo", 1, "pergunta").status_code == 200
    assert not estado.ler(s["codigo"]).sala.estado()["tempoEsgotado"]

    estado.apagar(estado.ler(s["codigo"]))
    m = nova(jogo=14, questoes=[_quatro(1), _quatro(2), _quatro(3), _quatro(4)], alunos=ALUNOS)
    ha, hb = jogador(m, "ana"), jogador(m, "bia")
    controle(sala_http, m, "avancar", -1, "espera")
    visao = estado.ler(m["codigo"]).sala.estado()
    assert visao["turno"]["porPessoa"] == 2 and visao["total"] == 4
    dono = visao["turno"]["nome"]
    outro = hb if dono == "Ana" else ha
    titular = ha if dono == "Ana" else hb
    assert post(sala_http, "responder", outro, codigo=m["codigo"], indice=0, letra="B").status_code == 400
    ajuda = post(sala_http, "ajuda", titular, codigo=m["codigo"], indice=0)
    assert ajuda.status_code == 200 and len(ajuda.get_json()["eliminadas"]) == 2
    assert post(sala_http, "responder", titular, codigo=m["codigo"], indice=0, letra="B").status_code == 200


def test_jogadas_simultaneas(r):
    s = nova(alunos=_turma(30), jogo=2)
    hs = [jogador(s, f"a{i}") for i in range(30)]
    a = app_da_sala()
    http = a.test_client()
    controle(http, s, "avancar", -1, "espera")
    for h in hs:
        post(http, "responder", h, codigo=s["codigo"], indice=0, letra="B")
    controle(http, s, "fechar", 0, "pergunta")
    controle(http, s, "jogo", 0, "correcao")
    with ThreadPoolExecutor(30) as ex:
        status = list(ex.map(lambda h: post(a.test_client(), "jogar", h, codigo=s["codigo"], indice=0, rev=0,
                                            a="safe").status_code, hs))
    assert status == [200] * 30
    e = estado.ler(s["codigo"]).sala.estado()
    assert e["concluidos"] == 30 and e["fechado"]


def test_reconexao_mantem_progresso(servidor):
    s = nova()
    h = jogador(s)
    P = {"X-Painel": s["token"]}
    f = Fluxo(servidor, s["codigo"], h)
    enviar(servidor, "controle", P, codigo=s["codigo"], acao="avancar", indice=-1, fase="espera")
    enviar(servidor, "responder", h, codigo=s["codigo"], indice=0, letra="B")
    f.ate(lambda e: (e.get("eu") or {}).get("resposta") == "B")
    f.fechar()
    enviar(servidor, "controle", P, codigo=s["codigo"], acao="fechar", indice=0, fase="pergunta")
    volta = Fluxo(servidor, s["codigo"], h).ate(lambda e: e.get("fase") == "correcao")
    assert volta["eu"]["acertos"] == 1 and volta["eu"]["resposta"] == "B"
    assert monitoramento.metricas()["reconexoes"] == 1


def test_partida_sobrevive_a_reinicio_do_worker(servidor, redis_url, monkeypatch):
    s = nova()
    h = jogador(s)
    P = {"X-Painel": s["token"]}
    enviar(servidor, "controle", P, codigo=s["codigo"], acao="avancar", indice=-1, fase="espera")
    enviar(servidor, "responder", h, codigo=s["codigo"], indice=0, letra="B")
    f = Fluxo(servidor, s["codigo"], h)
    f.ate(lambda e: e.get("fase") == "pergunta")
    tempo_real.central.encerrar()
    assert f.fim.wait(5) and not f.recebidos[-1].get("saiu")
    # Worker novo: sem cache, com outro cliente Redis e outra central de eventos.
    estado._fixos.clear()
    monkeypatch.setattr(estado, "_cliente", estado.criar_cliente(redis_url))
    nova_central = tempo_real.Central()
    monkeypatch.setattr(tempo_real, "central", nova_central)
    try:
        g = Fluxo(servidor, s["codigo"], h)
        assert g.ate(lambda e: e.get("fase") == "pergunta")["eu"]["resposta"] == "B"
        enviar(servidor, "controle", P, codigo=s["codigo"], acao="fechar", indice=0, fase="pergunta")
        assert g.ate(lambda e: e.get("fase") == "correcao")["eu"]["acertos"] == 1
    finally:
        nova_central.encerrar()


def test_dois_workers_compartilham_eventos(servidor, monkeypatch):
    s = nova()
    h = jogador(s)
    outro = tempo_real.Central()
    reg = estado.ler(s["codigo"])
    c = tempo_real.Conexao(reg, None, "painel|x")
    outro.entrar(c)
    try:
        c.esperar(0.1)
        enviar(servidor, "controle", {"X-Painel": s["token"]}, codigo=s["codigo"], acao="avancar", indice=-1,
               fase="espera")
        assert any(e["k"] == "todos" and e.get("v") for e in c.esperar(3))
        enviar(servidor, "responder", h, codigo=s["codigo"], indice=0, letra="B")
        assert any(e["k"] == "resposta" for e in c.esperar(3))
    finally:
        outro.encerrar()


def test_expiracao_da_sala(r, monkeypatch):
    s = nova()
    ttl = r.pttl(estado.chave(s["codigo"]))
    assert 4 * 3600_000 < ttl <= 4 * 3600_000 + 120_000
    assert all(r.pttl(k) > 0 for k in r.keys("ao_vivo:online:imagem:*"))
    agora = estado.agora()
    r.hset(estado.chave(s["codigo"]), mapping={"limite": agora - 1})
    with pytest.raises(estado.SalaErro):
        estado.ler(s["codigo"])
    assert not r.exists(estado.chave(s["codigo"]))


def test_partida_em_andamento_ganha_prorrogacao(sala_http, r):
    s = nova()
    jogador(s)
    controle(sala_http, s, "avancar", -1, "espera")
    agora = estado.agora()
    r.hset(estado.chave(s["codigo"]), mapping={"criada": agora - 4 * 3600_000, "limite": agora - 1})
    reg = estado.ler(s["codigo"])
    assert reg.limite > agora and r.pttl(estado.chave(s["codigo"])) > 10 * 60_000
    r.hset(estado.chave(s["codigo"]), mapping={"criada": agora - 5 * 3600_000 - 1, "limite": agora - 1})
    with pytest.raises(estado.SalaErro):
        estado.ler(s["codigo"])


def test_sala_sem_professor_expira(r):
    s = nova()
    r.hset(estado.chave(s["codigo"]), "visto", estado.agora() - 3600_001)
    with pytest.raises(estado.SalaErro):
        estado.ler(s["codigo"])


def test_redis_fora_do_ar_na_sala(sala_http, monkeypatch):
    s = nova()
    monkeypatch.setattr(estado, "_cliente", estado.criar_cliente("redis://127.0.0.1:1/0", 0.2))
    resp = controle(sala_http, s, "avancar", -1, "espera")
    assert resp.status_code == 503 and resp.headers["Retry-After"]
    assert monitoramento.monitor.fila.get_nowait()["tipo"] == "redis_fora"


def test_sobrecarga_de_conexoes(sala_http, monkeypatch):
    s = nova()
    monkeypatch.setattr(tempo_real, "conexoes", tempo_real._Vagas(0))
    resp = sala_http.get(f"/ao-vivo/sala/api/acompanhamento?sala={s['codigo']}", headers={"X-Painel": s["token"]})
    assert resp.status_code == 503 and resp.headers["Retry-After"] == "2"
    assert monitoramento.metricas()["conexoes_recusadas"] == 1


def test_limite_de_abas_por_credencial(r):
    s = nova()
    reg = estado.ler(s["codigo"])
    membros = [estado.conectar(reg, None)[0] for _ in range(6)]
    with pytest.raises(estado.SalaErro) as exc:
        estado.conectar(reg, None)
    assert exc.value.status == 429
    estado.desconectar(reg.codigo, membros[0])
    assert estado.conectar(reg, None)[1] is True


def test_limite_rest_nao_bloqueia_a_sala():
    liberar, dentro = threading.Event(), threading.Event()

    def app_wsgi(environ, start_response):
        if environ["PATH_INFO"] == "/lento":
            dentro.set()
            liberar.wait(5)
        return [b"ok"]

    limite = LimiteRest(app_wsgi, ["/ao-vivo/sala/"], 1, 0.05)
    t = threading.Thread(target=limite, args=({"PATH_INFO": "/lento"}, None))
    t.start()
    dentro.wait(2)
    sala = {"PATH_INFO": "/ao-vivo/sala/api/responder"}
    rest = {"PATH_INFO": "/outra"}
    assert limite(sala, None) == [b"ok"] and "afirmeplay.rest_ocupado" not in sala
    limite(rest, None)
    assert rest["afirmeplay.rest_ocupado"]
    liberar.set()
    t.join()


# ---------------------------------------------------------------- alertas

@pytest.fixture
def telegram(r, monkeypatch):
    enviados = []
    monkeypatch.setenv("TELEGRAM_ALERT_ENABLED", "true")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token-teste")
    monkeypatch.setenv("TELEGRAM_GROUP_ID", "grupo")
    monkeypatch.setenv("AO_VIVO_AMBIENTE", "prod")
    telegram_alert._last_alert_time.clear()

    def falso(url, json=None, timeout=None):
        enviados.append(json["text"])
        return SimpleNamespace(raise_for_status=lambda: None, status_code=200, text="")

    monkeypatch.setattr(telegram_alert.requests, "post", falso)
    return enviados


def test_alerta_telegram_com_deduplicacao(telegram, monkeypatch):
    s = nova()
    jogador(s)
    reg = estado.ler(s["codigo"])
    (ident,) = reg.sala.jogadores
    estado.conectar(reg, ident)
    monitoramento.definir_worker(2)
    for _ in range(20):
        monitoramento.latencia(2850, s["codigo"])
    m = monitoramento.monitor
    assert m.fila.qsize() == 1
    assert m.enviar(m.fila.get_nowait())
    (msg,) = telegram
    for trecho in ("ALERTA — AFIRMEPLAY PROD", "Latência elevada na sala online.", f"Sala: {s['codigo']}",
                   "Jogadores conectados: 1", "Latência: 2.850 ms", "Worker: 2", "Horário:", "Ocorrências: 5"):
        assert trecho in msg
    # Outro worker no mesmo intervalo não repete o alerta.
    outro = monitoramento.Monitor()
    assert not outro.enviar({"tipo": "latencia", "sala": s["codigo"], "ms": 3000, "detalhe": "", "ocorrencias": 3})
    assert len(telegram) == 1


def test_erro_inesperado_gera_alerta_sem_dados_sensiveis(telegram, sala_http, monkeypatch):
    s = nova()
    h = jogador(s)

    def quebrar(*_a, **_k):
        raise KeyError("Ana gabarito B " + h["X-Jogador"])

    monkeypatch.setattr(estado, "responder", quebrar)
    resp = post(sala_http, "responder", h, codigo=s["codigo"], indice=0, letra="B")
    assert resp.status_code == 500
    m = monitoramento.monitor
    m.enviar(m.fila.get_nowait())
    (msg,) = telegram
    assert "Falha ao registrar respostas." in msg and "KeyError" in msg
    assert "Ana" not in msg and h["X-Jogador"] not in msg and "gabarito" not in msg


def test_falha_no_telegram_nao_afeta_a_partida(telegram, sala_http, monkeypatch):
    def cair(*_a, **_k):
        raise requests.ConnectionError("fora")

    monkeypatch.setattr(telegram_alert.requests, "post", cair)
    s = nova()
    h = jogador(s)
    monitoramento.erro("partida", RuntimeError("x"), s["codigo"])
    m = monitoramento.monitor
    assert m.enviar(m.fila.get_nowait()) is False
    monkeypatch.setattr(monitoramento, "send_telegram_alert", lambda *a, **k: 1 / 0)
    assert m.enviar({"tipo": "encerrar", "sala": None, "ms": None, "detalhe": "", "ocorrencias": 1}) is False
    assert controle(sala_http, s, "avancar", -1, "espera").status_code == 200
    assert post(sala_http, "responder", h, codigo=s["codigo"], indice=0, letra="B").status_code == 200


def test_alerta_de_redis_fora_mesmo_sem_redis(telegram, monkeypatch):
    monkeypatch.setattr(estado, "_cliente", estado.criar_cliente("redis://127.0.0.1:1/0", 0.2))
    monitoramento.erro("partida", RedisForaDoAr("x"))
    m = monitoramento.monitor
    assert m.enviar(m.fila.get_nowait())
    assert "Redis indisponível" in telegram[0]


def test_limites_configuraveis(r, monkeypatch):
    monkeypatch.setenv("AO_VIVO_ALERTA_OCORRENCIAS", "1")
    monkeypatch.setenv("AO_VIVO_ALERTA_OPERACAO_MS", "100")
    monitoramento.operacao("responder", 50)
    assert monitoramento.monitor.fila.empty()
    monitoramento.operacao("responder", 150)
    assert monitoramento.monitor.fila.get_nowait()["tipo"] == "operacao_lenta"


def test_todos_os_tipos_de_alerta_sao_formatados():
    for tipo in monitoramento.TIPOS:
        assert "ALERTA — AFIRMEPLAY" in monitoramento.formatar(tipo, "123456", 10, 100, "detalhe")


def test_token_depende_da_chave(r, monkeypatch):
    a = seguranca.token_do_painel("x")
    monkeypatch.setenv("JWT_SECRET_KEY", "outra")
    assert seguranca.token_do_painel("x") != a
