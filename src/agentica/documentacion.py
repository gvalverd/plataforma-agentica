"""Documentación viva, generada desde la configuración y las trazas.

- `doc_sistema`: ficha del sistema (agentes, equipos y modos, eventos,
  gobernanza) con un diagrama Mermaid de la topología.
- `informe_ejecucion`: informe Markdown de una ejecución (resultado, coste,
  árbol de trazas). Se guarda en el almacén de artefactos al terminar cada una.
"""
from __future__ import annotations

import datetime as dt
import json
import re

from .config import SistemaCfg
from .modos import MODOS


def _id(nombre: str) -> str:
    return re.sub(r"\W", "_", nombre)


def diagrama(cfg: SistemaCfg) -> str:
    lineas = ["flowchart LR"]
    for n, a in cfg.agentes.items():
        lineas.append(f'  {_id(n)}["{n}<br/><small>{(a.modelo or cfg.modelo_por_defecto)}</small>"]')
    for n, e in cfg.equipos.items():
        lineas.append(f'  {_id(n)}{{{{"{n}<br/><small>{e.modo}</small>"}}}}')
        for p in e.agentes:
            lineas.append(f"  {_id(n)} --> {_id(p)}")
        for k, v in e.opciones.items():
            if isinstance(v, str) and v in cfg.participantes():
                lineas.append(f"  {_id(n)} -. {k} .-> {_id(v)}")
    for i, s in enumerate(cfg.eventos.suscripciones):
        t = f"ev{i}"
        lineas.append(f'  {t}(["evento {s.tema}"]) --> {_id(s.equipo)}')
        if s.publicar_resultado_en:
            lineas.append(f'  {_id(s.equipo)} --> {t}r(["evento {s.publicar_resultado_en}"])')
    return "\n".join(lineas)


def doc_sistema(cfg: SistemaCfg) -> str:
    g = cfg.gobernanza
    p = g.presupuesto
    out = [f"# {cfg.sistema}", "", cfg.descripcion or "", "",
           f"> Documento generado el {dt.datetime.now():%Y-%m-%d %H:%M} a partir de la configuración.", "",
           "## Topología", "", "```mermaid", diagrama(cfg), "```", "",
           "## Agentes", "", "| Agente | Modelo | Herramientas | Descripción |", "|---|---|---|---|"]
    for n, a in cfg.agentes.items():
        out.append(f"| {n} | `{a.modelo or cfg.modelo_por_defecto}` | {', '.join(a.herramientas) or '—'} "
                   f"| {a.descripcion or a.instrucciones[:80].replace(chr(10), ' ')} |")
    out += ["", "## Equipos", "", "| Equipo | Modo | Participantes | Opciones |", "|---|---|---|---|"]
    for n, e in cfg.equipos.items():
        out.append(f"| {n} | {MODOS[e.modo].titulo} (`{e.modo}`) | {', '.join(e.agentes)} "
                   f"| {json.dumps(e.opciones, ensure_ascii=False) if e.opciones else '—'} |")
    out += ["", "## Eventos", "", f"Bus: `{cfg.eventos.bus.tipo}`", ""]
    if cfg.eventos.suscripciones:
        out += ["| Tema | Ejecuta | Publica el resultado en | Reintentos |", "|---|---|---|---|"]
        out += [f"| `{s.tema}` | {s.equipo} | {s.publicar_resultado_en or '—'} | {s.reintentos} |"
                for s in cfg.eventos.suscripciones]
    else:
        out.append("Sin suscripciones.")
    out += ["", "## Gobernanza", "",
            f"- Presupuesto por ejecución: {p.max_coste_usd_ejecucion} USD, {p.max_tokens_ejecucion} tokens, "
            f"{p.max_pasos_ejecucion} pasos, {p.max_segundos_ejecucion} s (aviso al {int(p.aviso_pct * 100)} %).",
            f"- Presupuesto diario: {p.max_coste_usd_dia} USD.",
            f"- Ejecuciones simultáneas: {g.max_ejecuciones_concurrentes}. Profundidad máxima de eventos: "
            f"{g.max_profundidad_eventos}.",
            f"- Redacción de datos personales: {'sí' if g.guardarrailes.redactar_pii else 'no'}. "
            f"Patrones bloqueados: {len(g.guardarrailes.bloquear_patrones)}.",
            f"- Herramientas prohibidas: {', '.join(g.herramientas_prohibidas) or 'ninguna'}.",
            "- Aprobaciones humanas: " + ("; ".join(
                f"{a.herramienta or ''}{' de ' + a.agente if a.agente else ''}{a.equipo or ''} "
                f"(caduca en {a.timeout_s} s)".strip() for a in g.aprobaciones) or "ninguna") + ".",
            "", "## Comunicación", ""]
    out += [f"- `{r.evento}` → {', '.join(r.canales)}" for r in cfg.notificaciones.reglas]
    return "\n".join(out) + "\n"


def informe_ejecucion(ej: dict, spans: list[dict]) -> str:
    dur = (ej["fin"] or ej["inicio"]) - ej["inicio"]
    out = [f"# Ejecución {ej['id']} · {ej['objetivo']}", "",
           f"- Estado: **{ej['estado']}** · origen: {ej['origen']} · correlación: `{ej['correlacion']}`",
           f"- Inicio: {dt.datetime.fromtimestamp(ej['inicio']):%Y-%m-%d %H:%M:%S} · duración: {dur:.1f} s",
           f"- Tokens: {ej['tokens_entrada']} entrada / {ej['tokens_salida']} salida · coste: {ej['coste']:.4f} USD "
           f"· pasos de modelo: {ej['pasos']}", ""]
    if ej.get("error"):
        out += ["## Error", "", f"```\n{ej['error']}\n```", ""]
    out += ["## Entrada", "", ej["entrada"] or "", "", "## Resultado", "", ej.get("salida") or "—", ""]
    hijos: dict[str | None, list[dict]] = {}
    for s in spans:
        hijos.setdefault(s["padre"], []).append(s)
    out += ["## Traza", ""]

    def pintar(s: dict, nivel: int) -> None:
        d = (s["fin"] or s["inicio"]) - s["inicio"]
        extra = f" · {s['tokens_entrada'] + s['tokens_salida']} tok · {s['coste']:.4f} USD" if s["tipo"] == "llm" else ""
        marca = "" if s["estado"] == "ok" else f" · **{s['estado']}**"
        out.append(f"{'  ' * nivel}- `{s['tipo']}` {s['nombre']} · {d:.2f} s{extra}{marca}")
        for h in hijos.get(s["id"], []):
            pintar(h, nivel + 1)

    for raiz in hijos.get(None, []):
        pintar(raiz, 0)
    return "\n".join(out) + "\n"
