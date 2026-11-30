"""Servicio de procesos: clasifica y promedia la actividad aunque la página no esté abierta."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QObject, Signal

from app.core.monitor.models import Snapshot
from app.core.processes import detector
from app.core.processes.inventory import ActivityTracker, ProcGroup, build
from app.core.processes.services import service_map

SERVICES_EVERY_S = 10.0


class ProcessService(QObject):
    updated = Signal()

    def __init__(self, monitor, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.tracker = ActivityTracker()
        self.groups: list[ProcGroup] = []
        self.findings: list[detector.Finding] = []
        self._last_procs = None
        self._services: dict = {}
        self._services_t = 0.0
        self.own_pids = {os.getpid()}
        monitor.updated.connect(self._on_snapshot)

    def _on_snapshot(self, snap: Snapshot) -> None:
        # La lista de procesos se renueva cada 2 s; no recalcular si no ha cambiado
        if snap.processes is self._last_procs or not snap.processes:
            return
        self._last_procs = snap.processes
        now = time.monotonic()
        if now - self._services_t >= SERVICES_EVERY_S:
            self._services = service_map()
            self._services_t = now
        groups = build(snap.processes, snap.gpu_procs, self._services, self.own_pids)
        self.tracker.add(snap.timestamp, groups)
        self.tracker.annotate(groups)
        self.groups = groups
        self.findings = detector.find(groups)
        self.updated.emit()

    def group(self, key: str) -> ProcGroup | None:
        return next((g for g in self.groups if g.key == key), None)
