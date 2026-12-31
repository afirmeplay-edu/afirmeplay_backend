# -*- coding: utf-8 -*-
"""Worker gthread que fecha as conexões da sala online ao desligar."""
import sys

from gunicorn.workers.gthread import ThreadWorker


class Worker(ThreadWorker):
    def handle_exit(self, sig, frame):
        super().handle_exit(sig, frame)
        tempo_real = sys.modules.get("app.ao_vivo.tempo_real")
        if tempo_real is not None:
            tempo_real.central.desligando = True
