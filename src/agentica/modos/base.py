"""Base de los modos de colaboración.

Un modo recibe el equipo (participantes + opciones) y una entrada, y orquesta
llamadas a `motor.participante(...)`, que ejecuta un agente o, si el
participante es otro equipo, su modo. Así cualquier modo se puede anidar en
otro (jerarquías, equipos de equipos).

Los roles de decisión (enrutador, supervisor, juez…) responden con salida
estructurada (JSON Schema), por eso deben ser agentes y no equipos.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..config import EquipoCfg, SistemaCfg
    from ..motor import Contexto, Motor


class ErrorModo(RuntimeError):
    pass


@dataclass
class Resultado:
    texto: str
    datos: Any = None
    traza: list[dict] = field(default_factory=list)
    transferencia: dict | None = None


def obj(props: dict[str, Any], requeridos: list[str] | None = None) -> dict:
    """Esquema de objeto compatible con salidas estructuradas estrictas."""
    return {"type": "object", "properties": props, "required": requeridos or list(props),
            "additionalProperties": False}


STR = {"type": "string"}
BOOL = {"type": "boolean"}


def enum(valores: list[str]) -> dict:
    return {"type": "string", "enum": list(valores)}


def bloque(traza: list[dict], campo: str = "texto") -> str:
    return "\n\n".join(f"### {t['agente']}\n{t[campo]}" for t in traza) or "(nada todavía)"


class Modo:
    nombre: str = ""
    titulo: str = ""
    descripcion: str = ""
    cuando: str = ""
    patron: str = ""                         # nombre habitual en la literatura
    opciones: dict[str, str] = {}
    roles_agente: tuple[str, ...] = ()       # opciones cuyo valor debe ser un agente
    roles_participante: tuple[str, ...] = () # opciones cuyo valor puede ser agente o equipo
    requeridos: tuple[str, ...] = ()
    min_participantes: int = 1
    solo_agentes: bool = False               # los participantes deben ser agentes

    def validar(self, eq: "EquipoCfg", cfg: "SistemaCfg") -> list[str]:
        err: list[str] = []
        if len(eq.agentes) < self.min_participantes:
            err.append(f"el modo {self.nombre} necesita al menos {self.min_participantes} participantes")
        for k in self.requeridos:
            if not eq.opciones.get(k):
                err.append(f"falta la opción '{k}' del modo {self.nombre}")
        for k in self.roles_agente:
            v = eq.opciones.get(k)
            if v and v not in cfg.agentes:
                err.append(f"opción '{k}': '{v}' debe ser un agente (decide con salida estructurada)")
        for k in self.roles_participante:
            v = eq.opciones.get(k)
            if v and v not in cfg.participantes():
                err.append(f"opción '{k}': '{v}' no existe")
        if self.solo_agentes:
            err += [f"'{p}' debe ser un agente en el modo {self.nombre}" for p in eq.agentes
                    if p in cfg.equipos]
        conocidas = set(self.opciones)
        err += [f"opción desconocida '{k}' para el modo {self.nombre}" for k in eq.opciones if k not in conocidas]
        return err + self.validar_extra(eq, cfg)

    def validar_extra(self, eq: "EquipoCfg", cfg: "SistemaCfg") -> list[str]:
        return []

    def participantes_extra(self, eq: "EquipoCfg") -> set[str]:
        return {eq.opciones[k] for k in (*self.roles_agente, *self.roles_participante) if eq.opciones.get(k)}

    def ficha(self) -> dict:
        return {"nombre": self.nombre, "titulo": self.titulo, "patron": self.patron,
                "descripcion": self.descripcion, "cuando": self.cuando, "opciones": self.opciones,
                "requeridos": list(self.requeridos), "min_participantes": self.min_participantes}

    async def ejecutar(self, motor: "Motor", ctx: "Contexto", nombre: str, eq: "EquipoCfg",
                       entrada: str) -> Resultado:
        raise NotImplementedError
