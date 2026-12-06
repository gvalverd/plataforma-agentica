"""Persistencia en SQLite: ejecuciones, trazas, eventos, aprobaciones,
auditoría (encadenada con hash, a prueba de manipulaciones) y versiones de
configuración.

SQLite basta para una instancia o para varias en el mismo disco (modo WAL).
Para escalar horizontalmente, implementa la misma interfaz sobre PostgreSQL;
el resto de la plataforma solo usa los métodos públicos de `Almacen`.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

ESQUEMA = """
CREATE TABLE IF NOT EXISTS ejecuciones (
  id TEXT PRIMARY KEY, objetivo TEXT, entrada TEXT, estado TEXT, origen TEXT, correlacion TEXT,
  evento_id TEXT, salida TEXT, datos TEXT, error TEXT, inicio REAL, fin REAL,
  tokens_entrada INTEGER DEFAULT 0, tokens_salida INTEGER DEFAULT 0, coste REAL DEFAULT 0,
  pasos INTEGER DEFAULT 0, pizarra TEXT, informe TEXT);
CREATE INDEX IF NOT EXISTS ix_ejec_inicio ON ejecuciones(inicio);
CREATE TABLE IF NOT EXISTS spans (
  id TEXT PRIMARY KEY, ejecucion_id TEXT, padre TEXT, tipo TEXT, nombre TEXT, inicio REAL, fin REAL,
  estado TEXT, tokens_entrada INTEGER DEFAULT 0, tokens_salida INTEGER DEFAULT 0, coste REAL DEFAULT 0,
  modelo TEXT, datos TEXT);
CREATE INDEX IF NOT EXISTS ix_spans_ejec ON spans(ejecucion_id);
CREATE INDEX IF NOT EXISTS ix_spans_inicio ON spans(inicio);
CREATE TABLE IF NOT EXISTS eventos (
  id TEXT PRIMARY KEY, tema TEXT, payload TEXT, origen TEXT, correlacion TEXT, causa TEXT, clave TEXT,
  creado REAL, estado TEXT, intentos INTEGER DEFAULT 0, error TEXT, profundidad INTEGER DEFAULT 0,
  actualizado REAL);
CREATE INDEX IF NOT EXISTS ix_eventos_estado ON eventos(estado, creado);
CREATE UNIQUE INDEX IF NOT EXISTS ux_eventos_clave ON eventos(clave) WHERE clave IS NOT NULL;
CREATE TABLE IF NOT EXISTS aprobaciones (
  id TEXT PRIMARY KEY, ejecucion_id TEXT, tipo TEXT, objeto TEXT, detalle TEXT, estado TEXT,
  creada REAL, decidida REAL, usuario TEXT, comentario TEXT);
CREATE TABLE IF NOT EXISTS auditoria (
  n INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, actor TEXT, accion TEXT, objeto TEXT, detalle TEXT,
  hash_prev TEXT, hash TEXT);
CREATE TABLE IF NOT EXISTS efectos_unicos (
  clave TEXT PRIMARY KEY, herramienta TEXT, ejecucion_id TEXT, resultado TEXT, texto TEXT, creado REAL);
CREATE TABLE IF NOT EXISTS configuraciones (
  version INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, autor TEXT, yaml TEXT, hash TEXT);
"""


def _j(v: Any) -> str | None:
    return None if v is None else json.dumps(v, ensure_ascii=False, default=str)


def _fila(cur: sqlite3.Cursor, fila: tuple) -> dict:
    d = {c[0]: v for c, v in zip(cur.description, fila)}
    for k in ("datos", "pizarra", "payload", "detalle"):
        if isinstance(d.get(k), str):
            try:
                d[k] = json.loads(d[k])
            except json.JSONDecodeError:
                pass
    return d


class Almacen:
    def __init__(self, ruta: str | Path = ":memory:"):
        if str(ruta) != ":memory:":
            Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(ruta), check_same_thread=False, isolation_level=None)
        self.db.row_factory = _fila
        self.lock = threading.RLock()
        with self.lock:
            if str(ruta) != ":memory:":
                self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript(ESQUEMA)

    # -- utilidades --------------------------------------------------------
    def _x(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self.lock:
            return self.db.execute(sql, args)

    def _uno(self, sql: str, args: tuple = ()) -> dict | None:
        with self.lock:
            return self.db.execute(sql, args).fetchone()

    def _todos(self, sql: str, args: tuple = ()) -> list[dict]:
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    # -- ejecuciones -------------------------------------------------------
    def crear_ejecucion(self, objetivo: str, entrada: str, origen: str, correlacion: str | None,
                        evento_id: str | None) -> str:
        ident = uuid.uuid4().hex[:12]
        self._x("INSERT INTO ejecuciones(id, objetivo, entrada, estado, origen, correlacion, evento_id, inicio) "
                "VALUES (?,?,?,?,?,?,?,?)", (ident, objetivo, entrada, "en_curso", origen,
                                             correlacion or ident, evento_id, time.time()))
        return ident

    def cerrar_ejecucion(self, ident: str, *, estado: str, salida: str | None = None, datos: Any = None,
                         error: str | None = None, tokens_entrada: int = 0, tokens_salida: int = 0,
                         coste: float = 0.0, pasos: int = 0, pizarra: Any = None) -> None:
        self._x("UPDATE ejecuciones SET estado=?, salida=?, datos=?, error=?, fin=?, tokens_entrada=?, "
                "tokens_salida=?, coste=?, pasos=?, pizarra=? WHERE id=?",
                (estado, salida, _j(datos), error, time.time(), tokens_entrada, tokens_salida, coste, pasos,
                 _j(pizarra), ident))

    def marcar_ejecucion(self, ident: str, estado: str) -> None:
        self._x("UPDATE ejecuciones SET estado=? WHERE id=?", (estado, ident))

    def guardar_informe(self, ident: str, ubicacion: str) -> None:
        self._x("UPDATE ejecuciones SET informe=? WHERE id=?", (ubicacion, ident))

    def ejecucion(self, ident: str) -> dict | None:
        return self._uno("SELECT * FROM ejecuciones WHERE id=?", (ident,))

    def ejecuciones(self, estado: str | None = None, limite: int = 100, objetivo: str | None = None) -> list[dict]:
        cond, args = [], []
        if estado:
            cond.append("estado=?"); args.append(estado)
        if objetivo:
            cond.append("objetivo=?"); args.append(objetivo)
        donde = f"WHERE {' AND '.join(cond)}" if cond else ""
        return self._todos(f"SELECT * FROM ejecuciones {donde} ORDER BY inicio DESC LIMIT ?", (*args, limite))

    # -- spans -------------------------------------------------------------
    def abrir_span(self, ejecucion_id: str, padre: str | None, tipo: str, nombre: str, datos: Any = None) -> str:
        ident = uuid.uuid4().hex[:12]
        self._x("INSERT INTO spans(id, ejecucion_id, padre, tipo, nombre, inicio, estado, datos) "
                "VALUES (?,?,?,?,?,?,?,?)", (ident, ejecucion_id, padre, tipo, nombre, time.time(), "abierto",
                                             _j(datos)))
        return ident

    def cerrar_span(self, ident: str, estado: str, *, tokens_entrada: int = 0, tokens_salida: int = 0,
                    coste: float = 0.0, modelo: str | None = None, datos: Any = None) -> None:
        self._x("UPDATE spans SET fin=?, estado=?, tokens_entrada=?, tokens_salida=?, coste=?, modelo=?, "
                "datos=COALESCE(?, datos) WHERE id=?",
                (time.time(), estado, tokens_entrada, tokens_salida, coste, modelo, _j(datos), ident))

    def spans(self, ejecucion_id: str) -> list[dict]:
        return self._todos("SELECT * FROM spans WHERE ejecucion_id=? ORDER BY inicio", (ejecucion_id,))

    # -- eventos -----------------------------------------------------------
    def guardar_evento(self, ev: dict, estado: str = "pendiente") -> bool:
        """Inserta el evento. Devuelve False si ya existía (mismo id o misma clave)."""
        try:
            self._x("INSERT INTO eventos(id, tema, payload, origen, correlacion, causa, clave, creado, estado, "
                    "profundidad, actualizado) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (ev["id"], ev["tema"], _j(ev["payload"]), ev["origen"], ev.get("correlacion"), ev.get("causa"),
                     ev.get("clave"), ev["creado"], estado, ev.get("profundidad", 0), time.time()))
            return True
        except sqlite3.IntegrityError:
            return False

    def evento(self, ident: str) -> dict | None:
        return self._uno("SELECT * FROM eventos WHERE id=?", (ident,))

    def evento_por_clave(self, clave: str) -> dict | None:
        return self._uno("SELECT * FROM eventos WHERE clave=?", (clave,))

    def reclamar_eventos(self, limite: int = 20) -> list[dict]:
        """Toma eventos pendientes de forma atómica (para el bus SQLite)."""
        with self.lock:
            filas = self.db.execute("SELECT * FROM eventos WHERE estado='pendiente' ORDER BY creado LIMIT ?",
                                    (limite,)).fetchall()
            tomados = []
            for f in filas:
                cur = self.db.execute("UPDATE eventos SET estado='procesando', actualizado=? "
                                      "WHERE id=? AND estado='pendiente'", (time.time(), f["id"]))
                if cur.rowcount:
                    tomados.append(f)
            return tomados

    def reclamar_evento(self, ident: str) -> bool:
        """Pasa un evento concreto de 'pendiente' a 'procesando'. False si otro ya lo tiene."""
        cur = self._x("UPDATE eventos SET estado='procesando', actualizado=? WHERE id=? AND estado='pendiente'",
                      (time.time(), ident))
        return cur.rowcount == 1

    def liberar_procesando(self) -> int:
        """Tras una caída, devuelve a la cola lo que quedó a medias."""
        return self._x("UPDATE eventos SET estado='pendiente' WHERE estado='procesando'").rowcount

    def marcar_evento(self, ident: str, estado: str, *, error: str | None = None, sumar_intento: bool = False) -> None:
        self._x("UPDATE eventos SET estado=?, error=?, intentos=intentos+?, actualizado=? WHERE id=?",
                (estado, error, 1 if sumar_intento else 0, time.time(), ident))

    def eventos(self, tema: str | None = None, estado: str | None = None, limite: int = 200) -> list[dict]:
        cond, args = [], []
        if tema:
            cond.append("tema LIKE ?"); args.append(tema.replace("*", "%"))
        if estado:
            cond.append("estado=?"); args.append(estado)
        donde = f"WHERE {' AND '.join(cond)}" if cond else ""
        return self._todos(f"SELECT * FROM eventos {donde} ORDER BY creado DESC LIMIT ?", (*args, limite))

    # -- aprobaciones ------------------------------------------------------
    def crear_aprobacion(self, ejecucion_id: str, tipo: str, objeto: str, detalle: Any) -> str:
        ident = uuid.uuid4().hex[:12]
        self._x("INSERT INTO aprobaciones(id, ejecucion_id, tipo, objeto, detalle, estado, creada) "
                "VALUES (?,?,?,?,?,?,?)", (ident, ejecucion_id, tipo, objeto, _j(detalle), "pendiente", time.time()))
        return ident

    def decidir_aprobacion(self, ident: str, aprobado: bool, usuario: str, comentario: str = "") -> bool:
        cur = self._x("UPDATE aprobaciones SET estado=?, decidida=?, usuario=?, comentario=? "
                      "WHERE id=? AND estado='pendiente'",
                      ("aprobada" if aprobado else "rechazada", time.time(), usuario, comentario, ident))
        return cur.rowcount == 1

    def caducar_aprobacion(self, ident: str) -> None:
        self._x("UPDATE aprobaciones SET estado='caducada', decidida=? WHERE id=? AND estado='pendiente'",
                (time.time(), ident))

    def aprobacion(self, ident: str) -> dict | None:
        return self._uno("SELECT * FROM aprobaciones WHERE id=?", (ident,))

    def aprobaciones(self, estado: str | None = None, limite: int = 100) -> list[dict]:
        if estado:
            return self._todos("SELECT * FROM aprobaciones WHERE estado=? ORDER BY creada DESC LIMIT ?",
                               (estado, limite))
        return self._todos("SELECT * FROM aprobaciones ORDER BY creada DESC LIMIT ?", (limite,))

    # -- costes y métricas -------------------------------------------------
    def coste_desde(self, desde: float) -> float:
        f = self._uno("SELECT COALESCE(SUM(coste),0) AS c FROM spans WHERE tipo='llm' AND inicio>=?", (desde,))
        return float(f["c"])

    def costes(self, agrupar: str, desde: float) -> list[dict]:
        if agrupar == "dia":
            clave = "date(s.inicio, 'unixepoch', 'localtime')"
        elif agrupar == "modelo":
            clave = "s.modelo"
        elif agrupar == "agente":
            clave = "(SELECT p.nombre FROM spans p WHERE p.id=s.padre)"
        elif agrupar == "equipo":
            clave = "e.objetivo"
        else:
            raise ValueError("agrupar debe ser dia, modelo, agente o equipo")
        return self._todos(
            f"SELECT {clave} AS clave, COUNT(*) AS llamadas, SUM(s.tokens_entrada) AS tokens_entrada, "
            f"SUM(s.tokens_salida) AS tokens_salida, ROUND(SUM(s.coste), 6) AS coste "
            f"FROM spans s JOIN ejecuciones e ON e.id=s.ejecucion_id WHERE s.tipo='llm' AND s.inicio>=? "
            f"GROUP BY clave ORDER BY coste DESC", (desde,))

    def resumen_metricas(self) -> dict:
        ej = self._todos("SELECT estado, COUNT(*) AS n FROM ejecuciones GROUP BY estado")
        ev = self._todos("SELECT estado, COUNT(*) AS n FROM eventos GROUP BY estado")
        tot = self._uno("SELECT COALESCE(SUM(tokens_entrada),0) AS te, COALESCE(SUM(tokens_salida),0) AS ts, "
                        "COALESCE(SUM(coste),0) AS c FROM spans WHERE tipo='llm'")
        lat = self._todos("SELECT tipo, COUNT(*) AS n, AVG(fin-inicio) AS media FROM spans WHERE fin IS NOT NULL "
                          "GROUP BY tipo")
        ap = self._uno("SELECT COUNT(*) AS n FROM aprobaciones WHERE estado='pendiente'")
        return {"ejecuciones": {f["estado"]: f["n"] for f in ej}, "eventos": {f["estado"]: f["n"] for f in ev},
                "tokens_entrada": tot["te"], "tokens_salida": tot["ts"], "coste": tot["c"],
                "latencias": {f["tipo"]: (f["n"], f["media"]) for f in lat}, "aprobaciones_pendientes": ap["n"]}

    # -- efectos únicos entre ejecuciones ------------------------------------
    def efecto_unico(self, clave: str, desde: float) -> dict | None:
        d = self._uno("SELECT * FROM efectos_unicos WHERE clave=? AND creado>=?", (clave, desde))
        if d and isinstance(d.get("resultado"), str):
            try:
                d["resultado"] = json.loads(d["resultado"])
            except json.JSONDecodeError:
                pass
        return d

    def registrar_efecto_unico(self, clave: str, herramienta: str, ejecucion_id: str, resultado: Any,
                               texto: str) -> None:
        self._x("INSERT OR REPLACE INTO efectos_unicos(clave, herramienta, ejecucion_id, resultado, texto, creado) "
                "VALUES (?,?,?,?,?,?)", (clave, herramienta, ejecucion_id, _j(resultado), texto, time.time()))

    # -- auditoría ---------------------------------------------------------
    def auditar(self, actor: str, accion: str, objeto: str, detalle: Any = None) -> None:
        with self.lock:
            prev = self.db.execute("SELECT hash FROM auditoria ORDER BY n DESC LIMIT 1").fetchone()
            hash_prev = prev["hash"] if prev else "0" * 64
            ts = time.time()
            det = _j(detalle)
            h = hashlib.sha256(f"{hash_prev}|{ts:.6f}|{actor}|{accion}|{objeto}|{det}".encode()).hexdigest()
            self.db.execute("INSERT INTO auditoria(ts, actor, accion, objeto, detalle, hash_prev, hash) "
                            "VALUES (?,?,?,?,?,?,?)", (ts, actor, accion, objeto, det, hash_prev, h))

    def auditoria(self, limite: int = 200) -> list[dict]:
        return self._todos("SELECT * FROM auditoria ORDER BY n DESC LIMIT ?", (limite,))

    def verificar_auditoria(self) -> dict:
        with self.lock:
            filas = self.db.execute("SELECT n, ts, actor, accion, objeto, detalle, hash_prev, hash "
                                    "FROM auditoria ORDER BY n").fetchall()
        prev = "0" * 64
        for f in filas:
            det = _j(f["detalle"])  # se guardó con _j y la lectura lo deserializa
            esperado = hashlib.sha256(
                f"{prev}|{f['ts']:.6f}|{f['actor']}|{f['accion']}|{f['objeto']}|{det}".encode()).hexdigest()
            if f["hash_prev"] != prev or f["hash"] != esperado:
                return {"integra": False, "registros": len(filas), "primer_error": f["n"]}
            prev = f["hash"]
        return {"integra": True, "registros": len(filas), "primer_error": None}

    # -- configuración -----------------------------------------------------
    def guardar_config(self, yaml_texto: str, autor: str) -> int:
        h = hashlib.sha256(yaml_texto.encode()).hexdigest()
        ultima = self._uno("SELECT version, hash FROM configuraciones ORDER BY version DESC LIMIT 1")
        if ultima and ultima["hash"] == h:
            return ultima["version"]
        cur = self._x("INSERT INTO configuraciones(ts, autor, yaml, hash) VALUES (?,?,?,?)",
                      (time.time(), autor, yaml_texto, h))
        return cur.lastrowid

    def configuraciones(self, limite: int = 50) -> list[dict]:
        return self._todos("SELECT version, ts, autor, hash FROM configuraciones ORDER BY version DESC LIMIT ?",
                           (limite,))

    def config(self, version: int) -> dict | None:
        return self._uno("SELECT * FROM configuraciones WHERE version=?", (version,))
