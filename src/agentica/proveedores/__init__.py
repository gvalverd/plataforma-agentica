"""Registro de proveedores de modelos. Para añadir uno nuevo, implementa
`Proveedor` y regístralo con `registrar_tipo`."""
from __future__ import annotations

from typing import Callable

from ..config import ProveedorCfg
from .base import (Conversacion, EspecHerramienta, ErrorProveedor, LlamadaHerramienta, Paso, Proveedor,
                   ResultadoHerramienta, Uso)

_FABRICAS: dict[str, Callable[[ProveedorCfg], Proveedor]] = {}


def registrar_tipo(tipo: str, fabrica: Callable[[ProveedorCfg], Proveedor]) -> None:
    _FABRICAS[tipo] = fabrica


def crear_proveedor(cfg: ProveedorCfg) -> Proveedor:
    if cfg.tipo in _FABRICAS:
        return _FABRICAS[cfg.tipo](cfg)
    if cfg.tipo in ("anthropic", "bedrock", "vertex", "foundry", "databricks"):
        from .anthropic_claude import ProveedorClaude
        return ProveedorClaude(cfg)
    if cfg.tipo == "openai_compat":
        from .openai_compat import ProveedorOpenAICompat
        return ProveedorOpenAICompat(cfg)
    if cfg.tipo == "mock":
        from .mock import ProveedorMock
        return ProveedorMock(cfg)
    raise ErrorProveedor(f"Tipo de proveedor desconocido: {cfg.tipo}")


__all__ = ["Conversacion", "EspecHerramienta", "ErrorProveedor", "LlamadaHerramienta", "Paso", "Proveedor",
           "ResultadoHerramienta", "Uso", "crear_proveedor", "registrar_tipo"]
