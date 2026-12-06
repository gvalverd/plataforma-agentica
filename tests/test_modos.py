from __future__ import annotations

import json

import pytest

from agentica.modos import MODOS

from .conftest import config_demo, crear_motor


async def test_todos_los_equipos_de_la_demo_terminan(motor):
    for equipo in motor.config.equipos:
        r = await motor.ejecutar(equipo, "Analiza la siniestralidad por granizo de 2025")
        assert r["estado"] == "completada", (equipo, r["error"])
        assert r["salida"], equipo
        assert r["informe"], equipo


def test_cada_modo_registrado_tiene_un_equipo_en_la_demo(cfg_demo):
    usados = {e["modo"] for e in cfg_demo["equipos"].values()}
    assert usados == set(MODOS)


async def test_router_envia_a_un_unico_destino(motor):
    r = await motor.ejecutar("t_router", "No me funciona la app")
    agentes = [s["nombre"] for s in motor.almacen.spans(r["id"]) if s["tipo"] == "agente"]
    assert agentes[0] == "clasificador"
    assert len(agentes) == 2 and agentes[1] in ("ventas", "soporte")


async def test_reflexion_itera_hasta_aprobar(motor):
    r = await motor.ejecutar("t_reflexion", "Carta al cliente")
    # El simulado suspende la primera revisión y aprueba la segunda.
    assert r["datos"] == {"aprobado": True, "iteraciones": 2}
    # La reescritura pide el entregable limpio, sin lista de cambios (fallo visto con Claude real).
    from agentica.modos.deliberacion import REESCRITURA
    reescrituras = [h for h in motor.proveedores["simulado"].historial
                    if h["agente"] == "redactor" and "Comentarios del revisor" in h["entrada"]]
    assert reescrituras and REESCRITURA in reescrituras[0]["entrada"]


async def test_supervisor_delega_y_termina(motor):
    r = await motor.ejecutar("t_supervisor", "Informe de mercado")
    assert r["datos"]["rondas"] == 1


async def test_jerarquico_ejecuta_subequipos(motor):
    r = await motor.ejecutar("t_jerarquico", "Plan anual")
    equipos = {s["nombre"] for s in motor.almacen.spans(r["id"]) if s["tipo"] == "equipo"}
    assert "t_jerarquico" in equipos and equipos & {"t_paralelo", "t_secuencial"}


async def test_votacion_cuenta_votos(motor):
    r = await motor.ejecutar("t_votacion", "¿Es fraude?")
    assert sum(r["datos"]["votos"].values()) == 3


async def test_enjambre_transfiere(motor):
    r = await motor.ejecutar("t_enjambre", "Quiero un seguro de hogar")
    assert r["datos"] == {"transferencias": 1, "final": "contratacion"}


async def test_coreografia_sigue_la_cadena_de_eventos(motor):
    r = await motor.ejecutar("t_coreografia", "Procesa el pedido 42")
    assert r["datos"]["completo"] is True
    assert r["salida"] == "Pedido 42 procesado de principio a fin."
    temas = [e["tema"] for e in motor.almacen.eventos() if e["correlacion"] == r["id"]]
    assert set(temas) == {"pedido.recibido", "pedido.validado", "fin"}


async def test_mapa_reduce_con_lista_json(motor):
    r = await motor.ejecutar("t_mapa", json.dumps(["doc 1", "doc 2", "doc 3"]))
    assert r["datos"]["partes"] == 3


async def test_paralelo_tolera_fallos_si_se_pide(tmp_path):
    from agentica.proveedores.mock import ProveedorMock

    class Falla(ProveedorMock):
        def paso(self, conv, modelo, herramientas, **kw):
            if kw["agente"] == "investigador_b":
                raise RuntimeError("caído")
            return super().paso(conv, modelo, herramientas, **kw)

    d = config_demo(tmp_path)
    d["equipos"]["t_paralelo"]["opciones"]["tolerar_fallos"] = True
    m = await crear_motor(d, proveedores={"simulado": Falla()})
    try:
        r = await m.ejecutar("t_paralelo", "x")
        assert r["estado"] == "completada"
        d["equipos"]["t_paralelo"]["opciones"]["tolerar_fallos"] = False
    finally:
        await m.detener()


@pytest.mark.parametrize("cambio, mensaje", [
    (lambda d: d["equipos"]["t_router"]["agentes"].append("nadie"), "participante desconocido"),
    (lambda d: d["equipos"]["t_router"]["opciones"].update(enrutador="t_unico"), "debe ser un agente"),
    (lambda d: d["equipos"]["t_router"]["opciones"].pop("enrutador"), "falta la opción 'enrutador'"),
    (lambda d: d["equipos"]["t_unico"].update(opciones={"x": 1}), "opción desconocida"),
    (lambda d: d["equipos"]["t_unico"].update(modo="inventado"), "modo desconocido"),
    (lambda d: d["equipos"]["t_paralelo"]["agentes"].append("t_jerarquico"), "Ciclo"),
    (lambda d: d["agentes"]["juez"].update(modelo="nube:x"), "proveedor declarado"),
    (lambda d: d["agentes"]["cierre"].update(herramientas=[]), "necesita la herramienta emitir_evento"),
])
def test_validacion_de_configuracion(tmp_path, cambio, mensaje):
    from agentica.config import SistemaCfg
    d = config_demo(tmp_path)
    cambio(d)
    with pytest.raises(ValueError, match=mensaje):
        SistemaCfg.model_validate(d)
