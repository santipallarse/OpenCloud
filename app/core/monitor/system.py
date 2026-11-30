"""CPU, memoria, disco y temperaturas."""
from __future__ import annotations

import ctypes
import logging
import os
import time
from ctypes import wintypes

import psutil

from app.core.monitor.models import CpuStats, DiskStats, MemoryStats, Temperature
from app.core.monitor.pdh import PdhQuery

log = logging.getLogger(__name__)


class _PERFORMANCE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("CommitTotal", ctypes.c_size_t),
        ("CommitLimit", ctypes.c_size_t),
        ("CommitPeak", ctypes.c_size_t),
        ("PhysicalTotal", ctypes.c_size_t),
        ("PhysicalAvailable", ctypes.c_size_t),
        ("SystemCache", ctypes.c_size_t),
        ("KernelTotal", ctypes.c_size_t),
        ("KernelPaged", ctypes.c_size_t),
        ("KernelNonpaged", ctypes.c_size_t),
        ("PageSize", ctypes.c_size_t),
        ("HandleCount", wintypes.DWORD),
        ("ProcessCount", wintypes.DWORD),
        ("ThreadCount", wintypes.DWORD),
    ]


def performance_info() -> _PERFORMANCE_INFORMATION | None:
    info = _PERFORMANCE_INFORMATION()
    info.cb = ctypes.sizeof(info)
    try:
        if ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(info), info.cb):
            return info
    except (AttributeError, OSError):
        pass
    return None


class SystemCollector:
    """Recolector de CPU, RAM, disco y temperaturas. Úsalo siempre desde el mismo hilo."""

    def __init__(self) -> None:
        self.pdh = PdhQuery()
        # Igual que el Administrador de tareas (Windows 8+): "% Processor Utility"
        # tiene en cuenta el turbo; puede superar 100, se recorta.
        self.pdh.add("cpu_util", r"\Processor Information(_Total)\% Processor Utility")
        self.pdh.add("cpu_perf", r"\Processor Information(_Total)\% Processor Performance")
        self.pdh.add("cpu_freq", r"\Processor Information(_Total)\Processor Frequency")
        self.pdh.add("disk_idle", r"\PhysicalDisk(_Total)\% Idle Time")
        self.pdh.add("standby_core", r"\Memory\Standby Cache Core Bytes")
        self.pdh.add("standby_normal", r"\Memory\Standby Cache Normal Priority Bytes")
        self.pdh.add("standby_reserve", r"\Memory\Standby Cache Reserve Bytes")
        self.pdh.add("modified", r"\Memory\Modified Page List Bytes")
        self.pdh.add("free", r"\Memory\Free & Zero Page List Bytes")
        # Zonas térmicas ACPI: algunos equipos las exponen, otros no.
        if not self.pdh.add("thermal_hp", r"\Thermal Zone Information(*)\High Precision Temperature"):
            pass
        self.pdh.add("thermal", r"\Thermal Zone Information(*)\Temperature")

        self.logical = psutil.cpu_count(logical=True) or os.cpu_count() or 1
        self.physical = psutil.cpu_count(logical=False)
        try:
            f = psutil.cpu_freq()
            self.freq_max = float(f.max) if f and f.max else None
        except Exception:
            self.freq_max = None

        self.system_drive = os.environ.get("SystemDrive", "C:") + "\\"
        self._last_io = psutil.disk_io_counters()
        self._last_io_t = time.monotonic()

        psutil.cpu_percent(percpu=True)  # primera llamada: inicializa la referencia
        self.pdh.collect()

    # ---------------------------------------------------------------- CPU
    def cpu(self, per_core: list[float]) -> CpuStats:
        util = self.pdh.value("cpu_util")
        percent = min(util, 100.0) if util is not None else (sum(per_core) / len(per_core) if per_core else 0.0)
        freq = None
        base = self.pdh.value("cpu_freq")
        perf = self.pdh.value("cpu_perf")
        if base and perf:
            freq = base * perf / 100.0  # frecuencia efectiva (como el Administrador de tareas)
        return CpuStats(
            percent=max(0.0, percent),
            per_core=tuple(per_core),
            freq_mhz=freq,
            freq_max_mhz=self.freq_max or base,
            logical=self.logical,
            physical=self.physical,
        )

    # ------------------------------------------------------------ memoria
    def memory(self) -> MemoryStats:
        vm = psutil.virtual_memory()
        pi = performance_info()
        commit_used = commit_limit = None
        if pi is not None:
            commit_used = pi.CommitTotal * pi.PageSize
            commit_limit = pi.CommitLimit * pi.PageSize
        sb = [self.pdh.value(k) for k in ("standby_core", "standby_normal", "standby_reserve")]
        standby = int(sum(p for p in sb if p is not None)) if any(p is not None for p in sb) else None
        modified = self.pdh.value("modified")
        free = self.pdh.value("free")
        # "En caché" como el Administrador de tareas: en espera + modificada
        cached = (standby or 0) + int(modified or 0) if standby is not None or modified is not None else None
        return MemoryStats(
            total=vm.total,
            used=vm.total - vm.available,
            available=vm.available,
            percent=vm.percent,
            commit_used=commit_used,
            commit_limit=commit_limit,
            cached=cached,
            standby=standby,
            modified=int(modified) if modified is not None else None,
            free=int(free) if free is not None else None,
        )

    # -------------------------------------------------------------- disco
    def disk(self) -> DiskStats:
        now = time.monotonic()
        io = psutil.disk_io_counters()
        dt = max(now - self._last_io_t, 1e-3)
        read_bps = write_bps = 0.0
        if io and self._last_io:
            read_bps = max(0.0, (io.read_bytes - self._last_io.read_bytes) / dt)
            write_bps = max(0.0, (io.write_bytes - self._last_io.write_bytes) / dt)
        self._last_io, self._last_io_t = io, now

        idle = self.pdh.value("disk_idle")
        active = None if idle is None else min(100.0, max(0.0, 100.0 - idle))
        try:
            du = psutil.disk_usage(self.system_drive)
            total, free = du.total, du.free
        except OSError:
            total = free = 0
        return DiskStats(active, read_bps, write_bps, self.system_drive.rstrip("\\"), total, free)

    # ------------------------------------------------------- temperaturas
    def temperatures(self) -> list[Temperature]:
        temps: list[Temperature] = []
        hp = self.pdh.array("thermal_hp")
        raw = hp if hp else self.pdh.array("thermal")
        divisor = 10.0 if hp else 1.0  # High Precision está en décimas de Kelvin
        for inst, val in sorted(raw.items()):
            kelvin = val / divisor
            celsius = kelvin - 273.15
            if not (-20.0 < celsius < 130.0):  # sensor sin datos o valor imposible
                continue
            zone = inst.split(".")[-1] if "." in inst else inst
            temps.append(Temperature(
                label=f"Zona térmica ACPI ({zone})",
                celsius=round(celsius, 1),
                source="Firmware ACPI (contador de Windows)",
                note="Sensor de la placa definido por el fabricante; no es necesariamente la temperatura del núcleo de la CPU.",
            ))
        return temps

    def sample(self) -> tuple[CpuStats, MemoryStats, DiskStats, list[Temperature]]:
        per_core = psutil.cpu_percent(percpu=True)
        self.pdh.collect()
        return self.cpu(per_core), self.memory(), self.disk(), self.temperatures()

    def close(self) -> None:
        self.pdh.close()
