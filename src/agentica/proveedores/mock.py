"""Proveedor simulado y determinista, para pruebas, demos y CI sin claves.

- Si hay `guion` para el agente, devuelve sus elementos en orden:
  texto, `{"json": {...}}` o `{"herramienta": {"nombre": ..., "argumentos": {...}}}`.
- Si se pide un esquema, genera una instancia válida y determinista: los
  `enum` rotan con cada llamada del agente y los booleanos alternan
  (falso, verdadero), así los bucles de los modos terminan.
- Si no, responde con un eco corto de la última entrada.
"""
from __future__ import annotations

import json
import threading
from collections import defaultdict, deque
from typing import Any

from ..config import ProveedorCfg
from .base import (Conversacion, EspecHerramienta, LlamadaHerramienta, Paso, Proveedor, ResultadoHerramienta,
                   Uso)


def instancia_de_esquema(esquema: dict, n: int, clave: str = "valor") -> Any:
    if "enum" in esquema:
        return esquema["enum"][n % len(esquema["enum"])]
    if "anyOf" in esquema:
        return instancia_de_esquema(esquema["anyOf"][0], n, clave)
    t = esquema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "string")
    if t == "object":
        return {k: instancia_de_esquema(v, n, k) for k, v in esquema.get("properties", {}).items()}
    if t == "array":
        cuantos = max(esquema.get("minItems", 2), 1)
        return [instancia_de_esquema(esquema.get("items", {"type": "string"}), n + i, clave) for i in range(cuantos)]
    if t == "boolean":
        return n % 2 == 1
    if t == "integer":
        return n + 1
    if t == "number":
        return float(n + 1) / 2
    return f"{clave}-{n}"


class ProveedorMock(Proveedor):
    def __init__(self, cfg: ProveedorCfg | None = None):
        self.guion: dict[str, deque] = {k: deque(v) for k, v in ((cfg.guion if cfg else {}) or {}).items()}
        self.ciclico = bool(cfg and cfg.guion_ciclico)
        self.llamadas: dict[str, int] = defaultdict(int)
        self.historial: list[dict] = []      # lo que se pidió, para inspeccionarlo en tests
        self._lock = threading.Lock()
        self._ids = 0

    def anadir_usuario(self, conv: Conversacion, texto: str) -> None:
        conv.mensajes.append({"role": "user", "content": texto})

    def anadir_resultados(self, conv: Conversacion, resultados: list[ResultadoHerramienta]) -> None:
        conv.mensajes.append({"role": "user", "content": [
            {"tipo": "resultado", "id": r.id, "contenido": r.contenido, "error": r.es_error} for r in resultados]})

    def paso(self, conv: Conversacion, modelo: str, herramientas: list[EspecHerramienta], *,
             max_tokens: int, esfuerzo: str | None, esquema: dict | None, agente: str) -> Paso:
        with self._lock:
            n = self.llamadas[agente]
            self.llamadas[agente] += 1
            cola = self.guion.get(agente)
            item = cola.popleft() if cola else None
            if item is not None and self.ciclico:
                cola.append(item)
            self._ids += 1
            ident = f"llamada-{self._ids}"
        ultimo = conv.mensajes[-1]["content"] if conv.mensajes else ""
        self.historial.append({"agente": agente, "n": n, "esquema": bool(esquema), "entrada": ultimo,
                               "herramientas": [h.nombre for h in herramientas]})
        llamadas: list[LlamadaHerramienta] = []
        datos = None
        if isinstance(item, dict) and "herramienta" in item:
            h = item["herramienta"]
            llamadas = [LlamadaHerramienta(id=ident, nombre=h["nombre"], argumentos=h.get("argumentos", {}))]
            texto = ""
        elif isinstance(item, dict) and "json" in item:
            datos = item["json"]
            texto = json.dumps(datos, ensure_ascii=False)
        elif isinstance(item, str):
            texto = item
        elif esquema:
            datos = instancia_de_esquema(esquema, n)
            texto = json.dumps(datos, ensure_ascii=False)
        else:
            base = ultimo if isinstance(ultimo, str) else json.dumps(ultimo, ensure_ascii=False)
            texto = f"[{agente}] respuesta a: {' '.join(base.split())[:120]}"
        if esquema and datos is None and texto and not llamadas:
            try:
                datos = json.loads(texto)
            except json.JSONDecodeError:
                pass
        entrada_tokens = sum(len(str(m.get("content", ""))) for m in conv.mensajes) // 4 + len(conv.sistema) // 4
        conv.mensajes.append({"role": "assistant", "content": texto, "llamadas": [l.__dict__ for l in llamadas]})
        return Paso(texto=texto, llamadas=llamadas, fin="herramientas" if llamadas else "fin", modelo=modelo,
                    datos=datos, uso=Uso(entrada=entrada_tokens, salida=max(len(texto) // 4, 1)))
