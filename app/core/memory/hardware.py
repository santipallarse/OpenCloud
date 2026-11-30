"""Datos físicos de la memoria: instalada, utilizable, módulos y archivo de paginación."""
from __future__ import annotations

import ctypes
import logging
from dataclasses import dataclass, field

import psutil

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MemoryModule:
    capacity: int
    speed_mhz: int | None          # velocidad máxima del módulo
    configured_mhz: int | None     # velocidad a la que funciona
    slot: str


@dataclass(frozen=True)
class PageFile:
    path: str
    allocated_mb: int
    current_mb: int
    peak_mb: int


@dataclass(frozen=True)
class MemoryHardware:
    installed: int | None          # bytes instalados físicamente
    usable: int                    # bytes que ve Windows
    modules: tuple[MemoryModule, ...] = field(default_factory=tuple)
    slots_total: int | None = None
    auto_pagefile: bool | None = None
    pagefiles: tuple[PageFile, ...] = field(default_factory=tuple)

    @property
    def reserved(self) -> int | None:
        """Memoria reservada por el hardware (gráfica integrada, firmware)."""
        return self.installed - self.usable if self.installed else None

    @property
    def free_slots(self) -> int | None:
        if self.slots_total is None:
            return None
        return max(0, self.slots_total - len(self.modules))


def installed_bytes() -> int | None:
    kb = ctypes.c_ulonglong()
    try:
        if ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kb)):
            return int(kb.value) * 1024
    except (AttributeError, OSError):
        pass
    return None


def read_hardware() -> MemoryHardware:
    """Lee datos vía WMI. Llamar en un hilo de fondo (WMI tarda ~0,2-1 s)."""
    modules: list[MemoryModule] = []
    slots = auto = None
    pagefiles: list[PageFile] = []
    try:
        import pythoncom
        import wmi

        pythoncom.CoInitialize()
        c = wmi.WMI()
        for m in c.Win32_PhysicalMemory():
            modules.append(MemoryModule(
                capacity=int(m.Capacity or 0),
                speed_mhz=int(m.Speed) if m.Speed else None,
                configured_mhz=int(m.ConfiguredClockSpeed) if m.ConfiguredClockSpeed else None,
                slot=str(m.DeviceLocator or m.BankLabel or ""),
            ))
        arrays = c.Win32_PhysicalMemoryArray()
        if arrays:
            slots = sum(int(a.MemoryDevices or 0) for a in arrays) or None
        cs = c.Win32_ComputerSystem()
        if cs:
            auto = bool(cs[0].AutomaticManagedPagefile)
        for p in c.Win32_PageFileUsage():
            pagefiles.append(PageFile(str(p.Name), int(p.AllocatedBaseSize or 0),
                                      int(p.CurrentUsage or 0), int(p.PeakUsage or 0)))
    except Exception as exc:
        log.warning("No se pudo leer el hardware de memoria por WMI: %s", exc)
    return MemoryHardware(
        installed=installed_bytes(),
        usable=psutil.virtual_memory().total,
        modules=tuple(modules),
        slots_total=slots,
        auto_pagefile=auto,
        pagefiles=tuple(pagefiles),
    )
