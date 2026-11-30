"""Estado general del sistema a partir de reglas explícitas y comprobables.

Cada regla usa medias de los últimos segundos para no alarmar por picos puntuales.
Los umbrales están aquí, a la vista, para que se puedan revisar y ajustar.
"""
from __future__ import annotations

from collections.abc import Sequence

from app.core.monitor.models import CpuStats, DiskStats, GpuStats, HealthIssue, MemoryStats

GB = 1024 ** 3

RAM_WARN, RAM_BAD = 85.0, 93.0
COMMIT_WARN, COMMIT_BAD = 85.0, 95.0
CPU_WARN = 90.0             # media de la ventana
DISK_ACTIVE_WARN = 90.0     # media de la ventana
FREE_WARN_PCT, FREE_BAD_PCT = 10.0, 5.0
FREE_WARN_BYTES = 15 * GB
GPU_TEMP_MARGIN = 3.0       # aviso a 3 °C del umbral de reducción de rendimiento de NVIDIA
GPU_TEMP_DEFAULT = 87.0


def _avg(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def evaluate(
    cpu_window: Sequence[CpuStats],
    mem: MemoryStats,
    disk_window: Sequence[DiskStats],
    gpus: Sequence[GpuStats],
    gpu_slowdown: dict[str, float | None] | None = None,
) -> tuple[HealthIssue, ...]:
    issues: list[HealthIssue] = []

    # --- Memoria
    if mem.percent >= RAM_BAD:
        issues.append(HealthIssue("bad", "Memoria RAM casi llena",
                                  f"{mem.percent:.0f} % en uso. Windows empezará a usar el disco como memoria, "
                                  "lo que causa tirones. Cierra aplicaciones que no uses."))
    elif mem.percent >= RAM_WARN:
        issues.append(HealthIssue("warn", "Uso de RAM alto",
                                  f"{mem.percent:.0f} % en uso. Queda poco margen para juegos o programas pesados."))

    if mem.commit_used and mem.commit_limit:
        cp = mem.commit_used / mem.commit_limit * 100
        if cp >= COMMIT_BAD:
            issues.append(HealthIssue("bad", "Memoria comprometida al límite",
                                      f"{cp:.0f} % del límite (RAM + archivo de paginación). "
                                      "Si llega al 100 %, las aplicaciones pueden cerrarse por falta de memoria."))
        elif cp >= COMMIT_WARN:
            issues.append(HealthIssue("warn", "Memoria comprometida alta",
                                      f"{cp:.0f} % del límite de memoria comprometida."))

    # --- CPU (media de la ventana)
    if len(cpu_window) >= 5:
        avg = _avg([c.percent for c in cpu_window])
        if avg >= CPU_WARN:
            issues.append(HealthIssue("warn", "Procesador saturado",
                                      f"Media de {avg:.0f} % en los últimos {len(cpu_window)} s. "
                                      "Revisa los procesos con más consumo."))

    # --- Disco
    actives = [d.active_percent for d in disk_window if d.active_percent is not None]
    if len(actives) >= 5 and _avg(actives) >= DISK_ACTIVE_WARN:
        issues.append(HealthIssue("warn", "Disco muy ocupado",
                                  f"Activo el {_avg(actives):.0f} % del tiempo en los últimos {len(actives)} s. "
                                  "Puede ralentizar la apertura de programas."))
    if disk_window:
        d = disk_window[-1]
        if d.system_total:
            free_pct = d.system_free / d.system_total * 100
            free_gb = d.system_free / GB
            if free_pct < FREE_BAD_PCT:
                issues.append(HealthIssue("bad", f"Disco {d.system_drive} casi lleno",
                                          f"Solo {free_gb:.1f} GB libres ({free_pct:.0f} %). Windows necesita espacio "
                                          "para el archivo de paginación, actualizaciones y temporales."))
            elif free_pct < FREE_WARN_PCT or d.system_free < FREE_WARN_BYTES:
                issues.append(HealthIssue("warn", f"Poco espacio en {d.system_drive}",
                                          f"{free_gb:.1f} GB libres ({free_pct:.0f} %)."))

    # --- Temperatura de GPU (solo donde hay sensor fiable)
    for g in gpus:
        if g.temp_c is None:
            continue
        limit = (gpu_slowdown or {}).get(g.name) or GPU_TEMP_DEFAULT
        if g.temp_c >= limit - GPU_TEMP_MARGIN:
            issues.append(HealthIssue("warn", f"{g.name} muy caliente",
                                      f"{g.temp_c:.0f} °C (reduce rendimiento a {limit:.0f} °C). "
                                      "Revisa ventilación y polvo."))

    if not issues:
        issues.append(HealthIssue("ok", "Todo en orden", "No se detectan problemas de rendimiento en este momento."))
    return tuple(issues)
