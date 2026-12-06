"""Gobernanza: qué puede hacer el sistema, cuánto puede gastar y quién lo autoriza.

Puntos de control (todos en el motor, no en las instrucciones del modelo):
1. Admisión: sistema pausado, presupuesto diario agotado, concurrencia máxima.
2. Entrada: longitud y patrones bloqueados.
3. Antes de cada llamada al modelo: presupuesto de la ejecución (coste,
   tokens, pasos, tiempo). Aviso al cruzar `aviso_pct`.
4. Antes de cada herramienta: lista de permitidas del agente, prohibidas
   globales y aprobación humana si una regla lo exige.
5. Antes de arrancar un agente o equipo: aprobación humana si una regla lo exige.
6. Salida: redacción de datos personales (email, teléfono, DNI/NIE, IBAN, tarjeta).
Cada decisión relevante queda en la auditoría encadenada.
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field

from .almacen import Almacen
from .config import AgenteCfg, AprobacionCfg, GobernanzaCfg, PresupuestoCfg
from .observabilidad import Observador
from .proveedores import Uso


class ErrorGobernanza(Exception):
    """Base de los cortes de gobernanza: se registran y no se reintentan."""


class PresupuestoExcedido(ErrorGobernanza):
    pass


class Bloqueado(ErrorGobernanza):
    pass


class SistemaPausado(ErrorGobernanza):
    pass


class AprobacionRechazada(ErrorGobernanza):
    pass


PII = [
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){4,7}(?:[ ]?[A-Z0-9]{1,3})?\b")),
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("TARJETA", re.compile(r"\b(?:\d[ -]?){12,18}\d\b")),
    ("NIE", re.compile(r"\b[XYZ]\d{7}[A-HJ-NP-TV-Z]\b")),
    ("DNI", re.compile(r"\b\d{8}[A-HJ-NP-TV-Z]\b")),
    ("TELEFONO", re.compile(r"(?<![\d\w])(?:\+34[ ]?)?[6789]\d{2}[ ]?\d{3}[ ]?\d{3}(?!\d)")),
]


def redactar(texto: str) -> str:
    for etiqueta, patron in PII:
        texto = patron.sub(f"[{etiqueta}]", texto)
    return texto


@dataclass
class PresupuestoEjecucion:
    cfg: PresupuestoCfg
    tokens: int = 0
    coste: float = 0.0
    pasos: int = 0
    inicio: float = field(default_factory=time.monotonic)
    avisado: bool = False

    def verificar(self) -> None:
        c = self.cfg
        if self.coste >= c.max_coste_usd_ejecucion:
            raise PresupuestoExcedido(f"coste {self.coste:.4f} USD ≥ {c.max_coste_usd_ejecucion}")
        if self.tokens >= c.max_tokens_ejecucion:
            raise PresupuestoExcedido(f"tokens {self.tokens} ≥ {c.max_tokens_ejecucion}")
        if self.pasos >= c.max_pasos_ejecucion:
            raise PresupuestoExcedido(f"pasos {self.pasos} ≥ {c.max_pasos_ejecucion}")
        if time.monotonic() - self.inicio >= c.max_segundos_ejecucion:
            raise PresupuestoExcedido(f"tiempo ≥ {c.max_segundos_ejecucion} s")

    def sumar(self, uso: Uso, coste: float) -> bool:
        """Acumula; devuelve True la primera vez que se cruza el umbral de aviso."""
        self.tokens += uso.entrada + uso.salida
        self.coste += coste
        self.pasos += 1
        c = self.cfg
        uso_pct = max(self.coste / c.max_coste_usd_ejecucion, self.tokens / c.max_tokens_ejecucion,
                      self.pasos / c.max_pasos_ejecucion)
        if not self.avisado and uso_pct >= c.aviso_pct:
            self.avisado = True
            return True
        return False


class Gobernanza:
    def __init__(self, cfg: GobernanzaCfg, almacen: Almacen, observador: Observador):
        self.cfg = cfg
        self.almacen = almacen
        self.obs = observador
        self.pausado = False
        self._esperas: dict[str, asyncio.Future] = {}
        self._bloqueos = [re.compile(p, re.IGNORECASE) for p in cfg.guardarrailes.bloquear_patrones]

    # -- admisión y presupuesto -------------------------------------------
    def nuevo_presupuesto(self) -> PresupuestoEjecucion:
        return PresupuestoEjecucion(self.cfg.presupuesto)

    def coste_hoy(self) -> float:
        hoy = time.localtime()
        medianoche = time.mktime((hoy.tm_year, hoy.tm_mon, hoy.tm_mday, 0, 0, 0, 0, 0, -1))
        return self.almacen.coste_desde(medianoche)

    def verificar_admision(self) -> None:
        if self.pausado:
            raise SistemaPausado("El sistema está en pausa")
        limite = self.cfg.presupuesto.max_coste_usd_dia
        gastado = self.coste_hoy()
        if gastado >= limite:
            self.obs.publicar("sistema.presupuesto.agotado", ambito="dia", gastado=gastado, limite=limite)
            raise PresupuestoExcedido(f"presupuesto diario agotado: {gastado:.2f} ≥ {limite} USD")

    def pausar(self, actor: str) -> None:
        self.pausado = True
        self.almacen.auditar(actor, "pausar", "sistema")
        self.obs.publicar("sistema.pausado", actor=actor)

    def reanudar(self, actor: str) -> None:
        self.pausado = False
        self.almacen.auditar(actor, "reanudar", "sistema")
        self.obs.publicar("sistema.reanudado", actor=actor)

    # -- guardarraíles -----------------------------------------------------
    def verificar_entrada(self, texto: str) -> None:
        g = self.cfg.guardarrailes
        if len(texto) > g.max_caracteres_entrada:
            raise Bloqueado(f"entrada de {len(texto)} caracteres > {g.max_caracteres_entrada}")
        for p in self._bloqueos:
            if p.search(texto):
                raise Bloqueado(f"la entrada contiene un patrón bloqueado: {p.pattern}")

    def filtrar_salida(self, texto: str) -> str:
        """Bloquea patrones prohibidos. La redacción de datos personales se aplica
        a la salida final y a las trazas, no entre agentes (que pueden necesitarlos)."""
        for p in self._bloqueos:
            if p.search(texto):
                raise Bloqueado(f"la salida contiene un patrón bloqueado: {p.pattern}")
        return texto

    # -- herramientas y aprobaciones --------------------------------------
    def herramienta_permitida(self, agente: AgenteCfg, nombre: str) -> bool:
        return nombre in agente.herramientas and nombre not in self.cfg.herramientas_prohibidas

    def regla_herramienta(self, herramienta: str, agente: str) -> AprobacionCfg | None:
        for r in self.cfg.aprobaciones:
            if r.herramienta == herramienta and r.agente in (None, agente):
                return r
        return None

    def regla_arranque(self, participante: str) -> AprobacionCfg | None:
        for r in self.cfg.aprobaciones:
            if r.herramienta is None and participante in (r.equipo, r.agente):
                return r
        return None

    async def solicitar_aprobacion(self, ejecucion_id: str, tipo: str, objeto: str, detalle: dict,
                                   timeout_s: float) -> bool:
        aid = self.almacen.crear_aprobacion(ejecucion_id, tipo, objeto, detalle)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._esperas[aid] = fut
        self.almacen.marcar_ejecucion(ejecucion_id, "esperando")
        self.obs.publicar("sistema.aprobacion.pendiente", aprobacion=aid, ejecucion=ejecucion_id, tipo_aprobacion=tipo,
                          objeto=objeto, detalle=detalle)
        limite = time.monotonic() + timeout_s
        try:
            while True:
                restante = limite - time.monotonic()
                if restante <= 0:
                    self.almacen.caducar_aprobacion(aid)
                    self.obs.publicar("sistema.aprobacion.caducada", aprobacion=aid, ejecucion=ejecucion_id)
                    return False
                try:
                    return await asyncio.wait_for(asyncio.shield(fut), timeout=min(1.0, restante))
                except asyncio.TimeoutError:
                    # Puede haberla decidido otra instancia que comparte el almacén.
                    a = self.almacen.aprobacion(aid)
                    if a and a["estado"] != "pendiente":
                        return a["estado"] == "aprobada"
        finally:
            self._esperas.pop(aid, None)
            self.almacen.marcar_ejecucion(ejecucion_id, "en_curso")

    def decidir(self, aid: str, aprobado: bool, usuario: str, comentario: str = "") -> bool:
        if not self.almacen.decidir_aprobacion(aid, aprobado, usuario, comentario):
            return False
        self.almacen.auditar(usuario, "aprobar" if aprobado else "rechazar", f"aprobacion:{aid}",
                             {"comentario": comentario})
        fut = self._esperas.get(aid)
        if fut and not fut.done():
            fut.set_result(aprobado)
        self.obs.publicar("sistema.aprobacion.decidida", aprobacion=aid, aprobado=aprobado, usuario=usuario)
        return True
