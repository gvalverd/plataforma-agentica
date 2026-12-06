"""API REST, flujo en vivo (SSE), métricas Prometheus y la interfaz web.

Seguridad: tokens Bearer con rol (lector < operador < admin) declarados en
`seguridad.tokens`. Sin tokens declarados, la API funciona en modo desarrollo
(todo el mundo es admin) y el panel lo muestra en rojo.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .documentacion import doc_sistema, informe_ejecucion
from .gobernanza import ErrorGobernanza, PresupuestoExcedido, SistemaPausado
from .modos import MODOS
from .motor import Motor
from .nubes.secretos import resolver_secreto
from .observabilidad import metricas_prometheus

NIVEL = {"lector": 0, "operador": 1, "admin": 2}
WEB = Path(__file__).parent / "web"


class LanzarReq(BaseModel):
    objetivo: str
    entrada: str
    esperar: bool = False


class EventoReq(BaseModel):
    tema: str
    payload: dict[str, Any] = {}
    origen: str | None = None
    clave: str | None = None
    correlacion: str | None = None


class DecisionReq(BaseModel):
    aprobado: bool
    comentario: str = ""


class ConfigReq(BaseModel):
    yaml: str


def crear_app(motor: Motor) -> FastAPI:
    tokens: dict[str, tuple[str, str]] = {}
    for t in motor.config.seguridad.tokens:
        tokens[resolver_secreto(t.token)] = (t.rol, t.nombre or t.rol)
    modo_desarrollo = not tokens

    @asynccontextmanager
    async def vida(app: FastAPI):
        await motor.iniciar()
        yield
        await motor.detener()

    app = FastAPI(title=f"Agéntica · {motor.config.sistema}", lifespan=vida)
    app.state.motor = motor

    def requiere(rol: str) -> Callable[[Request], dict]:
        def dep(request: Request) -> dict:
            if modo_desarrollo:
                return {"nombre": "desarrollo", "rol": "admin"}
            cab = request.headers.get("authorization", "")
            tok = cab[7:] if cab.lower().startswith("bearer ") else request.query_params.get("token", "")
            if tok not in tokens:
                raise HTTPException(401, "Token ausente o no válido")
            r, nombre = tokens[tok]
            if NIVEL[r] < NIVEL[rol]:
                raise HTTPException(403, f"Hace falta el rol {rol}")
            return {"nombre": nombre, "rol": r}
        return dep

    lector, operador, admin = requiere("lector"), requiere("operador"), requiere("admin")

    def gob_error(e: ErrorGobernanza) -> HTTPException:
        codigo = 423 if isinstance(e, SistemaPausado) else 429 if isinstance(e, PresupuestoExcedido) else 409
        return HTTPException(codigo, f"{type(e).__name__}: {e}")

    # -- estado y configuración -------------------------------------------
    @app.get("/salud")
    def salud() -> dict:
        return {"ok": True}

    @app.get("/api/estado")
    def estado(u: dict = Depends(lector)) -> dict:
        c = motor.config
        return {"sistema": c.sistema, "descripcion": c.descripcion, "version_config": motor.version_config,
                "pausado": motor.gob.pausado, "en_curso": motor.en_curso, "modo_desarrollo": modo_desarrollo,
                "usuario": u, "bus": c.eventos.bus.tipo, "coste_hoy": round(motor.gob.coste_hoy(), 4),
                "presupuesto_dia": c.gobernanza.presupuesto.max_coste_usd_dia,
                "metricas": motor.almacen.resumen_metricas(), "modelos_sin_precio": sorted(motor.precios.desconocidos)}

    @app.get("/api/config")
    def config(u: dict = Depends(lector)) -> dict:
        v = motor.almacen.config(motor.version_config)
        return {"version": motor.version_config, "yaml": v["yaml"] if v else "",
                "historial": motor.almacen.configuraciones()}

    @app.post("/api/config/validar")
    def validar(req: ConfigReq, u: dict = Depends(lector)) -> dict:
        from .config import config_desde_yaml
        try:
            cfg = config_desde_yaml(req.yaml)
        except Exception as e:
            return {"valida": False, "error": str(e)}
        return {"valida": True, "agentes": len(cfg.agentes), "equipos": len(cfg.equipos)}

    @app.put("/api/config")
    def guardar_config(req: ConfigReq, u: dict = Depends(admin)) -> dict:
        try:
            return {"version": motor.recargar(req.yaml, u["nombre"])}
        except Exception as e:
            raise HTTPException(422, str(e))

    @app.get("/api/modos")
    def modos(u: dict = Depends(lector)) -> list[dict]:
        return [m.ficha() for m in MODOS.values()]

    @app.get("/api/topologia")
    def topologia(u: dict = Depends(lector)) -> dict:
        c = motor.config
        return {"agentes": {n: a.model_dump() for n, a in c.agentes.items()},
                "equipos": {n: e.model_dump() for n, e in c.equipos.items()},
                "suscripciones": [s.model_dump() for s in c.eventos.suscripciones],
                "proveedores": {n: p.tipo for n, p in c.proveedores.items()}}

    @app.get("/api/documentacion", response_class=PlainTextResponse)
    def documentacion(u: dict = Depends(lector)) -> str:
        return doc_sistema(motor.config)

    # -- ejecuciones --------------------------------------------------------
    @app.post("/api/ejecuciones", status_code=202)
    async def lanzar(req: LanzarReq, u: dict = Depends(operador)) -> dict:
        try:
            if req.esperar:
                return await motor.ejecutar(req.objetivo, req.entrada, origen=f"api:{u['nombre']}",
                                            actor=u["nombre"])
            return {"id": await motor.lanzar(req.objetivo, req.entrada, origen=f"api:{u['nombre']}",
                                             actor=u["nombre"])}
        except KeyError as e:
            raise HTTPException(404, str(e))
        except ErrorGobernanza as e:
            raise gob_error(e)

    @app.get("/api/ejecuciones")
    def ejecuciones(estado: str | None = None, objetivo: str | None = None, limite: int = 100,
                    u: dict = Depends(lector)) -> list[dict]:
        return motor.almacen.ejecuciones(estado, limite, objetivo)

    @app.get("/api/ejecuciones/{ident}")
    def ejecucion(ident: str, u: dict = Depends(lector)) -> dict:
        ej = motor.almacen.ejecucion(ident)
        if not ej:
            raise HTTPException(404, "No existe")
        return {**ej, "spans": motor.almacen.spans(ident)}

    @app.get("/api/ejecuciones/{ident}/informe", response_class=PlainTextResponse)
    def informe(ident: str, u: dict = Depends(lector)) -> str:
        ej = motor.almacen.ejecucion(ident)
        if not ej:
            raise HTTPException(404, "No existe")
        return informe_ejecucion(ej, motor.almacen.spans(ident))

    @app.post("/api/ejecuciones/{ident}/cancelar")
    def cancelar(ident: str, u: dict = Depends(operador)) -> dict:
        return {"cancelada": motor.cancelar(ident, u["nombre"])}

    # -- eventos -----------------------------------------------------------
    @app.post("/api/eventos", status_code=202)
    async def publicar(req: EventoReq, u: dict = Depends(operador)) -> dict:
        try:
            ev = await motor.emitir(req.tema, req.payload, origen=req.origen or f"api:{u['nombre']}",
                                    clave=req.clave, correlacion=req.correlacion)
        except ErrorGobernanza as e:
            raise gob_error(e)
        return {"id": ev.id, "tema": ev.tema}

    @app.get("/api/eventos")
    def eventos(tema: str | None = None, estado: str | None = None, limite: int = 200,
                u: dict = Depends(lector)) -> list[dict]:
        return motor.almacen.eventos(tema, estado, limite)

    @app.post("/api/eventos/{ident}/reintentar")
    async def reintentar(ident: str, u: dict = Depends(operador)) -> dict:
        return {"reintentado": await motor.reintentar_evento(ident, u["nombre"])}

    # -- gobernanza ----------------------------------------------------------
    @app.get("/api/aprobaciones")
    def aprobaciones(estado: str | None = "pendiente", u: dict = Depends(lector)) -> list[dict]:
        return motor.almacen.aprobaciones(estado or None)

    @app.post("/api/aprobaciones/{ident}")
    def decidir(ident: str, req: DecisionReq, u: dict = Depends(operador)) -> dict:
        if not motor.gob.decidir(ident, req.aprobado, u["nombre"], req.comentario):
            raise HTTPException(409, "La aprobación no existe o ya se decidió")
        return {"ok": True}

    @app.post("/api/sistema/pausar")
    def pausar(u: dict = Depends(admin)) -> dict:
        motor.gob.pausar(u["nombre"])
        return {"pausado": True}

    @app.post("/api/sistema/reanudar")
    def reanudar(u: dict = Depends(admin)) -> dict:
        motor.gob.reanudar(u["nombre"])
        return {"pausado": False}

    @app.get("/api/auditoria")
    def auditoria(limite: int = 200, u: dict = Depends(lector)) -> list[dict]:
        return motor.almacen.auditoria(limite)

    @app.get("/api/auditoria/verificar")
    def verificar(u: dict = Depends(lector)) -> dict:
        return motor.almacen.verificar_auditoria()

    # -- control de costes -------------------------------------------------
    @app.get("/api/costes")
    def costes(agrupar: str = "equipo", dias: int = Query(7, ge=1, le=366), u: dict = Depends(lector)) -> dict:
        try:
            filas = motor.almacen.costes(agrupar, time.time() - dias * 86400)
        except ValueError as e:
            raise HTTPException(422, str(e))
        return {"agrupar": agrupar, "dias": dias, "filas": filas,
                "hoy": round(motor.gob.coste_hoy(), 4),
                "presupuesto_dia": motor.config.gobernanza.presupuesto.max_coste_usd_dia}

    # -- monitorización en vivo ----------------------------------------------
    @app.get("/api/stream")
    async def stream(request: Request, u: dict = Depends(lector)) -> StreamingResponse:
        cola: asyncio.Queue[dict] = asyncio.Queue(maxsize=1000)

        def recibir(msg: dict) -> None:
            if not cola.full():
                cola.put_nowait(msg)

        baja = motor.obs.suscribir(recibir)

        async def generar():
            try:
                for m in list(motor.obs.recientes)[-50:]:
                    yield f"data: {json.dumps(m, default=str, ensure_ascii=False)}\n\n"
                while not await request.is_disconnected():
                    try:
                        m = await asyncio.wait_for(cola.get(), 15)
                        yield f"data: {json.dumps(m, default=str, ensure_ascii=False)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": latido\n\n"
            finally:
                baja()

        return StreamingResponse(generar(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/metrics", response_class=PlainTextResponse)
    def metricas() -> str:
        return metricas_prometheus(motor.almacen, motor.en_curso, motor.gob.pausado)

    if WEB.exists():
        app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
    return app


def crear_app_desde_entorno() -> FastAPI:
    """Fábrica para uvicorn: `uvicorn agentica.api:crear_app_desde_entorno --factory`."""
    return crear_app(Motor.desde_fichero(os.environ.get("AGENTICA_CONFIG", "agentica.yaml")))
