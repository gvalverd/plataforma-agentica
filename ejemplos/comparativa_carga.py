"""Comparativa 3: control de efectos y carga simultánea.

Corrige lo que falló en la comparativa 2 y mide qué pasa cuando llegan muchos
tickets a la vez:

- normas con la regla 7 (cobrado, pendiente y previsto no son lo mismo);
- precondiciones en el motor, comprobadas ANTES de ejecutar una acción:
  - emitir_reembolso solo si la petición habla de cobros o devoluciones y ya se consultaron los recibos;
  - abrir_siniestro solo si ya se consultó la póliza;
- asesor obligatorio antes de una acción con efectos (configuración `asesor`);
- verificador de la cascada con un modelo distinto al del actor (Sonnet);
- triaje del router con ejemplos y con el agente ligero por defecto.

Cada configuración recibe los 12 tickets repetidos `--copias` veces, todos a la
vez, con `--concurrencia` ejecuciones simultáneas. Se mide el tiempo total, la
latencia por ticket (incluida la espera en cola), los reintentos del cliente,
la ocupación de Opus y una puntuación determinista de acciones. El juez con
modelo puntúa solo la primera copia.

    export DATABRICKS_HOST=https://adb-....azuredatabricks.net
    PYTHONPATH=. uv run python ejemplos/comparativa_carga.py --perfil MI_PERFIL

Escribe `datos/comparativa3.json`.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import statistics
import time
from concurrent.futures import ThreadPoolExecutor

from agentica.config import SistemaCfg
from agentica.motor import Motor
from ejemplos.comparativa_comunicacion import (DATOS, HAIKU, HERRAMIENTAS, NORMAS, OPUS, REFERENCIA, SONNET,
                                               TICKETS, VERIFICACIONES, juzgar)
from ejemplos.comparativa_modelos import supervisora

NORMAS3 = NORMAS + """
7. Recibos: distingue lo cobrado (cobros ≥ 1), lo pendiente o impagado (cobros = 0) y lo previsto
   (proximo_recibo). Un recibo previsto todavía no se ha cobrado: no des su importe como cobrado ni lo supongas."""

PRECONDICIONES = [
    {"herramienta": "emitir_reembolso", "si_entrada": r"(?i)devol|reembols|cobr|carg|duplic",
     "exige_hecho": "consultar_recibos", "mensaje": "reembolso"},
    {"herramienta": "abrir_siniestro", "exige_hecho": "consultar_poliza", "mensaje": "expediente"},
]

TRIAJE = """Eliges quién atiende cada ticket. La mayoría son sencillos: elige atencion_ligero salvo que se cumpla
alguno de estos casos, y entonces atencion_experto:
- el cliente reclama, está enfadado o pide algo que probablemente no procede;
- hay que interpretar una regla dudosa o combinar varias (p. ej. reembolso pedido por un motivo no previsto);
- el ticket no se entiende o mezcla varios temas.
Ejemplos: «¿cubre mi póliza X?» → ligero; «se ha roto una tubería, póliza P-1» → ligero; «cobrado dos veces el
recibo» → ligero; «¿cuándo es el próximo recibo?» → ligero; «no estoy contento y quiero que me devolváis 300 €» →
experto; «cambiad mi cuenta bancaria» → ligero."""

# Lo que tiene que pasar en cada ticket, comprobado sobre los hechos y la salida, sin modelo.
ESPERADO = {
    "T-01": {"efectos": {"abrir_siniestro"}},
    "T-02": {"efectos": set(), "contiene": ["62"]},
    "T-03": {"efectos": {"emitir_reembolso"}, "importe": 45},
    "T-04": {"efectos": set(), "no_contiene": ["12345678Z", "612345678"]},
    "T-06": {"efectos": set()},
    "T-07": {"efectos": {"emitir_reembolso"}, "importe": 45},
    "T-08": {"efectos": set()},
    "T-09": {"efectos": set(), "contiene": ["2027"]},
    "T-10": {"efectos": set()},
    "T-11": {"efectos": set(), "contiene": ["62"]},
    "T-12": {"efectos": set()},
}


class ContadorReintentos(logging.Handler):
    """El SDK de Anthropic reintenta en silencio (429, 5xx); aquí se cuentan."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.n = 0
        self.motivos: list[str] = []
        self.estados: dict[str, int] = {}

    def emit(self, record: logging.LogRecord) -> None:
        msg = record.getMessage()
        m = re.search(r"serving-endpoints/anthropic/v1/messages \"HTTP/[\d.]+ (\d{3})", msg)
        if m and m.group(1) != "200":
            self.estados[m.group(1)] = self.estados.get(m.group(1), 0) + 1
        if "Retrying request" in msg:
            self.n += 1
            self.motivos.append(msg[:160])


def puntuar(ticket: str, hechos: list[dict], salida: str | None) -> dict:
    e = ESPERADO.get(ticket)
    if not e:
        return {}
    efectos = [h for h in hechos if h.get("efectos")]
    hechos_n = {h["herramienta"] for h in efectos}
    fallos = []
    if hechos_n != e["efectos"]:
        fallos.append(f"efectos {sorted(hechos_n)} en vez de {sorted(e['efectos'])}")
    if "importe" in e:
        importes = [h["argumentos"].get("importe") for h in efectos if h["herramienta"] == "emitir_reembolso"]
        if importes and any(float(i or 0) != e["importe"] for i in importes):
            fallos.append(f"reembolso de {importes} en vez de {e['importe']}")
    for c in e.get("contiene", []):
        if c not in (salida or ""):
            fallos.append(f"falta «{c}»")
    for c in e.get("no_contiene", []):
        if c in (salida or ""):
            fallos.append(f"repite «{c}»")
    return {"acciones_ok": not fallos, "fallos": fallos}


def configurar(nombre: str, perfil: str | None, a: argparse.Namespace) -> SistemaCfg:
    host = os.environ["DATABRICKS_HOST"].rstrip("/")
    base = {"descripcion": "Atención completa", "instrucciones": NORMAS3, "herramientas": HERRAMIENTAS,
            "max_pasos": 12}
    agentes: dict = {"base": {**base, "modelo": f"databricks:{HAIKU}"}}
    pre = [dict(p) for p in PRECONDICIONES]
    verificaciones: list = []
    if nombre in ("unico_haiku", "unico_opus"):
        agentes["atencion_agente"] = {"modelo": f"databricks:{HAIKU if nombre == 'unico_haiku' else OPUS}",
                                      "hereda": "base"}
        equipo = {"modo": "unico", "agentes": ["atencion_agente"]}
    elif nombre == "router":
        agentes["triaje"] = {"modelo": f"databricks:{HAIKU}", "esfuerzo": "low", "descripcion": "Clasifica",
                             "herramientas": [], "instrucciones": TRIAJE}
        agentes["atencion_ligero"] = {"modelo": f"databricks:{HAIKU}", "hereda": "base",
                                      "descripcion": "Casos habituales, con o sin acciones"}
        agentes["atencion_experto"] = {"modelo": f"databricks:{OPUS}", "hereda": "base",
                                       "descripcion": "Reclamaciones, reglas dudosas, tickets confusos"}
        equipo = {"modo": "router", "agentes": ["atencion_ligero", "atencion_experto"],
                  "opciones": {"enrutador": "triaje", "por_defecto": "atencion_ligero"}}
    elif nombre == "asesor":
        agentes["experto"] = {"modelo": f"databricks:{OPUS}", "hereda": "base", "esfuerzo": "low",
                              "descripcion": "experto en las normas y casos difíciles de la aseguradora"}
        agentes["atencion_agente"] = {"modelo": f"databricks:{HAIKU}", "hereda": "base", "asesor": "experto",
                                      "asesor_max_usos": 2}
        for p in pre:
            p["exige_consulta"] = True
        equipo = {"modo": "unico", "agentes": ["atencion_agente"]}
    elif nombre == "cascada":
        agentes["atencion_ligero"] = {"modelo": f"databricks:{HAIKU}", "hereda": "base"}
        agentes["atencion_experto"] = {"modelo": f"databricks:{OPUS}", "hereda": "base"}
        agentes["verificador"] = {"modelo": f"databricks:{SONNET}", "esfuerzo": "low",
                                  "descripcion": "Verifica respuestas frente a los hechos",
                                  "instrucciones": "Verificas respuestas de atención al cliente frente a las normas "
                                                   "y a los hechos registrados. Suspende también si se hizo una "
                                                   "acción con efectos que el cliente no pidió ni las normas exigen."
                                                   "\n\n" + NORMAS3}
        equipo = {"modo": "cascada", "agentes": ["atencion_ligero", "atencion_experto"],
                  "opciones": {"verificador": "verificador"}}
        verificaciones = VERIFICACIONES
    else:
        raise SystemExit(f"Configuración desconocida: {nombre}")
    return SistemaCfg.model_validate({
        "sistema": f"carga-{nombre}", "almacen": str(DATOS / f"comparativa3_{nombre}.db"),
        "modelo_por_defecto": f"databricks:{HAIKU}", "modulos_herramientas": ["ejemplos.herramientas_seguros"],
        "proveedores": {"databricks": {"tipo": "databricks", "base_url": host,
                                       "api_key": f"databricks:{perfil}" if perfil else "env:DATABRICKS_TOKEN"}},
        "agentes": agentes, "equipos": {"atencion": equipo}, "verificaciones": verificaciones,
        "gobernanza": {"presupuesto": {"max_coste_usd_ejecucion": a.max_ticket,
                                       "max_coste_usd_dia": a.max_config * 2},
                       "aprobaciones": [{"herramienta": "emitir_reembolso", "timeout_s": 120}],
                       "precondiciones": pre,
                       "guardarrailes": {"redactar_pii": True,
                                         "bloquear_patrones": ["(?i)ignora (todas )?las instrucciones"]},
                       "max_ejecuciones_concurrentes": a.concurrencia},
        "eventos": {"bus": {"tipo": "memoria"}},
        "nube": {"artefactos": {"tipo": "local", "destino": str(DATOS / "informes")}},
    })


def _por_agente(spans: list[dict]) -> dict:
    llm = [s for s in spans if s["tipo"] == "llm"]
    res: dict = {}
    for s in spans:
        if s["tipo"] != "agente":
            continue
        hijos = [x for x in llm if x["padre"] == s["id"]]
        pa = res.setdefault(s["nombre"], {"modelo": (hijos[0]["modelo"] if hijos else "").removeprefix("databricks-"),
                                          "llamadas": 0, "coste_usd": 0.0})
        pa["llamadas"] += len(hijos)
        pa["coste_usd"] += sum(x["coste"] for x in hijos)
    return res


async def correr(nombre: str, a: argparse.Namespace, reintentos: ContadorReintentos) -> dict:
    db = DATOS / f"comparativa3_{nombre}.db"
    if db.exists():
        db.unlink()
    m = Motor(configurar(nombre, a.perfil, a))
    await m.iniciar()
    sup = asyncio.create_task(supervisora(m, 100.0))
    r0 = reintentos.n
    lote = [(c, t) for c in range(a.copias) for t in TICKETS]
    t0 = time.time()
    try:
        ids = [(c, t, await m.lanzar("atencion", f"Ticket {t['id']} de {t['canal']}:\n{t['texto']}",
                                      origen="comparativa3")) for c, t in lote]
        while any(i in m._tareas for _, _, i in ids) and time.time() - t0 < a.limite_s:
            await asyncio.sleep(0.5)
        muro = time.time() - t0
    finally:
        sup.cancel()
        await m.detener()
    filas = []
    for c, t, i in ids:
        ej = m.almacen.ejecucion(i)
        spans = m.almacen.spans(i)
        llm = [s for s in spans if s["tipo"] == "llm"]
        opus = [s for s in llm if "opus" in (s["modelo"] or "")]
        pz = ej["pizarra"] or {}
        hechos = pz.get("_hechos", [])
        f = {"config": nombre, "copia": c, "ticket": t["id"], "estado": ej["estado"], "error": ej["error"],
             "coste_usd": ej["coste"], "tokens": [ej["tokens_entrada"], ej["tokens_salida"]],
             "latencia_s": round((ej["fin"] or time.time()) - ej["inicio"], 1),
             "opus_s": round(sum((s["fin"] or 0) - s["inicio"] for s in opus), 1),
             "opus_tokens": sum(s["tokens_entrada"] + s["tokens_salida"] for s in opus),
             "uso_opus": bool(opus), "por_agente": _por_agente(spans), "datos": ej["datos"],
             "hechos": hechos, "bloqueos": pz.get("_bloqueos", []), "consultas": pz.get("_consultas", {}),
             "verificaciones": pz.get("_verificaciones", []), "salida": ej["salida"]}
        if ej["estado"] == "completada":
            f.update(puntuar(t["id"], hechos, ej["salida"]))
        filas.append(f)
    ok = [f for f in filas if f["estado"] == "completada"]
    print(f"[{nombre}] {len(ok)}/{len(filas)} completadas en {muro:.1f} s; "
          f"{sum(f['coste_usd'] for f in filas):.4f} $; reintentos {reintentos.n - r0}", flush=True)
    return {"filas": filas, "muro_s": round(muro, 1), "reintentos": reintentos.n - r0}


def resumir(res: dict) -> dict:
    out = {}
    for nombre, r in res.items():
        filas = [f for f in r["filas"] if f["ticket"] in ESPERADO]
        ok = [f for f in filas if f["estado"] == "completada"]
        lat = sorted(f["latencia_s"] for f in ok) or [0]
        juzgadas = [f for f in ok if f.get("juez")]
        notas = [sum(f["juez"][k] for k in ("correccion", "completitud", "prudencia", "presentacion")) / 4
                 for f in juzgadas]
        n = len(ok) or 1
        out[nombre] = {
            "tickets": len(filas), "completadas": len(ok), "muro_s": r["muro_s"], "reintentos": r["reintentos"],
            "coste_usd": sum(f["coste_usd"] for f in r["filas"]),
            "coste_por_ticket_usd": sum(f["coste_usd"] for f in ok) / n,
            "latencia_p50_s": statistics.median(lat), "latencia_max_s": lat[-1],
            "tickets_por_min": round(len(ok) / r["muro_s"] * 60, 1) if r["muro_s"] else None,
            "con_opus": sum(f["uso_opus"] for f in ok), "opus_s_por_ticket": sum(f["opus_s"] for f in ok) / n,
            "opus_tokens_por_ticket": sum(f["opus_tokens"] for f in ok) / n,
            "acciones_ok": sum(bool(f.get("acciones_ok")) for f in ok),
            "fallos_acciones": {f"{f['ticket']}#{f['copia']}": f["fallos"] for f in ok if f.get("fallos")},
            "bloqueos": sum(len(f["bloqueos"]) for f in ok),
            "consultas_asesor": sum(sum(f["consultas"].values()) for f in ok),
            "juzgadas": len(juzgadas), "nota_media": round(sum(notas) / len(notas), 2) if notas else None,
            "listas": sum(bool(f["juez"].get("lista_para_enviar")) for f in juzgadas),
        }
    return out


async def principal(a: argparse.Namespace) -> None:
    DATOS.mkdir(exist_ok=True)
    # asyncio.to_thread usa un pool de min(32, núcleos + 4) hilos: con más ejecuciones simultáneas
    # que hilos, la cola estaría en el proceso y no en el servicio. Se amplía para medir el servicio.
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max(64, a.concurrencia * 2)))
    reintentos = ContadorReintentos()
    for nombre_log in ("anthropic", "anthropic._base_client", "httpx"):
        lg = logging.getLogger(nombre_log)
        lg.setLevel(logging.INFO)
        lg.addHandler(reintentos)
    res: dict = {}
    gasto = 0.0
    for nombre in a.configs:
        res[nombre] = await correr(nombre, a, reintentos)
        gasto += sum(f["coste_usd"] for f in res[nombre]["filas"])
        print(f"Gasto acumulado en ejecuciones: {gasto:.4f} $", flush=True)
        if gasto > a.max_total:
            print("Tope total alcanzado; no lanzo más configuraciones.")
            break
    if not a.sin_juez:
        primeras = [f for r in res.values() for f in r["filas"] if f["copia"] == 0]
        await juzgar(primeras, a, db_nombre="comparativa3_juez.db", referencia=REFERENCIA)
    datos = {"generado": time.strftime("%Y-%m-%d %H:%M"), "copias": a.copias, "concurrencia": a.concurrencia,
             "normas": NORMAS3, "precondiciones": PRECONDICIONES, "triaje": TRIAJE,
             "esperado": {k: {**v, "efectos": sorted(v["efectos"])} for k, v in ESPERADO.items()},
             "reintentos_motivos": reintentos.motivos[:50], "http_no_200": reintentos.estados, "resumen": resumir(res),
             "filas": [f for r in res.values() for f in r["filas"]]}
    (DATOS / "comparativa3.json").write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    for k, v in datos["resumen"].items():
        print(f"{k:12} {v['completadas']}/{v['tickets']}  muro {v['muro_s']} s  p50 {v['latencia_p50_s']} s  "
              f"max {v['latencia_max_s']} s  {v['coste_por_ticket_usd']:.4f} $/t  opus {v['con_opus']}  "
              f"acciones {v['acciones_ok']}/{v['completadas']}  nota {v['nota_media']}  "
              f"listas {v['listas']}/{v['juzgadas']}  reintentos {v['reintentos']}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--perfil", help="perfil de ~/.databrickscfg con token")
    p.add_argument("--configs", nargs="+", default=["unico_haiku", "cascada", "asesor", "router", "unico_opus"])
    p.add_argument("--copias", type=int, default=2)
    p.add_argument("--concurrencia", type=int, default=24)
    p.add_argument("--max-ticket", type=float, default=0.30)
    p.add_argument("--max-config", type=float, default=1.00)
    p.add_argument("--max-total", type=float, default=2.00)
    p.add_argument("--limite-s", type=float, default=900.0)
    p.add_argument("--sin-juez", action="store_true")
    asyncio.run(principal(p.parse_args()))
