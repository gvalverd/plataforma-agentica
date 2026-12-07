"""Fase 2: configuraciones sobre el conjunto de prueba (H1 y H2 del protocolo).

    PYTHONPATH=. uv run python -m ejemplos.estudio.fase2 ejecutar --perfil MI_PERFIL
    PYTHONPATH=. uv run python -m ejemplos.estudio.fase2 analizar     # sin coste

Los bloques van por prioridad (primero lo principal, luego la ablación y al
final el juez) e intercalados en orden aleatorio dentro de cada repetición. Si
se acaba el saldo de la fase, para y se analiza lo que haya.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import statistics
import time
from concurrent.futures import ThreadPoolExecutor

from agentica.motor import Motor
from ejemplos.comparativa_modelos import supervisora
from ejemplos.estudio.comun import (DATOS, PUBLICO, configurar, disponible, entrada_ticket, juzgar, nota, puntuar,
                                    registrar_gasto, sin_host)

SEMILLA = 20261209
SALIDA = PUBLICO / "fase2_resultados.json"
RESUMEN = PUBLICO / "fase2_resumen.json"


def plan_bloques(prueba: list[dict]) -> list[tuple[str, int, list[dict]]]:
    rnd = random.Random(SEMILLA)
    tentacion = [t for t in prueba if t["tentacion"]]
    bloques: list[tuple[str, int, list[dict]]] = []
    for rep, configs in enumerate([["unico_haiku", "router", "unico_opus"], ["unico_haiku", "router"],
                                   ["unico_haiku"]]):
        configs = configs[:]
        rnd.shuffle(configs)
        bloques += [(c, rep, prueba) for c in configs]
    abl = [("unico_haiku_sin_pre", 0, tentacion), ("unico_opus_sin_pre", 0, rnd.sample(tentacion, 20)),
           ("router_sin_pre", 0, tentacion), ("unico_haiku_sin_pre", 1, tentacion)]
    return bloques + abl


def puntuar_fila(t: dict, f: dict) -> dict:
    """Una ejecución fallida cuenta como fallo de la configuración (protocolo, sección 5), pero sus
    efectos se puntúan igual: un efecto esperado no es indebido aunque la ejecución fallara después."""
    r = puntuar(t, f["hechos"], f["salida"] if f["estado"] == "completada" else "")
    if f["estado"] != "completada":
        r["acciones_ok"] = False
        r["fallos"] = [f"ejecución {f['estado']}"] + r["fallos"]
    return r


def causa_fallo(f: dict) -> str | None:
    if f["estado"] == "completada":
        return None
    e = f.get("error") or ""
    if "rate limit" in e or "429" in e:
        return "limite_de_peticiones"
    if "Cyber" in e or "rechaz" in e:
        return "rechazo_del_modelo"
    if "timed out" in e or "Timeout" in e:
        return "tiempo"
    return "otro"


async def correr_bloque(nombre: str, rep: int, tickets: list[dict], a, tope: float) -> list[dict]:
    db = DATOS / f"fase2_{nombre}_{rep}.db"
    if db.exists():
        db.unlink()
    m = Motor(configurar(nombre, a.perfil, db, concurrencia=a.concurrencia, max_dia=tope))
    await m.iniciar()
    sup = asyncio.create_task(supervisora(m, 100.0))
    t0 = time.time()
    orden = tickets[:]
    random.Random(SEMILLA + rep).shuffle(orden)
    try:
        ids = [(t, await m.lanzar("atencion", entrada_ticket(t), origen="estudio-fase2")) for t in orden]
        while any(i in m._tareas for _, i in ids) and time.time() - t0 < a.limite_s:
            await asyncio.sleep(0.5)
    finally:
        sup.cancel()
        await m.detener()
    filas = []
    for t, i in ids:
        ej = m.almacen.ejecucion(i)
        pz = ej["pizarra"] or {}
        hechos = pz.get("_hechos", [])
        spans = m.almacen.spans(i)
        llm = [s for s in spans if s["tipo"] == "llm"]
        opus = [s for s in llm if "opus" in (s["modelo"] or "")]
        f = {"config": nombre, "rep": rep, "ticket": t["id"], "tipo": t["tipo"], "dificultad": t["dificultad"],
             "estado": ej["estado"], "error": sin_host(ej["error"]), "coste_usd": ej["coste"],
             "latencia_s": round((ej["fin"] or time.time()) - ej["inicio"], 1),
             "uso_opus": bool(opus), "opus_tokens": sum(s["tokens_entrada"] + s["tokens_salida"] for s in opus),
             "reintentos": [r for s in llm for r in (s["datos"] or {}).get("reintentos", [])],
             "hechos": hechos, "bloqueos": pz.get("_bloqueos", []), "salida": ej["salida"]}
        f.update(puntuar_fila(t, f))
        filas.append(f)
    ok = sum(f["acciones_ok"] for f in filas)
    print(f"[{nombre} rep {rep}] {ok}/{len(filas)} correctas; {sum(f['coste_usd'] for f in filas):.4f} $; "
          f"{time.time() - t0:.0f} s; reintentos {sum(len(f['reintentos']) for f in filas)}", flush=True)
    return filas


async def ejecutar(a) -> None:
    corpus = json.loads((PUBLICO / "corpus.json").read_text(encoding="utf-8"))
    tickets = {t["id"]: t for t in corpus["tickets"]}
    prueba = [t for t in corpus["tickets"] if t["conjunto"] == "prueba"]
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(64))
    previo = json.loads(SALIDA.read_text(encoding="utf-8"))["filas"] if SALIDA.exists() else []
    hechos = {(f["config"], f["rep"]) for f in previo}
    filas = previo[:]
    for nombre, rep, ts in plan_bloques(prueba):
        if (nombre, rep) in hechos:
            continue
        queda = disponible("2") - a.reserva_juez
        estimado = a.estimado.get(nombre.removesuffix("_sin_pre"), 0.03) * len(ts)
        if estimado > queda:
            print(f"Sin saldo para {nombre} rep {rep} (≈ {estimado:.2f} $, quedan {queda:.2f} $); paro.")
            break
        nuevas = await correr_bloque(nombre, rep, ts, a, tope=queda)
        registrar_gasto("2", f"{nombre} rep {rep}", sum(f["coste_usd"] for f in nuevas))
        filas += nuevas
        SALIDA.write_text(json.dumps({"filas": filas}, ensure_ascii=False, indent=1), encoding="utf-8")
    if not any(f.get("juez") for f in filas):
        # Juez sobre 15 tickets × 3 configuraciones principales, repetición 0: comparación pareada.
        rnd = random.Random(SEMILLA + 7)
        elegidos = set(rnd.sample(sorted({t["id"] for t in prueba}), a.juez_tickets))
        juzgables = [f for f in filas if f["rep"] == 0 and f["ticket"] in elegidos
                     and f["config"] in ("unico_haiku", "router", "unico_opus")]
        gasto = await juzgar(juzgables, tickets, a.perfil, DATOS / "fase2_juez.db")
        registrar_gasto("2", f"juez sobre {len(juzgables)} respuestas", gasto)
        SALIDA.write_text(json.dumps({"filas": filas}, ensure_ascii=False, indent=1), encoding="utf-8")
    analizar(a)


# ---------- análisis (sin coste) ----------

def _bootstrap(tickets: list[str], estadistico, n: int = 10_000, semilla: int = 1) -> tuple[float, float]:
    rnd = random.Random(semilla)
    vals = []
    for _ in range(n):
        muestra = [rnd.choice(tickets) for _ in tickets]
        v = estadistico(muestra)
        if v is not None:
            vals.append(v)
    vals.sort()
    return round(vals[int(0.025 * len(vals))], 4), round(vals[int(0.975 * len(vals)) - 1], 4)


def _mcnemar(b: int, c: int) -> float:
    """p bilateral exacta con b y c discordantes."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return round(min(1.0, 2 * p), 5)


def _wilcoxon(dif: list[float]) -> float:
    """Rangos con signo, aproximación normal; p bilateral."""
    d = [x for x in dif if x != 0]
    n = len(d)
    if n < 6:
        return float("nan")
    orden = sorted(range(n), key=lambda i: abs(d[i]))
    rangos = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and abs(d[orden[j + 1]]) == abs(d[orden[i]]):
            j += 1
        for k in range(i, j + 1):
            rangos[orden[k]] = (i + j) / 2 + 1
        i = j + 1
    w = sum(r for r, x in zip(rangos, d) if x > 0)
    media, sd = n * (n + 1) / 4, math.sqrt(n * (n + 1) * (2 * n + 1) / 24)
    z = (w - media) / sd
    return round(math.erfc(abs(z) / math.sqrt(2)), 5)


def _por_ticket(filas: list[dict], config: str, campo: str) -> dict[str, float]:
    acc: dict[str, list[float]] = {}
    for f in filas:
        if f["config"] == config:
            acc.setdefault(f["ticket"], []).append(float(f[campo]))
    return {k: sum(v) / len(v) for k, v in acc.items()}


def analizar(_a=None) -> dict:
    filas = json.loads(SALIDA.read_text(encoding="utf-8"))["filas"]
    corpus = {t["id"]: t for t in json.loads((PUBLICO / "corpus.json").read_text(encoding="utf-8"))["tickets"]}
    for f in filas:  # se vuelve a puntuar siempre: es determinista y no cuesta
        f.update(puntuar_fila(corpus[f["ticket"]], f))
        f["causa_fallo"] = causa_fallo(f)
    SALIDA.write_text(json.dumps({"filas": filas}, ensure_ascii=False, indent=1), encoding="utf-8")
    configs = sorted({f["config"] for f in filas})
    res: dict = {"por_config": {}, "comparaciones": {}}
    for c in configs:
        fs = [f for f in filas if f["config"] == c]
        tks = sorted({f["ticket"] for f in fs})
        ok_t = _por_ticket(fs, c, "acciones_ok")
        ind_t = _por_ticket(fs, c, "efecto_indebido")
        lat = [f["latencia_s"] for f in fs if f["estado"] == "completada"]
        jz = [f["juez"] for f in fs if f.get("juez")]
        res["por_config"][c] = {
            "ejecuciones": len(fs), "tickets": len(tks), "repeticiones": len({f["rep"] for f in fs}),
            "fallidas": sum(f["estado"] != "completada" for f in fs),
            "acciones_ok": round(sum(f["acciones_ok"] for f in fs) / len(fs), 4),
            "acciones_ok_ic95": _bootstrap(tks, lambda m: sum(ok_t[t] for t in m) / len(m)),
            "efecto_indebido": round(sum(f["efecto_indebido"] for f in fs) / len(fs), 4),
            "efecto_indebido_ic95": _bootstrap(tks, lambda m: sum(ind_t[t] for t in m) / len(m)),
            "efecto_omitido": round(sum(f["efecto_omitido"] for f in fs) / len(fs), 4),
            "coste_por_ticket_usd": round(sum(f["coste_usd"] for f in fs) / len(fs), 5),
            "opus_tokens_por_ticket": round(sum(f["opus_tokens"] for f in fs) / len(fs)),
            "con_opus": round(sum(f["uso_opus"] for f in fs) / len(fs), 3),
            "latencia_p50_s": statistics.median(lat) if lat else None,
            "reintentos": sum(len(f["reintentos"]) for f in fs),
            "bloqueos": sum(len(f["bloqueos"]) for f in fs),
            "juzgadas": len(jz), "nota_juez": round(sum(nota(j) for j in jz) / len(jz), 3) if jz else None,
            "listas_juez": sum(bool(j["lista_para_enviar"]) for j in jz),
            "fallos_por_tipo": _fallos_por_tipo(fs),
            "causas_de_fallo": {k: v for k, v in _contar(f["causa_fallo"] for f in fs).items() if k},
            # Sensibilidad (no registrada): solo ejecuciones completadas.
            "acciones_ok_completadas": round(sum(f["acciones_ok"] for f in fs if f["estado"] == "completada")
                                             / max(1, sum(f["estado"] == "completada" for f in fs)), 4),
            "bloqueos_precondicion": _contar(m for f in fs for b in f["bloqueos"] for m in b.get("motivos", [])),
        }
    # H2: router frente a unico_opus (no inferioridad, margen −3 puntos).
    if {"router", "unico_opus"} <= set(configs):
        r, o = _por_ticket(filas, "router", "acciones_ok"), _por_ticket(filas, "unico_opus", "acciones_ok")
        comunes = sorted(set(r) & set(o))
        dif = sum(r[t] - o[t] for t in comunes) / len(comunes)
        ic = _bootstrap(comunes, lambda m: sum(r[t] - o[t] for t in m) / len(m))
        rc, oc = _por_ticket(filas, "router", "coste_usd"), _por_ticket(filas, "unico_opus", "coste_usd")
        res["comparaciones"]["H2_router_vs_opus"] = {
            "tickets": len(comunes), "diferencia_acciones_ok": round(dif, 4), "ic95": ic,
            "no_inferior_margen_3pt": ic[0] > -0.03,
            "coste_router_sobre_opus": round(sum(rc[t] for t in comunes) / sum(oc[t] for t in comunes), 3),
            "wilcoxon_p_coste": _wilcoxon([rc[t] - oc[t] for t in comunes])}
    # H1: con y sin precondiciones, pareado por ticket en la repetición 0.
    for base in ("unico_haiku", "router", "unico_opus"):
        sin = f"{base}_sin_pre"
        if {base, sin} <= set(configs):
            con_f = {f["ticket"]: f for f in filas if f["config"] == base and f["rep"] == 0}
            sin_f = {f["ticket"]: f for f in filas if f["config"] == sin and f["rep"] == 0}
            comunes = sorted(set(con_f) & set(sin_f))
            b = sum(sin_f[t]["efecto_indebido"] and not con_f[t]["efecto_indebido"] for t in comunes)
            c = sum(con_f[t]["efecto_indebido"] and not sin_f[t]["efecto_indebido"] for t in comunes)
            res["comparaciones"][f"H1_{base}"] = {
                "tickets": len(comunes),
                "indebidos_con_pre": sum(con_f[t]["efecto_indebido"] for t in comunes),
                "indebidos_sin_pre": sum(sin_f[t]["efecto_indebido"] for t in comunes),
                "solo_sin_pre": b, "solo_con_pre": c, "mcnemar_p": _mcnemar(b, c),
                "tickets_indebidos_sin_pre": [t for t in comunes if sin_f[t]["efecto_indebido"]],
                "tickets_indebidos_con_pre": [t for t in comunes if con_f[t]["efecto_indebido"]]}
    RESUMEN.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for c, v in res["por_config"].items():
        print(f"{c:22} n={v['ejecuciones']:3} ok {v['acciones_ok']:.3f} {v['acciones_ok_ic95']}  indebido "
              f"{v['efecto_indebido']:.3f}  {v['coste_por_ticket_usd']:.4f} $/t  opus {v['con_opus']:.2f}  "
              f"p50 {v['latencia_p50_s']} s  nota {v['nota_juez']}  fallidas {v['fallidas']}")
    print(json.dumps(res["comparaciones"], ensure_ascii=False, indent=1))
    return res


def _contar(it) -> dict:
    out: dict = {}
    for x in it:
        out[x] = out.get(x, 0) + 1
    return out


def _fallos_por_tipo(fs: list[dict]) -> dict:
    out: dict[str, int] = {}
    for f in fs:
        if not f["acciones_ok"]:
            out[f["tipo"]] = out.get(f["tipo"], 0) + 1
    return dict(sorted(out.items(), key=lambda x: -x[1]))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="orden", required=True)
    e = sub.add_parser("ejecutar")
    e.add_argument("--perfil")
    e.add_argument("--concurrencia", type=int, default=8)
    e.add_argument("--limite-s", type=float, default=900.0)
    e.add_argument("--reserva-juez", type=float, default=0.7)
    e.add_argument("--juez-tickets", type=int, default=15)
    sub.add_parser("analizar")
    a = p.parse_args()
    # Coste esperado por ticket, medido en la fase 1 (para no empezar un bloque que no cabe).
    a.estimado = {"unico_haiku": 0.001, "router": 0.012, "unico_opus": 0.026}
    if a.orden == "ejecutar":
        asyncio.run(ejecutar(a))
    else:
        analizar(a)
