"""Servicio de memoria: acumula datos para detectar fugas aunque la página no esté abierta."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from app.core.memory.hardware import MemoryHardware, read_hardware
from app.core.memory.leaks import LeakDetector
from app.core.monitor.models import Snapshot
from app.ui.tasks import run_async


class RamService(QObject):
    hardware_loaded = Signal(object)

    def __init__(self, monitor, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.detector = LeakDetector()
        self.hardware: MemoryHardware | None = None
        monitor.updated.connect(self._on_snapshot)

    def load_hardware(self) -> None:
        def done(hw):
            self.hardware = hw
            self.hardware_loaded.emit(hw)

        run_async(read_hardware, done, lambda e: None)

    def _on_snapshot(self, snap: Snapshot) -> None:
        if snap.processes:
            self.detector.add(snap.timestamp, snap.processes)
