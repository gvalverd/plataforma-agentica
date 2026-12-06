"""Monitorización y control de costes.

- `Observador`: canal interno de actividad del sistema (`sistema.*`). Alimenta
  el panel web en vivo (SSE), las notificaciones y los avisos de presupuesto.
- `Tracer`: trazas jerárquicas ejecución → equipo → agente → llamada al modelo
  / herramienta, con tokens, coste y latencia. Se guardan en el almacén.
- `Precios`: coste por modelo (USD por millón de tokens), ampliable por config.
- `metricas_prometheus`: exposición en formato texto para Prometheus/Grafana,
  CloudWatch, Azure Monitor o Cloud Monitoring (vía sus agentes de scraping).
"""
from __future__ import annotations

import asyncio
import contextvars
import inspect
import logging
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Callable

from .almacen import Almacen
from .proveedores import Uso

log = logging.getLogger("agentica")

SPAN_ACTUAL: contextvars.ContextVar[str | None] = contextvars.ContextVar("span_actual", default=None)

# USD por millón de tokens (entrada, salida). Tarifas de la API de Anthropic;
# en Bedrock y Vertex el precio lo fija cada nube: sobrescríbelo en `precios`.
PRECIOS_BASE: dict[str, tuple[float, float]] = {
    "claude-fable-5-2": (8.0, 40.0),
    "claude-fable-5-1": (10.0, 50.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.0, 5.0),
}


class Precios:
    def __init__(self, extra: dict[str, tuple[float, float]] | None = None):
        self.tabla = {**PRECIOS_BASE, **(extra or {})}
        self.desconocidos: set[str] = set()

    def coste(self, modelo: str, uso: Uso) -> float:
        # Bedrock antepone «anthropic.» y los endpoints de Databricks «databricks-».
        clave = modelo.removeprefix("anthropic.").removeprefix("databricks-")
        precio = self.tabla.get(modelo) or self.tabla.get(clave)
        if precio is None:
            self.desconocidos.add(modelo)
            return 0.0
        pin, pout = precio
        return (uso.entrada * pin + uso.salida * pout + uso.cache_lectura * pin * 0.1) / 1_000_000


class Observador:
    """Pub/sub en proceso para la actividad del sistema."""

    def __init__(self, historial: int = 500):
        self._subs: list[Callable[[dict], Any]] = []
        self.recientes: deque[dict] = deque(maxlen=historial)

    def suscribir(self, fn: Callable[[dict], Any]) -> Callable[[], None]:
        self._subs.append(fn)
        return lambda: self._subs.remove(fn) if fn in self._subs else None

    def publicar(self, tipo: str, **datos: Any) -> dict:
        msg = {"tipo": tipo, "ts": time.time(), **datos}
        self.recientes.append(msg)
        for fn in list(self._subs):
            try:
                r = fn(msg)
                if inspect.isawaitable(r):
                    asyncio.ensure_future(r)
            except Exception:  # un suscriptor roto no debe parar el sistema
                log.exception("Fallo en un suscriptor del observador")
        return msg


@dataclass
class Span:
    id: str
    tipo: str
    nombre: str
    tokens_entrada: int = 0
    tokens_salida: int = 0
    coste: float = 0.0
    modelo: str | None = None
    datos: dict = field(default_factory=dict)


class Tracer:
    def __init__(self, almacen: Almacen, observador: Observador):
        self.almacen = almacen
        self.obs = observador

    @asynccontextmanager
    async def span(self, ejecucion_id: str, tipo: str, nombre: str, datos: dict | None = None) -> AsyncIterator[Span]:
        padre = SPAN_ACTUAL.get()
        sid = self.almacen.abrir_span(ejecucion_id, padre, tipo, nombre, datos)
        sp = Span(id=sid, tipo=tipo, nombre=nombre, datos=dict(datos or {}))
        token = SPAN_ACTUAL.set(sid)
        self.obs.publicar("sistema.span.abierto", ejecucion=ejecucion_id, span=sid, padre=padre, tipo_span=tipo,
                          nombre=nombre)
        estado = "ok"
        try:
            yield sp
        except asyncio.CancelledError:
            estado = "cancelado"
            raise
        except BaseException as e:
            estado = "error"
            sp.datos["error"] = f"{type(e).__name__}: {e}"
            raise
        finally:
            SPAN_ACTUAL.reset(token)
            self.almacen.cerrar_span(sid, estado, tokens_entrada=sp.tokens_entrada, tokens_salida=sp.tokens_salida,
                                     coste=sp.coste, modelo=sp.modelo, datos=sp.datos or None)
            self.obs.publicar("sistema.span.cerrado", ejecucion=ejecucion_id, span=sid, tipo_span=tipo,
                              nombre=nombre, estado=estado, coste=sp.coste,
                              tokens=sp.tokens_entrada + sp.tokens_salida)


def metricas_prometheus(almacen: Almacen, en_curso: int, pausado: bool) -> str:
    m = almacen.resumen_metricas()
    lineas = [
        "# HELP agentica_ejecuciones Ejecuciones por estado",
        "# TYPE agentica_ejecuciones gauge",
        *[f'agentica_ejecuciones{{estado="{k}"}} {v}' for k, v in m["ejecuciones"].items()],
        "# HELP agentica_eventos Eventos por estado",
        "# TYPE agentica_eventos gauge",
        *[f'agentica_eventos{{estado="{k}"}} {v}' for k, v in m["eventos"].items()],
        "# TYPE agentica_tokens_total counter",
        f'agentica_tokens_total{{sentido="entrada"}} {m["tokens_entrada"]}',
        f'agentica_tokens_total{{sentido="salida"}} {m["tokens_salida"]}',
        "# TYPE agentica_coste_usd_total counter",
        f"agentica_coste_usd_total {m['coste']:.6f}",
        "# TYPE agentica_latencia_media_segundos gauge",
        *[f'agentica_latencia_media_segundos{{tipo="{k}"}} {media or 0:.4f}'
          for k, (_, media) in m["latencias"].items()],
        "# TYPE agentica_aprobaciones_pendientes gauge",
        f"agentica_aprobaciones_pendientes {m['aprobaciones_pendientes']}",
        "# TYPE agentica_en_curso gauge",
        f"agentica_en_curso {en_curso}",
        "# TYPE agentica_pausado gauge",
        f"agentica_pausado {int(pausado)}",
    ]
    return "\n".join(lineas) + "\n"
