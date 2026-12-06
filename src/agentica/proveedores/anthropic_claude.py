"""Claude a través del SDK oficial `anthropic`.

Un solo adaptador para las cuatro vías de acceso a Claude, cada una con su
cliente dedicado del SDK:

- `anthropic`: API de Anthropic (incluye el fallback de rechazos en servidor).
- `bedrock`: Amazon Bedrock (`AnthropicBedrockMantle`, ids con prefijo `anthropic.`).
- `vertex`: Google Cloud Vertex AI (`AnthropicVertex`).
- `foundry`: Microsoft Foundry (`AnthropicFoundry`).
- `databricks`: endpoints `databricks-claude-*` de un workspace, por su API nativa
  de Anthropic (`<host>/serving-endpoints/anthropic`). Su API compatible con
  OpenAI no admite salida estructurada con los Claude actuales.
"""
from __future__ import annotations

import json
import os
from typing import Any

from ..config import ProveedorCfg
from ..nubes.secretos import resolver_secreto
from .base import (Conversacion, EspecHerramienta, ErrorProveedor, LlamadaHerramienta, Paso, Proveedor,
                   ResultadoHerramienta, Uso)

# Modelos con fallback de rechazo en servidor (`fallbacks: "default"`).
MODELOS_CON_FALLBACK = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}
BETA_FALLBACK = "server-side-fallback-2026-07-01"

_FIN = {"end_turn": "fin", "stop_sequence": "fin", "tool_use": "herramientas", "max_tokens": "limite",
        "refusal": "rechazo", "pause_turn": "pausa"}


class ProveedorClaude(Proveedor):
    def __init__(self, cfg: ProveedorCfg, cliente: Any = None):
        self.cfg = cfg
        self._cliente = cliente

    @property
    def cliente(self) -> Any:
        if self._cliente is None:
            self._cliente = self._crear_cliente()
        return self._cliente

    def _crear_cliente(self) -> Any:
        try:
            import anthropic
        except ImportError as e:  # pragma: no cover - depende del entorno
            raise ErrorProveedor("Instala el extra: pip install 'agentica[anthropic]'") from e
        clave = resolver_secreto(self.cfg.api_key) if self.cfg.api_key else None
        comunes: dict[str, Any] = {}
        if self.cfg.cabeceras:
            comunes["default_headers"] = self.cfg.cabeceras
        t = self.cfg.tipo
        if t == "anthropic":
            if self.cfg.base_url:
                comunes["base_url"] = self.cfg.base_url
            return anthropic.Anthropic(api_key=clave, **comunes) if clave else anthropic.Anthropic(**comunes)
        if t == "bedrock":
            return anthropic.AnthropicBedrockMantle(aws_region=self.cfg.region, **comunes)
        if t == "vertex":
            return anthropic.AnthropicVertex(project_id=self.cfg.proyecto, region=self.cfg.region or "global", **comunes)
        if t == "foundry":
            return anthropic.AnthropicFoundry(api_key=clave, resource=self.cfg.recurso, **comunes)
        if t == "databricks":
            host = (self.cfg.base_url or os.environ.get("DATABRICKS_HOST", "")).rstrip("/")
            token = clave or os.environ.get("DATABRICKS_TOKEN")
            if not host or not token:
                raise ErrorProveedor("databricks necesita base_url (o DATABRICKS_HOST) y api_key (o DATABRICKS_TOKEN)")
            return anthropic.Anthropic(base_url=f"{host}/serving-endpoints/anthropic", auth_token=token,
                                       api_key=None, **comunes)
        raise ErrorProveedor(f"Tipo no soportado por el adaptador de Claude: {t}")

    def modelo_nativo(self, modelo: str) -> str:
        if self.cfg.tipo == "bedrock" and not modelo.startswith("anthropic."):
            return f"anthropic.{modelo}"
        if self.cfg.tipo == "databricks" and not modelo.startswith("databricks-"):
            return f"databricks-{modelo}"
        return modelo

    def anadir_usuario(self, conv: Conversacion, texto: str) -> None:
        conv.mensajes.append({"role": "user", "content": texto})

    def anadir_resultados(self, conv: Conversacion, resultados: list[ResultadoHerramienta]) -> None:
        # Todos los resultados de un turno van en un único mensaje de usuario.
        conv.mensajes.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": r.id, "content": r.contenido, "is_error": r.es_error}
            for r in resultados]})

    def paso(self, conv: Conversacion, modelo: str, herramientas: list[EspecHerramienta], *,
             max_tokens: int, esfuerzo: str | None, esquema: dict | None, agente: str) -> Paso:
        params: dict[str, Any] = {
            "model": self.modelo_nativo(modelo),
            "max_tokens": max_tokens,
            "messages": conv.mensajes,
        }
        if conv.sistema:
            params["system"] = conv.sistema
        if herramientas:
            params["tools"] = [{"name": h.nombre, "description": h.descripcion, "input_schema": h.esquema}
                               for h in herramientas]
        salida: dict[str, Any] = {}
        if esfuerzo:
            salida["effort"] = esfuerzo
        if esquema:
            salida["format"] = {"type": "json_schema", "schema": esquema}
        if salida:
            params["output_config"] = salida

        if self.cfg.tipo == "anthropic" and self.cfg.fallback_rechazo and modelo in MODELOS_CON_FALLBACK:
            resp = self.cliente.beta.messages.create(betas=[BETA_FALLBACK], fallbacks="default", **params)
        else:
            resp = self.cliente.messages.create(**params)

        # Se devuelve el contenido completo (con bloques de razonamiento) tal cual.
        conv.mensajes.append({"role": "assistant", "content": resp.content})
        textos, llamadas = [], []
        for b in resp.content:
            if b.type == "text":
                textos.append(b.text)
            elif b.type == "tool_use":
                args = b.input if isinstance(b.input, dict) else json.loads(b.input or "{}")
                llamadas.append(LlamadaHerramienta(id=b.id, nombre=b.name, argumentos=args))
        texto = "".join(textos)
        u = resp.usage
        uso = Uso(entrada=u.input_tokens or 0, salida=u.output_tokens or 0,
                  cache_lectura=getattr(u, "cache_read_input_tokens", 0) or 0)
        fin = _FIN.get(resp.stop_reason, "fin")
        detalle = ""
        if fin == "rechazo":
            sd = getattr(resp, "stop_details", None)
            detalle = f"{getattr(sd, 'category', None)}: {getattr(sd, 'explanation', '')}" if sd else ""
        datos = None
        if esquema and fin == "fin" and texto:
            try:
                datos = json.loads(texto)
            except json.JSONDecodeError as e:
                raise ErrorProveedor(f"Salida estructurada no válida de {agente}: {e}") from e
        return Paso(texto=texto, llamadas=llamadas, fin=fin, uso=uso, modelo=resp.model or modelo,
                    datos=datos, detalle=detalle)
