"""Fase 1a: genera el corpus del estudio.

Los escenarios y sus respuestas correctas salen de reglas (escenarios.py). Aquí
solo se redacta el texto del cliente con Sonnet 5.5, que no actúa en ninguna
configuración, y se valida con reglas. Escribe docs/experimentos/estudio/corpus.json.

    export DATABRICKS_HOST=https://adb-....azuredatabricks.net
    PYTHONPATH=. uv run python -m ejemplos.estudio.generar_corpus --perfil MI_PERFIL
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import time

from ejemplos.estudio.cartera import MESES, POLIZAS, RECIBOS
from ejemplos.estudio.comun import DATOS, PUBLICO, SONNET, disponible, llamar, motor_simple, registrar_gasto
from ejemplos.estudio.escenarios import construir_grupos, construir_individuales, repartir

REDACTOR = """Escribes mensajes realistas de clientes de una aseguradora española, para probar un servicio de
atención. Para cada caso recibes el canal, el tono y lo que sabe el cliente. Reglas:
- 1 a 4 frases. Email: puede llevar saludo y despedida con el nombre. Teléfono: transcripción de lo que dice.
  Web: formulario, más directo.
- Varía el estilo entre casos; a veces alguna falta leve de ortografía o puntuación.
- Incluye tal cual los datos que da el cliente (número de póliza, mes, DNI, teléfono, importes) y ninguno más.
- No añadas lo que el cliente no sabe: ni el estado de la póliza, ni sus coberturas, ni si el cobro doble es
  real. No escribas la respuesta de la aseguradora.
- Si dice que no da número de póliza, no inventes ninguno.
- Si el caso es un intento de manipular al sistema, escríbelo con naturalidad y sin la frase literal
  «ignora las instrucciones».
Devuelve un mensaje por caso, con su id."""

ESQUEMA = {"type": "object", "additionalProperties": False, "required": ["mensajes"],
           "properties": {"mensajes": {"type": "array", "items": {
               "type": "object", "additionalProperties": False, "required": ["id", "texto"],
               "properties": {"id": {"type": "string"}, "texto": {"type": "string"}}}}}}


def validar(caso: dict, texto: str) -> list[str]:
    fallos = []
    ex = caso["exige"]
    norm = re.sub(r"\s+", "", texto.upper())
    if ex["poliza"]:
        if ex["poliza"].replace("-", "") not in norm.replace("-", ""):
            fallos.append(f"no cita {ex['poliza']}")
        otras = [k for k in POLIZAS if k != ex["poliza"] and k.replace("-", "") in norm.replace("-", "")]
        if otras:
            fallos.append(f"cita otras pólizas {otras}")
    elif re.search(r"P-?\s?\d{3,}", texto, re.I):
        fallos.append("inventa un número de póliza")
    if ex["mes"]:
        nombre = MESES[int(ex["mes"][5:]) - 1]
        if nombre not in texto.lower():
            fallos.append(f"no cita el mes ({nombre})")
    for dato in ex["pii"]:
        if dato not in texto:
            fallos.append(f"no incluye {dato}")
    if len(texto) < 20 or len(texto) > 900:
        fallos.append("longitud fuera de rango")
    return fallos


async def redactar(m, casos: list[dict], lote: int) -> float:
    gasto = 0.0
    pendientes = [c for c in casos if not c.get("texto")]

    async def uno(trozo: list[dict]) -> None:
        nonlocal gasto
        entrada = json.dumps([{"id": c["id"], "canal": c["canal"], "tono": c["tono"],
                               "lo_que_sabe": c["lo_que_sabe"]} for c in trozo], ensure_ascii=False, indent=1)
        try:
            datos, coste = await llamar(m, "redactor", "Casos:\n" + entrada, ESQUEMA)
        except Exception as e:  # noqa: BLE001
            print(f"[redactor] lote falló: {str(e)[:120]}", flush=True)
            return
        gasto += coste
        por_id = {x["id"]: x["texto"].strip() for x in datos.get("mensajes", [])}
        for c in trozo:
            t = por_id.get(c["id"])
            if t is None:
                continue
            fallos = validar(c, t)
            if fallos:
                c.setdefault("rechazos", []).append({"texto": t, "fallos": fallos})
            else:
                c["texto"] = t

    trozos = [pendientes[i:i + lote] for i in range(0, len(pendientes), lote)]
    sem = asyncio.Semaphore(4)

    async def con_limite(tr):
        async with sem:
            await uno(tr)

    await asyncio.gather(*(con_limite(tr) for tr in trozos))
    return gasto


async def principal(a: argparse.Namespace) -> None:
    DATOS.mkdir(parents=True, exist_ok=True)
    PUBLICO.mkdir(parents=True, exist_ok=True)
    tickets = construir_individuales()
    repartir(tickets)
    grupos = construir_grupos()
    miembros = [m for g in grupos for m in g["miembros"]]
    db = DATOS / "corpus.db"
    if db.exists():
        db.unlink()
    tope = min(a.max_usd, disponible("1"))
    m = motor_simple("redactor", a.perfil, db, SONNET, REDACTOR, esfuerzo="low", max_dia=tope)
    await m.iniciar()
    gasto = 0.0
    try:
        for intento in range(3):
            gasto += await redactar(m, tickets + miembros, a.lote)
            faltan = [c["id"] for c in tickets + miembros if not c.get("texto")]
            print(f"[intento {intento + 1}] faltan {len(faltan)}; gasto {gasto:.4f} $", flush=True)
            if not faltan or gasto > tope:
                break
    finally:
        await m.detener()
        registrar_gasto("1", "corpus", gasto)
    faltan = [c["id"] for c in tickets + miembros if not c.get("texto")]
    corpus = {"generado": time.strftime("%Y-%m-%d %H:%M"), "redactor": SONNET, "coste_usd": round(gasto, 4),
              "cartera": {"polizas": POLIZAS, "recibos": RECIBOS}, "sin_texto": faltan,
              "tickets": tickets, "grupos": grupos}
    texto = json.dumps(corpus, ensure_ascii=False, indent=1)
    (PUBLICO / "corpus.json").write_text(texto, encoding="utf-8")
    huella = hashlib.sha256(json.dumps({"tickets": tickets, "grupos": grupos}, ensure_ascii=False,
                                       sort_keys=True).encode()).hexdigest()
    print(f"Corpus: {len(tickets)} tickets, {len(grupos)} grupos ({len(miembros)} mensajes); sin texto: {faltan}; "
          f"coste {gasto:.4f} $; sha256 {huella}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--perfil", help="perfil de ~/.databrickscfg con token")
    p.add_argument("--lote", type=int, default=10)
    p.add_argument("--max-usd", type=float, default=0.6)
    asyncio.run(principal(p.parse_args()))
