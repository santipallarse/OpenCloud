"""Diario de operaciones (SQLite).

Guarda cada cambio con su estado anterior y posterior, de forma que se pueda
deshacer incluso después de cerrar la aplicación o reiniciar el equipo.
También guarda un registro de actividad legible (eventos).

El estado "pending" se escribe ANTES de aplicar un cambio: si la aplicación se
cerrara de golpe a mitad, al volver a abrirse se detecta y se revierte.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

# Estados de una operación
PENDING = "pending"          # registrada, aplicándose
APPLIED = "applied"          # aplicada y verificada
FAILED = "failed"            # falló y no cambió nada
ROLLED_BACK = "rolled_back"  # falló a mitad y se revirtió automáticamente
UNDONE = "undone"            # deshecha por el usuario
UNDO_FAILED = "undo_failed"  # no se pudo deshacer (requiere atención)

STATUS_TEXT = {
    PENDING: "En curso",
    APPLIED: "Aplicado",
    FAILED: "Falló (sin cambios)",
    ROLLED_BACK: "Falló (revertido)",
    UNDONE: "Deshecho",
    UNDO_FAILED: "Error al deshacer",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS operations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at      TEXT NOT NULL,
    action_type     TEXT NOT NULL,
    title           TEXT NOT NULL,
    category        TEXT NOT NULL,
    params          TEXT NOT NULL,
    before          TEXT,
    after           TEXT,
    backup_file     TEXT,
    status          TEXT NOT NULL,
    requires_reboot INTEGER NOT NULL DEFAULT 0,
    undone_at       TEXT,
    error           TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       TEXT NOT NULL,
    level    TEXT NOT NULL,
    op_id    INTEGER,
    message  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ops_status ON operations(status);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
"""

MAX_EVENTS = 5000  # se recortan los más antiguos para no crecer sin límite


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@dataclass
class Operation:
    id: int
    created_at: str
    action_type: str
    title: str
    category: str
    params: dict[str, Any]
    before: Any
    after: Any
    backup_file: str | None
    status: str
    requires_reboot: bool
    undone_at: str | None
    error: str | None

    @property
    def status_text(self) -> str:
        return STATUS_TEXT.get(self.status, self.status)

    @property
    def can_undo(self) -> bool:
        return self.status in (APPLIED, UNDO_FAILED)


@dataclass
class Event:
    id: int
    ts: str
    level: str
    op_id: int | None
    message: str


class Journal:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._conn() as c:
            c.executescript(_SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        """Conexión que confirma al salir y SIEMPRE se cierra (en Windows un archivo
        abierto queda bloqueado)."""
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")  # el diario debe sobrevivir a un corte
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ----------------------------------------------------------- operaciones
    def create(self, action_type: str, title: str, category: str, params: dict,
               before: Any, requires_reboot: bool, backup_file: str | None = None) -> int:
        with self._lock, self._conn() as c:
            cur = c.execute(
                "INSERT INTO operations (created_at, action_type, title, category, params, before,"
                " backup_file, status, requires_reboot) VALUES (?,?,?,?,?,?,?,?,?)",
                (_now(), action_type, title, category, json.dumps(params), json.dumps(before),
                 backup_file, PENDING, int(requires_reboot)),
            )
            return int(cur.lastrowid)

    def update(self, op_id: int, *, status: str | None = None, after: Any = None,
               error: str | None = None, undone: bool = False, backup_file: str | None = None) -> None:
        sets, vals = [], []
        if status is not None:
            sets.append("status=?"); vals.append(status)
        if after is not None:
            sets.append("after=?"); vals.append(json.dumps(after))
        if error is not None:
            sets.append("error=?"); vals.append(error)
        if undone:
            sets.append("undone_at=?"); vals.append(_now())
        if backup_file is not None:
            sets.append("backup_file=?"); vals.append(backup_file)
        if not sets:
            return
        vals.append(op_id)
        with self._lock, self._conn() as c:
            c.execute(f"UPDATE operations SET {', '.join(sets)} WHERE id=?", vals)

    def get(self, op_id: int) -> Operation | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM operations WHERE id=?", (op_id,)).fetchone()
        return self._row(row) if row else None

    def list(self, statuses: tuple[str, ...] | None = None, limit: int = 500) -> list[Operation]:
        q, args = "SELECT * FROM operations", []
        if statuses:
            q += f" WHERE status IN ({','.join('?' * len(statuses))})"
            args.extend(statuses)
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        with self._conn() as c:
            return [self._row(r) for r in c.execute(q, args).fetchall()]

    @staticmethod
    def _row(r: sqlite3.Row) -> Operation:
        return Operation(
            id=r["id"], created_at=r["created_at"], action_type=r["action_type"], title=r["title"],
            category=r["category"], params=json.loads(r["params"]),
            before=json.loads(r["before"]) if r["before"] else None,
            after=json.loads(r["after"]) if r["after"] else None,
            backup_file=r["backup_file"], status=r["status"], requires_reboot=bool(r["requires_reboot"]),
            undone_at=r["undone_at"], error=r["error"],
        )

    # --------------------------------------------------------------- eventos
    def log(self, message: str, level: str = "info", op_id: int | None = None) -> None:
        with self._lock, self._conn() as c:
            c.execute("INSERT INTO events (ts, level, op_id, message) VALUES (?,?,?,?)",
                      (_now(), level, op_id, message))
            c.execute("DELETE FROM events WHERE id <= (SELECT MAX(id) FROM events) - ?", (MAX_EVENTS,))

    def events(self, limit: int = 200) -> list[Event]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [Event(r["id"], r["ts"], r["level"], r["op_id"], r["message"]) for r in rows]
