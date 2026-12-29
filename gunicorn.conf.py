# -*- coding: utf-8 -*-
"""Gunicorn do backend: threads para as conexões da sala online e limite próprio para o REST."""
import os

bind = "0.0.0.0:5000"
workers = int(os.getenv("GUNICORN_WORKERS") or 4)
worker_class = "app.utils.gunicorn_worker.Worker"
threads = int(os.getenv("GUNICORN_THREADS") or 320)
timeout = 120
graceful_timeout = 8
keepalive = 5
worker_tmp_dir = "/dev/shm"

# Conexões da sala + ações da sala + REST cabem nas threads do worker.
os.environ.setdefault("AO_VIVO_CONEXOES_POR_WORKER", str(max(10, threads - 56)))
os.environ.setdefault("AO_VIVO_ACOES_POR_WORKER", "16")
os.environ.setdefault("REST_CONCORRENCIA_POR_WORKER", "3")


def post_worker_init(worker):
    from app.ao_vivo import monitoramento

    monitoramento.definir_worker(worker.age)
