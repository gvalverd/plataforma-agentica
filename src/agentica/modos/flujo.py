"""Modos de flujo: el código decide el orden (único, secuencial, paralelo,
mapa-reduce) o un agente elige un único destino (router)."""
from __future__ import annotations

import asyncio
import json

from .base import ErrorModo, Modo, Resultado, STR, bloque, enum, obj


class Unico(Modo):
    nombre = "unico"
    titulo = "Agente único"
    patron = "Single agent / ReAct con herramientas"
    descripcion = "Un solo participante resuelve la tarea con sus herramientas."
    cuando = "Tareas acotadas. Es la línea base contra la que comparar cualquier modo multiagente."

    async def ejecutar(self, motor, ctx, nombre, eq, entrada):
        return await motor.participante(ctx, eq.agentes[0], entrada)


class Secuencial(Modo):
    nombre = "secuencial"
    titulo = "Cadena secuencial"
    patron = "Pipeline / prompt chaining"
    descripcion = "Cada participante trabaja sobre el resultado del anterior, en el orden declarado."
    cuando = "Procesos con fases fijas: extraer → analizar → redactar → revisar."
    opciones = {"pasar": "'ultimo' (por defecto) pasa solo el resultado anterior; 'todo' pasa todas las fases; "
                         "'hechos' pasa el resultado anterior y los hechos registrados por las herramientas"}

    def validar_extra(self, eq, cfg):
        p = eq.opciones.get("pasar", "ultimo")
        return [] if p in ("ultimo", "todo", "hechos") else [f"pasar='{p}' no es válido (ultimo, todo, hechos)"]

    async def ejecutar(self, motor, ctx, nombre, eq, entrada):
        traza: list[dict] = []
        r = None
        pasar = eq.opciones.get("pasar", "ultimo")
        for i, p in enumerate(eq.agentes):
            if i == 0:
                msg = entrada
            else:
                previo = bloque(traza) if pasar == "todo" else traza[-1]["texto"]
                hechos = (f"\n\nHechos registrados por las herramientas (fiables; no repitas acciones):\n"
                          f"{ctx.hechos_texto()}") if pasar == "hechos" else ""
                msg = (f"Tarea original:\n{entrada}\n\nTrabajo de las fases anteriores:\n{previo}{hechos}\n\n"
                       f"Te toca a ti ({p}). Continúa a partir de ese trabajo.")
            r = await motor.participante(ctx, p, msg)
            traza.append({"agente": p, "texto": r.texto})
        return Resultado(r.texto, r.datos, traza)


class Paralelo(Modo):
    nombre = "paralelo"
    titulo = "Paralelo con agregador"
    patron = "Fan-out / fan-in (parallelization, sectioning)"
    descripcion = "Todos trabajan a la vez sobre la misma entrada; un agregador opcional integra las respuestas."
    cuando = "Perspectivas independientes (legal, técnica, negocio) o redundancia para robustez."
    opciones = {"agregador": "participante que integra las respuestas (si falta, se concatenan)",
                "tolerar_fallos": "true para seguir aunque falle algún participante"}
    roles_participante = ("agregador",)
    min_participantes = 2

    async def ejecutar(self, motor, ctx, nombre, eq, entrada):
        rs = await asyncio.gather(*(motor.participante(ctx, p, entrada) for p in eq.agentes),
                                  return_exceptions=True)
        traza = []
        for p, r in zip(eq.agentes, rs):
            if isinstance(r, BaseException):
                if not eq.opciones.get("tolerar_fallos") or isinstance(r, asyncio.CancelledError):
                    raise r
                traza.append({"agente": p, "texto": f"(falló: {r})"})
            else:
                traza.append({"agente": p, "texto": r.texto})
        ag = eq.opciones.get("agregador")
        if not ag:
            return Resultado(bloque(traza), traza=traza)
        r = await motor.participante(ctx, ag, f"Tarea:\n{entrada}\n\nRespuestas de los participantes:\n"
                                              f"{bloque(traza)}\n\nIntégralas en una sola respuesta, "
                                              f"resolviendo contradicciones y señalando dudas.")
        return Resultado(r.texto, r.datos, traza + [{"agente": ag, "texto": r.texto}])


class Router(Modo):
    nombre = "router"
    titulo = "Enrutador"
    patron = "Routing / triage"
    descripcion = "Un agente clasifica la petición y la envía a un único participante especialista."
    cuando = "Peticiones heterogéneas (soporte, siniestros, consultas) con especialistas por tipo."
    opciones = {"enrutador": "agente que decide (obligatorio)",
                "por_defecto": "participante si la decisión no es válida"}
    roles_agente = ("enrutador",)
    roles_participante = ("por_defecto",)
    requeridos = ("enrutador",)

    async def ejecutar(self, motor, ctx, nombre, eq, entrada):
        enr = eq.opciones["enrutador"]
        d = await motor.participante(
            ctx, enr, f"Decide qué participante debe atender esta petición.\n\nParticipantes:\n"
                      f"{motor.describir(eq.agentes)}\n\nPetición:\n{entrada}",
            esquema=obj({"destino": enum(eq.agentes), "motivo": STR}))
        destino = (d.datos or {}).get("destino")
        if destino not in eq.agentes:
            destino = eq.opciones.get("por_defecto")
            if not destino:
                raise ErrorModo(f"El enrutador devolvió un destino no válido: {d.datos}")
        r = await motor.participante(ctx, destino, entrada)
        return Resultado(r.texto, r.datos, [
            {"agente": enr, "texto": f"→ {destino}: {(d.datos or {}).get('motivo', '')}"},
            {"agente": destino, "texto": r.texto}])


class MapaReduce(Modo):
    nombre = "mapa_reduce"
    titulo = "Mapa-reduce"
    patron = "Map-reduce / divide y vencerás"
    descripcion = ("Divide la entrada en partes (lista JSON, un agente divisor o párrafos), procesa cada parte "
                   "en paralelo con el mismo trabajador y combina los resultados.")
    cuando = "Volumen: muchos documentos, comentarios o registros con el mismo tratamiento."
    opciones = {"trabajador": "participante que procesa cada parte (por defecto, el primero)",
                "divisor": "agente que parte la entrada (opcional)",
                "reductor": "participante que combina (opcional; si falta, se concatenan)",
                "max_paralelo": "partes simultáneas (5)", "max_partes": "límite de partes (50)"}
    roles_agente = ("divisor",)
    roles_participante = ("trabajador", "reductor")

    async def ejecutar(self, motor, ctx, nombre, eq, entrada):
        o = eq.opciones
        trab = o.get("trabajador") or eq.agentes[0]
        maxp = int(o.get("max_partes", 50))
        partes = None
        try:
            v = json.loads(entrada)
            if isinstance(v, list):
                partes = [x if isinstance(x, str) else json.dumps(x, ensure_ascii=False) for x in v]
        except (json.JSONDecodeError, TypeError):
            pass
        if partes is None and o.get("divisor"):
            d = await motor.participante(
                ctx, o["divisor"], f"Divide esta tarea en partes independientes (máximo {maxp}).\n\n{entrada}",
                esquema=obj({"partes": {"type": "array", "items": STR}}))
            partes = list((d.datos or {}).get("partes") or [])
        if partes is None:
            partes = [p.strip() for p in entrada.split("\n\n") if p.strip()]
        partes = partes[:maxp]
        if not partes:
            raise ErrorModo("No hay partes que procesar")
        sem = asyncio.Semaphore(int(o.get("max_paralelo", 5)))

        async def uno(i: int, parte: str) -> Resultado:
            async with sem:
                return await motor.participante(ctx, trab, f"Parte {i + 1} de {len(partes)}:\n{parte}")

        rs = await asyncio.gather(*(uno(i, p) for i, p in enumerate(partes)))
        traza = [{"agente": f"{trab}[{i + 1}]", "texto": r.texto} for i, r in enumerate(rs)]
        datos = {"partes": len(partes), "parciales": [r.datos if r.datos is not None else r.texto for r in rs]}
        red = o.get("reductor")
        if not red:
            return Resultado(bloque(traza), datos, traza)
        r = await motor.participante(ctx, red, f"Combina estos resultados parciales en una respuesta final.\n\n"
                                               f"Tarea:\n{entrada[:4000]}\n\nResultados:\n{bloque(traza)}")
        return Resultado(r.texto, datos, traza + [{"agente": red, "texto": r.texto}])
