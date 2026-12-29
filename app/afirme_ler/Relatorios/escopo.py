# -*- coding: utf-8 -*-
"""Filtros e escopo por perfil dos relatórios do Afirme Alfabetização."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, Mapping, Optional
from uuid import UUID

from app.permissions.roles import Roles
from app.permissions.utils import get_manager_school, get_teacher_classes

RELATORIOS_ROLES = (
    Roles.ADMIN,
    Roles.TECADM,
    Roles.DIRETOR,
    Roles.COORDENADOR,
    Roles.PROFESSOR,
)

FONTE_FLUENCIA = "fluencia"
FONTE_ICA = "ica"
FONTES = (FONTE_FLUENCIA, FONTE_ICA)

ESCOPO_MUNICIPIO = "municipio"
ESCOPO_ESCOLA = "escola"
ESCOPO_TURMA = "turma"


def _texto(filtros: Mapping[str, Any], chave: str) -> Optional[str]:
    valor = filtros.get(chave)
    if valor is None:
        return None
    texto = str(valor).strip()
    return texto or None


def normalizar_id(valor: Any) -> Optional[str]:
    if valor is None:
        return None
    texto = str(valor).strip()
    if not texto:
        return None
    try:
        return str(UUID(texto))
    except ValueError:
        return texto


@dataclass(frozen=True)
class FiltrosRelatorio:
    fonte: str
    avaliacao_id: Optional[str] = None
    escola_id: Optional[str] = None
    serie_id: Optional[str] = None
    turma_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Optional[str]]:
        return {
            "fonte": self.fonte,
            "avaliacaoId": self.avaliacao_id,
            "escolaId": self.escola_id,
            "serieId": self.serie_id,
            "turmaId": self.turma_id,
        }


def ler_filtros(args: Optional[Mapping[str, Any]]) -> FiltrosRelatorio:
    args = args or {}
    fonte = (_texto(args, "fonte") or "").lower()
    if not fonte:
        raise ValueError("fonte é obrigatória. Valores permitidos: fluencia, ica.")
    if fonte not in FONTES:
        raise ValueError("fonte inválida. Valores permitidos: fluencia, ica.")
    return FiltrosRelatorio(
        fonte=fonte,
        avaliacao_id=_texto(args, "avaliacaoId"),
        escola_id=normalizar_id(_texto(args, "escolaId")),
        serie_id=normalizar_id(_texto(args, "serieId")),
        turma_id=normalizar_id(_texto(args, "turmaId")),
    )


@dataclass(frozen=True)
class EscopoUsuario:
    nivel: str
    escola_id: Optional[str] = None
    turma_ids: FrozenSet[str] = field(default_factory=frozenset)

    @property
    def municipio_inteiro(self) -> bool:
        return self.nivel == ESCOPO_MUNICIPIO

    def permite(self, escola_id: Any, turma_id: Any) -> bool:
        if self.nivel == ESCOPO_MUNICIPIO:
            return True
        if self.nivel == ESCOPO_ESCOLA:
            return bool(self.escola_id) and normalizar_id(escola_id) == self.escola_id
        return normalizar_id(turma_id) in self.turma_ids

    def to_dict(self) -> Dict[str, Any]:
        return {"nivel": self.nivel, "escolaId": self.escola_id}


def resolver_escopo(user: Dict[str, Any]) -> EscopoUsuario:
    role = Roles.normalize(user.get("role", ""))
    user_id = user.get("id") or user.get("user_id")
    if role in (Roles.ADMIN, Roles.TECADM):
        return EscopoUsuario(nivel=ESCOPO_MUNICIPIO)
    if role in (Roles.DIRETOR, Roles.COORDENADOR):
        escola_id = get_manager_school(user_id) if user_id else None
        return EscopoUsuario(nivel=ESCOPO_ESCOLA, escola_id=normalizar_id(escola_id))
    if role == Roles.PROFESSOR:
        turmas = (get_teacher_classes(user_id) or []) if user_id else []
        return EscopoUsuario(
            nivel=ESCOPO_TURMA,
            turma_ids=frozenset(tid for tid in map(normalizar_id, turmas) if tid),
        )
    raise PermissionError("Perfil sem acesso aos relatórios.")


def turma_no_recorte(
    escopo: EscopoUsuario,
    filtros: FiltrosRelatorio,
    escola_id: Any,
    serie_id: Any,
    turma_id: Any,
) -> bool:
    """Filtro fora do escopo resulta em recorte vazio, como em _apply_permission_roster."""
    if not escopo.permite(escola_id, turma_id):
        return False
    if filtros.escola_id and normalizar_id(escola_id) != filtros.escola_id:
        return False
    if filtros.serie_id and normalizar_id(serie_id) != filtros.serie_id:
        return False
    if filtros.turma_id and normalizar_id(turma_id) != filtros.turma_id:
        return False
    return True
