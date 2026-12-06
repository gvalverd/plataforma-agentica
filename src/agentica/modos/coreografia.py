"""Coreografía por eventos dentro de un equipo.

No hay coordinador: cada participante se suscribe a temas y reacciona a los
eventos que llegan, publicando otros con la herramienta `emitir_evento`. La
ejecución termina al llegar el tema final. Los eventos quedan registrados en el
almacén (estado `interno`) con la ejecución como correlación.

Para coreografías entre ejecuciones, sistemas o servicios externos, usa las
`suscripciones` del bus de eventos (ver `agentica.eventos`).
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections import deque
from fnmatch import fnmatch

from .base import ErrorModo, Modo, Resultado


class Coreografia(Modo):
    nombre = "coreografia"
    titulo = "Coreografía por eventos"
    patron = "Event-driven choreography / pub-sub"
    descripcion = ("Los participantes reaccionan a temas (campo 'escucha' de cada agente u opción 'escucha') y "
                   "publican eventos con 'emitir_evento'. Empieza con 'tema_inicial' y termina al publicarse "
                   "'tema_final'.")
    cuando = "Procesos reactivos y desacoplados: cada paso lo dispara un hecho, no un orquestador."
    opciones = {"tema_inicial": "tema del primer evento (inicio)", "tema_final": "tema que cierra (fin)",
                "max_eventos": "eventos máximos por ejecución (30)",
                "escucha": "mapa participante → lista de temas (sustituye al 'escucha' del agente)"}

    def _escucha(self, eq, cfg) -> dict[str, list[str]]:
        o = eq.opciones.get("escucha") or {}
        return {p: list(o.get(p) or (cfg.agentes[p].escucha if p in cfg.agentes else [])) for p in eq.agentes}

    def validar_extra(self, eq, cfg):
        err = [f"'{p}' no escucha ningún tema" for p, t in self._escucha(eq, cfg).items() if not t]
        err += [f"el agente '{p}' necesita la herramienta emitir_evento" for p in eq.agentes
                if p in cfg.agentes and "emitir_evento" not in cfg.agentes[p].herramientas]
        return err

    async def ejecutar(self, motor, ctx, nombre, eq, entrada):
        o = eq.opciones
        inicial, final_tema = o.get("tema_inicial", "inicio"), o.get("tema_final", "fin")
        escucha = self._escucha(eq, motor.config)
        cola: deque[tuple[str, dict, str]] = deque([(inicial, {"entrada": entrada}, f"equipo:{nombre}")])
        traza: list[dict] = []
        procesados = 0
        final: dict | None = None
        anterior = ctx.emisor

        async def emisor(tema: str, payload: dict, origen: str) -> str:
            ident = uuid.uuid4().hex
            cola.append((tema, payload, origen))
            motor.almacen.guardar_evento({"id": ident, "tema": tema, "payload": payload, "origen": origen,
                                          "correlacion": ctx.id, "creado": time.time()}, estado="interno")
            motor.obs.publicar("sistema.evento.publicado", evento=ident, tema=tema, origen=origen, interno=True,
                               ejecucion=ctx.id)
            return ident

        ctx.emisor = emisor
        try:
            while cola:
                if procesados >= int(o.get("max_eventos", 30)):
                    raise ErrorModo("Se superó el máximo de eventos de la coreografía")
                tema, payload, origen = cola.popleft()
                procesados += 1
                traza.append({"agente": f"evento {tema}", "texto": f"de {origen}: "
                              f"{json.dumps(payload, ensure_ascii=False)[:500]}"})
                if fnmatch(tema, final_tema):
                    final = payload
                    break
                oyentes = [p for p in eq.agentes if any(fnmatch(tema, t) for t in escucha[p])]
                rs = await asyncio.gather(*(motor.participante(
                    ctx, p, f"Ha llegado el evento «{tema}» (de {origen}):\n"
                            f"{json.dumps(payload, ensure_ascii=False, indent=1)}\n\nTarea general del equipo:\n"
                            f"{entrada}\n\nHaz tu parte y publica con emitir_evento lo que produzcas. Cuando el "
                            f"trabajo esté terminado, publica «{final_tema}» con el resultado en el campo "
                            f"'resultado'.") for p in oyentes))
                traza += [{"agente": p, "texto": r.texto} for p, r in zip(oyentes, rs)]
        finally:
            ctx.emisor = anterior
        if final is None:
            ultimo = next((t["texto"] for t in reversed(traza) if not t["agente"].startswith("evento ")), "")
            return Resultado(ultimo, {"completo": False, "eventos": procesados}, traza)
        texto = final.get("resultado") if isinstance(final.get("resultado"), str) else json.dumps(final,
                                                                                               ensure_ascii=False)
        return Resultado(texto, {"completo": True, "eventos": procesados, "final": final}, traza)
