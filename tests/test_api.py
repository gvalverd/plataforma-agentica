from __future__ import annotations

import time

import pytest
import yaml
from fastapi.testclient import TestClient

from agentica.almacen import Almacen
from agentica.api import crear_app
from agentica.config import SistemaCfg
from agentica.motor import Motor

from .conftest import config_demo


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("T_ADMIN", "a-secreto")
    monkeypatch.setenv("T_LECTOR", "l-secreto")
    d = config_demo(tmp_path)
    d["seguridad"] = {"tokens": [{"token": "env:T_ADMIN", "rol": "admin", "nombre": "ana"},
                                 {"token": "env:T_LECTOR", "rol": "lector", "nombre": "luis"}]}
    motor = Motor(SistemaCfg.model_validate(d), almacen=Almacen(":memory:"))
    with TestClient(crear_app(motor)) as c:
        c.cfg = d
        yield c


ADMIN = {"Authorization": "Bearer a-secreto"}
LECTOR = {"Authorization": "Bearer l-secreto"}


def test_roles(cliente):
    assert cliente.get("/api/estado").status_code == 401
    assert cliente.get("/api/estado", headers=LECTOR).json()["usuario"]["nombre"] == "luis"
    r = cliente.post("/api/ejecuciones", json={"objetivo": "t_unico", "entrada": "x"}, headers=LECTOR)
    assert r.status_code == 403
    assert cliente.post("/api/sistema/pausar", headers=LECTOR).status_code == 403


def test_ejecucion_completa_por_api(cliente):
    r = cliente.post("/api/ejecuciones", json={"objetivo": "t_secuencial", "entrada": "Hola", "esperar": True},
                     headers=ADMIN)
    assert r.status_code == 202 and r.json()["estado"] == "completada"
    ident = r.json()["id"]
    det = cliente.get(f"/api/ejecuciones/{ident}", headers=LECTOR).json()
    assert {s["tipo"] for s in det["spans"]} == {"ejecucion", "equipo", "agente", "llm"}
    assert "## Traza" in cliente.get(f"/api/ejecuciones/{ident}/informe", headers=LECTOR).text
    costes = cliente.get("/api/costes?agrupar=agente", headers=LECTOR).json()
    assert {f["clave"] for f in costes["filas"]} == {"analista", "redactor", "revisor"}
    assert cliente.post("/api/ejecuciones", json={"objetivo": "nadie", "entrada": "x"},
                        headers=ADMIN).status_code == 404


def test_eventos_por_api(cliente):
    r = cliente.post("/api/eventos", json={"tema": "tickets.nuevo", "payload": {"texto": "Hola"}}, headers=ADMIN)
    assert r.status_code == 202
    ident = r.json()["id"]
    for _ in range(100):
        if cliente.get("/api/eventos?tema=tickets.resuelto", headers=LECTOR).json():
            break
        time.sleep(0.05)
    assert cliente.get("/api/eventos?tema=tickets.resuelto", headers=LECTOR).json()[0]["causa"] == ident


def test_pausa_y_auditoria(cliente):
    assert cliente.post("/api/sistema/pausar", headers=ADMIN).json() == {"pausado": True}
    r = cliente.post("/api/ejecuciones", json={"objetivo": "t_unico", "entrada": "x"}, headers=ADMIN)
    assert r.status_code == 423
    cliente.post("/api/sistema/reanudar", headers=ADMIN)
    assert cliente.get("/api/auditoria/verificar", headers=LECTOR).json()["integra"]


def test_configuracion_validar_y_guardar(cliente):
    d = dict(cliente.cfg)
    d["descripcion"] = "v2"
    texto = yaml.safe_dump(d, allow_unicode=True)
    assert cliente.post("/api/config/validar", json={"yaml": texto}, headers=LECTOR).json()["valida"]
    assert cliente.put("/api/config", json={"yaml": texto}, headers=LECTOR).status_code == 403
    assert cliente.put("/api/config", json={"yaml": texto}, headers=ADMIN).json()["version"] == 2
    malo = cliente.post("/api/config/validar", json={"yaml": "sistema: x\nequipos: {a: {modo: z, agentes: []}}"},
                        headers=LECTOR).json()
    assert not malo["valida"] and "modo desconocido" in malo["error"]


def test_catalogo_documentacion_metricas_y_web(cliente):
    modos = cliente.get("/api/modos", headers=LECTOR).json()
    assert len(modos) == 16
    assert "```mermaid" in cliente.get("/api/documentacion", headers=LECTOR).text
    cliente.post("/api/ejecuciones", json={"objetivo": "t_unico", "entrada": "x", "esperar": True}, headers=ADMIN)
    met = cliente.get("/metrics").text
    assert 'agentica_ejecuciones{estado="completada"} 1' in met
    assert "<title>" in cliente.get("/").text
