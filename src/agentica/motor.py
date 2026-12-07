"""Motor: une configuración, proveedores, modos, gobernanza, observabilidad,
eventos y notificaciones.

Ciclo de una ejecución:
  admisión (gobernanza) → registro → [aprobación de arranque] → modo del equipo
  → agentes (bucle con presupuesto, herramientas y aprobaciones) → salida
  (redacción de datos personales) → cierre, informe y aviso.
"""
from __future__ import annotations

import asyncio
import importlib
import json
import logging
import time
from collections import defaultdict
from typing import Any

import yaml

from .almacen import Almacen
from .config import SistemaCfg, config_desde_yaml
from .coordinacion import LimitadorCuota, clave_efecto
from .documentacion import informe_ejecucion
from .eventos import Disparador, Evento, crear_bus
from .gobernanza import AprobacionRechazada, ErrorGobernanza, Gobernanza, PresupuestoEjecucion, redactar
from .herramientas import REGISTRO, ContextoHerramienta, Herramienta
from .modos import MODOS, Resultado
from .notificaciones import Notificador
from .nubes.artefactos import Artefactos
from .observabilidad import Observador, Precios, Tracer
from .proveedores import LlamadaHerramienta, Proveedor, ResultadoHerramienta, crear_proveedor
from .verificacion import comprobar, precondiciones

log = logging.getLogger("agentica")


class ErrorAgente(RuntimeError):
    pass


class Contexto:
    """Estado compartido por todos los participantes de una ejecución."""

    def __init__(self, motor: "Motor", ejecucion_id: str, presupuesto: PresupuestoEjecucion,
                 evento: dict | None, correlacion: str):
        self.motor = motor
        self.id = ejecucion_id
        self.presupuesto = presupuesto
        self.evento = evento
        self.correlacion = correlacion
        self.pizarra: dict[str, Any] = {}
        self.emisor = None  # lo sustituye el modo coreografía
        self.tokens_entrada = 0
        self.tokens_salida = 0
        # Hechos: lo que las herramientas hicieron de verdad. Solo los escribe el motor
        # (de solo añadir); se pasan a quien escala o asesora en vez de transcripciones.
        self.hechos: list[dict] = []
        self.entrada = ""                     # petición original de la ejecución
        self.consultas: dict[str, int] = {}   # consultas al asesor por agente

    def hechos_texto(self, desde: int = 0) -> str:
        if len(self.hechos) <= desde:
            return "(ninguno)"
        return "\n".join(
            f"- {h['herramienta']}({json.dumps(h['argumentos'], ensure_ascii=False)}) → "
            f"{json.dumps(h['resultado'], ensure_ascii=False) if not isinstance(h['resultado'], str) else h['resultado']}"
            f"{' [con efectos]' if h['efectos'] else ''}" for h in self.hechos[desde:])

    async def emitir(self, tema: str, payload: dict, origen: str) -> str:
        if self.emisor:
            return await self.emisor(tema, payload, origen)
        ev = await self.motor.emitir(tema, payload, origen=origen, causa=self.evento, correlacion=self.correlacion)
        return ev.id


class Motor:
    def __init__(self, config: SistemaCfg, *, almacen: Almacen | None = None,
                 proveedores: dict[str, Proveedor] | None = None, yaml_texto: str | None = None):
        self.config = config
        self.almacen = almacen or Almacen(config.almacen)
        self.obs = Observador()
        self.tracer = Tracer(self.almacen, self.obs)
        self._proveedores_fijos = proveedores or {}
        self._aplicar(config)
        self.version_config = self.almacen.guardar_config(
            yaml_texto or yaml.safe_dump(config.model_dump(mode="json"), allow_unicode=True, sort_keys=False),
            "arranque")
        self._tareas: dict[str, asyncio.Task] = {}
        self._iniciado = False

    def _aplicar(self, cfg: SistemaCfg) -> None:
        """Construye los componentes que dependen de la configuración."""
        for m in cfg.modulos_herramientas:
            importlib.import_module(m)
        faltan = {h for a in cfg.agentes.values() for h in a.herramientas if h not in REGISTRO}
        if faltan:
            raise ValueError(f"Herramientas no registradas: {sorted(faltan)}")
        self.config = cfg
        self.proveedores = {n: self._proveedores_fijos.get(n) or crear_proveedor(p)
                            for n, p in cfg.proveedores.items()}
        self.precios = Precios(cfg.precios)
        pausado = getattr(getattr(self, "gob", None), "pausado", False)
        self.gob = Gobernanza(cfg.gobernanza, self.almacen, self.obs)
        self.gob.pausado = pausado
        self.artefactos = Artefactos(cfg.nube.artefactos)
        self._sem = asyncio.Semaphore(cfg.gobernanza.max_ejecuciones_concurrentes)
        self.cuotas = {c.modelo: LimitadorCuota(c.tokens_minuto, c.ventana_s) for c in cfg.gobernanza.cuotas}
        self._cerrojos_efecto: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    @classmethod
    def desde_fichero(cls, ruta: str, **kw: Any) -> "Motor":
        with open(ruta, encoding="utf-8") as f:
            texto = f.read()
        return cls(config_desde_yaml(texto), yaml_texto=texto, **kw)

    # -- ciclo de vida -------------------------------------------------------
    async def iniciar(self) -> None:
        if self._iniciado:
            return
        self.bus = crear_bus(self.config.eventos.bus, self.almacen)
        self.disparador = Disparador(self)
        self.notificador = Notificador(self.config.notificaciones, self.obs)
        self.notificador.iniciar()
        await self.bus.iniciar(self.disparador.despachar)
        self._iniciado = True
        self.obs.publicar("sistema.iniciado", sistema=self.config.sistema, bus=self.config.eventos.bus.tipo)

    async def detener(self) -> None:
        for t in list(self._tareas.values()):
            t.cancel()
        if self._iniciado:
            await self.bus.detener()
            self.notificador.detener()
        self._iniciado = False

    def recargar(self, yaml_texto: str, autor: str) -> int:
        """Valida y aplica una configuración nueva; las ejecuciones en curso siguen con la anterior."""
        cfg = config_desde_yaml(yaml_texto)
        if cfg.eventos.bus != self.config.eventos.bus and self._iniciado:
            raise ValueError("Cambiar el bus de eventos requiere reiniciar el servicio")
        self._aplicar(cfg)
        if self._iniciado:
            self.notificador.cfg = cfg.notificaciones
        self.version_config = self.almacen.guardar_config(yaml_texto, autor)
        self.almacen.auditar(autor, "configurar", f"config:v{self.version_config}")
        self.obs.publicar("sistema.config.actualizada", version=self.version_config, autor=autor)
        return self.version_config

    # -- utilidades ----------------------------------------------------------
    def resolver_modelo(self, ref: str | None) -> tuple[Proveedor, str]:
        prov, _, modelo = (ref or self.config.modelo_por_defecto).partition(":")
        return self.proveedores[prov], modelo

    def describir(self, nombres: list[str]) -> str:
        lineas = []
        for n in nombres:
            if n in self.config.agentes:
                a = self.config.agentes[n]
                d = a.descripcion or a.instrucciones.split("\n")[0][:160]
            else:
                e = self.config.equipos[n]
                d = e.descripcion or f"equipo en modo {e.modo}"
            lineas.append(f"- {n}: {d}")
        return "\n".join(lineas)

    @property
    def en_curso(self) -> int:
        return len(self._tareas)

    # -- ejecuciones -------------------------------------------------------
    async def lanzar(self, objetivo: str, entrada: str, *, origen: str = "api", evento: dict | None = None,
                     correlacion: str | None = None, actor: str = "sistema") -> str:
        if objetivo not in self.config.participantes():
            raise KeyError(f"No existe el agente o equipo '{objetivo}'")
        self.gob.verificar_admision()
        ident = self.almacen.crear_ejecucion(objetivo, entrada, origen, correlacion,
                                             evento["id"] if evento else None)
        self.almacen.auditar(actor, "lanzar", f"ejecucion:{ident}", {"objetivo": objetivo, "origen": origen})
        tarea = asyncio.create_task(self._correr(ident, objetivo, entrada, evento, correlacion or ident))
        self._tareas[ident] = tarea
        tarea.add_done_callback(lambda _t: self._tareas.pop(ident, None))
        return ident

    async def ejecutar(self, objetivo: str, entrada: str, **kw: Any) -> dict:
        ident = await self.lanzar(objetivo, entrada, **kw)
        tarea = self._tareas.get(ident)
        if tarea:
            await asyncio.shield(tarea)
        return self.almacen.ejecucion(ident)

    def cancelar(self, ident: str, actor: str) -> bool:
        t = self._tareas.get(ident)
        if not t:
            return False
        t.cancel()
        self.almacen.auditar(actor, "cancelar", f"ejecucion:{ident}")
        return True

    async def _correr(self, ident: str, objetivo: str, entrada: str, evento: dict | None, correlacion: str) -> None:
        ctx = Contexto(self, ident, self.gob.nuevo_presupuesto(), evento, correlacion)
        ctx.entrada = entrada
        estado, salida, datos, error = "fallida", None, None, None
        try:
            async with self._sem:
                self.obs.publicar("sistema.ejecucion.iniciada", ejecucion=ident, objetivo=objetivo)
                async with self.tracer.span(ident, "ejecucion", objetivo):
                    res = await self.participante(ctx, objetivo, entrada)
            estado, datos = "completada", res.datos
            salida = redactar(res.texto) if self.gob.cfg.guardarrailes.redactar_pii else res.texto
        except asyncio.CancelledError:
            estado, error = "cancelada", "Cancelada"
        except ErrorGobernanza as e:
            error = f"Gobernanza: {type(e).__name__}: {e}"
        except Exception as e:
            log.exception("Ejecución %s fallida", ident)
            error = f"{type(e).__name__}: {e}"
        p = ctx.presupuesto
        self.almacen.cerrar_ejecucion(ident, estado=estado, salida=salida, datos=datos, error=error,
                                      tokens_entrada=ctx.tokens_entrada, tokens_salida=ctx.tokens_salida,
                                      coste=p.coste, pasos=p.pasos,
                                      pizarra=self._pizarra_final(ctx))
        try:
            ubic = self.artefactos.guardar(f"{ident}.md", informe_ejecucion(self.almacen.ejecucion(ident),
                                                                            self.almacen.spans(ident)))
            self.almacen.guardar_informe(ident, ubic)
        except Exception:
            log.exception("No se pudo guardar el informe de %s", ident)
        self.obs.publicar(f"sistema.ejecucion.{estado}", ejecucion=ident, objetivo=objetivo, error=error,
                          coste=round(p.coste, 6))

    @staticmethod
    def _pizarra_final(ctx: Contexto) -> dict | None:
        p = dict(ctx.pizarra)
        if ctx.hechos:
            p["_hechos"] = [{**{k: h[k] for k in ("agente", "herramienta", "argumentos", "resultado", "efectos")},
                             **({"compartido": True} if h.get("compartido") else {})} for h in ctx.hechos]
        if ctx.consultas:
            p["_consultas"] = dict(ctx.consultas)
        return p or None

    async def participante(self, ctx: Contexto, nombre: str, entrada: str, *, esquema: dict | None = None,
                           extra_herramientas: list[Herramienta] | None = None, verificar: bool = True) -> Resultado:
        res = await self._participante(ctx, nombre, entrada, esquema=esquema, extra_herramientas=extra_herramientas)
        reglas = [v for v in self.config.verificaciones if v.aplica_a == nombre]
        if not verificar or not reglas or esquema:
            return res
        eq = self.config.equipos.get(nombre)
        if eq and getattr(MODOS[eq.modo], "gestiona_verificacion", False):
            return res   # la cascada verifica y escala por su cuenta
        fallos = await self.verificar(ctx, nombre, entrada, res.texto)
        if fallos and any(v.al_fallar == "reintentar" for v in reglas):
            res = await self._participante(ctx, nombre, self.texto_correccion(ctx, entrada, fallos),
                                           extra_herramientas=extra_herramientas)
            fallos = await self.verificar(ctx, nombre, entrada, res.texto, intento=2)
        if fallos:
            self.obs.publicar("sistema.verificacion.fallida", ejecucion=ctx.id, objetivo=nombre, fallos=fallos)
        return res

    async def verificar(self, ctx: Contexto, nombre: str, entrada: str, salida: str, *, intento: int = 1) -> list[str]:
        """Aplica las verificaciones deterministas de `nombre`; deja traza y registro en la pizarra."""
        reglas = [v for v in self.config.verificaciones if v.aplica_a == nombre]
        if not reglas:
            return []
        async with self.tracer.span(ctx.id, "verificacion", nombre, {"intento": intento}) as sp:
            fallos = comprobar(reglas, entrada, salida, ctx.hechos)
            sp.datos["fallos"] = fallos
        ctx.pizarra.setdefault("_verificaciones", []).append({"objetivo": nombre, "intento": intento,
                                                             "fallos": fallos})
        return fallos

    @staticmethod
    def texto_correccion(ctx: Contexto, entrada: str, fallos: list[str]) -> str:
        return (f"{entrada}\n\n---\nUn intento anterior no superó estas comprobaciones:\n"
                + "\n".join(f"- {f}" for f in fallos)
                + f"\n\nHechos ya realizados en este caso (no repitas acciones con efectos; usa sus resultados):\n"
                  f"{ctx.hechos_texto()}\n\nEntrega la respuesta completa y corregida.")

    async def _participante(self, ctx: Contexto, nombre: str, entrada: str, *, esquema: dict | None = None,
                            extra_herramientas: list[Herramienta] | None = None) -> Resultado:
        regla = self.gob.regla_arranque(nombre)
        if regla:
            ok = await self.gob.solicitar_aprobacion(ctx.id, "arranque", nombre, {"entrada": entrada[:2000]},
                                                     regla.timeout_s)
            if not ok:
                raise AprobacionRechazada(f"'{nombre}' no fue aprobado")
        if nombre in self.config.agentes:
            return await self.ejecutar_agente(ctx, nombre, entrada, esquema=esquema, extra=extra_herramientas)
        if esquema:
            raise ErrorAgente(f"'{nombre}' es un equipo y no puede dar salida estructurada")
        eq = self.config.equipos[nombre]
        async with self.tracer.span(ctx.id, "equipo", nombre, {"modo": eq.modo}) as sp:
            res = await MODOS[eq.modo].ejecutar(self, ctx, nombre, eq, entrada)
            sp.datos["traza"] = [{**t, "texto": str(t.get("texto", ""))[:300]} for t in res.traza][:50]
        return res

    async def ejecutar_agente(self, ctx: Contexto, nombre: str, entrada: str, *, esquema: dict | None = None,
                              extra: list[Herramienta] | None = None, sin_herramientas: bool = False) -> Resultado:
        cfg = self.config.agentes[nombre]
        prov, modelo = self.resolver_modelo(cfg.modelo)
        self.gob.verificar_entrada(entrada)
        herrs: dict[str, Herramienta] = {}
        if not sin_herramientas:
            herrs = {n: REGISTRO[n] for n in cfg.herramientas if self.gob.herramienta_permitida(cfg, n)}
            for h in extra or []:
                herrs[h.nombre] = h
            if cfg.asesor and cfg.asesor_max_usos > 0:
                h = self._herramienta_asesor(ctx, nombre, cfg.asesor, cfg.asesor_max_usos, entrada)
                herrs[h.nombre] = h
        specs = [h.espec() for h in herrs.values()]
        sistema = (cfg.instrucciones.strip() + f"\n\nEres el agente «{nombre}» del sistema «{self.config.sistema}». "
                   "Trabajas dentro de un equipo: céntrate en tu parte y sé concreto.").strip()
        conv = prov.nueva_conversacion(sistema, entrada)
        redac = redactar if self.gob.cfg.guardarrailes.redactar_pii else (lambda t: t)
        async with self.tracer.span(ctx.id, "agente", nombre, {"modelo": modelo, "entrada": redac(entrada[:500])}) as sa:
            for _ in range(cfg.max_pasos):
                ctx.presupuesto.verificar()
                cuota = self.cuotas.get(modelo.split(":")[-1].removeprefix("databricks-"))
                reserva, espera = (await cuota.admitir()) if cuota else (None, 0.0)
                if espera:
                    sa.datos["espera_cuota_s"] = round(sa.datos.get("espera_cuota_s", 0) + espera, 2)
                async with self.tracer.span(ctx.id, "llm", modelo, {"espera_cuota_s": round(espera, 2)}
                                            if espera else None) as sp:
                    try:
                        paso = await asyncio.to_thread(prov.paso, conv, modelo, specs, max_tokens=cfg.max_tokens,
                                                       esfuerzo=cfg.esfuerzo, esquema=esquema, agente=nombre)
                    except BaseException:
                        if cuota:
                            cuota.consumir(reserva, 0)
                        raise
                    if cuota:
                        cuota.consumir(reserva, paso.uso.entrada + paso.uso.salida)
                    coste = self.precios.coste(paso.modelo, paso.uso)
                    sp.tokens_entrada, sp.tokens_salida, sp.coste, sp.modelo = (paso.uso.entrada, paso.uso.salida,
                                                                                coste, paso.modelo)
                    sp.datos["fin"] = paso.fin
                    if paso.reintentos:
                        sp.datos["reintentos"] = paso.reintentos
                        sa.datos["reintentos"] = sa.datos.get("reintentos", 0) + len(paso.reintentos)
                ctx.tokens_entrada += paso.uso.entrada
                ctx.tokens_salida += paso.uso.salida
                if ctx.presupuesto.sumar(paso.uso, coste):
                    p = ctx.presupuesto
                    self.obs.publicar("sistema.presupuesto.aviso", ejecucion=ctx.id, coste=round(p.coste, 4),
                                      tokens=p.tokens, pasos=p.pasos)
                if paso.fin == "rechazo":
                    raise ErrorAgente(f"El modelo rechazó la petición de {nombre}: {paso.detalle}")
                if paso.fin == "pausa":
                    continue
                if paso.llamadas:
                    resultados, transferencia = [], None
                    for ll in paso.llamadas:
                        r = await self._herramienta(ctx, nombre, herrs, ll)
                        resultados.append(r)
                        if ll.nombre == "transferir_a" and not r.es_error:
                            transferencia = ll.argumentos
                    prov.anadir_resultados(conv, resultados)
                    if transferencia:
                        sa.datos["transferencia"] = transferencia
                        return Resultado(paso.texto, transferencia=transferencia)
                    continue
                if paso.fin == "limite":
                    raise ErrorAgente(f"{nombre} agotó max_tokens={cfg.max_tokens} sin terminar la respuesta")
                texto = self.gob.filtrar_salida(paso.texto) if not esquema else paso.texto
                if esquema and paso.datos is None:
                    raise ErrorAgente(f"{nombre} no devolvió la salida estructurada pedida")
                sa.datos["salida"] = redac(texto[:500])
                return Resultado(texto, paso.datos)
        raise ErrorAgente(f"{nombre} superó max_pasos={cfg.max_pasos} sin terminar")

    def _herramienta_asesor(self, ctx: Contexto, agente: str, asesor: str, max_usos: int,
                            entrada: str) -> Herramienta:
        """Consulta puntual a un agente experto con contexto mínimo: pregunta, petición y hechos.

        El experto no tiene herramientas ni asesor (no actúa ni encadena consultas);
        su coste queda en su propia traza dentro de la del agente que consulta.
        """
        usos = {"n": 0}

        async def _f(args: dict, c: ContextoHerramienta) -> str:
            if usos["n"] >= max_usos:
                return f"Ya has consultado {max_usos} veces al experto. Decide tú con lo que tienes."
            usos["n"] += 1
            ctx.consultas[agente] = ctx.consultas.get(agente, 0) + 1
            pregunta = (f"Un agente («{agente}») te consulta como experto. Responde breve y accionable "
                        f"(qué hacer y por qué, como mucho 150 palabras). No tienes herramientas: razona con lo que "
                        f"se te da.\n\nPregunta:\n{args.get('pregunta', '')}\n\nPetición original:\n"
                        f"{entrada[:3000]}\n\nHechos registrados:\n{ctx.hechos_texto()}")
            r = await self.ejecutar_agente(ctx, asesor, pregunta, sin_herramientas=True)
            return r.texto

        desc = self.config.agentes[asesor].descripcion or "experto"
        return Herramienta(
            "consultar_experto",
            f"Consulta a un experto ({desc}) cuando dudes en una decisión importante: qué acción tomar, si "
            f"aplicar una regla, cómo resolver un caso no rutinario. No lo uses para lo evidente.",
            {"type": "object", "properties": {"pregunta": {"type": "string",
                                                           "description": "La duda concreta y lo que ya sabes"}},
             "required": ["pregunta"]}, _f, registra_hecho=False)

    async def _herramienta(self, ctx: Contexto, agente: str, herrs: dict[str, Herramienta],
                           ll: LlamadaHerramienta) -> ResultadoHerramienta:
        async with self.tracer.span(ctx.id, "herramienta", ll.nombre,
                                    {"argumentos": redactar(json.dumps(ll.argumentos, ensure_ascii=False))[:1000]}) as sp:
            h = herrs.get(ll.nombre)
            if h is None:
                sp.datos["denegada"] = True
                self.almacen.auditar(f"agente:{agente}", "herramienta_denegada", ll.nombre, {"ejecucion": ctx.id})
                return ResultadoHerramienta(ll.id, f"La herramienta '{ll.nombre}' no está permitida para ti.", True)
            if h.efectos:
                clave = json.dumps(ll.argumentos, sort_keys=True, ensure_ascii=False)
                previo = next((x for x in ctx.hechos if x["herramienta"] == ll.nombre and x["clave"] == clave), None)
                if previo:
                    sp.datos["repetida"] = True
                    self.almacen.auditar(f"agente:{agente}", "efecto_repetido_evitado", ll.nombre,
                                         {"ejecucion": ctx.id, "argumentos": ll.argumentos})
                    return ResultadoHerramienta(ll.id, f"(Ya se ejecutó en este caso; no se repite.) {previo['texto']}")
            pre = self.config.gobernanza.precondiciones
            if pre:
                tiene_asesor = bool(self.config.agentes[agente].asesor) if agente in self.config.agentes else False
                fallos = precondiciones(pre, ll.nombre, ctx.entrada, ctx.hechos,
                                        ctx.consultas.get(agente, 0) if tiene_asesor else None)
                if fallos:
                    sp.datos["bloqueada"] = fallos
                    ctx.pizarra.setdefault("_bloqueos", []).append({"agente": agente, "herramienta": ll.nombre,
                                                                    "motivos": fallos})
                    self.almacen.auditar(f"agente:{agente}", "precondicion_incumplida", ll.nombre,
                                         {"ejecucion": ctx.id, "motivos": fallos})
                    return ResultadoHerramienta(ll.id, "No se ejecuta: " + "; ".join(fallos) + ". Si de verdad "
                                                       "procede, cumple antes la condición; si no, no lo hagas.", True)
            unico = next((e for e in self.config.gobernanza.efectos_unicos if e.herramienta == ll.nombre), None)
            if h.efectos and unico:
                clave_u = clave_efecto(ll.nombre, unico.clave, ll.argumentos)
                async with self._cerrojos_efecto[clave_u]:
                    previo = self.almacen.efecto_unico(clave_u, time.time() - unico.ventana_h * 3600)
                    if previo and previo["ejecucion_id"] != ctx.id:
                        sp.datos["compartida"] = previo["ejecucion_id"]
                        self.almacen.auditar(f"agente:{agente}", "efecto_compartido_evitado", ll.nombre,
                                             {"ejecucion": ctx.id, "previa": previo["ejecucion_id"],
                                              "argumentos": ll.argumentos})
                        ctx.hechos.append({"agente": agente, "herramienta": ll.nombre, "argumentos": ll.argumentos,
                                           "clave": json.dumps(ll.argumentos, sort_keys=True, ensure_ascii=False),
                                           "resultado": previo["resultado"], "texto": previo["texto"],
                                           "efectos": True, "compartido": True})
                        return ResultadoHerramienta(ll.id, "(Ya se hizo en otra gestión de este mismo caso; no se "
                                                           f"repite. Comunícalo con su referencia.) {previo['texto']}")
                    res = await self._ejecutar_herramienta(ctx, agente, h, ll, sp)
                    if not res.es_error and ctx.hechos and ctx.hechos[-1]["herramienta"] == ll.nombre:
                        self.almacen.registrar_efecto_unico(clave_u, ll.nombre, ctx.id, ctx.hechos[-1]["resultado"],
                                                            ctx.hechos[-1]["texto"])
                    return res
            return await self._ejecutar_herramienta(ctx, agente, h, ll, sp)

    async def _ejecutar_herramienta(self, ctx: Contexto, agente: str, h: Herramienta, ll: LlamadaHerramienta,
                                    sp: Any) -> ResultadoHerramienta:
        """Aprobación (si la exige una regla), ejecución y registro del hecho."""
        regla = self.gob.regla_herramienta(ll.nombre, agente)
        if regla:
            ok = await self.gob.solicitar_aprobacion(ctx.id, "herramienta", ll.nombre,
                                                     {"agente": agente, "argumentos": ll.argumentos},
                                                     regla.timeout_s)
            sp.datos["aprobada"] = ok
            if not ok:
                return ResultadoHerramienta(ll.id, "Una persona rechazó esta acción o no la aprobó a tiempo. "
                                                   "No la repitas; explica qué necesitabas.", True)
        try:
            salida = await asyncio.wait_for(h.ejecutar(ll.argumentos, ContextoHerramienta(ctx, agente)), 120)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            sp.datos["error"] = f"{type(e).__name__}: {e}"
            return ResultadoHerramienta(ll.id, f"Error: {type(e).__name__}: {e}", True)
        if h.registra_hecho:
            try:
                resultado: Any = json.loads(salida)
            except (json.JSONDecodeError, TypeError):
                resultado = salida[:2000]
            ctx.hechos.append({"agente": agente, "herramienta": ll.nombre, "argumentos": ll.argumentos,
                               "clave": json.dumps(ll.argumentos, sort_keys=True, ensure_ascii=False),
                               "resultado": resultado, "texto": salida[:2000], "efectos": h.efectos})
        return ResultadoHerramienta(ll.id, salida[:50_000])

    # -- eventos -------------------------------------------------------------
    async def emitir(self, tema: str, payload: dict, *, origen: str = "api", causa: dict | None = None,
                     correlacion: str | None = None, clave: str | None = None) -> Evento:
        profundidad = (causa.get("profundidad", 0) + 1) if causa else 0
        if profundidad > self.gob.cfg.max_profundidad_eventos:
            raise ErrorGobernanza(f"Cascada de eventos demasiado profunda ({profundidad}) al publicar {tema}")
        if clave:
            previo = self.almacen.evento_por_clave(clave)
            if previo:
                return Evento.desde_dict(previo)
        ev = Evento(tema=tema, payload=payload or {}, origen=origen, causa=causa["id"] if causa else None,
                    correlacion=correlacion or (causa or {}).get("correlacion"), clave=clave, profundidad=profundidad)
        if not self.almacen.guardar_evento(ev.a_dict(), estado="pendiente"):
            return Evento.desde_dict(self.almacen.evento_por_clave(clave) or self.almacen.evento(ev.id))
        self.obs.publicar("sistema.evento.publicado", evento=ev.id, tema=tema, origen=origen)
        if self._iniciado:
            await self.bus.publicar(ev)
        return ev

    async def reintentar_evento(self, ident: str, actor: str) -> bool:
        fila = self.almacen.evento(ident)
        if not fila or fila["estado"] not in ("muerto", "error", "sin_suscriptor"):
            return False
        self.almacen.marcar_evento(ident, "pendiente")
        self.almacen.auditar(actor, "reintentar", f"evento:{ident}")
        await self.bus.publicar(Evento.desde_dict(fila))
        return True
