"""Modos de coordinación: un agente dirige (supervisor, jerárquico,
planificar-ejecutar) o el control pasa de un agente a otro (enjambre)."""
from __future__ import annotations

from ..herramientas import herramienta_transferencia
from .base import ErrorModo, Modo, Resultado, STR, bloque, enum, obj


class Supervisor(Modo):
    nombre = "supervisor"
    titulo = "Supervisor y trabajadores"
    patron = "Orchestrator-workers / supervisor"
    descripcion = ("Un supervisor decide en cada ronda a qué trabajador delegar y con qué instrucción, ve el "
                   "resultado y decide si sigue o termina con la respuesta final.")
    cuando = "Tareas abiertas donde no se sabe de antemano qué pasos harán falta."
    opciones = {"supervisor": "agente que dirige (obligatorio)", "max_rondas": "delegaciones máximas (6)"}
    roles_agente = ("supervisor",)
    requeridos = ("supervisor",)

    async def ejecutar(self, motor, ctx, nombre, eq, entrada):
        sup = eq.opciones["supervisor"]
        hist: list[dict] = []
        esquema = obj({"accion": enum(["delegar", "terminar"]), "trabajador": enum(eq.agentes),
                       "instruccion": STR, "respuesta_final": STR})
        for _ in range(int(eq.opciones.get("max_rondas", 6))):
            d = await motor.participante(
                ctx, sup, f"Diriges un equipo. Tarea:\n{entrada}\n\nTrabajadores:\n{motor.describir(eq.agentes)}"
                          f"\n\nTrabajo hecho hasta ahora:\n{bloque(hist)}\n\nDecide: 'delegar' el siguiente paso "
                          f"en un trabajador con una instrucción concreta, o 'terminar' con la respuesta final "
                          f"completa. Rellena todos los campos y deja vacío el que no aplique.",
                esquema=esquema)
            dec = d.datos or {}
            if dec.get("accion") == "terminar":
                final = dec.get("respuesta_final") or (hist[-1]["texto"] if hist else "")
                return Resultado(final, {"rondas": len(hist)}, hist)
            trab = dec.get("trabajador")
            if trab not in eq.agentes:
                raise ErrorModo(f"El supervisor eligió un trabajador no válido: {trab}")
            instr = dec.get("instruccion") or entrada
            r = await motor.participante(ctx, trab, f"{instr}\n\nContexto (tarea general del equipo):\n{entrada}")
            hist.append({"agente": trab, "instruccion": instr, "texto": r.texto})
        r = await motor.participante(ctx, sup, f"Se agotaron las rondas. Redacta la respuesta final.\n\n"
                                               f"Tarea:\n{entrada}\n\nTrabajo hecho:\n{bloque(hist)}")
        return Resultado(r.texto, {"rondas": len(hist), "agotado": True}, hist)


class Jerarquico(Supervisor):
    nombre = "jerarquico"
    titulo = "Jerárquico (equipos de equipos)"
    patron = "Hierarchical teams"
    descripcion = ("Igual que el supervisor, pero sus trabajadores son equipos con su propio modo y su propio "
                   "supervisor. Permite organizaciones de varios niveles.")
    cuando = "Problemas grandes con áreas separadas (p. ej. datos, modelo y negocio), cada una con su equipo."

    def validar_extra(self, eq, cfg):
        if not any(p in cfg.equipos for p in eq.agentes):
            return ["el modo jerarquico necesita al menos un equipo entre los participantes"]
        return []


class PlanEjecutar(Modo):
    nombre = "plan_ejecutar"
    titulo = "Planificar y ejecutar"
    patron = "Plan-and-execute"
    descripcion = ("Un planificador descompone la tarea en pasos asignados a participantes; se ejecutan en "
                   "orden, cada uno con los resultados previos, y se sintetiza el resultado.")
    cuando = "Tareas largas y previsibles donde conviene un plan explícito y revisable antes de actuar."
    opciones = {"planificador": "agente que planifica (obligatorio)",
                "sintetizador": "participante que redacta el resultado final (opcional)",
                "max_pasos": "pasos máximos del plan (8)"}
    roles_agente = ("planificador",)
    roles_participante = ("sintetizador",)
    requeridos = ("planificador",)

    async def ejecutar(self, motor, ctx, nombre, eq, entrada):
        o = eq.opciones
        maxp = int(o.get("max_pasos", 8))
        plan = await motor.participante(
            ctx, o["planificador"], f"Divide la tarea en pasos (máximo {maxp}) y asigna cada uno al participante "
                                    f"adecuado.\n\nParticipantes:\n{motor.describir(eq.agentes)}\n\nTarea:\n{entrada}",
            esquema=obj({"pasos": {"type": "array", "items": obj({"participante": enum(eq.agentes),
                                                                   "tarea": STR})}}))
        pasos = [p for p in (plan.datos or {}).get("pasos", []) if p.get("participante") in eq.agentes][:maxp]
        if not pasos:
            raise ErrorModo("El planificador no devolvió pasos válidos")
        traza: list[dict] = [{"agente": o["planificador"],
                              "texto": "\n".join(f"{i + 1}. {p['participante']}: {p['tarea']}"
                                                 for i, p in enumerate(pasos))}]
        hechos: list[dict] = []
        for i, p in enumerate(pasos):
            r = await motor.participante(
                ctx, p["participante"], f"Paso {i + 1} de {len(pasos)}: {p['tarea']}\n\nTarea general:\n{entrada}"
                                        f"\n\nResultados de los pasos anteriores:\n{bloque(hechos)}")
            hechos.append({"agente": p["participante"], "texto": r.texto})
        traza += hechos
        sint = o.get("sintetizador")
        if not sint:
            return Resultado(hechos[-1]["texto"], {"plan": pasos}, traza)
        r = await motor.participante(ctx, sint, f"Redacta el resultado final de la tarea.\n\nTarea:\n{entrada}"
                                                f"\n\nResultados de cada paso:\n{bloque(hechos)}")
        return Resultado(r.texto, {"plan": pasos}, traza + [{"agente": sint, "texto": r.texto}])


class Enjambre(Modo):
    nombre = "enjambre"
    titulo = "Enjambre con traspasos"
    patron = "Swarm / handoffs"
    descripcion = ("El agente activo atiende la petición y, si otro es más adecuado, le cede el control con la "
                   "herramienta 'transferir_a'. Termina cuando un agente responde sin transferir.")
    cuando = "Conversaciones que cambian de tema (ventas → contratación → soporte) sin un coordinador central."
    opciones = {"inicial": "agente que empieza (por defecto, el primero)",
                "max_transferencias": "traspasos máximos (5)"}
    roles_agente = ("inicial",)
    solo_agentes = True
    min_participantes = 2

    async def ejecutar(self, motor, ctx, nombre, eq, entrada):
        actual = eq.opciones.get("inicial") or eq.agentes[0]
        msg = entrada
        traza: list[dict] = []
        for _ in range(int(eq.opciones.get("max_transferencias", 5)) + 1):
            destinos = [a for a in eq.agentes if a != actual]
            r = await motor.participante(ctx, actual, msg, extra_herramientas=[herramienta_transferencia(destinos)])
            traza.append({"agente": actual, "texto": r.texto or f"(transfiere a {r.transferencia['agente']})"
                          if r.transferencia else r.texto})
            if not r.transferencia:
                return Resultado(r.texto, {"transferencias": len(traza) - 1, "final": actual}, traza)
            motivo = r.transferencia.get("motivo", "")
            msg = (f"{actual} te transfiere la conversación. Motivo: {motivo}\n\nPetición original:\n{entrada}"
                   f"\n\nLo hecho hasta ahora:\n{bloque(traza)}")
            actual = r.transferencia["agente"]
        raise ErrorModo("Se superó el máximo de transferencias")
