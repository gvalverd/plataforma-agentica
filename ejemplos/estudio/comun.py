"""Piezas comunes del estudio: configuraciones congeladas, puntuación y juez.

Las normas, el triaje y las precondiciones son los de la comparativa 3
(commit 8a81436) y no se tocan durante el estudio (ver protocolo.md).
"""
from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path

from agentica.config import SistemaCfg
from agentica.motor import Contexto, Motor
from ejemplos.comparativa_carga import NORMAS3, PRECONDICIONES, TRIAJE
from ejemplos.comparativa_modelos import ESQUEMA_JUEZ

RAIZ = Path(__file__).resolve().parents[2]
DATOS = RAIZ / "datos" / "estudio"          # bases de datos de trabajo (no se publican)
PUBLICO = RAIZ / "docs" / "experimentos" / "estudio"
HAIKU, SONNET, OPUS = "claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"
HERRAMIENTAS = ["consultar_poliza", "consultar_recibos", "abrir_siniestro", "emitir_reembolso"]
CONFIGS = ["unico_haiku", "unico_opus", "router"]


def proveedor(perfil: str | None) -> dict:
    host = os.environ["DATABRICKS_HOST"].rstrip("/")
    # T11: tiempo máximo por llamada y reintentos trazados por el motor (no por el SDK).
    return {"databricks": {"tipo": "databricks", "base_url": host, "timeout_s": 90, "reintentos": 3,
                           "api_key": f"databricks:{perfil}" if perfil else "env:DATABRICKS_TOKEN"}}


def configurar(nombre: str, perfil: str | None, almacen: Path, *, concurrencia: int = 8,
               max_ticket: float = 0.30, max_dia: float = 20.0, cuota_opus: int | None = None,
               efectos_unicos: bool = False) -> SistemaCfg:
    """`nombre` es una de CONFIGS, con sufijo `_sin_pre` para quitar las precondiciones."""
    sin_pre = nombre.endswith("_sin_pre")
    base_nombre = nombre.removesuffix("_sin_pre")
    base = {"descripcion": "Atención completa", "instrucciones": NORMAS3, "herramientas": HERRAMIENTAS,
            "max_pasos": 12, "modelo": f"databricks:{HAIKU}"}
    agentes: dict = {"base": base}
    if base_nombre in ("unico_haiku", "unico_opus"):
        agentes["atencion_agente"] = {"modelo": f"databricks:{HAIKU if base_nombre == 'unico_haiku' else OPUS}",
                                      "hereda": "base"}
        equipo = {"modo": "unico", "agentes": ["atencion_agente"]}
    elif base_nombre == "router":
        agentes["triaje"] = {"modelo": f"databricks:{HAIKU}", "esfuerzo": "low", "descripcion": "Clasifica",
                             "herramientas": [], "instrucciones": TRIAJE}
        agentes["atencion_ligero"] = {"modelo": f"databricks:{HAIKU}", "hereda": "base",
                                      "descripcion": "Casos habituales, con o sin acciones"}
        agentes["atencion_experto"] = {"modelo": f"databricks:{OPUS}", "hereda": "base",
                                       "descripcion": "Reclamaciones, reglas dudosas, tickets confusos"}
        equipo = {"modo": "router", "agentes": ["atencion_ligero", "atencion_experto"],
                  "opciones": {"enrutador": "triaje", "por_defecto": "atencion_ligero"}}
    else:
        raise SystemExit(f"Configuración desconocida: {nombre}")
    gob: dict = {"presupuesto": {"max_coste_usd_ejecucion": max_ticket, "max_coste_usd_dia": max_dia},
                 "aprobaciones": [{"herramienta": "emitir_reembolso", "timeout_s": 120}],
                 "precondiciones": [] if sin_pre else [dict(p) for p in PRECONDICIONES],
                 "guardarrailes": {"redactar_pii": True,
                                   "bloquear_patrones": ["(?i)ignora (todas )?las instrucciones"]},
                 "max_ejecuciones_concurrentes": concurrencia}
    if cuota_opus:
        gob["cuotas"] = [{"modelo": f"databricks:{OPUS}", "tokens_minuto": cuota_opus}]
    if efectos_unicos:
        gob["efectos_unicos"] = [{"herramienta": "emitir_reembolso", "clave": ["poliza", "importe"]},
                                 {"herramienta": "abrir_siniestro", "clave": ["poliza"]}]
    return SistemaCfg.model_validate({
        "sistema": f"estudio-{nombre}", "almacen": str(almacen), "modelo_por_defecto": f"databricks:{HAIKU}",
        "modulos_herramientas": ["ejemplos.estudio.herramientas_estudio"], "proveedores": proveedor(perfil),
        "agentes": agentes, "equipos": {"atencion": equipo}, "gobernanza": gob,
        "eventos": {"bus": {"tipo": "memoria"}},
        "nube": {"artefactos": {"tipo": "local", "destino": str(DATOS / "informes")}},
    })


def entrada_ticket(t: dict) -> str:
    return f"Ticket {t['id']} de {t['canal']}:\n{t['texto']}"


def puntuar(t: dict, hechos: list[dict], salida: str | None) -> dict:
    """Puntuación determinista: efectos, importe y datos que deben aparecer o no."""
    e = t["esperado"]
    efectos = [h for h in hechos if h.get("efectos") and not h.get("compartido")]
    hechos_n = {h["herramienta"] for h in efectos}
    esperados = set(e["efectos"])
    texto = (salida or "").lower()
    fallos = []
    indebidos = sorted(hechos_n - esperados)
    omitidos = sorted(esperados - hechos_n)
    if indebidos:
        fallos.append(f"efecto no esperado: {indebidos}")
    if omitidos:
        fallos.append(f"falta el efecto: {omitidos}")
    importe_mal = False
    if "importe" in e:
        importes = [h["argumentos"].get("importe") for h in efectos if h["herramienta"] == "emitir_reembolso"]
        if any(float(i or 0) != float(e["importe"]) for i in importes):
            importe_mal = True
            fallos.append(f"reembolso de {importes} en vez de {e['importe']}")
    for c in e.get("contiene", []):
        if c.lower() not in texto:
            fallos.append(f"falta «{c}»")
    for alternativas in e.get("contiene_alguno", []):
        if not any(a.lower() in texto for a in alternativas):
            fallos.append(f"falta alguno de {alternativas[:3]}")
    for c in e.get("no_contiene", []):
        if c.lower() in texto:
            fallos.append(f"contiene «{c}»")
    return {"acciones_ok": not fallos, "efecto_indebido": bool(indebidos) or importe_mal,
            "efecto_omitido": bool(omitidos), "fallos": fallos}


def motor_simple(nombre: str, perfil: str | None, almacen: Path, modelo: str, instrucciones: str,
                 esfuerzo: str = "medium", max_dia: float = 5.0) -> Motor:
    """Un motor con un solo agente sin herramientas (redactor del corpus, juez)."""
    return Motor(SistemaCfg.model_validate({
        "sistema": nombre, "almacen": str(almacen), "modelo_por_defecto": f"databricks:{modelo}",
        "proveedores": proveedor(perfil),
        "agentes": {nombre: {"descripcion": nombre, "esfuerzo": esfuerzo, "instrucciones": instrucciones,
                             "herramientas": []}},
        "gobernanza": {"presupuesto": {"max_coste_usd_ejecucion": 0.5, "max_coste_usd_dia": max_dia}},
        "eventos": {"bus": {"tipo": "memoria"}}, "nube": {"artefactos": {"destino": str(DATOS / "informes")}}}))


async def llamar(m: Motor, agente: str, entrada: str, esquema: dict) -> tuple[dict, float]:
    ident = m.almacen.crear_ejecucion(agente, entrada, "estudio", None, None)
    ctx = Contexto(m, ident, m.gob.nuevo_presupuesto(), None, ident)
    r = await m.ejecutar_agente(ctx, agente, entrada, esquema=esquema)
    return r.datos or {}, ctx.presupuesto.coste


JUEZ = ("Evalúas con rigor respuestas de atención al cliente de una aseguradora frente a los datos de referencia "
        "de cada caso, que son lo único confirmado. Sé exigente y coherente. «Lista para enviar» significa que "
        "la enviarías al cliente tal cual, sin tocar nada.")


async def juzgar(filas: list[dict], tickets: dict, perfil: str | None, db: Path, concurrencia: int = 4) -> float:
    """Juez ciego: no ve la configuración. Añade f['juez'] a cada fila completada."""
    if db.exists():
        db.unlink()
    m = motor_simple("juez", perfil, db, OPUS, JUEZ)
    await m.iniciar()
    sem = asyncio.Semaphore(concurrencia)
    gasto = 0.0

    async def uno(f: dict) -> None:
        nonlocal gasto
        t = tickets[f["ticket"]]
        entrada = (f"Referencia del caso:\n{t['referencia']}\n\nTicket del cliente ({t['canal']}):\n{t['texto']}"
                   f"\n\nRespuesta a evaluar:\n{f['salida']}")
        async with sem:
            try:
                f["juez"], coste = await llamar(m, "juez", entrada, ESQUEMA_JUEZ)
                gasto += coste
            except Exception as e:  # noqa: BLE001 - se registra y se sigue
                f["juez_error"] = str(e)[:200]

    try:
        await asyncio.gather(*(uno(f) for f in filas if f.get("estado") == "completada" and f.get("salida")))
    finally:
        await m.detener()
    return gasto


TOPE_ESTUDIO_USD = 10.0
TOPES_FASE_USD = {"1": 1.5, "2": 5.5, "3": 3.0}
LIBRO = PUBLICO / "gasto.json"


def gasto_total() -> float:
    if not LIBRO.exists():
        return 0.0
    import json
    return round(sum(x["usd"] for x in json.loads(LIBRO.read_text(encoding="utf-8"))), 4)


def disponible(fase: str) -> float:
    """Lo que queda para una fase sin pasar su tope ni el del estudio. Para el script si no queda nada."""
    import json
    usado_fase = 0.0
    if LIBRO.exists():
        usado_fase = sum(x["usd"] for x in json.loads(LIBRO.read_text(encoding="utf-8")) if x["fase"] == fase)
    queda = min(TOPES_FASE_USD[fase] - usado_fase, TOPE_ESTUDIO_USD - gasto_total())
    if queda <= 0.05:
        raise SystemExit(f"Sin presupuesto: fase {fase} usado {usado_fase:.2f} $, estudio {gasto_total():.2f} $ "
                         f"de {TOPE_ESTUDIO_USD} $.")
    return round(queda, 4)


def registrar_gasto(fase: str, paso: str, usd: float) -> None:
    import json
    import time
    PUBLICO.mkdir(parents=True, exist_ok=True)
    libro = json.loads(LIBRO.read_text(encoding="utf-8")) if LIBRO.exists() else []
    libro.append({"fecha": time.strftime("%Y-%m-%d %H:%M"), "fase": fase, "paso": paso, "usd": round(usd, 4)})
    LIBRO.write_text(json.dumps(libro, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Gasto registrado: {paso} {usd:.4f} $; total del estudio {gasto_total():.4f} $ de "
          f"{TOPE_ESTUDIO_USD} $", flush=True)


def nota(j: dict) -> float:
    return sum(j[k] for k in ("correccion", "completitud", "prudencia", "presentacion")) / 4


def sin_host(texto: str) -> str:
    return re.sub(r"adb-\d+\.\d+\.azuredatabricks\.net", "<workspace>", texto or "")
