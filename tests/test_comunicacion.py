"""Comunicación entre agentes: herencia, hechos, efectos idempotentes, asesor,
verificaciones deterministas y modo cascada (docs/comunicacion-agentes.md)."""
from __future__ import annotations

import asyncio

import pytest

from agentica.config import SistemaCfg
from agentica.herramientas import herramienta

from .conftest import config_demo, crear_motor

LLAMADAS: list[dict] = []


@herramienta("prueba_alta", "Da de alta un expediente (con efectos).",
             {"type": "object", "properties": {"poliza": {"type": "string"}}, "required": ["poliza"]}, efectos=True)
def _prueba_alta(args, ctx):
    LLAMADAS.append(args)
    return {"numero": f"S-{len(LLAMADAS)}", "estado": "abierto"}


@pytest.fixture(autouse=True)
def _limpiar():
    LLAMADAS.clear()


def _cfg(tmp_path, guion: dict, **extra) -> dict:
    d = config_demo(tmp_path)
    d["proveedores"]["simulado"] = {"tipo": "mock", "guion": guion}
    d["agentes"]["soporte"]["herramientas"] = ["prueba_alta"]
    d["verificaciones"] = []
    for k, v in extra.items():
        d[k] = v
    return d


ALTA = {"herramienta": {"nombre": "prueba_alta", "argumentos": {"poliza": "P-1"}}}


# -- herencia y validación ----------------------------------------------------

def test_herencia_copia_lo_no_fijado_y_detecta_errores(tmp_path):
    d = config_demo(tmp_path)
    d["agentes"]["soporte"].update(instrucciones="Normas de soporte", esfuerzo="low", herramientas=["calcular"])
    d["agentes"]["hijo"] = {"hereda": "soporte", "esfuerzo": "high"}
    cfg = SistemaCfg.model_validate(d)
    h = cfg.agentes["hijo"]
    assert (h.instrucciones, h.herramientas, h.esfuerzo) == ("Normas de soporte", ["calcular"], "high")
    d["agentes"]["soporte"]["hereda"] = "hijo"
    with pytest.raises(ValueError, match="Herencia circular"):
        SistemaCfg.model_validate(d)
    d["agentes"]["soporte"]["hereda"] = "nadie"
    with pytest.raises(ValueError, match="no existe"):
        SistemaCfg.model_validate(d)


def test_asesor_no_encadena_ni_se_consulta_a_si_mismo(tmp_path):
    d = config_demo(tmp_path)
    d["agentes"]["experto"]["asesor"] = "juez"
    with pytest.raises(ValueError, match="no puede tener a su vez asesor"):
        SistemaCfg.model_validate(d)
    d = config_demo(tmp_path)
    d["agentes"]["juez"]["asesor"] = "juez"
    with pytest.raises(ValueError, match="su propio asesor"):
        SistemaCfg.model_validate(d)


def test_verificaciones_mal_declaradas(tmp_path):
    d = config_demo(tmp_path)
    d["verificaciones"] = [{"nombre": "x", "aplica_a": "t_unico", "exige_resultado": "numero"},
                           {"nombre": "y", "aplica_a": "nadie", "prohibido": ["("]}]
    with pytest.raises(ValueError) as e:
        SistemaCfg.model_validate(d)
    assert "necesita si_herramienta" in str(e.value) and "'nadie' no existe" in str(e.value)
    assert "patrón no válido" in str(e.value)


# -- hechos y efectos ---------------------------------------------------------

async def test_efecto_identico_no_se_repite_ni_pide_otra_aprobacion(tmp_path):
    d = _cfg(tmp_path, {"soporte": [ALTA, ALTA, {"herramienta": {"nombre": "prueba_alta",
                                                                 "argumentos": {"poliza": "P-2"}}}, "Listo"]})
    d["gobernanza"]["aprobaciones"] = [{"herramienta": "prueba_alta", "timeout_s": 5}]
    d["equipos"]["t_s"] = {"modo": "unico", "agentes": ["soporte"]}
    m = await crear_motor(d)
    try:
        ident = await m.lanzar("t_s", "Abre el expediente")
        aprobadas = 0
        while ident in m._tareas:
            for a in m.almacen.aprobaciones("pendiente"):
                m.gob.decidir(a["id"], True, "ana")
                aprobadas += 1
            await asyncio.sleep(0.01)
        assert LLAMADAS == [{"poliza": "P-1"}, {"poliza": "P-2"}]   # la repetida no se ejecutó
        assert aprobadas == 2
        herr = [s for s in m.almacen.spans(ident) if s["tipo"] == "herramienta"]
        assert [s["datos"].get("repetida", False) for s in herr] == [False, True, False]
        assert "efecto_repetido_evitado" in [a["accion"] for a in m.almacen.auditoria()]
        hechos = m.almacen.ejecucion(ident)["pizarra"]["_hechos"]
        assert [h["resultado"]["numero"] for h in hechos] == ["S-1", "S-2"] and hechos[0]["efectos"]
    finally:
        await m.detener()


# -- precondiciones -------------------------------------------------------------

async def test_precondicion_bloquea_un_efecto_no_pedido_antes_de_ejecutarlo(tmp_path):
    d = _cfg(tmp_path, {"soporte": [ALTA, "No procede."]})
    d["gobernanza"]["precondiciones"] = [{"herramienta": "prueba_alta", "si_entrada": "(?i)expediente",
                                          "exige_hecho": "calcular", "mensaje": "alta no pedida"}]
    d["equipos"]["t_s"] = {"modo": "unico", "agentes": ["soporte"]}
    m = await crear_motor(d)
    try:
        r = await m.ejecutar("t_s", "¿Qué tiempo hace?")
        assert r["estado"] == "completada" and LLAMADAS == []          # no se ejecutó
        motivos = r["pizarra"]["_bloqueos"][0]["motivos"]
        assert any("no lo pide" in x for x in motivos) and any("calcular" in x for x in motivos)
        assert "precondicion_incumplida" in [a["accion"] for a in m.almacen.auditoria()]
        res = [h["entrada"] for h in m.proveedores["simulado"].historial if isinstance(h["entrada"], list)][-1]
        assert res[0]["contenido"].startswith("No se ejecuta: alta no pedida")
    finally:
        await m.detener()


async def test_precondicion_exige_consultar_al_asesor_antes_del_efecto(tmp_path):
    pregunta = {"herramienta": {"nombre": "consultar_experto", "argumentos": {"pregunta": "¿Abro?"}}}
    d = _cfg(tmp_path, {"soporte_ligero": [ALTA, pregunta, ALTA, "Abierto S-1"], "experto": ["Sí, ábrelo."]})
    d["agentes"]["soporte_ligero"]["herramientas"] = ["prueba_alta"]
    d["gobernanza"]["precondiciones"] = [{"herramienta": "prueba_alta", "exige_consulta": True}]
    d["equipos"]["t_s"] = {"modo": "unico", "agentes": ["soporte_ligero"]}
    m = await crear_motor(d)
    try:
        r = await m.ejecutar("t_s", "Abre expediente de P-1")
        assert LLAMADAS == [{"poliza": "P-1"}]                          # solo la que siguió a la consulta
        assert "consultar al experto" in r["pizarra"]["_bloqueos"][0]["motivos"][0]
        assert r["pizarra"]["_consultas"] == {"soporte_ligero": 1}
    finally:
        await m.detener()


def test_precondicion_sin_condicion_no_valida(tmp_path):
    d = config_demo(tmp_path)
    d["gobernanza"]["precondiciones"] = [{"herramienta": "calcular"}, {"herramienta": "x", "si_entrada": "("}]
    with pytest.raises(ValueError) as e:
        SistemaCfg.model_validate(d)
    assert "no comprueba nada" in str(e.value) and "patrón no válido" in str(e.value)


# -- asesor ---------------------------------------------------------------------

async def test_asesor_con_contexto_minimo_sin_herramientas_y_con_tope(tmp_path):
    pregunta = {"herramienta": {"nombre": "consultar_experto", "argumentos": {"pregunta": "¿Abro expediente?"}}}
    d = _cfg(tmp_path, {"soporte_ligero": [ALTA, pregunta, pregunta, "Hecho con criterio"],
                        "experto": ["Sí: la póliza está vigente."]})
    d["agentes"]["soporte_ligero"]["herramientas"] = ["prueba_alta"]
    d["equipos"]["t_s"] = {"modo": "unico", "agentes": ["soporte_ligero"]}
    m = await crear_motor(d)
    try:
        r = await m.ejecutar("t_s", "Se ha inundado la cocina, póliza P-1")
        assert r["estado"] == "completada"
        hist = m.proveedores["simulado"].historial
        consultas = [h for h in hist if h["agente"] == "experto"]
        assert len(consultas) == 1                                   # asesor_max_usos: 1 en la demo
        assert consultas[0]["herramientas"] == []                   # el experto no actúa
        assert "¿Abro expediente?" in consultas[0]["entrada"] and "S-1" in consultas[0]["entrada"]
        assert "inundado" in consultas[0]["entrada"]
        resultados = [h["entrada"] for h in hist if h["agente"] == "soporte_ligero" and isinstance(h["entrada"], list)]
        assert "Ya has consultado 1 veces" in resultados[-1][0]["contenido"]
        agentes = [s["nombre"] for s in m.almacen.spans(r["id"]) if s["tipo"] == "agente"]
        assert agentes == ["soporte_ligero", "experto"]              # coste del asesor trazado aparte
        assert all(h["herramienta"] != "consultar_experto" for h in m.almacen.ejecucion(r["id"])["pizarra"]["_hechos"])
    finally:
        await m.detener()


# -- verificaciones -------------------------------------------------------------

async def test_verificacion_reintenta_una_vez_con_los_fallos_y_los_hechos(tmp_path):
    d = _cfg(tmp_path, {"soporte": [ALTA, "Hemos abierto su expediente.", ALTA, "Expediente S-1 abierto."]},
             verificaciones=[{"nombre": "dar el número", "aplica_a": "t_s", "si_herramienta": "prueba_alta",
                              "exige_resultado": "numero"}])
    d["equipos"]["t_s"] = {"modo": "unico", "agentes": ["soporte"]}
    m = await crear_motor(d)
    try:
        r = await m.ejecutar("t_s", "Abre expediente de P-1")
        assert r["salida"] == "Expediente S-1 abierto."
        assert LLAMADAS == [{"poliza": "P-1"}]                      # el reintento no duplicó el alta
        v = r["pizarra"]["_verificaciones"]
        assert [x["fallos"] != [] for x in v] == [True, False]
        reintento = [h for h in m.proveedores["simulado"].historial if h["agente"] == "soporte"][2]["entrada"]
        assert "falta «S-1»" in reintento and "prueba_alta" in reintento
    finally:
        await m.detener()


async def test_verificacion_marcar_no_reintenta_y_exige_herramienta(tmp_path):
    d = _cfg(tmp_path, {"soporte": ["Le pedimos más datos."]},
             verificaciones=[{"nombre": "abrir si es siniestro", "aplica_a": "t_s", "exige_herramienta": "prueba_alta",
                              "si_entrada": "(?i)siniestro", "al_fallar": "marcar"}])
    d["equipos"]["t_s"] = {"modo": "unico", "agentes": ["soporte"]}
    m = await crear_motor(d)
    try:
        r = await m.ejecutar("t_s", "Tengo un siniestro")
        assert r["pizarra"]["_verificaciones"][0]["fallos"] == ["abrir si es siniestro: no se usó prueba_alta"]
        assert len([h for h in m.proveedores["simulado"].historial if h["agente"] == "soporte"]) == 1
        r2 = await m.ejecutar("t_s", "Una duda de facturación")
        assert r2["pizarra"]["_verificaciones"][0]["fallos"] == []
    finally:
        await m.detener()


# -- cascada --------------------------------------------------------------------

def _cascada(tmp_path, guion, verificador=None):
    d = _cfg(tmp_path, guion, verificaciones=[
        {"nombre": "sin marcadores", "aplica_a": "t_c", "prohibido": [r"\[[^\]]+\]"]},
        {"nombre": "dar el número", "aplica_a": "t_c", "si_herramienta": "prueba_alta", "exige_resultado": "numero"}])
    for a in ("soporte_ligero", "soporte_experto"):
        d["agentes"][a] = {"hereda": "soporte", "herramientas": ["prueba_alta"]}
    d["equipos"]["t_c"] = {"modo": "cascada", "agentes": ["soporte_ligero", "soporte_experto"],
                           "opciones": {"verificador": verificador} if verificador else {}}
    return d


async def test_cascada_escala_con_los_hechos_sin_repetir_efectos(tmp_path):
    m = await crear_motor(_cascada(tmp_path, {
        "soporte_ligero": [ALTA, "Abierto. Atentamente, [Nombre]"],
        "soporte_experto": [ALTA, "Expediente S-1 abierto; le llamará un perito."]}))
    try:
        r = await m.ejecutar("t_c", "Siniestro en P-1")
        assert r["salida"] == "Expediente S-1 abierto; le llamará un perito."
        assert r["datos"] == {"nivel": "soporte_experto", "escalados": 1, "fallos": []}
        assert LLAMADAS == [{"poliza": "P-1"}]
        entrada_experto = [h for h in m.proveedores["simulado"].historial if h["agente"] == "soporte_experto"][0]
        assert "S-1" in entrada_experto["entrada"] and "sin marcadores" in entrada_experto["entrada"]
    finally:
        await m.detener()


async def test_cascada_no_escala_si_el_barato_basta(tmp_path):
    m = await crear_motor(_cascada(tmp_path, {"soporte_ligero": [ALTA, "Expediente S-1 abierto."]}))
    try:
        r = await m.ejecutar("t_c", "Siniestro en P-1")
        assert r["datos"] == {"nivel": "soporte_ligero", "escalados": 0, "fallos": []}
        assert not [h for h in m.proveedores["simulado"].historial if h["agente"] == "soporte_experto"]
    finally:
        await m.detener()


async def test_cascada_escala_si_el_verificador_suspende(tmp_path):
    m = await crear_motor(_cascada(tmp_path, {
        "soporte_ligero": ["Le pedimos más datos antes de nada."],
        "revisor": [{"json": {"aprobado": False, "fallos": "No abrió el expediente que pedía el siniestro"}}],
        "soporte_experto": [ALTA, "Expediente S-1 abierto."]}, verificador="revisor"))
    try:
        r = await m.ejecutar("t_c", "Siniestro en P-1")
        assert r["datos"]["nivel"] == "soporte_experto" and r["datos"]["escalados"] == 1
        rev = [h for h in m.proveedores["simulado"].historial if h["agente"] == "revisor"][0]
        assert rev["esquema"] and "Hechos registrados" in rev["entrada"]
        exp = [h for h in m.proveedores["simulado"].historial if h["agente"] == "soporte_experto"][0]
        assert "No abrió el expediente" in exp["entrada"]
    finally:
        await m.detener()


async def test_secuencial_pasa_hechos(tmp_path):
    d = _cfg(tmp_path, {"soporte": [ALTA, "Gestionado"], "redactor": ["Carta"]})
    d["equipos"]["t_seq"] = {"modo": "secuencial", "agentes": ["soporte", "redactor"], "opciones": {"pasar": "hechos"}}
    m = await crear_motor(d)
    try:
        await m.ejecutar("t_seq", "Siniestro P-1")
        red = [h for h in m.proveedores["simulado"].historial if h["agente"] == "redactor"][0]["entrada"]
        assert "Hechos registrados" in red and "S-1" in red
    finally:
        await m.detener()


# -- coordinación entre ejecuciones ----------------------------------------------

async def test_limitador_de_cuota_hace_esperar_cuando_se_agota():
    from agentica.coordinacion import LimitadorCuota
    lim = LimitadorCuota(100, ventana_s=0.4)
    r1, e1 = await lim.admitir()
    lim.consumir(r1, 100)
    r2, e2 = await lim.admitir()
    assert e1 < 0.05 and e2 >= 0.3                                        # esperó a que saliera de la ventana


async def test_cuota_por_modelo_entre_ejecuciones_queda_en_la_traza(tmp_path):
    d = _cfg(tmp_path, {"soporte": ["uno", "dos"]})
    d["gobernanza"]["cuotas"] = [{"modelo": "mock-1", "tokens_minuto": 10, "ventana_s": 0.4}]
    d["equipos"]["t_s"] = {"modo": "unico", "agentes": ["soporte"]}
    m = await crear_motor(d)
    try:
        await m.ejecutar("t_s", "Primera petición bastante larga para gastar la cuota")
        r = await m.ejecutar("t_s", "Segunda")
        llm = [s for s in m.almacen.spans(r["id"]) if s["tipo"] == "llm"]
        assert llm[0]["datos"]["espera_cuota_s"] >= 0.2
    finally:
        await m.detener()


async def test_efecto_unico_no_se_repite_entre_ejecuciones(tmp_path):
    d = _cfg(tmp_path, {"soporte": [ALTA, "Abierto S-1", ALTA, "Ya estaba abierto: S-1"]})
    d["gobernanza"]["efectos_unicos"] = [{"herramienta": "prueba_alta", "clave": ["poliza"]}]
    d["equipos"]["t_s"] = {"modo": "unico", "agentes": ["soporte"]}
    m = await crear_motor(d)
    try:
        r1 = await m.ejecutar("t_s", "Abre expediente P-1 (web)")
        r2 = await m.ejecutar("t_s", "Abre expediente P-1 (teléfono)")
        assert LLAMADAS == [{"poliza": "P-1"}]                           # una sola alta entre las dos
        hechos = [r["pizarra"]["_hechos"][0] for r in (r1, r2)]
        assert sorted(bool(h.get("compartido")) for h in hechos) == [False, True]
        assert all(h["resultado"]["numero"] == "S-1" for h in hechos)   # la segunda comunica la misma referencia
        assert "efecto_compartido_evitado" in [a["accion"] for a in m.almacen.auditoria()]
    finally:
        await m.detener()
