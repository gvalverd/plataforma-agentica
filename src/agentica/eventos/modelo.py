"""Evento: la unidad de comunicación entre agentes, equipos y servicios externos."""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Evento:
    tema: str
    payload: dict[str, Any] = field(default_factory=dict)
    origen: str = "api"                     # agente:x | equipo:x | api | servicio:x | sistema
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    correlacion: str | None = None          # agrupa todo lo que nace de una misma petición
    causa: str | None = None                # id del evento que lo provocó
    clave: str | None = None                # idempotencia: misma clave = mismo evento
    creado: float = field(default_factory=time.time)
    profundidad: int = 0                    # longitud de la cadena causal (corta cascadas)

    def a_dict(self) -> dict:
        return asdict(self)

    def a_json(self) -> str:
        return json.dumps(self.a_dict(), ensure_ascii=False, default=str)

    @classmethod
    def desde_dict(cls, d: dict) -> "Evento":
        campos = {k: d[k] for k in cls.__dataclass_fields__ if k in d and d[k] is not None}
        if not isinstance(campos.get("payload", {}), dict):
            campos["payload"] = {"valor": campos["payload"]}
        if "tema" not in campos:
            raise ValueError("El evento necesita 'tema'")
        return cls(**campos)

    @classmethod
    def desde_mensaje(cls, cuerpo: str | bytes | dict, origen_por_defecto: str = "servicio") -> "Evento":
        """Acepta un evento propio, un sobre de EventBridge o una notificación SNS."""
        d = json.loads(cuerpo) if isinstance(cuerpo, (str, bytes)) else cuerpo
        if d.get("Type") == "Notification" and "Message" in d:          # SNS → SQS
            return cls.desde_mensaje(d["Message"], origen_por_defecto)
        if "detail-type" in d and "detail" in d:                        # EventBridge
            det = d["detail"] if isinstance(d["detail"], dict) else json.loads(d["detail"])
            if "tema" in det:
                return cls.desde_dict(det)
            return cls(tema=d["detail-type"], payload=det, origen=f"servicio:{d.get('source', 'eventbridge')}",
                       id=d.get("id") or uuid.uuid4().hex)
        if "tema" in d:
            d = {"origen": origen_por_defecto, **d}
            return cls.desde_dict(d)
        raise ValueError("Mensaje sin 'tema' ni formato de evento reconocido")
