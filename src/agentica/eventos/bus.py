"""Buses de eventos intercambiables.

Todos garantizan entrega «al menos una vez»; la idempotencia la pone el
disparador (cada evento se reclama una sola vez en el almacén).

- `memoria`: cola en proceso. Para pruebas y demos.
- `sqlite`: el propio almacén hace de cola duradera (sobrevive a reinicios y
  sirve para varias instancias en el mismo disco). Por defecto.
- `redis`, `sqs`, `eventbridge`, `pubsub`, `servicebus`: en `eventos.nube`.
"""
from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from .modelo import Evento

if TYPE_CHECKING:
    from ..almacen import Almacen
    from ..config import BusCfg

log = logging.getLogger("agentica.eventos")

Despachador = Callable[..., Awaitable[None]]


class Bus(ABC):
    tipo = ""
    #: True si el bus lee del almacén y no necesita que se le entregue el evento
    usa_almacen = False

    @abstractmethod
    async def publicar(self, ev: Evento) -> None: ...

    @abstractmethod
    async def iniciar(self, despachar: Despachador) -> None: ...

    @abstractmethod
    async def detener(self) -> None: ...


class BusMemoria(Bus):
    tipo = "memoria"

    def __init__(self, concurrencia: int = 8):
        self.cola: asyncio.Queue[Evento] = asyncio.Queue()
        self.concurrencia = concurrencia
        self._tarea: asyncio.Task | None = None
        self._en_vuelo: set[asyncio.Task] = set()

    async def publicar(self, ev: Evento) -> None:
        await self.cola.put(ev)

    async def iniciar(self, despachar: Despachador) -> None:
        sem = asyncio.Semaphore(self.concurrencia)

        async def uno(ev: Evento) -> None:
            try:
                await despachar(ev)
            except Exception:
                log.exception("Error despachando %s", ev.id)
            finally:
                sem.release()

        async def bucle() -> None:
            while True:
                ev = await self.cola.get()
                await sem.acquire()
                t = asyncio.create_task(uno(ev))
                self._en_vuelo.add(t)
                t.add_done_callback(self._en_vuelo.discard)

        self._tarea = asyncio.create_task(bucle())

    async def detener(self) -> None:
        for t in [self._tarea, *self._en_vuelo]:
            if t:
                t.cancel()


class BusSQLite(Bus):
    tipo = "sqlite"
    usa_almacen = True

    def __init__(self, almacen: "Almacen", intervalo: float = 0.5, concurrencia: int = 8):
        self.almacen = almacen
        self.intervalo = intervalo
        self.concurrencia = concurrencia
        self._tarea: asyncio.Task | None = None
        self._en_vuelo: set[asyncio.Task] = set()
        self._aviso = asyncio.Event()

    async def publicar(self, ev: Evento) -> None:
        self._aviso.set()  # el evento ya está en el almacén como 'pendiente'

    async def iniciar(self, despachar: Despachador) -> None:
        # Tras una caída, lo que quedó a medias vuelve a la cola.
        self.almacen.liberar_procesando()
        sem = asyncio.Semaphore(self.concurrencia)

        async def uno(fila: dict) -> None:
            try:
                await despachar(Evento.desde_dict(fila), reclamado=True)
            except Exception:
                log.exception("Error despachando %s", fila["id"])
                self.almacen.marcar_evento(fila["id"], "error", error="fallo interno del despachador")
            finally:
                sem.release()

        async def bucle() -> None:
            while True:
                libres = self.concurrencia - len(self._en_vuelo)
                filas = self.almacen.reclamar_eventos(max(libres, 0)) if libres > 0 else []
                for f in filas:
                    await sem.acquire()
                    t = asyncio.create_task(uno(f))
                    self._en_vuelo.add(t)
                    t.add_done_callback(self._en_vuelo.discard)
                if not filas:
                    self._aviso.clear()
                    try:
                        await asyncio.wait_for(self._aviso.wait(), self.intervalo)
                    except asyncio.TimeoutError:
                        pass

        self._tarea = asyncio.create_task(bucle())

    async def detener(self) -> None:
        for t in [self._tarea, *self._en_vuelo]:
            if t:
                t.cancel()


class BusSondeo(Bus):
    """Base de los buses externos: un hilo recibe mensajes, se despachan en
    paralelo (con límite) y se confirman solo si el despachador termina."""

    def __init__(self, concurrencia: int = 4, espera_s: int = 10):
        self.concurrencia = concurrencia
        self.espera_s = espera_s
        self._tarea: asyncio.Task | None = None
        self._en_vuelo: set[asyncio.Task] = set()

    # Las subclases implementan estos tres (bloqueantes, se llaman en un hilo).
    def _recibir(self) -> list[Any]:
        raise NotImplementedError

    def _a_evento(self, mensaje: Any) -> Evento:
        raise NotImplementedError

    def _confirmar(self, mensaje: Any) -> None:
        raise NotImplementedError

    def _preparar(self) -> None:
        """Se llama una vez al iniciar (crear grupos, receptores…)."""

    async def iniciar(self, despachar: Despachador) -> None:
        await asyncio.to_thread(self._preparar)
        sem = asyncio.Semaphore(self.concurrencia)

        async def uno(m: Any) -> None:
            try:
                ev = self._a_evento(m)
                await despachar(ev)
                await asyncio.to_thread(self._confirmar, m)
            except ValueError:
                log.warning("Mensaje no reconocido; se descarta: %r", m)
                await asyncio.to_thread(self._confirmar, m)
            except Exception:
                log.exception("Error procesando un mensaje; se reentregará")
            finally:
                sem.release()

        async def bucle() -> None:
            while True:
                try:
                    mensajes = await asyncio.to_thread(self._recibir)
                except Exception:
                    log.exception("Error recibiendo de %s", self.tipo)
                    await asyncio.sleep(5)
                    continue
                for m in mensajes:
                    await sem.acquire()
                    t = asyncio.create_task(uno(m))
                    self._en_vuelo.add(t)
                    t.add_done_callback(self._en_vuelo.discard)
                if not mensajes:
                    await asyncio.sleep(0.2)

        self._tarea = asyncio.create_task(bucle())

    async def detener(self) -> None:
        for t in [self._tarea, *self._en_vuelo]:
            if t:
                t.cancel()


def crear_bus(cfg: "BusCfg", almacen: "Almacen") -> Bus:
    o = dict(cfg.opciones)
    if cfg.tipo == "memoria":
        return BusMemoria(**o)
    if cfg.tipo == "sqlite":
        return BusSQLite(almacen, **o)
    from . import nube
    clases = {"redis": nube.BusRedis, "sqs": nube.BusSQS, "eventbridge": nube.BusEventBridge,
              "pubsub": nube.BusPubSub, "servicebus": nube.BusServiceBus}
    return clases[cfg.tipo](**o)
