# -*- coding: utf-8 -*-
"""Diagnóstico de desempenho por requisição (app.utils.resultados_perf)."""
from __future__ import annotations

import logging
import threading
import time

import pytest
from flask import Flask, g, jsonify
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event, text

from app.utils import resultados_perf as rp
from app.utils.tenant_query_logging import _REGISTERED, register_tenant_query_logging

LOGGER = "innovaplay.resultados_perf"


def _montar_app(tmp_path, monkeypatch, *, diag="1", sample=None, min_ms=None):
    for nome, valor in (
        ("RESULTADOS_PERF_DIAG", diag),
        ("RESULTADOS_PERF_SAMPLE", sample),
        ("RESULTADOS_PERF_MIN_MS", min_ms),
    ):
        if valor is None:
            monkeypatch.delenv(nome, raising=False)
        else:
            monkeypatch.setenv(nome, valor)
    monkeypatch.delenv("TENANT_QUERY_LOG", raising=False)

    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{tmp_path / 'perf.db'}"
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    db = SQLAlchemy()
    db.init_app(app)

    with app.app_context():

        @event.listens_for(db.engine, "connect")
        def _sleep_fn(dbapi_conn, _):
            def sleep_ms(ms):
                time.sleep(ms / 1000.0)
                return ms

            dbapi_conn.create_function("sleep_ms", 1, sleep_ms)

    register_tenant_query_logging(app, db)
    rp.register_resultados_perf(app)

    def q(sql, **params):
        return db.session.execute(text(sql), params).fetchall()

    @app.route("/consultas/<int:n>")
    @rp.instrumentar_resultados_perf
    def consultas(n):
        rp.etapa_resultados_perf("bloco_a")
        for _ in range(n):
            q("SELECT 1")
        return jsonify(ok=True)

    @app.route("/nao-instrumentada")
    def nao_instrumentada():
        q("SELECT 1")
        return jsonify(ok=True)

    return app, db, q


@pytest.fixture
def capturar_estado(monkeypatch):
    """Guarda os estados finalizados (o resumo é formatado a partir deles)."""
    estados = []
    original = rp.formatar_resumo

    def _wrap(estado, total_ms, tenant="-"):
        estados.append((estado, total_ms))
        return original(estado, total_ms, tenant)

    monkeypatch.setattr(rp, "formatar_resumo", _wrap)
    return estados


def _logs(caplog):
    return [r.getMessage() for r in caplog.records if r.name == LOGGER]


def test_desativado_nao_mede_nem_loga(tmp_path, monkeypatch, caplog):
    app, db, _ = _montar_app(tmp_path, monkeypatch, diag=None)
    caplog.set_level(logging.INFO, logger=LOGGER)
    with app.app_context():
        assert not getattr(db.engine, _REGISTERED, False)

    with app.test_request_context("/consultas/2"):
        app.preprocess_request()
        assert rp.estado_atual() is None

    resp = app.test_client().get("/consultas/2")
    assert resp.status_code == 200
    assert _logs(caplog) == []


def test_desativado_explicitamente_com_zero(tmp_path, monkeypatch, caplog):
    app, _, _ = _montar_app(tmp_path, monkeypatch, diag="0")
    caplog.set_level(logging.INFO, logger=LOGGER)
    app.test_client().get("/consultas/2")
    assert _logs(caplog) == []


def test_ativado_conta_consultas_e_loga_resumo(tmp_path, monkeypatch, caplog):
    app, _, _ = _montar_app(tmp_path, monkeypatch)
    caplog.set_level(logging.INFO, logger=LOGGER)
    resp = app.test_client().get("/consultas/3")
    assert resp.status_code == 200

    logs = _logs(caplog)
    assert len(logs) == 1
    resumo = logs[0]
    assert resumo.startswith("[RESULTADOS_PERF]")
    assert "endpoint=/consultas/3 method=GET status=200" in resumo
    assert "sql_queries=3" in resumo
    assert "bloco_a:" in resumo
    assert "middleware_autenticacao:" in resumo


def test_rota_nao_instrumentada_nao_e_medida(tmp_path, monkeypatch, caplog):
    app, _, _ = _montar_app(tmp_path, monkeypatch)
    caplog.set_level(logging.INFO, logger=LOGGER)
    app.test_client().get("/nao-instrumentada")
    assert _logs(caplog) == []


def test_tempo_sql_acumulado(tmp_path, monkeypatch, capturar_estado):
    app, _, q = _montar_app(tmp_path, monkeypatch)

    @app.route("/lento")
    @rp.instrumentar_resultados_perf
    def lento():
        q("SELECT sleep_ms(30)")
        q("SELECT sleep_ms(30)")
        return jsonify(ok=True)

    app.test_client().get("/lento")
    estado, total_ms = capturar_estado[-1]
    assert estado.queries == 2
    assert estado.sql_s >= 0.055
    assert estado.sql_s * 1000.0 <= total_ms


def test_agrupa_mesmo_sql_e_parametros_e_separa_parametros_diferentes(
    tmp_path, monkeypatch, capturar_estado
):
    app, _, q = _montar_app(tmp_path, monkeypatch)

    @app.route("/repetidas")
    @rp.instrumentar_resultados_perf
    def repetidas():
        q("SELECT :x AS v", x=1)
        q("SELECT :x AS v", x=1)
        q("SELECT :x AS v", x=2)
        return jsonify(ok=True)

    app.test_client().get("/repetidas")
    estado, total_ms = capturar_estado[-1]
    assert estado.queries == 3
    contagens = sorted(c.count for c in estado.consultas.values())
    assert contagens == [1, 2]
    assert len({c.sql_hash for c in estado.consultas.values()}) == 1

    resumo = rp.formatar_resumo(estado, total_ms)
    assert "repeated_query_groups=1 repeated_executions=1" in resumo
    assert "params_hash=" in resumo
    assert "count=2" in resumo
    assert "same_sql_varied_params" in resumo
    assert "distinct_params=2" in resumo


def test_estado_registrar_sql_unitario():
    estado = rp.EstadoPerf("/x", "GET")
    estado.registrar_sql("SELECT  *\n FROM t WHERE id = ?", ("a",), 0.010)
    estado.registrar_sql("SELECT * FROM t WHERE id = ?", ("a",), 0.020)
    estado.registrar_sql("SELECT * FROM t WHERE id = ?", ("b",), 0.005)
    assert estado.queries == 3
    assert estado.sql_s == pytest.approx(0.035)
    por_count = {c.count: c for c in estado.consultas.values()}
    assert por_count[2].total_s == pytest.approx(0.030)
    assert por_count[1].total_s == pytest.approx(0.005)


def test_resumo_nao_expoe_parametros_nem_literais():
    estado = rp.EstadoPerf("/x", "GET")
    estado.registrar_sql(
        "SELECT * FROM student WHERE name = 'Maria Silva' AND age = 12 AND id = %(id_1)s",
        {"id_1": "cpf-123.456.789-00"},
        0.001,
    )
    estado.registrar_sql(
        "SELECT * FROM student WHERE name = 'Maria Silva' AND age = 12 AND id = %(id_1)s",
        {"id_1": "cpf-123.456.789-00"},
        0.001,
    )
    resumo = rp.formatar_resumo(estado, 10.0)
    assert "Maria" not in resumo
    assert "cpf-123" not in resumo
    assert " 12 " not in resumo
    assert "%(id_1)s" in resumo


def test_medir_bloco_conta_consultas_e_tempo(tmp_path, monkeypatch, capturar_estado):
    app, _, q = _montar_app(tmp_path, monkeypatch)

    @app.route("/bloco")
    @rp.instrumentar_resultados_perf
    def bloco():
        q("SELECT 1")
        with rp.medir_bloco("trecho"):
            q("SELECT sleep_ms(20)")
            q("SELECT 2")
        return jsonify(ok=True)

    app.test_client().get("/bloco")
    estado, _ = capturar_estado[-1]
    trecho = next(b for b in estado.blocos.values() if b.nome == "trecho")
    assert trecho.queries == 2
    assert trecho.chamadas == 1
    assert trecho.total_s >= 0.018
    assert trecho.sql_s >= 0.018
    assert estado.queries == 3


def test_blocos_aninhados_nao_duplicam_contagem_global(tmp_path, monkeypatch, capturar_estado):
    app, _, q = _montar_app(tmp_path, monkeypatch)

    @app.route("/aninhado")
    @rp.instrumentar_resultados_perf
    def aninhado():
        rp.etapa_resultados_perf("etapa")
        with rp.medir_bloco("externo"):
            q("SELECT 1")
            with rp.medir_bloco("interno"):
                q("SELECT 2")
        return jsonify(ok=True)

    app.test_client().get("/aninhado")
    estado, total_ms = capturar_estado[-1]
    blocos = {b.nome: b for b in estado.blocos.values()}
    assert estado.queries == 2
    assert blocos["etapa"].queries == 2 and blocos["etapa"].nivel == 0
    assert blocos["externo"].queries == 2 and blocos["externo"].nivel == 1
    assert blocos["interno"].queries == 1 and blocos["interno"].nivel == 2
    resumo = rp.formatar_resumo(estado, total_ms)
    assert "sql_queries=2 " in resumo


def test_resumo_lista_bloco_aninhado_sob_a_etapa_que_o_contem(
    tmp_path, monkeypatch, capturar_estado
):
    app, _, q = _montar_app(tmp_path, monkeypatch)

    @app.route("/ordem")
    @rp.instrumentar_resultados_perf
    def ordem():
        rp.etapa_resultados_perf("primeira")
        q("SELECT 1")
        rp.etapa_resultados_perf("segunda")
        with rp.medir_bloco("filho"):
            q("SELECT 2")
        return jsonify(ok=True)

    app.test_client().get("/ordem")
    estado, total_ms = capturar_estado[-1]
    linhas = rp.formatar_resumo(estado, total_ms).splitlines()
    nomes = [l.strip().split(":")[0] for l in linhas if l.endswith("SQL")]
    assert nomes == ["middleware_autenticacao", "primeira", "segunda", "filho"]
    assert any(l.startswith("    filho:") for l in linhas)


def test_etapas_sequenciais_e_repetidas_sao_somadas(tmp_path, monkeypatch, capturar_estado):
    app, _, q = _montar_app(tmp_path, monkeypatch)

    @app.route("/etapas")
    @rp.instrumentar_resultados_perf
    def etapas():
        rp.etapa_resultados_perf("a")
        q("SELECT 1")
        rp.etapa_resultados_perf("b")
        q("SELECT 2")
        q("SELECT 3")
        rp.etapa_resultados_perf("a")
        q("SELECT 4")
        return jsonify(ok=True)

    app.test_client().get("/etapas")
    estado, _ = capturar_estado[-1]
    blocos = {b.nome: b for b in estado.blocos.values()}
    assert blocos["a"].queries == 2 and blocos["a"].chamadas == 2
    assert blocos["b"].queries == 2 and blocos["b"].chamadas == 1


def test_requisicoes_simultaneas_isoladas(tmp_path, monkeypatch, capturar_estado):
    app, _, q = _montar_app(tmp_path, monkeypatch)
    barreira = threading.Barrier(2, timeout=10)

    @app.route("/paralela/<int:n>")
    @rp.instrumentar_resultados_perf
    def paralela(n):
        q("SELECT 1")
        barreira.wait()
        for _ in range(n - 1):
            q("SELECT 2")
        barreira.wait()
        return jsonify(ok=True)

    status = []

    def chamar(n):
        status.append(app.test_client().get(f"/paralela/{n}").status_code)

    threads = [threading.Thread(target=chamar, args=(n,)) for n in (3, 7)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    assert status == [200, 200]
    por_endpoint = {e.endpoint: e.queries for e, _ in capturar_estado}
    assert por_endpoint == {"/paralela/3": 3, "/paralela/7": 7}


def test_sem_contexto_flask_nao_quebra(tmp_path, monkeypatch):
    app, db, _ = _montar_app(tmp_path, monkeypatch)
    assert rp.estado_atual() is None
    rp.etapa_resultados_perf("fora")
    with rp.medir_bloco("fora"):
        pass
    rp.antes_sql(object())
    rp.depois_sql("SELECT 1", (), object())

    with app.app_context():
        with db.engine.connect() as conn:
            assert conn.execute(text("SELECT 1")).scalar() == 1
        assert db.session.execute(text("SELECT 1")).scalar() == 1


def test_min_ms_filtra_resumo(tmp_path, monkeypatch, caplog):
    app, _, _ = _montar_app(tmp_path, monkeypatch, min_ms="100000")
    caplog.set_level(logging.INFO, logger=LOGGER)
    app.test_client().get("/consultas/1")
    assert _logs(caplog) == []

    monkeypatch.setenv("RESULTADOS_PERF_MIN_MS", "0")
    app.test_client().get("/consultas/1")
    assert len(_logs(caplog)) == 1


def test_amostragem(tmp_path, monkeypatch, caplog):
    app, _, _ = _montar_app(tmp_path, monkeypatch, sample="0")
    caplog.set_level(logging.INFO, logger=LOGGER)
    client = app.test_client()
    client.get("/consultas/1")
    assert _logs(caplog) == []

    monkeypatch.setenv("RESULTADOS_PERF_SAMPLE", "0.5")
    monkeypatch.setattr(rp.random, "random", lambda: 0.6)
    client.get("/consultas/1")
    assert _logs(caplog) == []

    monkeypatch.setattr(rp.random, "random", lambda: 0.4)
    client.get("/consultas/1")
    assert len(_logs(caplog)) == 1


@pytest.mark.parametrize(
    "raw, esperado",
    [(None, 1.0), ("", 1.0), ("abc", 1.0), ("0.05", 0.05), ("2", 1.0), ("-1", 0.0)],
)
def test_taxa_amostragem_parse(monkeypatch, raw, esperado):
    if raw is None:
        monkeypatch.delenv("RESULTADOS_PERF_SAMPLE", raising=False)
    else:
        monkeypatch.setenv("RESULTADOS_PERF_SAMPLE", raw)
    assert rp.taxa_amostragem() == esperado


def test_excecao_nao_deixa_estado_preso(tmp_path, monkeypatch, capturar_estado):
    app, _, q = _montar_app(tmp_path, monkeypatch)
    app.config["PROPAGATE_EXCEPTIONS"] = False
    vazou = []

    @app.route("/erro")
    @rp.instrumentar_resultados_perf
    def erro():
        rp.etapa_resultados_perf("antes_do_erro")
        q("SELECT 1")
        with rp.medir_bloco("bloco_com_erro"):
            q("SELECT 2")
            raise RuntimeError("falha")

    @app.route("/depois")
    @rp.instrumentar_resultados_perf
    def depois():
        vazou.append(rp.estado_atual().blocos_abertos)
        q("SELECT 1")
        return jsonify(ok=True)

    client = app.test_client()
    assert client.get("/erro").status_code == 500
    estado_erro, _ = capturar_estado[-1]
    assert estado_erro.status == 500
    assert estado_erro.queries == 2
    assert estado_erro.blocos_abertos == 0
    assert estado_erro.etapa is None

    assert client.get("/depois").status_code == 200
    estado_depois, _ = capturar_estado[-1]
    assert estado_depois.queries == 1
    assert vazou == [0]

    with app.test_request_context("/depois"):
        assert getattr(g, rp._G_ATTR, None) is None


def test_registro_idempotente(tmp_path, monkeypatch, capturar_estado):
    app, db, _ = _montar_app(tmp_path, monkeypatch)
    register_tenant_query_logging(app, db)
    rp.register_resultados_perf(app)
    app.test_client().get("/consultas/2")
    estado, _ = capturar_estado[-1]
    assert estado.queries == 2
    assert len(capturar_estado) == 1
