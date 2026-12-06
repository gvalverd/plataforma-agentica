"""Catálogo de modos de colaboración. Para añadir uno, crea una subclase de
`Modo` y regístrala con `registrar_modo`."""
from __future__ import annotations

from .base import ErrorModo, Modo, Resultado
from .coordinacion import Enjambre, Jerarquico, PlanEjecutar, Supervisor
from .coreografia import Coreografia
from .deliberacion import ChatGrupal, Debate, Pizarra, Reflexion, Votacion
from .escalado import Cascada
from .flujo import MapaReduce, Paralelo, Router, Secuencial, Unico

MODOS: dict[str, Modo] = {}


def registrar_modo(modo: Modo) -> None:
    MODOS[modo.nombre] = modo


for _cls in (Unico, Secuencial, Paralelo, Router, MapaReduce, Supervisor, Jerarquico, PlanEjecutar, Enjambre,
             Reflexion, Debate, Votacion, ChatGrupal, Pizarra, Coreografia, Cascada):
    registrar_modo(_cls())

__all__ = ["MODOS", "ErrorModo", "Modo", "Resultado", "registrar_modo"]
