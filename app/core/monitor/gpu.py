"""Uso de GPU por adaptador, calculado igual que el Administrador de tareas.

Método (contadores "GPU Engine" de Windows, válidos para NVIDIA, AMD e Intel):
1. Cada instancia es pid_X_luid_A_B_phys_P_eng_E_engtype_T.
2. Se suma el uso de todos los procesos en cada motor (luid, phys, eng).
3. El uso del adaptador es el del motor más cargado (lo que muestra Windows).

La temperatura sale de NVML solo en GPUs NVIDIA. Windows no ofrece una API
pública y fiable de temperatura para AMD/Intel sin drivers de terceros, así que
en esas GPUs se deja en None ("No disponible").
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict

from app.core.monitor.dxgi import Adapter, list_adapters
from app.core.monitor.models import GpuProcUsage, GpuStats
from app.core.monitor.pdh import PdhQuery

log = logging.getLogger(__name__)

_ENGINE_RE = re.compile(r"luid_(0x[0-9A-Fa-f]+_0x[0-9A-Fa-f]+)_phys_(\d+)_eng_(\d+)_engtype_(.*)$")
_MEM_RE = re.compile(r"luid_(0x[0-9A-Fa-f]+_0x[0-9A-Fa-f]+)_phys_(\d+)")


def _norm_luid(luid: str) -> str:
    high, low = luid.split("_")
    return f"0x{int(high, 16):08X}_0x{int(low, 16):08X}"


def aggregate_engines(raw: dict[str, float]) -> dict[str, tuple[float, dict[str, float]]]:
    """Convierte el array de "GPU Engine" en {luid: (uso_total, {tipo_motor: uso})}."""
    engines: dict[tuple[str, str, str], float] = defaultdict(float)
    engine_type: dict[tuple[str, str, str], str] = {}
    for inst, val in raw.items():
        m = _ENGINE_RE.search(inst)
        if not m:
            continue
        luid, phys, eng, etype = m.groups()
        key = (_norm_luid(luid), phys, eng)
        engines[key] += max(val, 0.0)
        engine_type[key] = etype.strip() or "Otro"

    result: dict[str, tuple[float, dict[str, float]]] = {}
    per_type: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for key, val in engines.items():
        luid = key[0]
        etype = engine_type[key]
        val = min(val, 100.0)
        per_type[luid][etype] = max(per_type[luid][etype], val)
    for luid, types in per_type.items():
        result[luid] = (max(types.values()) if types else 0.0, dict(types))
    return result


_PID_ENGINE_RE = re.compile(r"pid_(\d+)_luid_(0x[0-9A-Fa-f]+_0x[0-9A-Fa-f]+)_phys_\d+_eng_\d+_engtype_")
_PID_MEM_RE = re.compile(r"pid_(\d+)_luid_(0x[0-9A-Fa-f]+_0x[0-9A-Fa-f]+)_phys_\d+")


def per_process(raw_engine: dict[str, float], raw_mem: dict[str, float],
                adapters: list[Adapter]) -> dict[int, GpuProcUsage]:
    """Uso de GPU y VRAM por proceso.

    - Uso: el motor más cargado por ese proceso (como la columna GPU del Administrador de tareas).
    - VRAM: memoria dedicada por proceso. Windows a veces da valores imposibles (mayores que la
      memoria de la tarjeta); esos se descartan y se dejan como None en vez de mostrarlos.
    """
    names = {a.luid: a.name for a in adapters}
    vram_cap = {a.luid: a.dedicated_vram for a in adapters}
    util: dict[int, tuple[float, str]] = {}
    for inst, val in raw_engine.items():
        m = _PID_ENGINE_RE.search(inst)
        if not m:
            continue
        pid, luid = int(m.group(1)), _norm_luid(m.group(2))
        if val > util.get(pid, (-1.0, ""))[0]:
            util[pid] = (min(max(val, 0.0), 100.0), luid)
    vram: dict[int, int | None] = {}
    for inst, val in raw_mem.items():
        m = _PID_MEM_RE.search(inst)
        if not m:
            continue
        pid, luid = int(m.group(1)), _norm_luid(m.group(2))
        cap = vram_cap.get(luid)
        if cap is None or cap <= 0:
            continue  # memoria de una gráfica integrada (compartida): no es VRAM dedicada
        if val < 0 or val > cap * 1.05:
            vram[pid] = None  # valor imposible: no se muestra
            continue
        if pid in vram and vram[pid] is None:
            continue
        vram[pid] = int(vram.get(pid) or 0) + int(val)
    out: dict[int, GpuProcUsage] = {}
    for pid in set(util) | set(vram):
        u, luid = util.get(pid, (0.0, ""))
        out[pid] = GpuProcUsage(u, names.get(luid), vram.get(pid))
    return out


class _Nvml:
    """Envoltorio de NVML tolerante a fallos (sin driver NVIDIA no hace nada)."""

    def __init__(self) -> None:
        self.ok = False
        self.handles: dict[str, object] = {}
        try:
            import pynvml

            pynvml.nvmlInit()
            self._nv = pynvml
            for i in range(pynvml.nvmlDeviceGetCount()):
                h = pynvml.nvmlDeviceGetHandleByIndex(i)
                name = pynvml.nvmlDeviceGetName(h)
                if isinstance(name, bytes):
                    name = name.decode(errors="replace")
                self.handles[name.strip()] = h
            self.ok = bool(self.handles)
        except Exception as exc:
            log.info("NVML no disponible: %s", exc)

    def temperature(self, name: str) -> float | None:
        h = self.handles.get(name)
        if not self.ok or h is None:
            return None
        try:
            return float(self._nv.nvmlDeviceGetTemperature(h, self._nv.NVML_TEMPERATURE_GPU))
        except Exception:
            return None

    def slowdown_temp(self, name: str) -> float | None:
        h = self.handles.get(name)
        if not self.ok or h is None:
            return None
        try:
            return float(self._nv.nvmlDeviceGetTemperatureThreshold(
                h, self._nv.NVML_TEMPERATURE_THRESHOLD_SLOWDOWN))
        except Exception:
            return None


class GpuCollector:
    def __init__(self) -> None:
        self.adapters: list[Adapter] = list_adapters()
        self.pdh = PdhQuery()
        self.pdh.add("engine", r"\GPU Engine(*)\Utilization Percentage")
        self.pdh.add("dedicated", r"\GPU Adapter Memory(*)\Dedicated Usage")
        self.pdh.add("proc_mem", r"\GPU Process Memory(*)\Dedicated Usage")
        self.proc_usage: dict[int, GpuProcUsage] = {}
        self.nvml = _Nvml()
        self.pdh.collect()  # primera muestra (los contadores de tasa necesitan dos)
        log.info("GPUs detectadas: %s", ", ".join(f"{a.name} [{a.luid}]" for a in self.adapters) or "ninguna")

    def slowdown_temp(self, name: str) -> float | None:
        return self.nvml.slowdown_temp(name)

    def sample(self) -> tuple[GpuStats, ...]:
        self.pdh.collect()
        raw_engine = self.pdh.array("engine")
        engines = aggregate_engines(raw_engine)
        self.proc_usage = per_process(raw_engine, self.pdh.array("proc_mem"), self.adapters)
        vram_used: dict[str, float] = defaultdict(float)
        for inst, val in self.pdh.array("dedicated").items():
            m = _MEM_RE.search(inst)
            if m:
                vram_used[_norm_luid(m.group(1))] += val

        has_engine_counter = self.pdh.has("engine")
        out = []
        for a in self.adapters:
            util, types = engines.get(a.luid, (0.0 if has_engine_counter else None, {}))
            out.append(GpuStats(
                name=a.name,
                luid=a.luid,
                vendor=a.vendor,
                integrated=a.integrated,
                util_percent=util,
                engine_util=types,
                vram_used=int(vram_used[a.luid]) if self.pdh.has("dedicated") else None,
                vram_total=a.dedicated_vram or None,
                temp_c=self.nvml.temperature(a.name) if a.vendor == "NVIDIA" else None,
            ))
        # La dedicada primero: es la que importa para juegos.
        out.sort(key=lambda g: g.integrated)
        return tuple(out)

    def close(self) -> None:
        self.pdh.close()
