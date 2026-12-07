"""Persistencia local del nodo (SQLite, un solo archivo en la carpeta de datos).

Dos usos:

1. Bandeja de eventos (outbox). Cada intento que el servidor no registró
   (decisiones sin conexión) y cada resultado físico de la puerta se guarda
   aquí con su eventId (UUID) y su hora original en UTC. El sincronizador los
   envía y solo los borra cuando el servidor confirma ese eventId. Así se
   cumple el BPMN de sincronización del Equipo 3: el mismo evento se reenvía
   con el mismo ID hasta tener confirmación y el servidor no lo duplica.

2. Caché de decisiones. La última respuesta del servidor para cada
   (identificador, puerta) con su userId central. Sirve para decidir sin
   conexión y para poner el userId correcto en los eventos.

3. Historial local. Cada decisión (con y sin conexión), cada resultado físico
   de la puerta y cada acción del menú de administración, para revisarlos en la
   pantalla del nodo. No se envía a ningún lado (la bitácora oficial es la del
   servidor central) y guarda solo los últimos HISTORIAL_MAXIMO registros.

No guarda claves ni rostros: eso sigue en la base local del prototipo.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

ESQUEMA = """
PRAGMA journal_mode = WAL;
CREATE TABLE IF NOT EXISTS eventos_pendientes (
    event_id        TEXT PRIMARY KEY,
    contenido       TEXT NOT NULL,
    creado          REAL NOT NULL,
    intentos        INTEGER NOT NULL DEFAULT 0,
    proximo_intento REAL NOT NULL DEFAULT 0,
    ultimo_error    TEXT
);
CREATE TABLE IF NOT EXISTS eventos_rechazados (
    event_id   TEXT PRIMARY KEY,
    contenido  TEXT NOT NULL,
    codigo     TEXT NOT NULL,
    rechazado  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS historial (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    momento       REAL NOT NULL,
    tipo          TEXT NOT NULL,
    metodo        TEXT,
    identificador TEXT,
    resultado     TEXT,
    detalle       TEXT,
    en_linea      INTEGER
);
CREATE INDEX IF NOT EXISTS idx_historial_momento ON historial (momento);
CREATE TABLE IF NOT EXISTS cache_decisiones (
    identificador TEXT NOT NULL,
    puerta        TEXT NOT NULL,
    resultado     TEXT NOT NULL,
    user_id       INTEGER,
    actualizado   REAL NOT NULL,
    PRIMARY KEY (identificador, puerta)
);
"""


# Registros del historial local que se conservan; los más viejos se borran.
HISTORIAL_MAXIMO = 20000


class Almacen:
    def __init__(self, ruta: str | Path):
        self.ruta = Path(ruta)
        if str(ruta) != ":memory:":
            self.ruta.parent.mkdir(parents=True, exist_ok=True)
        self._candado = threading.RLock()
        self._conexion = sqlite3.connect(str(ruta), check_same_thread=False,
                                         isolation_level=None)
        self._conexion.executescript(ESQUEMA)

    @contextmanager
    def _transaccion(self):
        with self._candado:
            self._conexion.execute("BEGIN IMMEDIATE")
            try:
                yield self._conexion
            except BaseException:
                self._conexion.execute("ROLLBACK")
                raise
            self._conexion.execute("COMMIT")

    def cerrar(self):
        with self._candado:
            self._conexion.close()

    # ------------------------------------------------------------ bandeja
    def encolar(self, evento: dict) -> None:
        """Guarda un evento con el formato del Equipo 3 (eventId, occurredAt...)."""
        with self._transaccion() as c:
            c.execute(
                "INSERT OR IGNORE INTO eventos_pendientes (event_id, contenido, creado) "
                "VALUES (?, ?, ?)",
                (evento["eventId"], json.dumps(evento, ensure_ascii=False), time.time()),
            )

    def tomar_lote(self, maximo: int, ahora: float | None = None) -> list[dict]:
        ahora = time.time() if ahora is None else ahora
        with self._candado:
            filas = self._conexion.execute(
                "SELECT contenido FROM eventos_pendientes WHERE proximo_intento <= ? "
                "ORDER BY creado LIMIT ?", (ahora, maximo)).fetchall()
        return [json.loads(f[0]) for f in filas]

    def confirmar(self, event_ids: list[str]) -> int:
        if not event_ids:
            return 0
        with self._transaccion() as c:
            return c.executemany("DELETE FROM eventos_pendientes WHERE event_id = ?",
                                 [(e,) for e in event_ids]).rowcount

    def rechazar(self, event_id: str, codigo: str) -> None:
        """Errores permanentes (EVENT_ID_CONFLICT, UNKNOWN_USER...): se apartan
        para revisión en vez de reintentarse para siempre."""
        with self._transaccion() as c:
            fila = c.execute("SELECT contenido FROM eventos_pendientes WHERE event_id = ?",
                             (event_id,)).fetchone()
            if fila is None:
                return
            c.execute("INSERT OR REPLACE INTO eventos_rechazados VALUES (?, ?, ?, ?)",
                      (event_id, fila[0], codigo, time.time()))
            c.execute("DELETE FROM eventos_pendientes WHERE event_id = ?", (event_id,))

    def posponer(self, event_ids: list[str], espera_s: float, error: str) -> None:
        with self._transaccion() as c:
            c.executemany(
                "UPDATE eventos_pendientes SET intentos = intentos + 1, "
                "proximo_intento = ?, ultimo_error = ? WHERE event_id = ?",
                [(time.time() + espera_s, error[:200], e) for e in event_ids])

    def reanudar(self) -> int:
        """El servidor volvió: todo lo pospuesto se puede enviar ya, sin esperar
        el tiempo de reintento de cada evento."""
        with self._transaccion() as c:
            return c.execute("UPDATE eventos_pendientes SET proximo_intento = 0 "
                             "WHERE proximo_intento > 0").rowcount

    def pendientes(self) -> int:
        with self._candado:
            return self._conexion.execute(
                "SELECT COUNT(*) FROM eventos_pendientes").fetchone()[0]

    def rechazados(self) -> list[dict]:
        with self._candado:
            filas = self._conexion.execute(
                "SELECT contenido, codigo FROM eventos_rechazados ORDER BY rechazado").fetchall()
        return [{**json.loads(c), "code": codigo} for c, codigo in filas]

    # -------------------------------------------------------------- caché
    def guardar_decision(self, identificador: str, puerta: str, resultado: str,
                         user_id: int | None) -> None:
        with self._transaccion() as c:
            c.execute("INSERT OR REPLACE INTO cache_decisiones VALUES (?, ?, ?, ?, ?)",
                      (identificador, puerta, resultado, user_id, time.time()))

    def decision_guardada(self, identificador: str, puerta: str,
                          vigencia_s: float) -> dict | None:
        with self._candado:
            fila = self._conexion.execute(
                "SELECT resultado, user_id, actualizado FROM cache_decisiones "
                "WHERE identificador = ? AND puerta = ?", (identificador, puerta)).fetchone()
        if fila is None or time.time() - fila[2] > vigencia_s:
            return None
        return {"result": fila[0], "userId": fila[1], "actualizado": fila[2]}

    def user_id_central(self, identificador: str) -> int | None:
        with self._candado:
            fila = self._conexion.execute(
                "SELECT user_id FROM cache_decisiones WHERE identificador = ? "
                "AND user_id IS NOT NULL ORDER BY actualizado DESC LIMIT 1",
                (identificador,)).fetchone()
        return fila[0] if fila else None

    # ---------------------------------------------------------- historial
    def registrar_historial(self, tipo: str, metodo: str | None = None,
                            identificador: str | None = None, resultado: str | None = None,
                            detalle: str | None = None, en_linea: bool | None = None,
                            momento: float | None = None) -> None:
        """tipo: "acceso", "puerta" o "admin"."""
        with self._transaccion() as c:
            fila = c.execute(
                "INSERT INTO historial (momento, tipo, metodo, identificador, resultado, "
                "detalle, en_linea) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (time.time() if momento is None else momento, tipo, metodo, identificador,
                 resultado, None if detalle is None else str(detalle)[:255],
                 None if en_linea is None else int(bool(en_linea))))
            if fila.lastrowid % 100 == 0:
                c.execute("DELETE FROM historial WHERE id <= ?",
                          (fila.lastrowid - HISTORIAL_MAXIMO,))

    def leer_historial(self, limite: int = 500, tipo: str | None = None,
                       desde: float | None = None) -> list[dict]:
        """Del más reciente al más antiguo."""
        condiciones, parametros = [], []
        if tipo:
            condiciones.append("tipo = ?")
            parametros.append(tipo)
        if desde is not None:
            condiciones.append("momento >= ?")
            parametros.append(desde)
        where = ("WHERE " + " AND ".join(condiciones)) if condiciones else ""
        with self._candado:
            filas = self._conexion.execute(
                "SELECT momento, tipo, metodo, identificador, resultado, detalle, en_linea "
                f"FROM historial {where} ORDER BY momento DESC, id DESC LIMIT ?",
                (*parametros, int(limite))).fetchall()
        claves = ("momento", "tipo", "metodo", "identificador", "resultado", "detalle",
                  "en_linea")
        return [dict(zip(claves, f)) for f in filas]