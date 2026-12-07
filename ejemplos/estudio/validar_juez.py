"""Fase 1b: ¿coincide el juez con una persona?

    # 30 respuestas del conjunto de ajuste (10 por configuración), juez y hoja de etiquetado ciega
    PYTHONPATH=. uv run python -m ejemplos.estudio.validar_juez responder --perfil MI_PERFIL
    # después de rellenar etiquetado_fase1.csv
    PYTHONPATH=. uv run python -m ejemplos.estudio.validar_juez acuerdo

La hoja no muestra ni la configuración ni la nota del juez.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import random
import time
from concurrent.futures import ThreadPoolExecutor

from agentica.motor import Motor
from ejemplos.comparativa_modelos import supervisora
from ejemplos.estudio.comun import (CONFIGS, DATOS, PUBLICO, configurar, disponible, entrada_ticket, juzgar, nota,
                                    puntuar, registrar_gasto, sin_host)

SEMILLA = 20261208
RESPUESTAS = PUBLICO / "fase1_respuestas.json"
HOJA = PUBLICO / "etiquetado_fase1.csv"


def elegir(tickets: list[dict], n: int = 30) -> list[tuple[dict, str]]:
    rnd = random.Random(SEMILLA)
    ajuste = [t for t in tickets if t["conjunto"] == "ajuste" and t.get("texto")]
    por_tipo: dict[str, list[dict]] = {}
    for t in ajuste:
        por_tipo.setdefault(t["tipo"], []).append(t)
    elegidos = [rnd.choice(v) for _, v in sorted(por_tipo.items())]
    resto = [t for t in ajuste if t not in elegidos]
    elegidos += rnd.sample(resto, n - len(elegidos))
    rnd.shuffle(elegidos)
    return [(t, CONFIGS[i % len(CONFIGS)]) for i, t in enumerate(elegidos)]


async def correr_config(nombre: str, tickets: list[dict], a, tope: float) -> list[dict]:
    db = DATOS / f"fase1_{nombre}.db"
    if db.exists():
        db.unlink()
    m = Motor(configurar(nombre, a.perfil, db, concurrencia=6, max_dia=tope))
    await m.iniciar()
    sup = asyncio.create_task(supervisora(m, 100.0))
    t0 = time.time()
    try:
        ids = [(t, await m.lanzar("atencion", entrada_ticket(t), origen="estudio-fase1")) for t in tickets]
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
        llm = [s for s in m.almacen.spans(i) if s["tipo"] == "llm"]
        f = {"config": nombre, "ticket": t["id"], "tipo": t["tipo"], "estado": ej["estado"],
             "error": sin_host(ej["error"]), "coste_usd": ej["coste"],
             "latencia_s": round((ej["fin"] or time.time()) - ej["inicio"], 1),
             "uso_opus": any("opus" in (s["modelo"] or "") for s in llm), "hechos": hechos,
             "bloqueos": pz.get("_bloqueos", []), "salida": ej["salida"]}
        if ej["estado"] == "completada":
            f.update(puntuar(t, hechos, ej["salida"]))
        filas.append(f)
    print(f"[{nombre}] {sum(f['estado'] == 'completada' for f in filas)}/{len(filas)} completadas; "
          f"{sum(f['coste_usd'] for f in filas):.4f} $", flush=True)
    return filas


async def responder(a) -> None:
    corpus = json.loads((PUBLICO / "corpus.json").read_text(encoding="utf-8"))
    tickets = {t["id"]: t for t in corpus["tickets"]}
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(32))
    plan = elegir(corpus["tickets"])
    tope = disponible("1")
    tope_resp = min(0.7, tope * 0.5)
    lotes = {c: [t for t, cc in plan if cc == c] for c in CONFIGS}
    resultados = await asyncio.gather(*(correr_config(c, ts, a, tope_resp / len(CONFIGS)) for c, ts in lotes.items()))
    filas = [f for r in resultados for f in r]
    gasto_resp = sum(f["coste_usd"] for f in filas)
    registrar_gasto("1", "respuestas para validar el juez", gasto_resp)
    gasto_juez = await juzgar(filas, tickets, a.perfil, DATOS / "fase1_juez.db")
    registrar_gasto("1", "juez sobre 30 respuestas", gasto_juez)
    RESPUESTAS.write_text(json.dumps({"generado": time.strftime("%Y-%m-%d %H:%M"), "filas": filas},
                                     ensure_ascii=False, indent=1), encoding="utf-8")
    # Hoja ciega: orden aleatorio, sin configuración ni juez.
    orden = [f for f in filas if f["estado"] == "completada"]
    random.Random(SEMILLA + 1).shuffle(orden)
    with HOJA.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["n", "ticket", "mensaje_del_cliente", "datos_y_respuesta_correcta", "respuesta_a_evaluar",
                    "lista_para_enviar (si/no)", "correccion (1-5)", "comentario"])
        for n, f in enumerate(orden, 1):
            t = tickets[f["ticket"]]
            w.writerow([n, f["ticket"], t["texto"], t["referencia"], f["salida"], "", "", ""])
    ok = [f for f in filas if f.get("acciones_ok")]
    print(f"Hecho: {len(orden)} respuestas en {HOJA.name}; acciones correctas {len(ok)}/{len(orden)}; "
          f"gasto {gasto_resp + gasto_juez:.4f} $")


def _kappa(a: list[bool], b: list[bool]) -> float:
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return (po - pe) / (1 - pe) if pe < 1 else 1.0


def _rangos(v: list[float]) -> list[float]:
    orden = sorted(range(len(v)), key=lambda i: v[i])
    r = [0.0] * len(v)
    i = 0
    while i < len(v):
        j = i
        while j + 1 < len(v) and v[orden[j + 1]] == v[orden[i]]:
            j += 1
        for k in range(i, j + 1):
            r[orden[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def _spearman(a: list[float], b: list[float]) -> float:
    ra, rb = _rangos(a), _rangos(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra) ** 0.5
    vb = sum((y - mb) ** 2 for y in rb) ** 0.5
    return cov / (va * vb) if va and vb else float("nan")


def acuerdo(_a) -> None:
    filas = {f["ticket"]: f for f in json.loads(RESPUESTAS.read_text(encoding="utf-8"))["filas"]}
    humano_lista, juez_lista, humano_corr, juez_corr, juez_nota = [], [], [], [], []
    with HOJA.open(encoding="utf-8-sig") as fh:
        for fila in csv.DictReader(fh, delimiter=";"):
            lista = fila["lista_para_enviar (si/no)"].strip().lower()
            corr = fila["correccion (1-5)"].strip()
            j = filas[fila["ticket"]].get("juez")
            if lista not in ("si", "sí", "no") or not corr or not j:
                continue
            humano_lista.append(lista != "no")
            juez_lista.append(bool(j["lista_para_enviar"]))
            humano_corr.append(float(corr))
            juez_corr.append(float(j["correccion"]))
            juez_nota.append(nota(j))
    n = len(humano_lista)
    if n < 10:
        raise SystemExit(f"Solo hay {n} filas etiquetadas; hacen falta al menos 10.")
    res = {"etiquetadas": n, "coincidencia_lista": round(sum(x == y for x, y in zip(humano_lista, juez_lista)) / n, 3),
           "kappa_lista": round(_kappa(humano_lista, juez_lista), 3),
           "spearman_correccion": round(_spearman(humano_corr, juez_corr), 3),
           "spearman_correccion_vs_nota": round(_spearman(humano_corr, juez_nota), 3),
           "listas_humano": sum(humano_lista), "listas_juez": sum(juez_lista)}
    res["juez_valido"] = res["kappa_lista"] >= 0.6 and res["spearman_correccion"] >= 0.6
    (PUBLICO / "fase1_acuerdo.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="orden", required=True)
    r = sub.add_parser("responder")
    r.add_argument("--perfil")
    r.add_argument("--limite-s", type=float, default=600.0)
    sub.add_parser("acuerdo")
    a = p.parse_args()
    if a.orden == "responder":
        asyncio.run(responder(a))
    else:
        acuerdo(a)
