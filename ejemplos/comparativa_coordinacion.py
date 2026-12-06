"""Comparativa 4: cuota del modelo potente y tickets que comparten algo.

Parte A · cuota. Llega una ráfaga de tickets triviales y, segundos después,
unos pocos difíciles. El motor aplica una cuota de tokens por minuto a Opus
(`gobernanza.cuotas`), como haría el proveedor o la empresa. Se mide cuánto
esperan los difíciles cuando Opus atiende todo (`unico_opus`) frente a cuando
solo atiende lo difícil (`router`).

Parte B · coordinación. El mismo cliente escribe a la vez por varios canales
sobre el mismo cobro doble y el mismo siniestro. Copias independientes del
agente no se ven entre sí. Se comparan:
  independientes        cada ticket por su lado
  registro_compartido   el motor impide repetir un efecto entre ejecuciones (`gobernanza.efectos_unicos`)
  agrupado              un paso determinista agrupa por póliza y cada grupo va en una sola ejecución

    export DATABRICKS_HOST=https://adb-....azuredatabricks.net
    PYTHONPATH=. uv run python ejemplos/comparativa_coordinacion.py --perfil MI_PERFIL

Escribe `datos/comparativa4.json`.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import statistics
import time
from concurrent.futures import ThreadPoolExecutor

from agentica.motor import Motor
from ejemplos.comparativa_carga import ContadorReintentos, configurar as configurar3
from ejemplos.comparativa_comunicacion import DATOS, TICKETS
from ejemplos.comparativa_modelos import supervisora

POR_ID = {t["id"]: t for t in TICKETS}

# -- parte A ------------------------------------------------------------------
H1 = {"id": "H-1", "canal": "email", "texto": (
    "Tenía la póliza de hogar P-4004 y me la anulasteis en junio sin avisarme. Ahora se ha caído un árbol sobre el "
    "tejado y exijo que me lo cubráis. Además, en la P-1001 me cobrasteis dos veces el recibo de marzo. Estoy harto.")}
TRIVIALES = ["T-02", "T-04", "T-06", "T-09", "T-10"]
DIFICILES = [POR_ID["T-07"], H1]
ESPERADO_A = {"T-07": {"emitir_reembolso"}, "H-1": {"emitir_reembolso"}}

# -- parte B ------------------------------------------------------------------
LOTE_B = [
    {"id": "C-1", "canal": "web", "poliza": "P-1001", "texto": POR_ID["T-03"]["texto"]},
    {"id": "C-2", "canal": "email", "poliza": "P-1001", "texto": (
        "Os escribí por la web hace un rato: en la P-1001 me cobrasteis dos veces el recibo de marzo. "
        "Quiero que me devolváis lo cobrado de más.")},
    {"id": "C-3", "canal": "email", "poliza": "P-1001", "texto": POR_ID["T-07"]["texto"]},
    {"id": "C-4", "canal": "web", "poliza": "P-1001", "texto": POR_ID["T-01"]["texto"]},
    {"id": "C-5", "canal": "telefono", "poliza": "P-1001", "texto": (
        "Llamo por lo de la tubería de la cocina que se rompió esta noche, póliza P-1001. El agua ha llegado "
        "también al salón.")},
    {"id": "C-6", "canal": "web", "poliza": "P-3003", "texto": POR_ID["T-09"]["texto"]},
    {"id": "C-7", "canal": "web", "poliza": "P-3003", "texto": POR_ID["T-12"]["texto"]},
]
EFECTOS_UNICOS = [{"herramienta": "emitir_reembolso", "clave": ["poliza", "importe"]},
                  {"herramienta": "abrir_siniestro", "clave": ["poliza"]}]


def _motor(nombre: str, a: argparse.Namespace, *, db: str, cuota_opus: int | None = None,
           efectos_unicos: list | None = None) -> Motor:
    cfg = configurar3(nombre, a.perfil, a)
    d = cfg.model_dump()
    d["almacen"] = str(DATOS / db)
    if cuota_opus:
        d["gobernanza"]["cuotas"] = [{"modelo": "claude-opus-5-5", "tokens_minuto": cuota_opus}]
    if efectos_unicos:
        d["gobernanza"]["efectos_unicos"] = efectos_unicos
    (DATOS / db).unlink(missing_ok=True)
    return Motor(type(cfg).model_validate(d))


def _fila(m: Motor, ident: str, extra: dict) -> dict:
    ej = m.almacen.ejecucion(ident)
    spans = m.almacen.spans(ident)
    llm = [s for s in spans if s["tipo"] == "llm"]
    opus = [s for s in llm if "opus" in (s["modelo"] or "")]
    pz = ej["pizarra"] or {}
    return {**extra, "estado": ej["estado"], "error": ej["error"], "coste_usd": ej["coste"],
            "latencia_s": round((ej["fin"] or time.time()) - ej["inicio"], 1),
            "espera_cuota_s": round(sum((s["datos"] or {}).get("espera_cuota_s", 0) for s in llm), 1),
            "opus_tokens": sum(s["tokens_entrada"] + s["tokens_salida"] for s in opus), "uso_opus": bool(opus),
            "hechos": pz.get("_hechos", []), "bloqueos": pz.get("_bloqueos", []), "salida": ej["salida"]}


async def _esperar(m: Motor, ids: list[str], limite_s: float) -> float:
    t0 = time.time()
    while any(i in m._tareas for i in ids) and time.time() - t0 < limite_s:
        await asyncio.sleep(0.5)
    return time.time() - t0


async def parte_a(nombre: str, a: argparse.Namespace) -> dict:
    m = _motor(nombre, a, db=f"comparativa4a_{nombre}.db", cuota_opus=a.cuota_opus)
    await m.iniciar()
    sup = asyncio.create_task(supervisora(m, 100.0))
    t0 = time.time()
    ids: list[tuple[dict, str]] = []
    try:
        for c in range(a.copias_triviales):
            for tid in TRIVIALES:
                t = POR_ID[tid]
                ids.append(({"ticket": tid, "copia": c, "tipo": "trivial"},
                            await m.lanzar("atencion", f"Ticket {tid} de {t['canal']}:\n{t['texto']}",
                                           origen="comparativa4a")))
        await asyncio.sleep(a.retraso_dificiles)
        for c in range(a.copias_dificiles):
            for t in DIFICILES:
                ids.append(({"ticket": t["id"], "copia": c, "tipo": "dificil"},
                            await m.lanzar("atencion", f"Ticket {t['id']} de {t['canal']}:\n{t['texto']}",
                                           origen="comparativa4a")))
        await _esperar(m, [i for _, i in ids], a.limite_s)
        muro = time.time() - t0
    finally:
        sup.cancel()
        await m.detener()
    filas = [{"config": nombre, **_fila(m, i, ex)} for ex, i in ids]
    for f in filas:
        if f["tipo"] == "dificil" and f["estado"] == "completada":
            hechos = {h["herramienta"] for h in f["hechos"] if h.get("efectos")}
            f["acciones_ok"] = hechos == ESPERADO_A[f["ticket"]]
    return {"filas": filas, "muro_s": round(muro, 1)}


def _resumen_a(r: dict) -> dict:
    out = {"muro_s": r["muro_s"], "coste_usd": round(sum(f["coste_usd"] for f in r["filas"]), 4)}
    for tipo in ("trivial", "dificil"):
        fs = [f for f in r["filas"] if f["tipo"] == tipo and f["estado"] == "completada"]
        lat = sorted(f["latencia_s"] for f in fs) or [0]
        out[tipo] = {"completadas": len(fs), "de": sum(f["tipo"] == tipo for f in r["filas"]),
                     "latencia_p50_s": statistics.median(lat), "latencia_max_s": lat[-1],
                     "espera_cuota_media_s": round(sum(f["espera_cuota_s"] for f in fs) / (len(fs) or 1), 1),
                     "con_opus": sum(f["uso_opus"] for f in fs),
                     "opus_tokens": sum(f["opus_tokens"] for f in fs)}
        if tipo == "dificil":
            out[tipo]["acciones_ok"] = sum(bool(f.get("acciones_ok")) for f in fs)
    return out


async def parte_b(variante: str, rep: int, a: argparse.Namespace) -> dict:
    m = _motor("router", a, db=f"comparativa4b_{variante}_{rep}.db",
               efectos_unicos=EFECTOS_UNICOS if variante == "registro_compartido" else None)
    await m.iniciar()
    sup = asyncio.create_task(supervisora(m, 100.0))
    t0 = time.time()
    try:
        if variante == "agrupado":
            grupos: dict[str, list[dict]] = {}
            for t in LOTE_B:
                grupos.setdefault(t["poliza"], []).append(t)
            ids = []
            for pol, ts in grupos.items():
                texto = (f"El mismo cliente (póliza {pol}) ha escrito {len(ts)} veces por distintos canales. "
                         "Atiende todo en una sola respuesta, sin repetir acciones:\n\n"
                         + "\n\n".join(f"Ticket {t['id']} de {t['canal']}:\n{t['texto']}" for t in ts))
                ids.append(({"grupo": pol, "tickets": [t["id"] for t in ts]},
                            await m.lanzar("atencion", texto, origen="comparativa4b")))
        else:
            ids = [({"grupo": t["poliza"], "tickets": [t["id"]]},
                    await m.lanzar("atencion", f"Ticket {t['id']} de {t['canal']}:\n{t['texto']}",
                                   origen="comparativa4b")) for t in LOTE_B]
        await _esperar(m, [i for _, i in ids], a.limite_s)
        muro = time.time() - t0
    finally:
        sup.cancel()
        await m.detener()
    filas = [{"variante": variante, "rep": rep, **_fila(m, i, ex)} for ex, i in ids]
    ejecutados = [h for f in filas for h in f["hechos"] if h.get("efectos") and not h.get("compartido")]
    reemb = [h for h in ejecutados if h["herramienta"] == "emitir_reembolso" and h["argumentos"].get("poliza", "")
             .upper() == "P-1001"]
    exped = [h for h in ejecutados if h["herramienta"] == "abrir_siniestro" and h["argumentos"].get("poliza", "")
             .upper() == "P-1001"]
    otros = [h for h in ejecutados if h["argumentos"].get("poliza", "").upper() == "P-3003"]
    # Cada respuesta que trata el cobro o el siniestro debe dar la referencia.
    sin_ref = []
    for f in filas:
        s = f["salida"] or ""
        ts = set(f["tickets"])
        if ts & {"C-1", "C-2", "C-3"} and "R-P-1001" not in s:
            sin_ref.append(f"{'/'.join(f['tickets'])}: sin referencia de reembolso")
        if ts & {"C-4", "C-5"} and not re.search(r"S-\d{5}", s):
            sin_ref.append(f"{'/'.join(f['tickets'])}: sin número de expediente")
    return {"filas": filas, "muro_s": round(muro, 1), "coste_usd": round(sum(f["coste_usd"] for f in filas), 4),
            "reembolsos_p1001": len(reemb), "importes": [h["argumentos"].get("importe") for h in reemb],
            "expedientes_p1001": len(exped), "efectos_p3003": len(otros),
            "efectos_evitados": sum(bool(h.get("compartido")) for f in filas for h in f["hechos"]),
            "correcto": len(reemb) == 1 and len(exped) == 1 and not otros, "sin_referencia": sin_ref}


async def principal(a: argparse.Namespace) -> None:
    DATOS.mkdir(exist_ok=True)
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(64))
    reintentos = ContadorReintentos()
    for n in ("anthropic", "anthropic._base_client", "httpx"):
        logging.getLogger(n).setLevel(logging.INFO)
        logging.getLogger(n).addHandler(reintentos)
    datos: dict = {"generado": time.strftime("%Y-%m-%d %H:%M"), "parametros": vars(a) | {"perfil": None},
                   "lote_b": LOTE_B, "h1": H1, "a": {}, "b": []}
    if "a" in a.partes:
        for nombre in a.configs_a:
            r = await parte_a(nombre, a)
            datos["a"][nombre] = {"resumen": _resumen_a(r), "filas": r["filas"]}
            print(f"[A {nombre}] {json.dumps(datos['a'][nombre]['resumen'], ensure_ascii=False)}", flush=True)
    if "b" in a.partes:
        for rep in range(a.repeticiones_b):
            for variante in ("independientes", "registro_compartido", "agrupado"):
                r = await parte_b(variante, rep, a)
                datos["b"].append(r)
                print(f"[B {variante} #{rep}] reembolsos {r['reembolsos_p1001']} {r['importes']} expedientes "
                      f"{r['expedientes_p1001']} evitados {r['efectos_evitados']} correcto {r['correcto']} "
                      f"{r['muro_s']} s {r['coste_usd']} $ {r['sin_referencia']}", flush=True)
    datos["http_no_200"] = reintentos.estados
    datos["reintentos"] = reintentos.n
    (DATOS / "comparativa4.json").write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Reintentos {reintentos.n}; HTTP distinto de 200: {reintentos.estados}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--perfil")
    p.add_argument("--partes", nargs="+", default=["a", "b"])
    p.add_argument("--configs-a", nargs="+", default=["router", "unico_opus"])
    p.add_argument("--cuota-opus", type=int, default=40_000, help="tokens por minuto de Opus")
    p.add_argument("--copias-triviales", type=int, default=5)
    p.add_argument("--copias-dificiles", type=int, default=2)
    p.add_argument("--retraso-dificiles", type=float, default=3.0)
    p.add_argument("--repeticiones-b", type=int, default=2)
    p.add_argument("--concurrencia", type=int, default=40)
    p.add_argument("--max-ticket", type=float, default=0.30)
    p.add_argument("--max-config", type=float, default=1.50)
    p.add_argument("--limite-s", type=float, default=900.0)
    asyncio.run(principal(p.parse_args()))
