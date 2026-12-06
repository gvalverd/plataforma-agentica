from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from agentica.almacen import Almacen
from agentica.config import SistemaCfg
from agentica.motor import Motor

DEMO = Path(__file__).resolve().parent.parent / "ejemplos" / "demo.yaml"


def config_demo(tmp_path: Path, **cambios) -> dict:
    d = yaml.safe_load(DEMO.read_text(encoding="utf-8"))
    d["almacen"] = ":memory:"
    d["eventos"]["bus"] = {"tipo": "memoria"}
    d["eventos"]["espera_reintento_s"] = 0.01
    d["nube"] = {"artefactos": {"tipo": "local", "destino": str(tmp_path / "informes")}}
    for k, v in cambios.items():
        d[k] = v
    return d


@pytest.fixture
def cfg_demo(tmp_path):
    return config_demo(tmp_path)


@pytest.fixture
async def motor(cfg_demo):
    m = Motor(SistemaCfg.model_validate(cfg_demo), almacen=Almacen(":memory:"))
    await m.iniciar()
    yield m
    await m.detener()


async def crear_motor(d: dict, **kw) -> Motor:
    m = Motor(SistemaCfg.model_validate(d), almacen=Almacen(":memory:"), **kw)
    await m.iniciar()
    return m
