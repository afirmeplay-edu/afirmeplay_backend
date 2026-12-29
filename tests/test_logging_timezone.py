# -*- coding: utf-8 -*-
"""Horário dos logs em America/Maceio, sem mudar o fuso do processo."""
import logging
import os
import time
from datetime import datetime, timezone

import pytest
from celery.app.log import TaskFormatter
from celery.utils.log import ColorFormatter
from gunicorn.glogging import Logger as GunicornLogger

import app.utils.logging_config  # noqa: F401  (aplica o fuso dos logs)


@pytest.fixture
def record():
    rec = logging.LogRecord("teste", logging.INFO, "arquivo.py", 1, "mensagem", None, None)
    rec.created = datetime(2026, 12, 29, 19, 30, 15, tzinfo=timezone.utc).timestamp() + 0.25
    rec.msecs = 250
    return rec


def test_log_da_aplicacao(record):
    formatter = logging.Formatter("[%(asctime)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    assert formatter.format(record) == "[2026-12-29 16:30:15] mensagem"


def test_log_do_gunicorn(record):
    formatter = logging.Formatter(GunicornLogger.error_fmt, GunicornLogger.datefmt)
    assert formatter.format(record).startswith("[2026-12-29 16:30:15 -0300]")


@pytest.mark.parametrize("formatter_cls", [ColorFormatter, TaskFormatter])
def test_log_do_celery(record, formatter_cls):
    formatter = formatter_cls("[%(asctime)s: %(levelname)s] %(message)s", use_color=False)
    assert formatter.format(record) == "[2026-12-29 16:30:15,250: INFO] mensagem"


def test_fuso_do_processo_nao_muda(record):
    antes = (os.environ.get("TZ"), time.tzname, time.timezone)
    logging.Formatter("%(asctime)s").format(record)
    assert (os.environ.get("TZ"), time.tzname, time.timezone) == antes
