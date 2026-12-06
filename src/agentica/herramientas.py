"""Herramientas que pueden usar los agentes.

Las propias del proyecto se registran con el decorador `herramienta` en un
módulo que se declara en `modulos_herramientas` de la configuración:

    from agentica.herramientas import herramienta

    @herramienta("consultar_poliza", "Devuelve el estado de una póliza",
                 {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]})
    async def consultar_poliza(args, ctx):
        return {"id": args["id"], "estado": "vigente"}

La función recibe los argumentos y un `ContextoHerramienta` y puede ser
síncrona o asíncrona. Lo que devuelve se convierte a texto para el modelo.

Marca con `efectos=True` las que cambian algo fuera (pagos, altas, envíos): una
llamada idéntica dentro de la misma ejecución no se repite, se devuelve el
resultado anterior. Así un reintento o un escalado no duplican la acción.
"""
from __future__ import annotations

import ast
import datetime as dt
import inspect
import json
import operator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Awaitable, Callable
from urllib.parse import urlparse

import httpx

from .proveedores import EspecHerramienta

if TYPE_CHECKING:
    from .motor import Contexto


@dataclass
class ContextoHerramienta:
    ctx: "Contexto"
    agente: str

    @property
    def pizarra(self) -> dict:
        return self.ctx.pizarra

    async def emitir(self, tema: str, payload: dict) -> str:
        return await self.ctx.emitir(tema, payload, origen=f"agente:{self.agente}")


Funcion = Callable[[dict, ContextoHerramienta], Any | Awaitable[Any]]


@dataclass
class Herramienta:
    nombre: str
    descripcion: str
    esquema: dict
    funcion: Funcion
    efectos: bool = False          # cambia algo fuera: no se repite dentro de una ejecución
    registra_hecho: bool = True    # las de coordinación (transferir, consultar) no son hechos

    def espec(self) -> EspecHerramienta:
        return EspecHerramienta(self.nombre, self.descripcion, self.esquema)

    async def ejecutar(self, args: dict, ctx: ContextoHerramienta) -> str:
        r = self.funcion(args, ctx)
        if inspect.isawaitable(r):
            r = await r
        return r if isinstance(r, str) else json.dumps(r, ensure_ascii=False, default=str)


REGISTRO: dict[str, Herramienta] = {}


def herramienta(nombre: str, descripcion: str, esquema: dict | None = None, *,
                efectos: bool = False) -> Callable[[Funcion], Funcion]:
    def deco(fn: Funcion) -> Funcion:
        REGISTRO[nombre] = Herramienta(nombre, descripcion,
                                       esquema or {"type": "object", "properties": {}}, fn, efectos=efectos)
        return fn
    return deco


def _obj(props: dict, requeridos: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": requeridos}


# -- herramientas integradas -------------------------------------------------

@herramienta("emitir_evento", "Publica un evento en el bus para que otros agentes, equipos o servicios reaccionen.",
             _obj({"tema": {"type": "string", "description": "p. ej. pedidos.revisado"},
                   "payload": {"type": "object", "description": "Datos del evento"}}, ["tema", "payload"]),
             efectos=True)
async def _emitir_evento(args: dict, c: ContextoHerramienta) -> str:
    ident = await c.emitir(args["tema"], args.get("payload") or {})
    return f"Evento {ident} publicado en {args['tema']}"


@herramienta("leer_pizarra", "Lee la pizarra compartida del equipo: lo que han aportado los demás agentes.")
def _leer_pizarra(args: dict, c: ContextoHerramienta) -> Any:
    return c.pizarra or "La pizarra está vacía."


@herramienta("escribir_pizarra", "Guarda una aportación en la pizarra compartida para el resto del equipo.",
             _obj({"clave": {"type": "string"}, "valor": {"type": "string"}}, ["clave", "valor"]))
def _escribir_pizarra(args: dict, c: ContextoHerramienta) -> str:
    c.pizarra[args["clave"]] = {"valor": args["valor"], "autor": c.agente}
    return f"Guardado en la pizarra: {args['clave']}"


@herramienta("fecha_actual", "Devuelve la fecha y hora actuales (ISO 8601).")
def _fecha_actual(args: dict, c: ContextoHerramienta) -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod, ast.USub: operator.neg, ast.FloorDiv: operator.floordiv}


def _evaluar(nodo: ast.AST) -> float:
    if isinstance(nodo, ast.Constant) and isinstance(nodo.value, (int, float)):
        return nodo.value
    if isinstance(nodo, ast.BinOp) and type(nodo.op) in _OPS:
        return _OPS[type(nodo.op)](_evaluar(nodo.left), _evaluar(nodo.right))
    if isinstance(nodo, ast.UnaryOp) and type(nodo.op) in _OPS:
        return _OPS[type(nodo.op)](_evaluar(nodo.operand))
    raise ValueError("Solo se admiten números y + - * / // % **")


@herramienta("calcular", "Evalúa una expresión aritmética exacta.",
             _obj({"expresion": {"type": "string"}}, ["expresion"]))
def _calcular(args: dict, c: ContextoHerramienta) -> str:
    return str(_evaluar(ast.parse(args["expresion"], mode="eval").body))


@herramienta("http_get", "Descarga una URL de un dominio autorizado y devuelve su texto (máx. 20 000 caracteres).",
             _obj({"url": {"type": "string"}}, ["url"]))
async def _http_get(args: dict, c: ContextoHerramienta) -> str:
    dominio = urlparse(args["url"]).hostname or ""
    permitidos = c.ctx.motor.config.gobernanza.dominios_http_permitidos
    if not any(dominio == d or dominio.endswith("." + d) for d in permitidos):
        raise PermissionError(f"Dominio no autorizado: {dominio}")
    async with httpx.AsyncClient(timeout=30, follow_redirects=False) as cli:
        r = await cli.get(args["url"])
    return f"HTTP {r.status_code}\n{r.text[:20_000]}"


def herramienta_transferencia(destinos: list[str]) -> Herramienta:
    """Herramienta que el modo enjambre inyecta para ceder el control a otro agente."""
    def _f(args: dict, c: ContextoHerramienta) -> str:
        return f"Transferencia a {args['agente']} registrada"
    return Herramienta("transferir_a", "Cede la conversación a otro agente más adecuado para continuar.",
                       _obj({"agente": {"type": "string", "enum": destinos},
                             "motivo": {"type": "string"}}, ["agente", "motivo"]), _f, registra_hecho=False)
