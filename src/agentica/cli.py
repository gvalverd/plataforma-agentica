"""Línea de órdenes.

    agentica servir    --config sistema.yaml [--host 0.0.0.0 --port 8000]
    agentica ejecutar  --config sistema.yaml OBJETIVO "entrada"
    agentica validar   sistema.yaml
    agentica doc       sistema.yaml > SISTEMA.md
    agentica modos
    agentica emitir    --url http://localhost:8000 TEMA '{"json": 1}' [--token T]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="agentica")
    sub = p.add_subparsers(dest="orden", required=True)
    s = sub.add_parser("servir")
    s.add_argument("--config", default=os.environ.get("AGENTICA_CONFIG", "agentica.yaml"))
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s = sub.add_parser("ejecutar")
    s.add_argument("--config", default=os.environ.get("AGENTICA_CONFIG", "agentica.yaml"))
    s.add_argument("objetivo")
    s.add_argument("entrada")
    s = sub.add_parser("validar")
    s.add_argument("config")
    s = sub.add_parser("doc")
    s.add_argument("config")
    sub.add_parser("modos")
    s = sub.add_parser("emitir")
    s.add_argument("--url", default=os.environ.get("AGENTICA_URL", "http://127.0.0.1:8000"))
    s.add_argument("--token", default=os.environ.get("AGENTICA_TOKEN"))
    s.add_argument("tema")
    s.add_argument("payload", nargs="?", default="{}")
    a = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s · %(message)s")

    if a.orden == "servir":
        import uvicorn
        from .api import crear_app
        from .motor import Motor
        uvicorn.run(crear_app(Motor.desde_fichero(a.config)), host=a.host, port=a.port)
        return 0
    if a.orden == "ejecutar":
        from .motor import Motor

        async def correr() -> dict:
            m = Motor.desde_fichero(a.config)
            await m.iniciar()
            try:
                return await m.ejecutar(a.objetivo, a.entrada, origen="cli", actor="cli")
            finally:
                await m.detener()

        r = asyncio.run(correr())
        print(f"[{r['estado']}] {r['coste']:.4f} USD · {r['tokens_entrada']}+{r['tokens_salida']} tokens\n")
        print(r["salida"] or r["error"])
        return 0 if r["estado"] == "completada" else 1
    if a.orden == "validar":
        from .config import cargar_config
        try:
            cfg = cargar_config(a.config)
        except Exception as e:
            print(f"NO VÁLIDA\n{e}")
            return 1
        print(f"Válida: {len(cfg.agentes)} agentes, {len(cfg.equipos)} equipos, "
              f"{len(cfg.eventos.suscripciones)} suscripciones")
        return 0
    if a.orden == "doc":
        from .config import cargar_config
        from .documentacion import doc_sistema
        print(doc_sistema(cargar_config(a.config)))
        return 0
    if a.orden == "modos":
        from .modos import MODOS
        for m in MODOS.values():
            print(f"{m.nombre:14} {m.titulo} — {m.patron}\n{'':14} {m.cuando}")
        return 0
    if a.orden == "emitir":
        import httpx
        cab = {"Authorization": f"Bearer {a.token}"} if a.token else {}
        r = httpx.post(f"{a.url.rstrip('/')}/api/eventos", json={"tema": a.tema, "payload": json.loads(a.payload),
                                                                 "origen": "cli"}, headers=cab, timeout=30)
        print(r.status_code, r.text)
        return 0 if r.status_code < 300 else 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
