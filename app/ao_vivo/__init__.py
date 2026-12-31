# -*- coding: utf-8 -*-
"""AfirmePlay Ao Vivo: pacote para jogar sem internet, recebimento dos resultados e jogos online."""
from app.ao_vivo.routes import bp
from app.ao_vivo.tempo_real import PREFIXO as PREFIXO_SALA
from app.ao_vivo.tempo_real import bp as sala_bp

__all__ = ["bp", "sala_bp", "PREFIXO_SALA"]
