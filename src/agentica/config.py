"""Configuración declarativa del sistema (YAML → modelos Pydantic validados).

Un fichero describe todo el sistema: proveedores de modelos, agentes, equipos
(con su modo de colaboración), gobernanza, eventos, notificaciones, seguridad y
nube. La validación cruzada (referencias, ciclos, roles de cada modo) se hace
aquí para que un error de configuración nunca llegue a ejecución.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

Esfuerzo = Literal["low", "medium", "high", "xhigh", "max"]
Rol = Literal["lector", "operador", "admin"]


class Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProveedorCfg(Base):
    tipo: Literal["anthropic", "bedrock", "vertex", "foundry", "databricks", "openai_compat", "mock"]
    api_key: str | None = Field(None, description="Referencia a secreto: env:VAR, aws:id, gcp:ruta, azure:url, databricks:perfil")
    base_url: str | None = None
    region: str | None = None
    proyecto: str | None = None
    recurso: str | None = None
    fallback_rechazo: bool = True
    timeout_s: float | None = Field(None, gt=0, description="Tiempo máximo por llamada; sin él, el del SDK (10 min)")
    reintentos: int = Field(2, ge=0, le=10, description="Reintentos ante errores transitorios (red, 429, 5xx), "
                                                       "hechos por el motor y trazados en el span de la llamada")
    cabeceras: dict[str, str] = {}
    parametros: dict[str, str] = {}
    guion: dict[str, list[Any]] = Field({}, description="Solo mock: respuestas por agente, en orden")
    guion_ciclico: bool = Field(False, description="Solo mock: repetir el guion al agotarse")


class AgenteCfg(Base):
    modelo: str | None = Field(None, description="proveedor:modelo; si falta, modelo_por_defecto")
    descripcion: str = ""
    instrucciones: str = ""
    herramientas: list[str] = []
    esfuerzo: Esfuerzo | None = None
    max_pasos: int = 10
    max_tokens: int = 16000
    escucha: list[str] = Field([], description="Temas a los que reacciona en modo coreografía")
    hereda: str | None = Field(None, description="Agente del que copia los campos que este no fija")
    asesor: str | None = Field(None, description="Agente experto al que puede consultar (consultar_experto)")
    asesor_max_usos: int = Field(2, ge=0, description="Consultas al asesor por cada vez que actúa el agente")


class EquipoCfg(Base):
    modo: str
    agentes: list[str] = Field(..., description="Participantes: agentes o equipos (anidamiento = jerarquía)")
    descripcion: str = ""
    opciones: dict[str, Any] = {}


class PresupuestoCfg(Base):
    max_coste_usd_ejecucion: float = 2.0
    max_tokens_ejecucion: int = 500_000
    max_pasos_ejecucion: int = 100
    max_segundos_ejecucion: int = 900
    max_coste_usd_dia: float = 50.0
    aviso_pct: float = 0.8


class AprobacionCfg(Base):
    herramienta: str | None = None
    agente: str | None = None
    equipo: str | None = None
    timeout_s: float = 3600


class PrecondicionCfg(Base):
    """Condición que el motor comprueba ANTES de ejecutar una herramienta (no después, como las
    verificaciones): si no se cumple, la acción no se ejecuta y el agente recibe el motivo."""
    herramienta: str
    si_entrada: str | None = Field(None, description="La petición original debe casar con este patrón (regex)")
    exige_hecho: str | None = Field(None, description="Herramienta que tiene que haberse usado antes en la ejecución")
    exige_consulta: bool = Field(False, description="Si el agente tiene asesor, debe haberlo consultado antes")
    mensaje: str = ""


class CuotaCfg(Base):
    """Tokens por minuto que puede consumir un modelo entre todas las ejecuciones del motor.
    Al agotarse, las llamadas esperan su turno (la espera queda en la traza)."""
    modelo: str = Field(description="Nombre del modelo sin proveedor, p. ej. claude-opus-5-5")
    tokens_minuto: int = Field(gt=0)
    ventana_s: float = Field(60, gt=0, description="Ventana de la cuota; 60 s salvo en pruebas")


class EfectoUnicoCfg(Base):
    """Una acción con efectos que no debe repetirse ENTRE ejecuciones distintas (el mismo cliente
    escribiendo por dos canales): misma herramienta y mismos valores de `clave` dentro de la ventana."""
    herramienta: str
    clave: list[str] = Field(min_length=1, description="Argumentos que identifican el efecto")
    ventana_h: float = Field(24, gt=0)


class GuardarrailesCfg(Base):
    bloquear_patrones: list[str] = []
    redactar_pii: bool = True
    max_caracteres_entrada: int = 200_000


class VerificacionCfg(Base):
    """Comprobación determinista (sin modelo) de la salida de un agente o equipo."""
    nombre: str
    aplica_a: str = Field(..., description="Agente o equipo cuya salida se comprueba")
    prohibido: list[str] = Field([], description="Expresiones regulares que no pueden aparecer en la salida")
    si_herramienta: str | None = Field(None, description="Herramienta cuyos resultados se comprueban")
    exige_resultado: str | None = Field(None, description="Campo del resultado de si_herramienta que debe "
                                                          "aparecer en la salida")
    exige_herramienta: str | None = Field(None, description="Herramienta que debe haberse usado")
    si_entrada: str | None = Field(None, description="Regex: exige_herramienta solo si la entrada encaja")
    al_fallar: Literal["reintentar", "marcar"] = "reintentar"
    mensaje: str = ""


class GobernanzaCfg(Base):
    presupuesto: PresupuestoCfg = PresupuestoCfg()
    aprobaciones: list[AprobacionCfg] = []
    precondiciones: list[PrecondicionCfg] = []
    cuotas: list[CuotaCfg] = []
    efectos_unicos: list[EfectoUnicoCfg] = []
    guardarrailes: GuardarrailesCfg = GuardarrailesCfg()
    herramientas_prohibidas: list[str] = []
    dominios_http_permitidos: list[str] = []
    max_ejecuciones_concurrentes: int = 4
    max_profundidad_eventos: int = 5


class BusCfg(Base):
    tipo: Literal["memoria", "sqlite", "redis", "sqs", "eventbridge", "pubsub", "servicebus"] = "sqlite"
    opciones: dict[str, Any] = {}


class SuscripcionCfg(Base):
    tema: str = Field(..., description="Patrón glob: tickets.*")
    equipo: str = Field(..., description="Agente o equipo que se ejecuta")
    entrada: str = "{payload}"
    filtro: dict[str, Any] = {}
    publicar_resultado_en: str | None = None
    reintentos: int = 2


class EventosCfg(Base):
    bus: BusCfg = BusCfg()
    suscripciones: list[SuscripcionCfg] = []
    espera_reintento_s: float = 2.0


class CanalCfg(Base):
    tipo: Literal["consola", "webhook", "slack", "teams", "email"]
    url: str | None = None
    opciones: dict[str, Any] = {}


class ReglaNotifCfg(Base):
    evento: str
    canales: list[str]


def _reglas_por_defecto() -> list[ReglaNotifCfg]:
    return [ReglaNotifCfg(evento=e, canales=["consola"]) for e in (
        "sistema.aprobacion.pendiente", "sistema.ejecucion.fallida", "sistema.presupuesto.*",
        "sistema.evento.muerto")]


class NotificacionesCfg(Base):
    canales: dict[str, CanalCfg] = {"consola": CanalCfg(tipo="consola")}
    reglas: list[ReglaNotifCfg] = Field(default_factory=_reglas_por_defecto)


class TokenCfg(Base):
    token: str = Field(..., description="Referencia a secreto, p. ej. env:AGENTICA_TOKEN_ADMIN")
    rol: Rol
    nombre: str = ""


class SeguridadCfg(Base):
    tokens: list[TokenCfg] = []


class ArtefactosCfg(Base):
    tipo: Literal["local", "s3", "gcs", "azure_blob"] = "local"
    destino: str = "datos/informes"


class NubeCfg(Base):
    artefactos: ArtefactosCfg = ArtefactosCfg()


class SistemaCfg(Base):
    sistema: str
    descripcion: str = ""
    almacen: str = "datos/agentica.db"
    modelo_por_defecto: str = "anthropic:claude-opus-5-5"
    proveedores: dict[str, ProveedorCfg] = Field(default_factory=lambda: {
        "anthropic": ProveedorCfg(tipo="anthropic"), "mock": ProveedorCfg(tipo="mock")})
    precios: dict[str, tuple[float, float]] = Field({}, description="USD por millón: entrada, salida")
    modulos_herramientas: list[str] = []
    agentes: dict[str, AgenteCfg] = {}
    equipos: dict[str, EquipoCfg] = {}
    verificaciones: list[VerificacionCfg] = []
    gobernanza: GobernanzaCfg = GobernanzaCfg()
    eventos: EventosCfg = EventosCfg()
    notificaciones: NotificacionesCfg = NotificacionesCfg()
    seguridad: SeguridadCfg = SeguridadCfg()
    nube: NubeCfg = NubeCfg()

    @model_validator(mode="before")
    @classmethod
    def _herencia(cls, datos: Any) -> Any:
        """Resuelve `hereda`: el agente hijo toma del padre los campos que no fija."""
        if not isinstance(datos, dict) or not isinstance(datos.get("agentes"), dict):
            return datos
        crudos = {n: (a.model_dump(exclude_unset=True) if isinstance(a, BaseModel) else dict(a or {}))
                  for n, a in datos["agentes"].items()}
        resueltos: dict[str, dict] = {}

        def resolver(n: str, camino: tuple[str, ...]) -> dict:
            if n in resueltos:
                return resueltos[n]
            a = crudos[n]
            padre = a.get("hereda")
            if padre:
                if padre not in crudos:
                    raise ValueError(f"Agente {n}: hereda de '{padre}', que no existe")
                if padre in camino:
                    raise ValueError("Herencia circular: " + " → ".join((*camino, n, padre)))
                base = {k: v for k, v in resolver(padre, (*camino, n)).items() if k != "hereda"}
                a = {**base, **a}
            resueltos[n] = a
            return a

        datos = dict(datos)
        datos["agentes"] = {n: resolver(n, ()) for n in crudos}
        return datos

    @model_validator(mode="after")
    def _validar(self) -> "SistemaCfg":
        errores = validar_referencias(self)
        if errores:
            raise ValueError("; ".join(errores))
        return self

    def participantes(self) -> set[str]:
        return set(self.agentes) | set(self.equipos)


def validar_referencias(cfg: SistemaCfg) -> list[str]:
    from .modos import MODOS  # import tardío: los modos dependen de la configuración

    err: list[str] = []
    dup = set(cfg.agentes) & set(cfg.equipos)
    if dup:
        err.append(f"Nombres usados a la vez como agente y equipo: {sorted(dup)}")
    for nombre, a in cfg.agentes.items():
        ref = a.modelo or cfg.modelo_por_defecto
        if ":" not in ref or ref.split(":", 1)[0] not in cfg.proveedores:
            err.append(f"Agente {nombre}: modelo '{ref}' no usa un proveedor declarado")
    todos = cfg.participantes()
    for nombre, e in cfg.equipos.items():
        modo = MODOS.get(e.modo)
        if modo is None:
            err.append(f"Equipo {nombre}: modo desconocido '{e.modo}'")
            continue
        for p in e.agentes:
            if p not in todos:
                err.append(f"Equipo {nombre}: participante desconocido '{p}'")
        err += [f"Equipo {nombre}: {m}" for m in modo.validar(e, cfg)]
    err += _ciclos(cfg)
    for s in cfg.eventos.suscripciones:
        if s.equipo not in todos:
            err.append(f"Suscripción a '{s.tema}': '{s.equipo}' no existe")
    for ap in cfg.gobernanza.aprobaciones:
        if ap.agente and ap.agente not in cfg.agentes:
            err.append(f"Aprobación: agente '{ap.agente}' no existe")
        if ap.equipo and ap.equipo not in cfg.equipos:
            err.append(f"Aprobación: equipo '{ap.equipo}' no existe")
    for pc in cfg.gobernanza.precondiciones:
        if not (pc.si_entrada or pc.exige_hecho or pc.exige_consulta):
            err.append(f"Precondición de '{pc.herramienta}': no comprueba nada")
        if pc.si_entrada:
            try:
                re.compile(pc.si_entrada)
            except re.error as e:
                err.append(f"Precondición de '{pc.herramienta}': patrón no válido {pc.si_entrada!r}: {e}")
    for nombre, a in cfg.agentes.items():
        if a.asesor:
            if a.asesor not in cfg.agentes:
                err.append(f"Agente {nombre}: el asesor '{a.asesor}' debe ser un agente")
            elif a.asesor == nombre:
                err.append(f"Agente {nombre}: no puede ser su propio asesor")
            elif cfg.agentes[a.asesor].asesor:
                err.append(f"Agente {nombre}: su asesor '{a.asesor}' no puede tener a su vez asesor")
    for v in cfg.verificaciones:
        if v.aplica_a not in todos:
            err.append(f"Verificación '{v.nombre}': '{v.aplica_a}' no existe")
        if v.exige_resultado and not v.si_herramienta:
            err.append(f"Verificación '{v.nombre}': exige_resultado necesita si_herramienta")
        if not (v.prohibido or v.exige_resultado or v.exige_herramienta):
            err.append(f"Verificación '{v.nombre}': no comprueba nada")
        for p in [*v.prohibido, *([v.si_entrada] if v.si_entrada else [])]:
            try:
                re.compile(p)
            except re.error as e:
                err.append(f"Verificación '{v.nombre}': patrón no válido {p!r}: {e}")
    for r in cfg.notificaciones.reglas:
        for c in r.canales:
            if c not in cfg.notificaciones.canales:
                err.append(f"Regla de notificación '{r.evento}': canal '{c}' no existe")
    return err


def _ciclos(cfg: SistemaCfg) -> list[str]:
    """Un equipo no puede contenerse a sí mismo, directa o indirectamente."""
    def roles(e: EquipoCfg) -> set[str]:
        from .modos import MODOS
        m = MODOS.get(e.modo)
        return set(e.agentes) | (m.participantes_extra(e) if m else set())

    estado: dict[str, int] = {}
    err: list[str] = []

    def visitar(n: str, camino: list[str]) -> None:
        if n not in cfg.equipos:
            return
        if estado.get(n) == 1:
            err.append("Ciclo entre equipos: " + " → ".join(camino + [n]))
            return
        if estado.get(n) == 2:
            return
        estado[n] = 1
        for p in roles(cfg.equipos[n]):
            visitar(p, camino + [n])
        estado[n] = 2

    for n in cfg.equipos:
        visitar(n, [])
    return err


def cargar_config(origen: str | Path | dict) -> SistemaCfg:
    if isinstance(origen, dict):
        return SistemaCfg.model_validate(origen)
    if isinstance(origen, str) and "\n" in origen:
        return config_desde_yaml(origen)
    return config_desde_yaml(Path(origen).read_text(encoding="utf-8"))


def config_desde_yaml(texto: str) -> SistemaCfg:
    datos = yaml.safe_load(texto)
    if not isinstance(datos, dict):
        raise ValueError("El YAML debe ser un mapa con al menos la clave 'sistema'")
    return SistemaCfg.model_validate(datos)
