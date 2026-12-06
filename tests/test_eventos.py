from __future__ import annotations

import asyncio
import base64
import json

import pytest

from agentica.eventos import BusSQLite, Evento, renderizar
from agentica.eventos.nube import BusSQS
from agentica.serverless import evento_desde_cloudevent, eventos_desde_lambda

from .conftest import config_demo, crear_motor


async def _esperar(cond, segundos: float = 5.0):
    for _ in range(int(segundos / 0.02)):
        if cond():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("No se cumplió la condición a tiempo")


@pytest.mark.parametrize("bus", ["memoria", "sqlite"])
async def test_suscripcion_dispara_equipo_y_encadena_resultado(tmp_path, bus):
    d = config_demo(tmp_path)
    d["eventos"]["bus"] = {"tipo": bus, "opciones": {"intervalo": 0.05} if bus == "sqlite" else {}}
    m = await crear_motor(d)
    try:
        ev = await m.emitir("tickets.nuevo", {"texto": "La app falla al pagar"}, origen="servicio:web")
        await _esperar(lambda: m.almacen.eventos(tema="tickets.resuelto"))
        ej = m.almacen.ejecuciones(objetivo="t_router")[0]
        assert ej["entrada"] == "La app falla al pagar" and ej["evento_id"] == ev.id
        resuelto = m.almacen.eventos(tema="tickets.resuelto")[0]
        assert resuelto["causa"] == ev.id and resuelto["profundidad"] == 1
        assert resuelto["correlacion"] == ej["correlacion"]
        await _esperar(lambda: m.almacen.evento(ev.id)["estado"] == "hecho")
        # tickets.resuelto no tiene suscriptores
        await _esperar(lambda: m.almacen.evento(resuelto["id"])["estado"] == "sin_suscriptor")
    finally:
        await m.detener()


async def test_idempotencia_por_clave(motor):
    a = await motor.emitir("otro.tema", {"x": 1}, clave="pedido-42")
    b = await motor.emitir("otro.tema", {"x": 2}, clave="pedido-42")
    assert a.id == b.id and len(motor.almacen.eventos(tema="otro.tema")) == 1


async def test_entrega_duplicada_se_procesa_una_vez(motor):
    ev = Evento(tema="tickets.nuevo", payload={"texto": "hola"})
    await asyncio.gather(motor.disparador.despachar(ev), motor.disparador.despachar(ev))
    assert len(motor.almacen.ejecuciones(objetivo="t_router")) == 1


async def test_reintentos_y_cola_de_muertos(tmp_path):
    from agentica.proveedores.mock import ProveedorMock

    class SiempreFalla(ProveedorMock):
        def paso(self, *a, **kw):
            raise RuntimeError("servicio caído")

    d = config_demo(tmp_path)
    d["eventos"]["suscripciones"][0]["reintentos"] = 2
    m = await crear_motor(d, proveedores={"simulado": SiempreFalla()})
    try:
        ev = await m.emitir("tickets.nuevo", {"texto": "x"})
        await _esperar(lambda: m.almacen.evento(ev.id)["estado"] == "muerto")
        fila = m.almacen.evento(ev.id)
        assert fila["intentos"] == 3 and "servicio caído" in fila["error"]
        assert len(m.almacen.ejecuciones(objetivo="t_router")) == 3
        assert any(x["tipo"] == "sistema.evento.muerto" for x in m.obs.recientes)
        assert await m.reintentar_evento(ev.id, "ana")
    finally:
        await m.detener()


async def test_cascada_de_eventos_limitada(tmp_path):
    d = config_demo(tmp_path)
    d["gobernanza"]["max_profundidad_eventos"] = 1
    d["eventos"]["suscripciones"] = [
        {"tema": "eco.*", "equipo": "t_unico", "publicar_resultado_en": "eco.siguiente", "reintentos": 0}]
    m = await crear_motor(d)
    try:
        await m.emitir("eco.inicio", {})
        await _esperar(lambda: m.almacen.eventos(estado="muerto"))
        temas = sorted(e["tema"] for e in m.almacen.eventos())
        assert temas == ["eco.inicio", "eco.siguiente"]
    finally:
        await m.detener()


async def test_filtro_de_suscripcion(tmp_path):
    d = config_demo(tmp_path)
    d["eventos"]["suscripciones"] = [{"tema": "pedidos.*", "equipo": "t_unico", "filtro": {"pais": "ES"}}]
    m = await crear_motor(d)
    try:
        a = await m.emitir("pedidos.nuevo", {"pais": "FR"})
        b = await m.emitir("pedidos.nuevo", {"pais": "ES"})
        await _esperar(lambda: m.almacen.evento(b.id)["estado"] == "hecho")
        await _esperar(lambda: m.almacen.evento(a.id)["estado"] == "sin_suscriptor")
    finally:
        await m.detener()


def test_renderizar_plantillas():
    ev = Evento(tema="t", payload={"cliente": {"nombre": "Ana"}, "lineas": [1, 2]}, origen="api")
    assert renderizar("Hola {payload.cliente.nombre} ({tema}, {origen})", ev) == "Hola Ana (t, api)"
    assert renderizar("{payload.lineas}", ev) == "[\n 1,\n 2\n]"
    assert renderizar("{payload.falta}", ev) == ""


def test_sobres_de_nube():
    propio = Evento(tema="a.b", payload={"x": 1})
    eb = {"detail-type": "a.b", "source": "agentica", "detail": propio.a_dict()}
    assert Evento.desde_mensaje(eb).id == propio.id
    externo = {"detail-type": "Object Created", "source": "aws.s3", "id": "e1", "detail": {"bucket": "b"}}
    e = Evento.desde_mensaje(externo)
    assert (e.tema, e.origen, e.payload) == ("Object Created", "servicio:aws.s3", {"bucket": "b"})
    sns = {"Type": "Notification", "Message": propio.a_json()}
    assert Evento.desde_mensaje(json.dumps(sns)).id == propio.id
    with pytest.raises(ValueError):
        Evento.desde_mensaje({"sin": "tema"})


def test_adaptadores_serverless():
    ev = Evento(tema="t.x", payload={"a": 1})
    sqs = {"Records": [{"body": ev.a_json()}]}
    assert eventos_desde_lambda(sqs)[0].id == ev.id
    apigw = {"body": json.dumps({"tema": "t.y", "payload": {"b": 2}})}
    assert eventos_desde_lambda(apigw)[0].tema == "t.y"
    s3 = {"Records": [{"eventName": "ObjectCreated:Put", "s3": {"bucket": {"name": "b"}, "object": {"key": "k"}}}]}
    assert eventos_desde_lambda(s3)[0].tema == "s3.objectcreated"
    ce = {"type": "google.cloud.pubsub.topic.v1.messagePublished", "source": "//pubsub",
          "data": {"message": {"data": base64.b64encode(ev.a_json().encode()).decode()}}}
    assert evento_desde_cloudevent(ce).id == ev.id


class SQSFalso:
    def __init__(self):
        self.cola: list[dict] = []
        self.borrados: list[str] = []

    def send_message(self, QueueUrl, MessageBody, MessageAttributes):
        self.cola.append({"Body": MessageBody, "ReceiptHandle": f"r{len(self.cola)}"})

    def receive_message(self, **kw):
        msgs, self.cola = self.cola[:10], self.cola[10:]
        return {"Messages": msgs}

    def delete_message(self, QueueUrl, ReceiptHandle):
        self.borrados.append(ReceiptHandle)


async def test_bus_sqs_con_cliente_inyectado():
    sqs = SQSFalso()
    bus = BusSQS("https://sqs/cola", cliente=sqs, espera_s=0)
    recibidos: list[Evento] = []

    async def despachar(ev):
        recibidos.append(ev)

    await bus.iniciar(despachar)
    try:
        await bus.publicar(Evento(tema="a", payload={"n": 1}))
        await _esperar(lambda: recibidos and sqs.borrados)
        assert recibidos[0].tema == "a" and sqs.borrados == ["r0"]
    finally:
        await bus.detener()


async def test_bus_sqlite_recupera_tras_caida():
    from agentica.almacen import Almacen
    alm = Almacen(":memory:")
    alm.guardar_evento(Evento(tema="a").a_dict(), estado="procesando")   # quedó a medias
    vistos = []

    async def despachar(ev, reclamado=False):
        vistos.append(ev.tema)
        alm.marcar_evento(ev.id, "hecho")

    bus = BusSQLite(alm, intervalo=0.02)
    await bus.iniciar(despachar)
    try:
        await _esperar(lambda: vistos == ["a"])
    finally:
        await bus.detener()
