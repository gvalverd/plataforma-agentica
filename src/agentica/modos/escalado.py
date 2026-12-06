"""Escalado por dificultad: el modelo caro solo cuando el barato no basta."""
from __future__ import annotations

from .base import BOOL, STR, Modo, Resultado, obj

_VERIFICAR = (
    "Comprueba si la respuesta resuelve la petición, apoyándote en los hechos registrados por las herramientas "
    "(son lo único confirmado). Suspende solo si: falta una acción que la petición exigía y que se podía hacer, "
    "la respuesta contradice un hecho, afirma algo que no consta o deja sin contestar lo que se preguntó. "
    "No suspendas por estilo ni por prudencia razonable.\n\nPetición:\n{entrada}\n\nHechos registrados:\n"
    "{hechos}\n\nRespuesta:\n{respuesta}")


class Cascada(Modo):
    nombre = "cascada"
    titulo = "Cascada por dificultad"
    patron = "Model cascade / escalation"
    descripcion = ("Intenta con el participante más barato; verifica (reglas deterministas y, si se declara, un "
                   "verificador que ve los hechos) y, si falla, escala al siguiente con los hechos ya realizados "
                   "para no repetir acciones. El último nivel no escala.")
    cuando = "La mayoría de casos son sencillos y hay una forma barata de saber si un intento salió bien."
    opciones = {"verificador": "agente que da el visto bueno con salida estructurada (opcional)",
                "verificar_ultimo": "verificar también el último nivel, solo para registrarlo (false)"}
    roles_agente = ("verificador",)
    min_participantes = 2
    gestiona_verificacion = True   # el motor no reintenta por su cuenta: aquí se escala

    async def ejecutar(self, motor, ctx, nombre, eq, entrada):
        traza: list[dict] = []
        verificador = eq.opciones.get("verificador")
        ultimo = len(eq.agentes) - 1
        msg, fallos, r = entrada, [], None
        for i, p in enumerate(eq.agentes):
            r = await motor.participante(ctx, p, msg)
            traza.append({"agente": p, "texto": r.texto})
            if i == ultimo and not eq.opciones.get("verificar_ultimo"):
                fallos = []
                break
            fallos = await motor.verificar(ctx, nombre, entrada, r.texto, intento=i + 1)
            if not fallos and verificador:
                v = await motor.participante(
                    ctx, verificador, _VERIFICAR.format(entrada=entrada, hechos=ctx.hechos_texto(),
                                                        respuesta=r.texto),
                    esquema=obj({"aprobado": BOOL, "fallos": STR}))
                d = v.datos or {}
                traza.append({"agente": verificador, "texto": ("APROBADO. " if d.get("aprobado") else "")
                              + str(d.get("fallos", ""))})
                if not d.get("aprobado"):
                    fallos = [str(d.get("fallos") or "el verificador no lo aprueba")]
            if not fallos or i == ultimo:
                break
            msg = motor.texto_correccion(ctx, entrada, fallos)
        intentos = [t for t in traza if t["agente"] in eq.agentes]
        return Resultado(r.texto, {"nivel": intentos[-1]["agente"], "escalados": len(intentos) - 1,
                                   "fallos": fallos}, traza)

