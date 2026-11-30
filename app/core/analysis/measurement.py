"""Medición del equipo en reposo para comparar antes y después de optimizar.

Se usan las muestras reales del monitor (una por segundo) durante el tiempo de la
medición, más un recuento de programas de inicio, servicios y programas en segundo
plano al final. Al comparar dos mediciones se indican:
- la diferencia de cada métrica (y si es mejor, peor o igual),
- los cambios aplicados entre ambas (según el Historial),
- las diferencias de condiciones que pueden falsear la comparación (otras
  aplicaciones abiertas, una medida recién encendido el equipo y otra no…).

No se inventan resultados: si la diferencia está dentro del ruido normal, se dice «igual».
"""
from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from app.core.monitor.models import Snapshot

GB = 1024 ** 3
MB = 1024 ** 2

# clave: (etiqueta, unidad, «menos es mejor», umbral absoluto, umbral relativo)
METRICS: dict[str, tuple[str, str, bool, float, float]] = {
    "cpu_avg": ("Procesador en reposo (media)", "%", True, 1.0, 0.0),
    "ram_used": ("RAM en uso", "MB", True, 100.0, 0.03),
    "commit": ("Memoria comprometida", "MB", True, 150.0, 0.03),
    "processes": ("Procesos", "", True, 3.0, 0.0),
    "bg_apps": ("Programas en segundo plano", "", True, 1.0, 0.0),
    "bg_private": ("Memoria de programas en segundo plano", "MB", True, 50.0, 0.05),
    "startup_enabled": ("Programas al iniciar Windows", "", True, 1.0, 0.0),
    "services_running": ("Servicios en ejecución", "", True, 2.0, 0.0),
    "disk_active": ("Disco activo (media)", "%", True, 2.0, 0.0),
    "gpu_avg": ("Gráfica en reposo (media)", "%", True, 2.0, 0.0),
    "gpu_temp": ("Temperatura de la gráfica (media)", "°C", True, 2.0, 0.0),
}


@dataclass
class Measurement:
    id: int | None
    started: float
    seconds: float
    label: str
    metrics: dict[str, float]
    context: dict = field(default_factory=dict)   # apps abiertas, minutos desde el arranque…

    @property
    def when(self) -> datetime:
        return datetime.fromtimestamp(self.started)


def summarize(snaps: Sequence[Snapshot]) -> dict[str, float]:
    if not snaps:
        return {}
    n = len(snaps)
    m: dict[str, float] = {
        "cpu_avg": sum(s.cpu.percent for s in snaps) / n,
        "cpu_max": max(s.cpu.percent for s in snaps),
        "ram_used": sum(s.memory.used for s in snaps) / n / MB,
        "ram_pct": sum(s.memory.percent for s in snaps) / n,
        "processes": sum(s.process_count for s in snaps) / n,
    }
    commits = [s.memory.commit_used for s in snaps if s.memory.commit_used]
    if commits:
        m["commit"] = sum(commits) / len(commits) / MB
    disks = [s.disk.active_percent for s in snaps if s.disk.active_percent is not None]
    if disks:
        m["disk_active"] = sum(disks) / len(disks)
    gpu = [next((g for g in s.gpus if not g.integrated), None) for s in snaps]
    utils = [g.util_percent for g in gpu if g and g.util_percent is not None]
    if utils:
        m["gpu_avg"] = sum(utils) / len(utils)
    temps = [g.temp_c for g in gpu if g and g.temp_c is not None]
    if temps:
        m["gpu_temp"] = sum(temps) / len(temps)
    return m


def context_from(last: Snapshot, boot_time: float) -> dict:
    from app.core.memory.apps import APP, group_processes

    open_apps = sorted({g.name for g in group_processes(last.processes) if g.category == APP
                        and any(p.has_window for p in last.processes if p.pid in g.pids)})
    return {"open_apps": open_apps, "uptime_min": (last.timestamp - boot_time) / 60}


@dataclass
class CompareRow:
    key: str
    label: str
    unit: str
    a: float | None
    b: float | None
    verdict: str        # "mejor" | "peor" | "igual" | ""

    @property
    def delta(self) -> float | None:
        return None if self.a is None or self.b is None else self.b - self.a


def compare(a: Measurement, b: Measurement) -> list[CompareRow]:
    rows = []
    for key, (label, unit, lower_better, abs_t, rel_t) in METRICS.items():
        va, vb = a.metrics.get(key), b.metrics.get(key)
        verdict = ""
        if va is not None and vb is not None:
            thr = max(abs_t, abs(va) * rel_t)
            d = vb - va
            if abs(d) < thr:
                verdict = "igual"
            else:
                verdict = "mejor" if (d < 0) == lower_better else "peor"
        rows.append(CompareRow(key, label, unit, va, vb, verdict))
    return rows


def caveats(a: Measurement, b: Measurement) -> list[str]:
    """Diferencias de condiciones que hacen la comparación menos fiable."""
    out = []
    oa, ob = set(a.context.get("open_apps", [])), set(b.context.get("open_apps", []))
    if oa != ob:
        only_a, only_b = sorted(oa - ob), sorted(ob - oa)
        parts = []
        if only_a:
            parts.append(f"solo en la primera: {', '.join(only_a[:5])}")
        if only_b:
            parts.append(f"solo en la segunda: {', '.join(only_b[:5])}")
        out.append("Había aplicaciones abiertas distintas (" + "; ".join(parts) + "). Para comparar bien, mide con "
                   "las mismas aplicaciones abiertas.")
    ua, ub = a.context.get("uptime_min"), b.context.get("uptime_min")
    if ua is not None and ub is not None and (min(ua, ub) < 15 <= max(ua, ub)):
        out.append("Una medición se hizo poco después de encender el equipo y la otra no. Recién encendido, Windows "
                   "termina tareas de inicio que suben el consumo; lo ideal es medir ambas tras reiniciar y esperar "
                   "unos minutos, o ambas con el equipo ya en marcha.")
    if abs(a.seconds - b.seconds) > 15:
        out.append("Las mediciones duraron tiempos distintos.")
    return out


class MeasurementStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.execute("CREATE TABLE IF NOT EXISTS measurements (id INTEGER PRIMARY KEY AUTOINCREMENT, started REAL, "
                      "seconds REAL, label TEXT, metrics TEXT, context TEXT)")

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            conn.row_factory = sqlite3.Row
            yield conn
            conn.commit()
        finally:
            conn.close()

    def save(self, m: Measurement) -> int:
        with self._conn() as c:
            cur = c.execute("INSERT INTO measurements (started, seconds, label, metrics, context) VALUES (?,?,?,?,?)",
                            (m.started, m.seconds, m.label, json.dumps(m.metrics), json.dumps(m.context)))
            m.id = int(cur.lastrowid)
            return m.id

    def list(self, limit: int = 50) -> list[Measurement]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM measurements ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [Measurement(r["id"], r["started"], r["seconds"], r["label"], json.loads(r["metrics"]),
                            json.loads(r["context"])) for r in rows]

    def delete(self, mid: int) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM measurements WHERE id=?", (mid,))


def changes_between(journal, a: Measurement, b: Measurement) -> list:
    """Operaciones del Historial aplicadas entre dos mediciones (y que siguen aplicadas al medir la segunda)."""
    t0, t1 = sorted((a.started, b.started))
    out = []
    for op in journal.list(limit=1000):
        try:
            ts = datetime.fromisoformat(op.created_at).timestamp()
        except ValueError:
            continue
        if t0 <= ts <= t1 and op.status in ("applied", "undone"):
            undone_before = op.undone_at and datetime.fromisoformat(op.undone_at).timestamp() <= t1
            if not undone_before:
                out.append(op)
    return out


def extra_counts() -> dict[str, float]:
    """Recuentos que no salen del monitor (llamar en segundo plano)."""
    out: dict[str, float] = {}
    try:
        from app.core.startup.entries import scan

        out["startup_enabled"] = sum(1 for e in scan() if e.enabled)
    except Exception:
        pass
    try:
        from app.core.processes.services import service_map

        out["services_running"] = sum(len(v) for v in service_map().values())
    except Exception:
        pass
    return out


def background_metrics(last: Snapshot) -> dict[str, float]:
    import os

    from app.core.processes.inventory import KIND_BACKGROUND, build

    groups = [g for g in build(last.processes, last.gpu_procs, {}, {os.getpid()}) if g.kind == KIND_BACKGROUND]
    return {"bg_apps": float(len(groups)), "bg_private": sum(g.app.private_bytes for g in groups) / MB}


def build_measurement(snaps: Sequence[Snapshot], label: str, boot_time: float,
                      counts: dict[str, float] | None = None) -> Measurement:
    m = summarize(snaps)
    m.update(background_metrics(snaps[-1]))
    m.update(counts or {})
    seconds = snaps[-1].timestamp - snaps[0].timestamp if len(snaps) > 1 else 0.0
    return Measurement(None, snaps[0].timestamp, seconds, label, m, context_from(snaps[-1], boot_time))


def now() -> float:
    return time.time()
