# -*- coding: utf-8 -*-
"""Módulo de Formação Continuada."""
from app.continuing_education.routes import bp
from app.continuing_education.certificate_routes import certificate_bp

__all__ = ["bp", "certificate_bp"]
