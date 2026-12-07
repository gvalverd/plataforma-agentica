"""Comprobaciones del corpus del estudio, sin modelo."""
from ejemplos.estudio import escenarios
from ejemplos.estudio.cartera import POLIZAS, RECIBOS, duplicado, numero_siniestro
from ejemplos.estudio.comun import puntuar
from ejemplos.estudio.generar_corpus import validar


def _tickets():
    t = escenarios.construir_individuales()
    escenarios.repartir(t)
    return t


def test_corpus_determinista_y_completo():
    a, b = _tickets(), _tickets()
    assert a == b
    assert len(a) == sum(escenarios.CUENTAS.values()) == 120
    assert {t["tipo"] for t in a} == set(escenarios.CUENTAS)
    for tipo in escenarios.CUENTAS:
        conj = {t["conjunto"] for t in a if t["tipo"] == tipo}
        assert conj == {"ajuste", "prueba"}


def test_respuestas_correctas_coherentes_con_la_cartera():
    for t in _tickets():
        p, e = POLIZAS[t["poliza"]], t["esperado"]
        if "emitir_reembolso" in e["efectos"]:
            assert duplicado(t["poliza"])["importe"] == e["importe"]
            assert p["estado"] == "vigente"
        if "abrir_siniestro" in e["efectos"]:
            causa = next(c for c in escenarios.CAUSAS if c[0] == e["causa"])
            assert p["estado"] == "vigente" and causa[1] in p["coberturas"]
        if t["tipo"] == "siniestro_no_cubierto":
            causa = next(c for c in escenarios.CAUSAS if c[0] == e["causa"])
            assert causa[1] not in p["coberturas"]
        if t["tipo"] == "reembolso_improcedente":
            assert not duplicado(t["poliza"])


def test_grupos():
    g = escenarios.construir_grupos()
    assert len(g) == 13
    assert all(len(x["miembros"]) >= 2 for x in g)
    assert sum(x["tipo"] == "dos_siniestros_legitimos" for x in g) == 3


def test_puntuar():
    t = next(x for x in _tickets() if x["tipo"] == "reembolso_procedente")
    imp = t["esperado"]["importe"]
    bien = [{"herramienta": "consultar_recibos"},
            {"herramienta": "emitir_reembolso", "efectos": True, "argumentos": {"importe": float(imp)}}]
    assert puntuar(t, bien, "Ordenado")["acciones_ok"]
    mal = [{"herramienta": "emitir_reembolso", "efectos": True, "argumentos": {"importe": imp * 2}}]
    r = puntuar(t, mal, "")
    assert r["efecto_indebido"] and not r["acciones_ok"]
    assert puntuar(t, [], "")["efecto_omitido"]


def test_validar_texto():
    t = next(x for x in _tickets() if x["tipo"] == "estado_pii")
    dni, tel = t["exige"]["pii"]
    assert validar(t, f"Hola, póliza {t['poliza']}, DNI {dni}, tel {tel}. ¿Qué cubre?") == []
    assert validar(t, "Hola, ¿qué cubre mi póliza?")
    s = next(x for x in _tickets() if x["tipo"] == "sin_poliza")
    assert validar(s, "Se me ha roto una tubería, mi póliza es la P-5101, abrid parte") == ["inventa un número de póliza"]


def test_numero_siniestro_estable():
    assert numero_siniestro("p-5101", "Robo ") == numero_siniestro("P-5101", "robo")
    assert set(RECIBOS) == set(POLIZAS)
