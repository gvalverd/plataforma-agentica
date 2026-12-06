"""Modelos que no son Claude, vía API compatible con Chat Completions.

Sirve para Azure OpenAI, Ollama, vLLM, LM Studio, Mistral, Groq, Together,
OpenRouter y cualquier pasarela con ese contrato. Se configura con
`base_url`, `api_key`, `cabeceras` y `parametros` (p. ej. `api-version` de Azure).
Para Azure, usa `cabeceras: {"api-key": ...}` o `parametros`, y `api_key` vacío.
"""
from __future__ import annotations

import json
from typing import Any

import httpx

from ..config import ProveedorCfg
from ..nubes.secretos import resolver_secreto
from .base import (Conversacion, EspecHerramienta, ErrorProveedor, LlamadaHerramienta, Paso, Proveedor,
                   ResultadoHerramienta, Uso)

_FIN = {"stop": "fin", "tool_calls": "herramientas", "length": "limite", "content_filter": "rechazo"}


class ProveedorOpenAICompat(Proveedor):
    def __init__(self, cfg: ProveedorCfg, cliente: httpx.Client | None = None):
        if not cfg.base_url:
            raise ErrorProveedor("openai_compat necesita base_url")
        self.cfg = cfg
        cab = {k: resolver_secreto(v) for k, v in cfg.cabeceras.items()}
        if cfg.api_key:
            clave = resolver_secreto(cfg.api_key)
            if not clave:
                raise ErrorProveedor(f"El secreto {cfg.api_key} está vacío")
            cab.setdefault("Authorization", f"Bearer {clave}")
        self.http = cliente or httpx.Client(base_url=cfg.base_url.rstrip("/"), headers=cab, timeout=600)

    def nueva_conversacion(self, sistema: str, mensaje: str) -> Conversacion:
        conv = Conversacion(sistema=sistema)
        if sistema:
            conv.mensajes.append({"role": "system", "content": sistema})
        self.anadir_usuario(conv, mensaje)
        return conv

    def anadir_usuario(self, conv: Conversacion, texto: str) -> None:
        conv.mensajes.append({"role": "user", "content": texto})

    def anadir_resultados(self, conv: Conversacion, resultados: list[ResultadoHerramienta]) -> None:
        for r in resultados:
            conv.mensajes.append({"role": "tool", "tool_call_id": r.id,
                                  "content": ("ERROR: " if r.es_error else "") + r.contenido})

    def paso(self, conv: Conversacion, modelo: str, herramientas: list[EspecHerramienta], *,
             max_tokens: int, esfuerzo: str | None, esquema: dict | None, agente: str) -> Paso:
        cuerpo: dict[str, Any] = {"model": modelo, "messages": conv.mensajes, "max_tokens": max_tokens}
        if herramientas:
            cuerpo["tools"] = [{"type": "function", "function": {
                "name": h.nombre, "description": h.descripcion, "parameters": h.esquema}} for h in herramientas]
        if esquema:
            cuerpo["response_format"] = {"type": "json_schema",
                                         "json_schema": {"name": "salida", "schema": esquema, "strict": True}}
        r = self.http.post("/chat/completions", json=cuerpo, params=self.cfg.parametros or None)
        if r.status_code >= 400:
            raise ErrorProveedor(f"{r.status_code}: {r.text[:500]}")
        datos_resp = r.json()
        eleccion = datos_resp["choices"][0]
        msg = eleccion["message"]
        conv.mensajes.append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")})
        llamadas = [LlamadaHerramienta(id=tc["id"], nombre=tc["function"]["name"],
                                       argumentos=json.loads(tc["function"].get("arguments") or "{}"))
                    for tc in msg.get("tool_calls") or []]
        texto = msg.get("content") or ""
        u = datos_resp.get("usage") or {}
        fin = _FIN.get(eleccion.get("finish_reason"), "fin")
        datos = None
        if esquema and fin == "fin" and texto:
            try:
                datos = json.loads(texto)
            except json.JSONDecodeError as e:
                raise ErrorProveedor(f"Salida estructurada no válida de {agente}: {e}") from e
        return Paso(texto=texto, llamadas=llamadas, fin=fin, modelo=datos_resp.get("model", modelo), datos=datos,
                    uso=Uso(entrada=u.get("prompt_tokens", 0), salida=u.get("completion_tokens", 0)))
