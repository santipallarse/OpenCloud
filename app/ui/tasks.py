"""Ejecutar trabajo en segundo plano sin congelar la ventana."""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

log = logging.getLogger(__name__)

_alive: set["_Task"] = set()  # evita que el recolector de basura elimine tareas en curso


class _Signals(QObject):
    done = Signal(object)
    error = Signal(object)


class _Task(QRunnable):
    def __init__(self, fn: Callable[[], Any]) -> None:
        super().__init__()
        self.fn = fn
        self.signals = _Signals()
        self.setAutoDelete(False)

    @Slot()
    def run(self) -> None:
        try:
            result = self.fn()
        except Exception as exc:  # se entrega a la interfaz
            log.debug("Tarea en segundo plano falló: %s", exc, exc_info=True)
            self._emit(self.signals.error, exc)
        else:
            self._emit(self.signals.done, result)

    @staticmethod
    def _emit(signal, value) -> None:
        try:
            signal.emit(value)
        except RuntimeError:
            # La ventana ya se cerró: el trabajo terminó igualmente, solo no hay a quién avisar.
            log.debug("Resultado de tarea descartado: la interfaz ya no existe")


def wait_all(timeout_ms: int = 30000) -> bool:
    """Espera a que terminen las tareas en curso (p. ej. al cerrar mientras se aplica un cambio)."""
    return QThreadPool.globalInstance().waitForDone(timeout_ms)


def run_async(fn: Callable[[], Any], on_done: Callable[[Any], None] | None = None,
              on_error: Callable[[Exception], None] | None = None) -> None:
    task = _Task(fn)
    _alive.add(task)

    def _finish(cb, value):
        _alive.discard(task)
        if cb:
            cb(value)

    task.signals.done.connect(lambda r: _finish(on_done, r))
    task.signals.error.connect(lambda e: _finish(on_error, e))
    QThreadPool.globalInstance().start(task)
