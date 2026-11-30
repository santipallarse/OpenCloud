"""Servicio de monitorización para la interfaz.

El muestreo se hace en un hilo propio (QThread) para que la ventana nunca se
congele. Las páginas se suscriben a la señal `updated` y leen el historial.
"""
from __future__ import annotations

import logging
import threading
from collections import deque

from PySide6.QtCore import QObject, QThread, Signal

from app.core.monitor.models import Snapshot

log = logging.getLogger(__name__)

HISTORY_SECONDS = 120


class _SamplerThread(QThread):
    sampled = Signal(object)
    failed = Signal(str)

    def __init__(self, interval: float = 1.0) -> None:
        super().__init__()
        self.interval = interval
        self._stop = threading.Event()

    def run(self) -> None:
        from app.core.monitor.sampler import SystemSampler

        try:
            sampler = SystemSampler()  # se crea en este hilo: PDH lo exige
        except Exception as exc:
            log.exception("No se pudo iniciar la monitorización")
            self.failed.emit(str(exc))
            return
        try:
            while not self._stop.wait(self.interval):
                try:
                    self.sampled.emit(sampler.sample())
                except Exception:
                    log.exception("Error tomando muestra")
        finally:
            sampler.close()

    def stop(self) -> None:
        self._stop.set()
        self.wait(3000)


class MonitorService(QObject):
    updated = Signal(object)   # Snapshot
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.history: deque[Snapshot] = deque(maxlen=HISTORY_SECONDS)
        self._thread = _SamplerThread()
        self._thread.sampled.connect(self._on_sample)
        self._thread.failed.connect(self.failed)

    @property
    def latest(self) -> Snapshot | None:
        return self.history[-1] if self.history else None

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._thread.stop()

    def _on_sample(self, snap: Snapshot) -> None:
        self.history.append(snap)
        self.updated.emit(snap)
