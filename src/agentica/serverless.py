"""Entradas serverless: AWS Lambda, Google Cloud Functions/Run y Azure Functions.

Dos maneras de usarlas:

1. **Reenvío** (recomendado): la función traduce el evento de la nube y lo
   publica en la API de la plataforma (`AGENTICA_URL`, `AGENTICA_TOKEN`). La
   plataforma corre como servicio (contenedor) y la función es un adaptador
   ligero.
2. **Embebido**: la función ejecuta el agente o equipo dentro de sí misma
   (`AGENTICA_CONFIG`, `AGENTICA_OBJETIVO`). Útil para cargas puntuales; el
   almacén debe estar en un disco compartido o ser `:memory:`.

Ejemplos de handler:
    AWS:   agentica.serverless.lambda_handler
    GCP:   agentica.serverless.gcp_handler      (functions-framework, CloudEvent)
    Azure: agentica.serverless.azure_handler    (Service Bus o Event Grid)
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
from typing import Any

import httpx

from .eventos import Disparador, Evento


def eventos_desde_lambda(evento: dict) -> list[Evento]:
    if "Records" in evento:
        res = []
        for r in evento["Records"]:
            if "body" in r:                                  # SQS
                res.append(Evento.desde_mensaje(r["body"], "servicio:sqs"))
            elif "Sns" in r:                                 # SNS
                res.append(Evento.desde_mensaje(r["Sns"]["Message"], "servicio:sns"))
            elif "kinesis" in r:                             # Kinesis
                res.append(Evento.desde_mensaje(base64.b64decode(r["kinesis"]["data"]), "servicio:kinesis"))
            elif "s3" in r:                                  # S3
                res.append(Evento(tema=f"s3.{r['eventName'].split(':')[0].lower()}", origen="servicio:s3",
                                  payload={"bucket": r["s3"]["bucket"]["name"], "clave": r["s3"]["object"]["key"]}))
        return res
    if "detail-type" in evento:                              # EventBridge
        return [Evento.desde_mensaje(evento)]
    if "body" in evento:                                     # API Gateway / URL de función
        cuerpo = evento["body"]
        if evento.get("isBase64Encoded"):
            cuerpo = base64.b64decode(cuerpo)
        return [Evento.desde_mensaje(cuerpo, "servicio:http")]
    return [Evento.desde_mensaje(evento)]


def evento_desde_cloudevent(ce: Any) -> Evento:
    """CloudEvent de Pub/Sub (Eventarc) o cualquier otro CloudEvent."""
    datos = ce.data if hasattr(ce, "data") else ce.get("data", {})
    atributos = ce if isinstance(ce, dict) else getattr(ce, "_attributes", {})
    if isinstance(datos, dict) and "message" in datos:     # Pub/Sub
        msg = datos["message"]
        cuerpo = base64.b64decode(msg.get("data", "")).decode("utf-8") or "{}"
        try:
            return Evento.desde_mensaje(cuerpo, "servicio:pubsub")
        except ValueError:
            tema = (msg.get("attributes") or {}).get("tema", "pubsub.mensaje")
            return Evento(tema=tema, payload=json.loads(cuerpo), origen="servicio:pubsub")
    tipo = atributos.get("type", "cloudevent")
    return Evento(tema=tipo, payload=datos if isinstance(datos, dict) else {"valor": datos},
                  origen=f"servicio:{atributos.get('source', 'gcp')}")


def evento_desde_azure(msg: Any) -> Evento:
    """Mensaje de Service Bus (`func.ServiceBusMessage`) o evento de Event Grid."""
    if hasattr(msg, "get_body"):
        return Evento.desde_mensaje(msg.get_body(), "servicio:servicebus")
    if hasattr(msg, "get_json"):                              # Event Grid
        return Evento(tema=msg.event_type, payload=msg.get_json() or {}, origen=f"servicio:{msg.topic}")
    return Evento.desde_mensaje(msg)


def reenviar(eventos: list[Evento], url: str | None = None, token: str | None = None) -> list[dict]:
    url = (url or os.environ["AGENTICA_URL"]).rstrip("/")
    token = token or os.environ.get("AGENTICA_TOKEN")
    cab = {"Authorization": f"Bearer {token}"} if token else {}
    res = []
    with httpx.Client(timeout=30, headers=cab) as cli:
        for ev in eventos:
            r = cli.post(f"{url}/api/eventos", json={"tema": ev.tema, "payload": ev.payload, "origen": ev.origen,
                                                    "clave": ev.clave or ev.id, "correlacion": ev.correlacion})
            r.raise_for_status()
            res.append(r.json())
    return res


def ejecutar_embebido(eventos: list[Evento], config: str | None = None, objetivo: str | None = None) -> list[dict]:
    """Ejecuta el objetivo (o las suscripciones si no se indica) dentro de la función."""
    from .motor import Motor

    async def correr() -> list[dict]:
        motor = Motor.desde_fichero(config or os.environ["AGENTICA_CONFIG"])
        obj = objetivo or os.environ.get("AGENTICA_OBJETIVO")
        salida = []
        for ev in eventos:
            if obj:
                r = await motor.ejecutar(obj, json.dumps(ev.payload, ensure_ascii=False), origen=f"evento:{ev.tema}",
                                         evento=ev.a_dict())
                salida.append({"ejecucion": r["id"], "estado": r["estado"], "salida": r["salida"]})
            else:
                await Disparador(motor).despachar(ev)
                salida.append({"evento": ev.id, "estado": motor.almacen.evento(ev.id)["estado"]})
        return salida

    return asyncio.run(correr())


def _despachar(eventos: list[Evento]) -> list[dict]:
    if os.environ.get("AGENTICA_URL"):
        return reenviar(eventos)
    return ejecutar_embebido(eventos)


def lambda_handler(evento: dict, contexto: Any = None) -> dict:
    res = _despachar(eventos_desde_lambda(evento))
    return {"statusCode": 202, "body": json.dumps(res, ensure_ascii=False)}


def gcp_handler(cloud_event: Any) -> str:
    return json.dumps(_despachar([evento_desde_cloudevent(cloud_event)]), ensure_ascii=False)


def azure_handler(msg: Any) -> None:
    _despachar([evento_desde_azure(msg)])
