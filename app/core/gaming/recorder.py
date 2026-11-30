"""Grabación de partidas: FPS, CPU, GPU, RAM y temperaturas mientras se juega.

Se graba siempre que se detecta un juego de la biblioteca, con o sin modo gaming,
para poder comparar partidas con datos reales. Los FPS solo están si PresentMon
está disponible y recibe datos; si no, simplemente no aparecen (no se estiman).
"""
from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from app.core.monitor.models import Snapshot

MIN_SECONDS = 60          # partidas más cortas no se guardan
MAX_POINTS = 1800         # puntos guardados por métrica (se reduce si la partida es larga)

METRICS = {
    "fps": ("FPS medios", "FPS", "higher"),
    "fps_1low": ("FPS del 1 % más lento", "FPS", "higher"),
    "cpu": ("Procesador (total)", "%", "lower"),
    "cpu_core_max": ("Núcleo de procesador más cargado", "%", None),
    "gpu": ("Gráfica (uso)", "%", None),
    "gpu_temp": ("Temperatura de la gráfica", "°C", "lower"),
    "vram": ("Memoria de vídeo usada", "MB", None),
    "ram": ("RAM usada", "%", "lower"),
    "game_cpu": ("Procesador usado por el juego", "%", None),
    "game_ram": ("Memoria del juego (en RAM)", "MB", None),
    "other_cpu": ("Procesador usado por el resto", "%", "lower"),
    "acpi_temp": ("Zona térmica ACPI", "°C", "lower"),
}


@dataclass
class Sample:
    t: float
    values: dict[str, float]


def sample_from(snap: Snapshot, game_pids: set[int], fps: float | None = None) -> Sample:
    v: dict[str, float] = {"cpu": snap.cpu.percent, "ram": snap.memory.percent}
    if snap.cpu.per_core:
        v["cpu_core_max"] = max(snap.cpu.per_core)
    if fps is not None:
        v["fps"] = fps
    dgpu = next((g for g in snap.gpus if not g.integrated), snap.gpus[0] if snap.gpus else None)
    if dgpu:
        if dgpu.util_percent is not None:
            v["gpu"] = dgpu.util_percent
        if dgpu.temp_c is not None:
            v["gpu_temp"] = dgpu.temp_c
        if dgpu.vram_used is not None:
            v["vram"] = dgpu.vram_used / 1024 ** 2
    game = [p for p in snap.processes if p.pid in game_pids]
    if game:
        v["game_cpu"] = sum(p.cpu_percent for p in game)
        v["game_ram"] = sum(p.working_set for p in game) / 1024 ** 2
        v["other_cpu"] = max(0.0, snap.cpu.percent - v["game_cpu"])
    if snap.temperatures:
        v["acpi_temp"] = max(t.celsius for t in snap.temperatures)
    return Sample(snap.timestamp, v)


def _pct(vals: list[float], q: float) -> float:
    s = sorted(vals)
    if not s:
        return 0.0
    i = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return s[i]


def summarize(samples: list[Sample], frame_times_ms: list[float] | None = None) -> dict[str, dict[str, float]]:
    out = {}
    for key in METRICS:
        vals = [s.values[key] for s in samples if key in s.values]
        if vals:
            out[key] = {"avg": sum(vals) / len(vals), "p95": _pct(vals, 0.95), "max": max(vals), "n": len(vals)}
    if frame_times_ms:
        from app.core.gaming.fps import stats_from

        st = stats_from(frame_times_ms)
        if st:
            # Con los fotogramas reales (más exacto que promediar los FPS de cada segundo)
            out["fps"] = {**out.get("fps", {}), "avg": st.fps_avg, "n": st.frames}
            out["fps_1low"] = {"avg": st.fps_1low, "max": st.fps_1low, "p95": st.fps_1low, "n": st.frames}
            out["frametime_p99"] = {"avg": st.frametime_p99_ms, "max": st.frametime_p99_ms,
                                    "p95": st.frametime_p99_ms, "n": st.frames}
    return out


MAX_FRAMES = 600_000   # ~1,5 h a 110 FPS; suficiente para el resumen sin gastar mucha memoria


class Recorder:
    def __init__(self) -> None:
        self.game_id: str | None = None
        self.game_name = ""
        self.samples: list[Sample] = []
        self.started: float | None = None
        self.gaming_mode = False
        self.tweaks: list[str] = []
        self.frames: list[float] = []

    @property
    def recording(self) -> bool:
        return self.game_id is not None

    def begin(self, game_id: str, game_name: str) -> None:
        self.game_id, self.game_name = game_id, game_name
        self.samples, self.started, self.frames = [], time.time(), []

    def add(self, snap: Snapshot, game_pids: set[int], gaming_mode: bool, tweaks: list[str],
            fps: float | None = None, frames: list[float] | None = None) -> None:
        if not self.recording:
            return
        if gaming_mode:
            self.gaming_mode = True
            self.tweaks = sorted(set(self.tweaks) | set(tweaks))
        if frames and len(self.frames) < MAX_FRAMES:
            self.frames.extend(frames[: MAX_FRAMES - len(self.frames)])
        if self.samples and snap.timestamp - self.samples[-1].t < 0.5:
            return
        self.samples.append(sample_from(snap, game_pids, fps))

    def finish(self) -> dict | None:
        if not self.recording:
            return None
        result = None
        if self.samples and self.samples[-1].t - self.samples[0].t >= MIN_SECONDS:
            result = {
                "game_id": self.game_id, "game_name": self.game_name,
                "started": self.samples[0].t, "ended": self.samples[-1].t,
                "gaming_mode": self.gaming_mode, "tweaks": self.tweaks,
                "summary": summarize(self.samples, self.frames), "series": downsample(self.samples),
            }
        self.game_id, self.samples, self.started, self.gaming_mode, self.tweaks = None, [], None, False, []
        self.frames = []
        return result


def downsample(samples: list[Sample], max_points: int = MAX_POINTS) -> dict[str, list[list[float]]]:
    if not samples:
        return {}
    step = max(1, len(samples) // max_points + (1 if len(samples) % max_points else 0))
    t0 = samples[0].t
    series: dict[str, list[list[float]]] = {}
    for i in range(0, len(samples), step):
        chunk = samples[i:i + step]
        for key in METRICS:
            vals = [s.values[key] for s in chunk if key in s.values]
            if vals:
                series.setdefault(key, []).append([round(chunk[0].t - t0, 1), round(sum(vals) / len(vals), 2)])
    return series


@dataclass
class SessionRecord:
    id: int
    game_id: str
    game_name: str
    started: float
    ended: float
    gaming_mode: bool
    tweaks: list[str]
    summary: dict
    series: dict = field(default_factory=dict)

    @property
    def minutes(self) -> float:
        return (self.ended - self.started) / 60

    def avg(self, key: str) -> float | None:
        m = self.summary.get(key)
        return m["avg"] if m else None


class SessionStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, game_id TEXT, game_name TEXT, started REAL, ended REAL,
                gaming_mode INTEGER, tweaks TEXT, summary TEXT, series TEXT)""")

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            conn.row_factory = sqlite3.Row
            yield conn
            conn.commit()
        finally:
            conn.close()

    def save(self, r: dict) -> int:
        with self._conn() as c:
            cur = c.execute(
                "INSERT INTO sessions (game_id, game_name, started, ended, gaming_mode, tweaks, summary, series) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (r["game_id"], r["game_name"], r["started"], r["ended"], int(r["gaming_mode"]),
                 json.dumps(r["tweaks"]), json.dumps(r["summary"]), json.dumps(r["series"])))
            return int(cur.lastrowid)

    def list(self, game_id: str | None = None, limit: int = 100, with_series: bool = False) -> list[SessionRecord]:
        q = "SELECT * FROM sessions" + (" WHERE game_id=?" if game_id else "") + " ORDER BY id DESC LIMIT ?"
        args = ([game_id] if game_id else []) + [limit]
        with self._conn() as c:
            rows = c.execute(q, args).fetchall()
        return [SessionRecord(r["id"], r["game_id"], r["game_name"], r["started"], r["ended"], bool(r["gaming_mode"]),
                              json.loads(r["tweaks"]), json.loads(r["summary"]),
                              json.loads(r["series"]) if with_series else {}) for r in rows]

    def get(self, sid: int) -> SessionRecord | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        if not r:
            return None
        return SessionRecord(r["id"], r["game_id"], r["game_name"], r["started"], r["ended"], bool(r["gaming_mode"]),
                             json.loads(r["tweaks"]), json.loads(r["summary"]), json.loads(r["series"]))

    def delete(self, sid: int) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM sessions WHERE id=?", (sid,))


def compare(a: SessionRecord, b: SessionRecord) -> list[tuple[str, str, float | None, float | None, float | None, str]]:
    """Filas (métrica, unidad, media A, media B, diferencia B−A, valoración)."""
    rows = []
    for key, (label, unit, better) in METRICS.items():
        va, vb = a.avg(key), b.avg(key)
        delta = (vb - va) if va is not None and vb is not None else None
        verdict = ""
        if delta is not None and better in ("lower", "higher"):
            if unit == "FPS":
                # Diferencias por debajo del 3 % están dentro de la variación normal entre partidas
                threshold = max(1.0, 0.03 * abs(va or 0))
            else:
                threshold = 1.0 if unit in ("%", "°C") else 0
            signed = delta if better == "higher" else -delta
            if signed >= threshold:
                verdict = "mejor"
            elif signed <= -threshold:
                verdict = "peor"
            else:
                verdict = "igual"
        rows.append((label, unit, va, vb, delta, verdict))
    return rows
