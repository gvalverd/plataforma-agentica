"""Buses de eventos gestionados de cada nube (y Redis).

Cada clase acepta un `cliente` ya construido para inyectarlo en tests o
reutilizar credenciales; si no se pasa, se crea con las credenciales por
defecto del entorno (rol IAM, cuenta de servicio, identidad gestionada…).

| tipo         | Publica en                      | Consume de                          |
|--------------|---------------------------------|-------------------------------------|
| sqs          | cola SQS                        | la misma cola                       |
| eventbridge  | bus de EventBridge (detail-type = tema) | cola SQS destino de una regla |
| pubsub       | tema de Pub/Sub (atributo tema) | suscripción pull                    |
| servicebus   | cola o tema de Service Bus      | cola o suscripción                  |
| redis        | stream de Redis                 | grupo de consumidores               |
"""
from __future__ import annotations

import json
import logging
import socket
from typing import Any

from ..nubes.secretos import resolver_secreto
from .bus import BusSondeo
from .modelo import Evento

log = logging.getLogger("agentica.eventos")


class BusSQS(BusSondeo):
    tipo = "sqs"

    def __init__(self, cola_url: str, region: str | None = None, cliente: Any = None, **kw: Any):
        super().__init__(**kw)
        self.cola_url = cola_url
        if cliente is None:
            import boto3
            cliente = boto3.client("sqs", region_name=region)
        self.cli = cliente

    async def publicar(self, ev: Evento) -> None:
        import asyncio
        await asyncio.to_thread(self.cli.send_message, QueueUrl=self.cola_url, MessageBody=ev.a_json(),
                                MessageAttributes={"tema": {"DataType": "String", "StringValue": ev.tema}})

    def _recibir(self) -> list[Any]:
        r = self.cli.receive_message(QueueUrl=self.cola_url, MaxNumberOfMessages=10,
                                     WaitTimeSeconds=self.espera_s, MessageAttributeNames=["All"])
        return r.get("Messages", [])

    def _a_evento(self, m: Any) -> Evento:
        return Evento.desde_mensaje(m["Body"])

    def _confirmar(self, m: Any) -> None:
        self.cli.delete_message(QueueUrl=self.cola_url, ReceiptHandle=m["ReceiptHandle"])


class BusEventBridge(BusSondeo):
    """Publica en EventBridge. Para consumir, crea una regla que envíe a una
    cola SQS y pasa `cola_url`; sin ella, el bus solo publica."""
    tipo = "eventbridge"

    def __init__(self, bus_nombre: str = "default", fuente: str = "agentica", cola_url: str | None = None,
                 region: str | None = None, cliente: Any = None, cliente_sqs: Any = None, **kw: Any):
        super().__init__(**kw)
        self.bus_nombre, self.fuente = bus_nombre, fuente
        if cliente is None:
            import boto3
            cliente = boto3.client("events", region_name=region)
        self.cli = cliente
        self.sqs = BusSQS(cola_url, region=region, cliente=cliente_sqs, **kw) if cola_url else None

    async def publicar(self, ev: Evento) -> None:
        import asyncio
        r = await asyncio.to_thread(self.cli.put_events, Entries=[{
            "Source": self.fuente, "DetailType": ev.tema, "Detail": ev.a_json(), "EventBusName": self.bus_nombre}])
        if r.get("FailedEntryCount"):
            raise RuntimeError(f"EventBridge rechazó el evento: {r.get('Entries')}")

    async def iniciar(self, despachar) -> None:
        if self.sqs:
            await self.sqs.iniciar(despachar)
        else:
            log.warning("EventBridge sin cola_url: este proceso solo publica eventos")

    async def detener(self) -> None:
        if self.sqs:
            await self.sqs.detener()


class BusPubSub(BusSondeo):
    tipo = "pubsub"

    def __init__(self, proyecto: str, tema: str, suscripcion: str | None = None, publicador: Any = None,
                 suscriptor: Any = None, **kw: Any):
        super().__init__(**kw)
        from google.cloud import pubsub_v1  # noqa: F401  (comprueba el extra)
        self.publicador = publicador or pubsub_v1.PublisherClient()
        self.tema_ruta = self.publicador.topic_path(proyecto, tema)
        self.suscriptor = None
        if suscripcion:
            self.suscriptor = suscriptor or pubsub_v1.SubscriberClient()
            self.sus_ruta = self.suscriptor.subscription_path(proyecto, suscripcion)

    async def publicar(self, ev: Evento) -> None:
        import asyncio
        futuro = self.publicador.publish(self.tema_ruta, ev.a_json().encode("utf-8"), tema=ev.tema)
        await asyncio.to_thread(futuro.result, 30)

    async def iniciar(self, despachar) -> None:
        if self.suscriptor:
            await super().iniciar(despachar)

    def _recibir(self) -> list[Any]:
        r = self.suscriptor.pull(request={"subscription": self.sus_ruta, "max_messages": 10},
                                 timeout=self.espera_s + 5)
        return list(r.received_messages)

    def _a_evento(self, m: Any) -> Evento:
        datos = m.message.data.decode("utf-8")
        try:
            return Evento.desde_mensaje(datos)
        except ValueError:
            tema = dict(m.message.attributes).get("tema")
            if not tema:
                raise
            return Evento(tema=tema, payload=json.loads(datos), origen="servicio:pubsub")

    def _confirmar(self, m: Any) -> None:
        self.suscriptor.acknowledge(request={"subscription": self.sus_ruta, "ack_ids": [m.ack_id]})


class BusServiceBus(BusSondeo):
    """Azure Service Bus. Autenticación con `conexion` (referencia a secreto)
    o con `espacio` (FQDN) + identidad gestionada / DefaultAzureCredential."""
    tipo = "servicebus"

    def __init__(self, cola: str | None = None, tema: str | None = None, suscripcion: str | None = None,
                 conexion: str | None = None, espacio: str | None = None, cliente: Any = None, **kw: Any):
        super().__init__(**kw)
        if not (cola or tema):
            raise ValueError("servicebus necesita 'cola' o 'tema'")
        self.cola, self.tema, self.suscripcion = cola, tema, suscripcion
        self._conexion, self._espacio = conexion, espacio
        self.cli = cliente or self._nuevo_cliente()
        self.cli_rx = None
        self.receptor = None

    def _nuevo_cliente(self) -> Any:
        from azure.servicebus import ServiceBusClient
        if self._conexion:
            return ServiceBusClient.from_connection_string(resolver_secreto(self._conexion))
        from azure.identity import DefaultAzureCredential
        return ServiceBusClient(fully_qualified_namespace=self._espacio, credential=DefaultAzureCredential())

    async def publicar(self, ev: Evento) -> None:
        import asyncio
        from azure.servicebus import ServiceBusMessage

        def enviar() -> None:
            emisor = self.cli.get_queue_sender(self.cola) if self.cola else self.cli.get_topic_sender(self.tema)
            with emisor:
                emisor.send_messages(ServiceBusMessage(ev.a_json(), subject=ev.tema,
                                                       application_properties={"tema": ev.tema}))
        await asyncio.to_thread(enviar)

    async def iniciar(self, despachar) -> None:
        if self.cola or self.suscripcion:
            await super().iniciar(despachar)

    def _preparar(self) -> None:
        self.cli_rx = self._nuevo_cliente() if (self._conexion or self._espacio) else self.cli
        self.receptor = (self.cli_rx.get_queue_receiver(self.cola) if self.cola
                         else self.cli_rx.get_subscription_receiver(self.tema, self.suscripcion))

    def _recibir(self) -> list[Any]:
        return list(self.receptor.receive_messages(max_message_count=10, max_wait_time=self.espera_s))

    def _a_evento(self, m: Any) -> Evento:
        cuerpo = m.body if isinstance(m.body, (bytes, str)) else b"".join(m.body)
        return Evento.desde_mensaje(cuerpo)

    def _confirmar(self, m: Any) -> None:
        self.receptor.complete_message(m)


class BusRedis(BusSondeo):
    tipo = "redis"

    def __init__(self, url: str = "redis://localhost:6379/0", stream: str = "agentica", grupo: str = "agentica",
                 consumidor: str | None = None, cliente: Any = None, **kw: Any):
        super().__init__(**kw)
        if cliente is None:
            import redis
            cliente = redis.Redis.from_url(resolver_secreto(url))
        self.cli, self.stream, self.grupo = cliente, stream, grupo
        self.consumidor = consumidor or socket.gethostname()

    async def publicar(self, ev: Evento) -> None:
        import asyncio
        await asyncio.to_thread(self.cli.xadd, self.stream, {"evento": ev.a_json()})

    def _preparar(self) -> None:
        try:
            self.cli.xgroup_create(self.stream, self.grupo, id="0", mkstream=True)
        except Exception as e:  # el grupo ya existe
            if "BUSYGROUP" not in str(e):
                raise

    def _recibir(self) -> list[Any]:
        r = self.cli.xreadgroup(self.grupo, self.consumidor, {self.stream: ">"}, count=10,
                                block=self.espera_s * 1000) or []
        return [(mid, campos) for _, mensajes in r for mid, campos in mensajes]

    def _a_evento(self, m: Any) -> Evento:
        campos = m[1]
        valor = campos.get(b"evento") or campos.get("evento")
        return Evento.desde_mensaje(valor)

    def _confirmar(self, m: Any) -> None:
        self.cli.xack(self.stream, self.grupo, m[0])
