"""Detección de POSIBLES fugas de memoria por tendencia.

Una fuga de memoria es un programa que reserva memoria y no la libera nunca:
su consumo sube y sube mientras está abierto. Lo detectamos así:

- Se guarda la memoria privada de cada proceso cada 10 s durante hasta 30 min.
- Se ajusta una recta (mínimos cuadrados) a su evolución.
- Se marca como "posible fuga" solo si, durante al menos 10 minutos:
    · crece al menos 150 MB y un 25 % sobre su valor inicial,
    · a un ritmo de 5 MB/min o más,
    · de forma sostenida (la recta explica ≥ 80 % de la variación, R² ≥ 0,8),
    · y la mayoría de los pasos son subidas, no un salto aislado.

Es una señal, no un diagnóstico: algunos programas crecen legítimamente (por
ejemplo, un navegador al abrir pestañas o un juego al cargar un mapa). Por eso
la interfaz dice "posible" y explica los datos en que se basa.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.core.monitor.models import ProcessInfo

MB = 1024 ** 2

SAMPLE_EVERY_S = 10.0
WINDOW_S = 30 * 60
MIN_DURATION_S = 10 * 60
MIN_GROWTH_BYTES = 150 * MB
MIN_GROWTH_RATIO = 0.25
MIN_SLOPE_MB_MIN = 5.0
MIN_R2 = 0.80
MIN_UP_FRACTION = 0.55

IGNORED = {"memory compression", "system", "registry", "secure system"}


@dataclass(frozen=True)
class LeakSuspect:
    pid: int
    name: str
    start_bytes: int
    current_bytes: int
    minutes: float
    slope_mb_per_min: float
    r2: float
    samples: tuple[tuple[float, int], ...]   # (segundos desde el inicio, bytes) para el gráfico

    @property
    def growth_bytes(self) -> int:
        return self.current_bytes - self.start_bytes


def linear_fit(points: Sequence[tuple[float, float]]) -> tuple[float, float]:
    """Pendiente y R² de la recta de mínimos cuadrados."""
    n = len(points)
    if n < 2:
        return 0.0, 0.0
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    sxx = sum((p[0] - mx) ** 2 for p in points)
    syy = sum((p[1] - my) ** 2 for p in points)
    sxy = sum((p[0] - mx) * (p[1] - my) for p in points)
    if sxx == 0:
        return 0.0, 0.0
    slope = sxy / sxx
    r2 = (sxy * sxy) / (sxx * syy) if syy > 0 else 0.0
    return slope, r2


def _median(vals: Sequence[float]) -> float:
    s = sorted(vals)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def evaluate_series(series: Sequence[tuple[float, int]]) -> tuple[bool, float, float]:
    """(es_sospechoso, pendiente MB/min, R²) para una serie (tiempo_s, bytes)."""
    if len(series) < 3:
        return False, 0.0, 0.0
    duration = series[-1][0] - series[0][0]
    if duration < MIN_DURATION_S:
        return False, 0.0, 0.0
    k = min(3, len(series) // 3) or 1
    start = _median([v for _, v in series[:k]])
    end = _median([v for _, v in series[-k:]])
    growth = end - start
    slope_bps, r2 = linear_fit([(t, float(v)) for t, v in series])
    slope_mb_min = slope_bps * 60 / MB
    steps = [b[1] - a[1] for a, b in zip(series, series[1:]) if b[1] != a[1]]
    up_fraction = (sum(1 for d in steps if d > 0) / len(steps)) if steps else 0.0
    suspicious = (
        growth >= MIN_GROWTH_BYTES
        and start > 0 and growth / start >= MIN_GROWTH_RATIO
        and slope_mb_min >= MIN_SLOPE_MB_MIN
        and r2 >= MIN_R2
        and up_fraction >= MIN_UP_FRACTION
    )
    return suspicious, slope_mb_min, r2


class LeakDetector:
    def __init__(self, sample_every: float = SAMPLE_EVERY_S, window: float = WINDOW_S) -> None:
        self.sample_every = sample_every
        self.window = window
        self._series: dict[tuple[int, float], deque[tuple[float, int]]] = {}
        self._names: dict[tuple[int, float], str] = {}
        self._last_t: float | None = None
        self.first_t: float | None = None

    def add(self, t: float, processes: Iterable[ProcessInfo]) -> bool:
        """Añade una muestra si ha pasado el intervalo. Devuelve True si la añadió."""
        if self._last_t is not None and t - self._last_t < self.sample_every - 0.5:
            return False
        self._last_t = t
        if self.first_t is None:
            self.first_t = t
        seen = set()
        maxlen = int(self.window / self.sample_every) + 2
        for p in processes:
            if p.name.lower() in IGNORED or p.private_bytes <= 0:
                continue
            key = (p.pid, p.create_time)
            seen.add(key)
            dq = self._series.get(key)
            if dq is None:
                dq = self._series[key] = deque(maxlen=maxlen)
                self._names[key] = p.name
            dq.append((t, p.private_bytes))
        for key in list(self._series):  # procesos cerrados
            if key not in seen:
                del self._series[key]
                self._names.pop(key, None)
        return True

    @property
    def observed_seconds(self) -> float:
        if self.first_t is None or self._last_t is None:
            return 0.0
        return self._last_t - self.first_t

    def suspects(self) -> list[LeakSuspect]:
        out = []
        for key, dq in self._series.items():
            series = list(dq)
            ok, slope, r2 = evaluate_series(series)
            if not ok:
                continue
            t0 = series[0][0]
            out.append(LeakSuspect(
                pid=key[0], name=self._names[key], start_bytes=series[0][1], current_bytes=series[-1][1],
                minutes=(series[-1][0] - t0) / 60, slope_mb_per_min=slope, r2=r2,
                samples=tuple((t - t0, v) for t, v in series),
            ))
        out.sort(key=lambda s: s.slope_mb_per_min, reverse=True)
        return out

    def trend_by_name(self, seconds: float = 300) -> dict[str, int]:
        """Variación de memoria por ejecutable en los últimos `seconds` (bytes, suma de procesos)."""
        out: dict[str, int] = {}
        for key, dq in self._series.items():
            if len(dq) < 2:
                continue
            last_t, last_v = dq[-1]
            past = next(((t, v) for t, v in dq if last_t - t <= seconds), dq[0])
            if last_t - past[0] < min(seconds, 60):
                continue
            name = self._names[key].lower()
            out[name] = out.get(name, 0) + (last_v - past[1])
        return out
