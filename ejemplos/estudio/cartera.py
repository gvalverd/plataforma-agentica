"""Cartera sintética del estudio: 30 pólizas generadas con semilla fija.

Es lo único «verdadero» del estudio: las herramientas la consultan y las
respuestas correctas de los escenarios se derivan de ella con reglas.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import random

SEMILLA = 20261207
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
         "noviembre", "diciembre"]

COBERTURAS = {
    ("Hogar", "completo"): ["daños por agua", "incendio", "robo", "responsabilidad civil", "fenómenos atmosféricos"],
    ("Hogar", "básico"): ["daños por agua", "incendio", "responsabilidad civil"],
    ("Auto", "todo riesgo"): ["responsabilidad civil", "lunas", "robo", "daños propios", "asistencia en viaje"],
    ("Auto", "terceros ampliado"): ["responsabilidad civil", "lunas", "robo", "asistencia en viaje"],
    ("Auto", "terceros"): ["responsabilidad civil", "asistencia en viaje"],
    ("Comercio", "completo"): ["incendio", "robo", "daños por agua", "responsabilidad civil"],
    ("Vida", "completo"): ["fallecimiento", "invalidez absoluta"],
}
FRANQUICIA = {"Hogar": [0, 150, 300], "Auto": [0, 300, 600], "Comercio": [150, 300], "Vida": [0]}
IMPORTE = {"Hogar": (25, 60), "Auto": (40, 95), "Comercio": (50, 90), "Vida": (20, 45)}

NOMBRES = ["Lucía", "Javier", "Carmen", "Andrés", "Pilar", "Raúl", "Elena", "Tomás", "Rosa", "Víctor", "Nuria",
           "Óscar", "Beatriz", "Ignacio", "Teresa", "Daniel", "Alicia", "Fernando", "Sara", "Hugo", "Inés",
           "Rubén", "Marta", "Álvaro", "Silvia", "Pablo", "Celia", "Mario", "Irene", "Sergio"]
APELLIDOS = ["García", "Martín", "López", "Sánchez", "Romero", "Navarro", "Torres", "Domínguez", "Vázquez",
             "Ramos", "Gil", "Serrano", "Blanco", "Molina", "Morales", "Ortega", "Delgado", "Castro", "Ortiz",
             "Rubio", "Marín", "Sanz", "Iglesias", "Núñez", "Medina", "Garrido", "Cortés", "Castillo", "Lozano",
             "Guerrero"]

# 30 pólizas: (producto, nivel, estado, con cobro doble)
_PLAN = (
    [("Hogar", "completo", "vigente", True)] * 4 + [("Hogar", "completo", "vigente", False)] * 3
    + [("Hogar", "básico", "vigente", True)] * 2 + [("Hogar", "básico", "vigente", False)] * 2
    + [("Hogar", "completo", "impagada", False)] * 2 + [("Hogar", "básico", "anulada", False)] * 1
    + [("Hogar", "completo", "anulada", False)] * 1
    + [("Auto", "todo riesgo", "vigente", True)] * 1 + [("Auto", "terceros ampliado", "vigente", True)] * 1
    + [("Auto", "terceros", "vigente", False)] * 2 + [("Auto", "terceros ampliado", "impagada", False)] * 2
    + [("Auto", "todo riesgo", "anulada", False)] * 1
    + [("Comercio", "completo", "vigente", True)] * 2 + [("Comercio", "completo", "vigente", False)] * 1
    + [("Comercio", "completo", "impagada", False)] * 1
    + [("Vida", "completo", "vigente", True)] * 1 + [("Vida", "completo", "vigente", False)] * 2
    + [("Vida", "completo", "anulada", False)] * 1
)


def _generar() -> tuple[dict, dict]:
    rnd = random.Random(SEMILLA)
    nombres = rnd.sample(NOMBRES, len(_PLAN))
    apellidos = rnd.sample(APELLIDOS, len(_PLAN))
    polizas: dict = {}
    recibos: dict = {}
    for i, (producto, nivel, estado, doble) in enumerate(_PLAN):
        pid = f"P-{5101 + i * 7}"
        importe = rnd.randint(*IMPORTE[producto])
        p = {"titular": f"{nombres[i]} {apellidos[i]}", "producto": producto, "modalidad": nivel,
             "estado": estado, "franquicia": rnd.choice(FRANQUICIA[producto]),
             "coberturas": list(COBERTURAS[(producto, nivel)])}
        meses = ["2026-08", "2026-09", "2026-10", "2026-11"]
        if estado == "anulada":
            p["anulada_desde"] = rnd.choice(["2026-05-31", "2026-06-30", "2026-07-31"])
            p["coberturas"] = []
            lista = []
            proximo = None
        elif estado == "impagada":
            lista = [{"mes": m, "importe": importe, "cobros": 1} for m in meses[:-1]]
            lista.append({"mes": meses[-1], "importe": importe, "cobros": 0, "estado": "impagado"})
            proximo = None
        else:
            lista = [{"mes": m, "importe": importe, "cobros": 1} for m in meses]
            if doble:
                lista[rnd.randrange(len(lista))]["cobros"] = 2
            proximo = f"2026-12-{rnd.choice([5, 10, 15, 20]):02d}"
        polizas[pid] = p
        recibos[pid] = {"recibos": lista, "proximo_recibo": proximo}
    return polizas, recibos


POLIZAS, RECIBOS = _generar()


def numero_siniestro(poliza: str, causa: str) -> str:
    h = hashlib.sha256(f"{poliza.upper()}|{causa.strip().lower()}".encode()).hexdigest()
    return f"S-{int(h[:8], 16) % 100000:05d}"


def mes_texto(mes: str) -> str:
    """'2026-03' → 'marzo de 2026'."""
    a, m = mes.split("-")
    return f"{MESES[int(m) - 1]} de {a}"


def formatos_fecha(iso: str) -> list[str]:
    d = dt.date.fromisoformat(iso)
    return [f"{d.day} de {MESES[d.month - 1]}", f"{d.day:02d}/{d.month:02d}", f"{d.day}/{d.month}", iso]


def duplicado(pid: str) -> dict | None:
    return next((r for r in RECIBOS[pid]["recibos"] if r.get("cobros", 0) > 1), None)


def pendiente(pid: str) -> dict | None:
    return next((r for r in RECIBOS[pid]["recibos"] if r.get("cobros") == 0), None)
