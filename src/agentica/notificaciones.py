"""Comunicación saliente: avisos a personas y sistemas según reglas.

Las reglas asocian patrones de tipo de actividad (`sistema.aprobacion.pendiente`,
`sistema.ejecucion.*`…) con canales. Canales: consola (log), webhook (JSON),
Slack y Teams (webhook entrante) y email (SMTP). Un canal que falla se registra
en el log y nunca detiene el sistema.
"""
from __future__ import annotations

import asyncio
import json
import logging
import smtplib
from email.message import EmailMessage
from fnmatch import fnmatch

import httpx

from .config import CanalCfg, NotificacionesCfg
from .gobernanza import redactar
from .nubes.secretos import resolver_secreto
from .observabilidad import Observador

log = logging.getLogger("agentica.notificaciones")

TITULOS = {
    "sistema.aprobacion.pendiente": "Aprobación pendiente",
    "sistema.ejecucion.fallida": "Ejecución fallida",
    "sistema.ejecucion.completada": "Ejecución completada",
    "sistema.presupuesto.aviso": "Aviso de presupuesto",
    "sistema.presupuesto.agotado": "Presupuesto agotado",
    "sistema.evento.muerto": "Evento a la cola de muertos",
}


def texto_aviso(msg: dict) -> str:
    tipo = msg["tipo"]
    campos = {k: v for k, v in msg.items() if k not in ("tipo", "ts")}
    cuerpo = ", ".join(f"{k}={v}" for k, v in campos.items() if not isinstance(v, (dict, list)))
    return redactar(f"[{TITULOS.get(tipo, tipo)}] {cuerpo}")[:3000]


class Notificador:
    def __init__(self, cfg: NotificacionesCfg, obs: Observador):
        self.cfg = cfg
        self.obs = obs
        self._baja = None
        self.enviados: list[tuple[str, str]] = []  # (canal, texto) — útil en tests y en el panel

    def iniciar(self) -> None:
        self._baja = self.obs.suscribir(self._recibir)

    def detener(self) -> None:
        if self._baja:
            self._baja()

    def _recibir(self, msg: dict) -> None:
        canales = {c for r in self.cfg.reglas if fnmatch(msg["tipo"], r.evento) for c in r.canales}
        for nombre in canales:
            asyncio.ensure_future(self._enviar(nombre, self.cfg.canales[nombre], msg))

    async def _enviar(self, nombre: str, canal: CanalCfg, msg: dict) -> None:
        texto = texto_aviso(msg)
        try:
            if canal.tipo == "consola":
                log.warning(texto)
            elif canal.tipo in ("webhook", "slack", "teams"):
                url = resolver_secreto(canal.url)
                if canal.tipo == "webhook":
                    cuerpo = {**{k: v for k, v in msg.items()}, "texto": texto}
                elif canal.tipo == "slack":
                    cuerpo = {"text": texto}
                else:
                    cuerpo = {"text": texto}
                async with httpx.AsyncClient(timeout=10) as cli:
                    r = await cli.post(url, content=json.dumps(cuerpo, default=str),
                                       headers={"Content-Type": "application/json"})
                    r.raise_for_status()
            elif canal.tipo == "email":
                await asyncio.to_thread(self._email, canal, texto)
            self.enviados.append((nombre, texto))
        except Exception:
            log.exception("No se pudo notificar por el canal %s", nombre)

    @staticmethod
    def _email(canal: CanalCfg, texto: str) -> None:
        o = canal.opciones
        m = EmailMessage()
        m["Subject"] = texto[:120]
        m["From"] = o["de"]
        m["To"] = ", ".join(o["para"]) if isinstance(o["para"], list) else o["para"]
        m.set_content(texto)
        with smtplib.SMTP(o.get("servidor", "localhost"), int(o.get("puerto", 587))) as s:
            if o.get("tls", True):
                s.starttls()
            if o.get("usuario"):
                s.login(resolver_secreto(o["usuario"]), resolver_secreto(o["clave"]))
            s.send_message(m)
