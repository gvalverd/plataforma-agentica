"""Modos de deliberación: los agentes se revisan, discuten, votan o
construyen juntos sobre un espacio compartido."""
from __future__ import annotations

import asyncio
import re
from collections import Counter

from .base import BOOL, Modo, Resultado, STR, bloque, enum, obj


# El generador tiende a añadir «cambios respecto a la versión anterior» y notas
# para el revisor; el resultado del modo es el entregable, así que se pide limpio.
REESCRITURA = ("Entrega solo la nueva versión completa, lista para entregar tal cual: sin explicar los "
               "cambios, sin notas para el revisor y sin comentarios fuera del propio entregable.")


class Reflexion(Modo):
    nombre = "reflexion"
    titulo = "Generador y crítico"
    patron = "Evaluator-optimizer / reflection"
    descripcion = ("Un generador produce un borrador y un crítico lo evalúa; se itera con sus comentarios "
                   "hasta que lo aprueba o se agotan las iteraciones.")
    cuando = "Calidad por encima de coste: textos para clientes, código, informes con criterios claros."
    opciones = {"generador": "participante que produce (por defecto, el primero)",
                "critico": "agente que evalúa (por defecto, el segundo)", "max_iter": "iteraciones (3)"}
    roles_agente = ("critico",)
    roles_participante = ("generador",)

    def validar_extra(self, eq, cfg):
        o = eq.opciones
        critico = o.get("critico") or (eq.agentes[1] if len(eq.agentes) > 1 else None)
        if not (o.get("generador") or eq.agentes) or not critico:
            return ["el modo reflexion necesita generador y crítico (dos participantes u opciones)"]
        if critico not in cfg.agentes:
            return [f"el crítico '{critico}' debe ser un agente"]
        return []

    async def ejecutar(self, motor, ctx, nombre, eq, entrada):
        o = eq.opciones
        gen = o.get("generador") or eq.agentes[0]
        cri = o.get("critico") or eq.agentes[1]
        borrador = await motor.participante(ctx, gen, entrada)
        traza = [{"agente": gen, "texto": borrador.texto}]
        aprobado, n = False, 0
        maxi = int(o.get("max_iter", 3))
        for n in range(1, maxi + 1):
            c = await motor.participante(
                ctx, cri, f"Evalúa este trabajo frente a la tarea. Apruébalo solo si está listo para entregar; si "
                          f"no, da comentarios concretos y accionables.\n\nTarea:\n{entrada}\n\n"
                          f"Trabajo (versión {n}):\n{borrador.texto}",
                esquema=obj({"aprobado": BOOL, "comentarios": STR}))
            dec = c.datos or {}
            traza.append({"agente": cri, "texto": ("APROBADO. " if dec.get("aprobado") else "") +
                          str(dec.get("comentarios", ""))})
            if dec.get("aprobado"):
                aprobado = True
                break
            if n == maxi:
                break
            borrador = await motor.participante(
                ctx, gen, f"Tarea:\n{entrada}\n\nTu versión anterior:\n{borrador.texto}\n\nComentarios del "
                          f"revisor:\n{dec.get('comentarios', '')}\n\n{REESCRITURA}")
            traza.append({"agente": gen, "texto": borrador.texto})
        return Resultado(borrador.texto, {"aprobado": aprobado, "iteraciones": n}, traza)


class Debate(Modo):
    nombre = "debate"
    titulo = "Debate con juez"
    patron = "Multi-agent debate"
    descripcion = ("Varios participantes exponen y defienden posturas durante varias rondas viendo los "
                   "argumentos de los demás; un juez decide y redacta la respuesta final.")
    cuando = "Decisiones con alternativas razonables, análisis de riesgos, contraste de hipótesis."
    opciones = {"juez": "agente que decide (obligatorio)", "rondas": "rondas de debate (2)"}
    roles_agente = ("juez",)
    requeridos = ("juez",)
    min_participantes = 2

    async def ejecutar(self, motor, ctx, nombre, eq, entrada):
        transcripcion: list[dict] = []
        rondas = int(eq.opciones.get("rondas", 2))
        for ronda in range(rondas):
            previo = bloque(transcripcion)

            def msg(p: str) -> str:
                base = f"Debate sobre:\n{entrada}\n\nRonda {ronda + 1} de {rondas}. Participas como {p}. "
                if ronda == 0:
                    return base + "Expón tu postura con argumentos y evidencias."
                return (base + f"Argumentos hasta ahora:\n{previo}\n\nResponde a los demás, refuta lo que no "
                               f"compartas y refuerza o corrige tu postura.")

            rs = await asyncio.gather(*(motor.participante(ctx, p, msg(p)) for p in eq.agentes))
            transcripcion += [{"agente": f"{p} (r{ronda + 1})", "texto": r.texto} for p, r in zip(eq.agentes, rs)]
        juez = eq.opciones["juez"]
        v = await motor.participante(
            ctx, juez, f"Eres el juez. Pregunta:\n{entrada}\n\nDebate:\n{bloque(transcripcion)}\n\nDecide qué "
                       f"postura es más sólida y redacta la respuesta final razonada en 'veredicto'.",
            esquema=obj({"ganador": enum(eq.agentes), "veredicto": STR}))
        dec = v.datos or {}
        return Resultado(dec.get("veredicto", v.texto), {"ganador": dec.get("ganador")},
                         transcripcion + [{"agente": juez, "texto": dec.get("veredicto", "")}])


def _normalizar(t: str) -> str:
    return re.sub(r"[^\w ]", "", str(t).lower()).strip()


class Votacion(Modo):
    nombre = "votacion"
    titulo = "Votación"
    patron = "Ensemble / majority voting / self-consistency"
    descripcion = ("Todos responden de forma independiente con una respuesta breve; gana la mayoría. Si hay "
                   "empate decide el juez (opcional) o la primera respuesta.")
    cuando = "Clasificaciones y decisiones cerradas donde varias opiniones independientes reducen errores."
    opciones = {"juez": "agente que deshace empates (opcional)"}
    roles_agente = ("juez",)
    solo_agentes = True
    min_participantes = 2

    async def ejecutar(self, motor, ctx, nombre, eq, entrada):
        esquema = obj({"respuesta": {"type": "string", "description": "Respuesta breve y canónica"},
                       "justificacion": STR})
        rs = await asyncio.gather(*(motor.participante(
            ctx, p, f"{entrada}\n\nDa una respuesta breve y canónica (una palabra, número o frase corta) en "
                    f"'respuesta' y justifícala.", esquema=esquema) for p in eq.agentes))
        respuestas = {p: str((r.datos or {}).get("respuesta", r.texto)) for p, r in zip(eq.agentes, rs)}
        votos = Counter(_normalizar(v) for v in respuestas.values())
        maximo = max(votos.values())
        empatados = [k for k, v in votos.items() if v == maximo]
        original = {_normalizar(v): v for v in reversed(list(respuestas.values()))}
        ganador = empatados[0]
        traza = [{"agente": p, "texto": f"{respuestas[p]} — {(r.datos or {}).get('justificacion', '')}"}
                 for p, r in zip(eq.agentes, rs)]
        if len(empatados) > 1 and eq.opciones.get("juez"):
            opciones = [original[k] for k in empatados]
            j = await motor.participante(ctx, eq.opciones["juez"],
                                         f"Hay empate en la votación.\n\nPregunta:\n{entrada}\n\nVotos:\n"
                                         f"{bloque(traza)}\n\nElige la respuesta correcta.",
                                         esquema=obj({"respuesta": enum(opciones), "motivo": STR}))
            ganador = _normalizar((j.datos or {}).get("respuesta", original[ganador]))
            traza.append({"agente": eq.opciones["juez"], "texto": str(j.datos)})
        return Resultado(original[ganador], {"votos": dict(votos), "ganador": original[ganador],
                                             "unanime": len(votos) == 1, "empate": len(empatados) > 1}, traza)


class ChatGrupal(Modo):
    nombre = "chat_grupal"
    titulo = "Conversación de grupo"
    patron = "Group chat (round-robin o con selector)"
    descripcion = ("Los participantes conversan sobre una transcripción común, por turnos o eligiendo un "
                   "selector quién habla. Termina cuando alguien escribe la palabra de cierre.")
    cuando = "Problemas que se benefician de iterar en grupo: diseño, lluvia de ideas, revisión cruzada."
    opciones = {"selector": "agente que elige quién habla (opcional; si falta, turnos rotatorios)",
                "max_turnos": "turnos máximos (8)", "palabra_fin": "palabra que cierra (TERMINADO)"}
    roles_agente = ("selector",)
    min_participantes = 2

    async def ejecutar(self, motor, ctx, nombre, eq, entrada):
        o = eq.opciones
        fin = o.get("palabra_fin", "TERMINADO")
        traza: list[dict] = []
        for turno in range(int(o.get("max_turnos", 8))):
            if o.get("selector"):
                d = await motor.participante(
                    ctx, o["selector"], f"Moderas una conversación de equipo sobre:\n{entrada}\n\nMensajes:\n"
                                        f"{bloque(traza)}\n\nParticipantes:\n{motor.describir(eq.agentes)}\n\n"
                                        f"Elige quién habla ahora, o termina si la tarea ya está resuelta.",
                    esquema=obj({"siguiente": enum(eq.agentes), "terminar": BOOL}))
                dec = d.datos or {}
                if dec.get("terminar") and traza:
                    break
                hablante = dec.get("siguiente") if dec.get("siguiente") in eq.agentes else eq.agentes[0]
            else:
                hablante = eq.agentes[turno % len(eq.agentes)]
            r = await motor.participante(
                ctx, hablante, f"Conversación de equipo. Tarea:\n{entrada}\n\nMensajes hasta ahora:\n{bloque(traza)}"
                               f"\n\nEres {hablante}. Aporta tu siguiente mensaje. Si la tarea está resuelta, "
                               f"escribe la respuesta final y termina con la palabra {fin}.")
            traza.append({"agente": hablante, "texto": r.texto})
            if fin in r.texto:
                break
        final = traza[-1]["texto"].replace(fin, "").strip() if traza else ""
        return Resultado(final, {"turnos": len(traza)}, traza)


class Pizarra(Modo):
    nombre = "pizarra"
    titulo = "Pizarra compartida"
    patron = "Blackboard"
    descripcion = ("Todos aportan en paralelo a una pizarra común en cada ronda (también con las herramientas "
                   "leer_pizarra/escribir_pizarra); un controlador decide cuándo está resuelto y redacta la "
                   "solución.")
    cuando = "Problemas mal estructurados donde la solución emerge combinando conocimientos parciales."
    opciones = {"controlador": "agente que decide si está completo (obligatorio)", "max_rondas": "rondas (3)"}
    roles_agente = ("controlador",)
    requeridos = ("controlador",)

    async def ejecutar(self, motor, ctx, nombre, eq, entrada):
        clave = f"aportaciones:{nombre}"
        tablero: list[dict] = ctx.pizarra.setdefault(clave, [])
        ctrl = eq.opciones["controlador"]
        maxr = int(eq.opciones.get("max_rondas", 3))

        def vista() -> str:
            extra = {k: v for k, v in ctx.pizarra.items() if not k.startswith("aportaciones:")}
            return bloque(tablero) + (f"\n\nNotas sueltas: {extra}" if extra else "")

        for ronda in range(maxr):
            rs = await asyncio.gather(*(motor.participante(
                ctx, p, f"Tarea común:\n{entrada}\n\nPizarra compartida (ronda {ronda + 1}):\n{vista()}\n\nAporta "
                        f"desde tu especialidad: hechos nuevos, correcciones o una solución parcial. No repitas lo "
                        f"que ya está.") for p in eq.agentes))
            tablero += [{"agente": f"{p} (r{ronda + 1})", "texto": r.texto} for p, r in zip(eq.agentes, rs)]
            c = await motor.participante(ctx, ctrl, f"¿Está resuelta la tarea con lo que hay en la pizarra? Si lo "
                                                    f"está, redacta la solución completa.\n\nTarea:\n{entrada}\n\n"
                                                    f"Pizarra:\n{vista()}",
                                         esquema=obj({"completo": BOOL, "solucion": STR}))
            if (c.datos or {}).get("completo"):
                return Resultado(c.datos.get("solucion", ""), {"rondas": ronda + 1}, list(tablero))
        r = await motor.participante(ctx, ctrl, f"Redacta la mejor solución posible con lo que hay.\n\nTarea:\n"
                                                f"{entrada}\n\nPizarra:\n{vista()}")
        return Resultado(r.texto, {"rondas": maxr, "agotado": True}, list(tablero))
