"""Acceso a contadores de rendimiento de Windows (PDH).

Se usan los nombres en inglés (PdhAddEnglishCounter) para que funcione igual en
Windows en español, inglés o cualquier otro idioma.
"""
from __future__ import annotations

import logging
import threading

import win32pdh

log = logging.getLogger(__name__)


class PdhQuery:
    """Consulta PDH con varios contadores. No es segura entre hilos: úsala en uno solo."""

    def __init__(self) -> None:
        self._query = win32pdh.OpenQuery()
        self._counters: dict[str, int] = {}
        self._lock = threading.Lock()

    def add(self, key: str, path: str) -> bool:
        try:
            self._counters[key] = win32pdh.AddEnglishCounter(self._query, path)
            return True
        except Exception as exc:  # contador inexistente en este equipo
            log.info("Contador PDH no disponible %s: %s", path, exc)
            return False

    def has(self, key: str) -> bool:
        return key in self._counters

    def collect(self) -> None:
        with self._lock:
            try:
                win32pdh.CollectQueryData(self._query)
            except Exception as exc:
                log.debug("CollectQueryData falló: %s", exc)

    def value(self, key: str) -> float | None:
        h = self._counters.get(key)
        if h is None:
            return None
        try:
            return float(win32pdh.GetFormattedCounterValue(h, win32pdh.PDH_FMT_DOUBLE)[1])
        except Exception:
            return None  # p. ej. la primera lectura de un contador de tasa

    def array(self, key: str) -> dict[str, float]:
        h = self._counters.get(key)
        if h is None:
            return {}
        try:
            # PDH_FMT_NOCAP100: no recortar a 100 (lo hacemos nosotros tras sumar)
            fmt = win32pdh.PDH_FMT_DOUBLE | getattr(win32pdh, "PDH_FMT_NOCAP100", 0x8000)
            return {k: float(v) for k, v in win32pdh.GetFormattedCounterArray(h, fmt).items()}
        except Exception:
            return {}

    def close(self) -> None:
        try:
            win32pdh.CloseQuery(self._query)
        except Exception:
            pass
