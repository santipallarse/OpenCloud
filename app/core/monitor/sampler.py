"""Combina todos los recolectores en una instantánea del sistema."""
from __future__ import annotations

import logging
import time
from collections import deque

import psutil

from app.core.monitor import health
from app.core.monitor.gpu import GpuCollector
from app.core.monitor.models import ProcessInfo, Snapshot
from app.core.monitor.processes import ProcessCollector
from app.core.monitor.system import SystemCollector
from app.core.processes.windows import foreground_pid

log = logging.getLogger(__name__)

HEALTH_WINDOW = 10   # segundos para las medias de estado
PROCESS_EVERY = 2    # la lista de procesos se refresca cada N muestras


class SystemSampler:
    """Toma instantáneas. Crea y usa el objeto en el mismo hilo (PDH lo requiere)."""

    def __init__(self) -> None:
        self.system = SystemCollector()
        self.gpu = GpuCollector()
        self.procs = ProcessCollector()
        self._cpu_hist: deque = deque(maxlen=HEALTH_WINDOW)
        self._disk_hist: deque = deque(maxlen=HEALTH_WINDOW)
        self._processes: tuple[ProcessInfo, ...] = ()
        self._tick = 0
        self._slowdown = {g.name: self.gpu.slowdown_temp(g.name) for g in self.gpu.adapters}
        self._processes = self.procs.sample()  # inicializa las referencias de CPU por proceso

    def sample(self) -> Snapshot:
        cpu, mem, disk, temps = self.system.sample()
        gpus = self.gpu.sample()
        if self._tick % PROCESS_EVERY == 0:
            self._processes = self.procs.sample()
        self._tick += 1

        self._cpu_hist.append(cpu)
        self._disk_hist.append(disk)
        issues = health.evaluate(list(self._cpu_hist), mem, list(self._disk_hist), gpus, self._slowdown)
        return Snapshot(
            timestamp=time.time(),
            cpu=cpu,
            memory=mem,
            disk=disk,
            gpus=gpus,
            temperatures=tuple(temps),
            processes=self._processes,
            process_count=len(psutil.pids()),
            health=issues,
            gpu_procs=dict(self.gpu.proc_usage),
            foreground_pid=foreground_pid(),
        )

    def close(self) -> None:
        self.system.close()
        self.gpu.close()
