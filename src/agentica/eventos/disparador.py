"""Disparador: convierte eventos en ejecuciones según las suscripciones.

Por cada evento: lo reclama una sola vez (idempotencia), busca las
suscripciones cuyo tema y filtro encajan, ejecuta el agente o equipo con la
entrada renderizada, reintenta con espera exponencial los fallos que no son
de gobernanza y, si se pide, publica el resultado como un evento nuevo
(encadenado por `causa` y `correlacion`). Lo que agota los reintentos pasa a
`muerto` (cola de mensajes muertos), visible y reintentable desde el panel.
"""
from __future__ import annotations

import asyncio
import json
import re
from fnmatch import fnmatch
from typing import TYPE_CHECKING, Any

from ..config import SuscripcionCfg
from ..gobernanza import ErrorGobernanza
from .modelo import Evento

if TYPE_CHECKING:
    from ..motor import Motor

_VAR = re.compile(r"\{(payload|tema|origen|id|correlacion)((?:\.[\w-]+)*)\}")


def _ruta(d: Any, ruta: str) -> Any:
    for parte in [p for p in ruta.split(".") if p]:
        if isinstance(d, dict):
            d = d.get(parte)
        elif isinstance(d, list) and parte.isdigit() and int(parte) < len(d):
            d = d[int(parte)]
        else:
            return None
    return d


def renderizar(plantilla: str, ev: Evento) -> str:
    def sustituir(m: re.Match) -> str:
        base = ev.payload if m.group(1) == "payload" else getattr(ev, m.group(1))
        v = _ruta(base, m.group(2))
        if v is None:
            return ""
        return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, indent=1)
    return _VAR.sub(sustituir, plantilla)


def encaja(s: SuscripcionCfg, ev: Evento) -> bool:
    return fnmatch(ev.tema, s.tema) and all(_ruta(ev.payload, k) == v for k, v in s.filtro.items())


class Disparador:
    def __init__(self, motor: "Motor"):
        self.motor = motor

    async def despachar(self, ev: Evento, reclamado: bool = False) -> None:
        alm = self.motor.almacen
        if not reclamado:
            if not alm.guardar_evento(ev.a_dict(), estado="procesando") and not alm.reclamar_evento(ev.id):
                return  # duplicado: ya se procesa o se procesó
        subs = [s for s in self.motor.config.eventos.suscripciones if encaja(s, ev)]
        if not subs:
            alm.marcar_evento(ev.id, "sin_suscriptor")
            return
        resultados = await asyncio.gather(*(self._atender(ev, s) for s in subs), return_exceptions=True)
        errores = [f"{type(e).__name__}: {e}" if isinstance(e, BaseException) else e for e in resultados if e]
        if errores:
            alm.marcar_evento(ev.id, "muerto", error="; ".join(errores)[:2000])
            self.motor.obs.publicar("sistema.evento.muerto", evento=ev.id, tema=ev.tema, error=errores[0])
        else:
            alm.marcar_evento(ev.id, "hecho")
            self.motor.obs.publicar("sistema.evento.procesado", evento=ev.id, tema=ev.tema)

    async def _atender(self, ev: Evento, s: SuscripcionCfg) -> str | None:
        entrada = renderizar(s.entrada, ev)
        espera = self.motor.config.eventos.espera_reintento_s
        error = "sin intentos"
        for intento in range(s.reintentos + 1):
            self.motor.almacen.marcar_evento(ev.id, "procesando", sumar_intento=True)
            try:
                r = await self.motor.ejecutar(s.equipo, entrada, origen=f"evento:{ev.tema}", evento=ev.a_dict(),
                                              correlacion=ev.correlacion, actor=ev.origen)
            except ErrorGobernanza as e:
                return f"{s.equipo}: {e}"
            if r["estado"] == "completada":
                if s.publicar_resultado_en:
                    try:
                        await self.motor.emitir(
                            s.publicar_resultado_en,
                            {"resultado": r["salida"], "datos": r["datos"], "ejecucion": r["id"],
                             "evento_origen": ev.id},
                            origen=f"equipo:{s.equipo}", causa=ev.a_dict(), correlacion=r["correlacion"])
                    except ErrorGobernanza as e:
                        return f"{s.equipo}: resultado no publicado en {s.publicar_resultado_en}: {e}"
                return None
            error = f"{s.equipo}: {r['error']}"
            if (r["error"] or "").startswith("Gobernanza"):
                return error
            if intento < s.reintentos:
                await asyncio.sleep(espera * (2 ** intento))
        return error
