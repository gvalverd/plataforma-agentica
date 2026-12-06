"""Verificaciones deterministas: reglas sobre la salida y los hechos, sin modelo.

Detectan justo lo que un revisor que solo lee texto no ve: una acción que se
hizo y no se comunica (expediente abierto sin dar su número), una que la
petición exigía y no se hizo, o texto que no debe llegar al cliente (notas
internas, marcadores por rellenar). Ver docs/comunicacion-agentes.md.
"""
from __future__ import annotations

import re
from typing import Iterable

from .config import PrecondicionCfg, VerificacionCfg


def comprobar(reglas: Iterable[VerificacionCfg], entrada: str, salida: str, hechos: list[dict]) -> list[str]:
    """Devuelve la lista de fallos (vacía si todo pasa)."""
    fallos: list[str] = []
    for v in reglas:
        motivo = v.mensaje or v.nombre
        for p in v.prohibido:
            m = re.search(p, salida or "")
            if m:
                fallos.append(f"{motivo}: la respuesta contiene «{m.group(0)[:60]}»")
        if v.si_herramienta and v.exige_resultado:
            for h in hechos:
                if h["herramienta"] != v.si_herramienta or not isinstance(h["resultado"], dict):
                    continue
                valor = h["resultado"].get(v.exige_resultado)
                if valor not in (None, "") and str(valor) not in (salida or ""):
                    fallos.append(f"{motivo}: falta «{valor}» ({v.exige_resultado} de {v.si_herramienta})")
        if v.exige_herramienta and (not v.si_entrada or re.search(v.si_entrada, entrada or "")):
            if not any(h["herramienta"] == v.exige_herramienta for h in hechos):
                fallos.append(f"{motivo}: no se usó {v.exige_herramienta}")
    return fallos


def precondiciones(reglas: Iterable[PrecondicionCfg], herramienta: str, entrada: str, hechos: list[dict],
                   consultas: int | None) -> list[str]:
    """Motivos por los que NO se puede ejecutar `herramienta` ahora (vacía si se puede).

    `consultas` es el número de consultas al asesor del agente, o None si no tiene asesor
    (entonces `exige_consulta` no aplica).
    """
    fallos: list[str] = []
    for p in reglas:
        if p.herramienta != herramienta:
            continue
        motivo = p.mensaje or f"precondición de {herramienta}"
        if p.si_entrada and not re.search(p.si_entrada, entrada or ""):
            fallos.append(f"{motivo}: la petición no lo pide")
        if p.exige_hecho and not any(h["herramienta"] == p.exige_hecho for h in hechos):
            fallos.append(f"{motivo}: antes hay que usar {p.exige_hecho}")
        if p.exige_consulta and consultas == 0:
            fallos.append(f"{motivo}: antes hay que consultar al experto (consultar_experto)")
    return fallos
