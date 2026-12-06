"""Coordinación entre ejecuciones simultáneas sin orquestador.

- `LimitadorCuota`: tokens por minuto de un modelo compartidos por todas las
  ejecuciones del motor. Modela la cuota del proveedor (o la que fije la
  empresa) para que un uso intensivo del modelo caro se note como espera.
- Las claves de efectos únicos (`clave_efecto`) identifican una acción con
  efectos entre ejecuciones distintas; el motor las guarda en el almacén.

Ver docs/comunicacion-agentes.md, sección «Ejecuciones que comparten algo».
"""
from __future__ import annotations

import asyncio
import time
from collections import deque


class LimitadorCuota:
    """Ventana deslizante de 60 s. Cada llamada reserva una estimación al entrar
    (la media de las anteriores) y la corrige con el consumo real al salir, para
    que muchas llamadas simultáneas no entren a la vez con la cuota casi agotada."""

    def __init__(self, tokens_minuto: int, ventana_s: float = 60.0):
        self.limite = tokens_minuto
        self.ventana = ventana_s
        self._registros: deque[list[float]] = deque()   # [instante, tokens]
        self._medias: deque[int] = deque(maxlen=50)
        self._lock = asyncio.Lock()

    def _usado(self, ahora: float) -> float:
        while self._registros and self._registros[0][0] < ahora - self.ventana:
            self._registros.popleft()
        return sum(r[1] for r in self._registros)

    def estimacion(self) -> int:
        return int(sum(self._medias) / len(self._medias)) if self._medias else 2000

    async def admitir(self) -> tuple[list[float], float]:
        """Espera hasta que quepa la estimación; devuelve la reserva y los segundos de espera."""
        t0 = time.monotonic()
        while True:
            async with self._lock:
                ahora = time.monotonic()
                est = self.estimacion()
                usado = self._usado(ahora)
                if usado == 0 or usado + est <= self.limite:
                    reserva = [ahora, float(est)]
                    self._registros.append(reserva)
                    return reserva, ahora - t0
            await asyncio.sleep(0.25)

    def consumir(self, reserva: list[float], tokens: int) -> None:
        reserva[0] = time.monotonic()
        reserva[1] = float(tokens)
        self._medias.append(tokens)


def _normal(v: object) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v if v is not None else "").strip().upper()


def clave_efecto(herramienta: str, campos: list[str], argumentos: dict) -> str:
    """45 y 45.0, o «p-1001» y «P-1001 », dan la misma clave."""
    return herramienta + "|" + "|".join(_normal(argumentos.get(k)) for k in campos)
