"""El ejemplo con Claude, ejecutado de punta a punta con un guion simulado."""
from __future__ import annotations

import asyncio
from pathlib import Path

import yaml

from agentica.almacen import Almacen
from agentica.config import ProveedorCfg, SistemaCfg
from agentica.motor import Motor
from agentica.proveedores.mock import ProveedorMock

EJEMPLO = Path(__file__).resolve().parent.parent / "ejemplos" / "soporte-claude.yaml"

GUION = {
    "triaje": [{"json": {"destino": "facturacion", "motivo": "Pide un reembolso"}}],
    "facturacion": [
        {"herramienta": {"nombre": "consultar_poliza", "argumentos": {"poliza": "P-1001"}}},
        {"herramienta": {"nombre": "emitir_reembolso",
                         "argumentos": {"poliza": "P-1001", "importe": 80, "motivo": "cobro duplicado"}}},
        "Reembolso de 80 € ordenado por cobro duplicado.",
    ],
    "redactor": ["Hola, Ana: hemos ordenado el reembolso de 80 €. Escríbenos a ana.perez@correo.es si no llega."],
    "revisor": [{"json": {"aprobado": True, "comentarios": "Correcta"}}],
}


async def test_ticket_de_reembolso_con_aprobacion(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTICA_TOKEN_ADMIN", "x")
    d = yaml.safe_load(EJEMPLO.read_text(encoding="utf-8"))
    d["eventos"]["bus"] = {"tipo": "memoria"}
    d["nube"]["artefactos"]["destino"] = str(tmp_path)
    simulado = ProveedorMock(ProveedorCfg(tipo="mock", guion=GUION))
    m = Motor(SistemaCfg.model_validate(d), almacen=Almacen(":memory:"), proveedores={"anthropic": simulado})
    await m.iniciar()
    try:
        await m.emitir("tickets.nuevo", {"id": "T-9", "canal": "web", "texto": "Me cobrasteis dos veces"})
        for _ in range(300):
            pend = m.almacen.aprobaciones("pendiente")
            if pend:
                break
            await asyncio.sleep(0.01)
        assert pend[0]["objeto"] == "emitir_reembolso" and pend[0]["detalle"]["argumentos"]["importe"] == 80
        m.gob.decidir(pend[0]["id"], True, "supervisora")
        for _ in range(300):
            if m.almacen.eventos(tema="tickets.respondido"):
                break
            await asyncio.sleep(0.01)
        ej = m.almacen.ejecuciones(objetivo="atencion")[0]
        assert ej["estado"] == "completada"
        assert ej["entrada"].startswith("Ticket T-9 de web:")
        assert "[EMAIL]" in ej["salida"] and "ana.perez" not in ej["salida"]   # redacción en la salida final
        agentes = [s["nombre"] for s in m.almacen.spans(ej["id"]) if s["tipo"] == "agente"]
        assert agentes == ["triaje", "facturacion", "redactor", "revisor"]
        herramientas = [s["nombre"] for s in m.almacen.spans(ej["id"]) if s["tipo"] == "herramienta"]
        assert herramientas == ["consultar_poliza", "emitir_reembolso"]
        assert ej["coste"] > 0  # precios de claude-opus-5-5 aplicados
        assert m.almacen.eventos(tema="tickets.respondido")[0]["payload"]["ejecucion"] == ej["id"]
    finally:
        await m.detener()
