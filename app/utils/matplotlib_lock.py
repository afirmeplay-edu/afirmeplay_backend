# -*- coding: utf-8 -*-
"""Serializa o uso do pyplot, que não é seguro com várias threads no mesmo processo."""
import functools
import threading

_trava = threading.RLock()


def matplotlib_serializado(funcao):
    @functools.wraps(funcao)
    def executar(*args, **kwargs):
        with _trava:
            return funcao(*args, **kwargs)
    return executar
