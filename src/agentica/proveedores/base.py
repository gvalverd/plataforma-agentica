"""Contrato común de los proveedores de modelos.

Cada proveedor guarda la conversación en su formato nativo (así no se pierde
nada al devolverla al modelo, p. ej. los bloques de razonamiento de Claude) y
expone tres operaciones: dar un paso, añadir resultados de herramientas y
añadir un mensaje del usuario. El bucle de agente es común y vive en
`agentica.agente`, donde la gobernanza intercepta cada paso.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal

Fin = Literal["fin", "herramientas", "limite", "rechazo", "pausa"]


@dataclass
class EspecHerramienta:
    nombre: str
    descripcion: str
    esquema: dict[str, Any]


@dataclass
class LlamadaHerramienta:
    id: str
    nombre: str
    argumentos: dict[str, Any]


@dataclass
class ResultadoHerramienta:
    id: str
    contenido: str
    es_error: bool = False


@dataclass
class Uso:
    entrada: int = 0
    salida: int = 0
    cache_lectura: int = 0


@dataclass
class Paso:
    texto: str
    llamadas: list[LlamadaHerramienta]
    fin: Fin
    uso: Uso
    modelo: str
    datos: Any = None          # JSON ya validado cuando se pidió un esquema
    detalle: str = ""          # p. ej. categoría del rechazo
    reintentos: list[str] = field(default_factory=list)  # motivo de cada reintento (red, 429, 5xx…)


@dataclass
class Conversacion:
    sistema: str
    mensajes: list[Any] = field(default_factory=list)


class ErrorProveedor(RuntimeError):
    pass


class Proveedor(ABC):
    """Interfaz que implementa cada proveedor. Las llamadas son síncronas;
    el motor las ejecuta en hilos para no bloquear el bucle de eventos."""

    def nueva_conversacion(self, sistema: str, mensaje: str) -> Conversacion:
        conv = Conversacion(sistema=sistema)
        self.anadir_usuario(conv, mensaje)
        return conv

    @abstractmethod
    def anadir_usuario(self, conv: Conversacion, texto: str) -> None: ...

    @abstractmethod
    def anadir_resultados(self, conv: Conversacion, resultados: list[ResultadoHerramienta]) -> None: ...

    @abstractmethod
    def paso(self, conv: Conversacion, modelo: str, herramientas: list[EspecHerramienta], *,
             max_tokens: int, esfuerzo: str | None, esquema: dict | None, agente: str) -> Paso: ...
