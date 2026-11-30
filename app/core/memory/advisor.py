"""Recomendaciones de memoria basadas en datos medidos en el equipo.

Cada recomendación explica qué ocurre, qué se puede hacer y qué beneficio puede
aportar. No se prometen cifras que no se hayan medido.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from app.core.memory.apps import AppGroup
from app.core.memory.hardware import MemoryHardware
from app.core.memory.leaks import LeakSuspect
from app.core.monitor.models import MemoryStats

GB = 1024 ** 3
MB = 1024 ** 2

PRESSURE_BAD = 90.0
PRESSURE_WARN = 80.0
BACKGROUND_MIN_BYTES = 100 * MB
BACKGROUND_WHEN_RAM_ABOVE = 70.0
BROWSER_MIN_BYTES = 1 * GB
LOW_RAM_BYTES = 12 * GB
COMMIT_WARN = 85.0


def _gb(n: float) -> str:
    return f"{n / GB:.1f} GB".replace(".", ",")


def _mb_or_gb(n: float) -> str:
    return _gb(n) if n >= GB else f"{n / MB:.0f} MB"


@dataclass(frozen=True)
class Recommendation:
    id: str
    level: str          # "info" | "warn" | "bad" | "ok"
    title: str
    detail: str
    benefit: str = ""
    # Acción opcional: {"kind": "close", "keys": [...], "label": "..."}
    action: dict = field(default_factory=dict)


def recommend(
    mem: MemoryStats,
    ram_history: Sequence[float],
    groups: Sequence[AppGroup],
    hw: MemoryHardware | None,
    suspects: Sequence[LeakSuspect] = (),
) -> list[Recommendation]:
    recs: list[Recommendation] = []
    window = list(ram_history)[-60:] or [mem.percent]
    avg = sum(window) / len(window)
    peak = max(list(ram_history) or [mem.percent])
    apps = [g for g in groups if g.category == "Aplicación"]

    # 1. Presión de memoria sostenida
    if avg >= PRESSURE_WARN:
        top = ", ".join(f"{g.name} ({_mb_or_gb(g.private_bytes)})" for g in apps[:3])
        recs.append(Recommendation(
            "pressure", "bad" if avg >= PRESSURE_BAD else "warn",
            f"Memoria al {avg:.0f} % de media en el último minuto",
            "Cuando la RAM se llena, Windows mueve datos al disco (archivo de paginación), que es "
            f"mucho más lento. Las aplicaciones que más ocupan ahora: {top}.",
            "Cerrar lo que no uses deja margen y reduce tirones y tiempos de carga.",
        ))

    # 2. Memoria comprometida cerca del límite
    if mem.commit_used and mem.commit_limit:
        cp = mem.commit_used / mem.commit_limit * 100
        if cp >= COMMIT_WARN:
            recs.append(Recommendation(
                "commit", "bad" if cp >= 95 else "warn",
                f"Memoria comprometida al {cp:.0f} % del límite",
                f"Los programas han reservado {_gb(mem.commit_used)} de un máximo de {_gb(mem.commit_limit)} "
                "(RAM + archivo de paginación). Si llega al 100 %, Windows cerrará aplicaciones por falta de memoria.",
                "Evita cierres inesperados de juegos y programas.",
            ))

    # 3. Aplicaciones en segundo plano conocidas
    if avg >= BACKGROUND_WHEN_RAM_ABOVE:
        for g in [g for g in groups if g.is_known_background and g.private_bytes >= BACKGROUND_MIN_BYTES][:4]:
            recs.append(Recommendation(
                f"bg:{g.key}", "warn",
                f"{g.name} usa {_mb_or_gb(g.private_bytes)} en segundo plano",
                f"{g.name} tiene {g.count} proceso{'s' if g.count != 1 else ''} abierto{'s' if g.count != 1 else ''}. "
                "Si no lo estás usando (por ejemplo, mientras juegas), puedes cerrarlo y volver a abrirlo después.",
                f"Libera hasta {_mb_or_gb(g.private_bytes)} de memoria reservada mientras esté cerrado.",
                {"kind": "close", "keys": list(g.keys), "label": f"Cerrar {g.name}"},
            ))

    # 4. Navegadores
    for g in [g for g in groups if g.is_browser and g.private_bytes >= BROWSER_MIN_BYTES]:
        recs.append(Recommendation(
            f"browser:{g.key}", "info",
            f"{g.name} usa {_mb_or_gb(g.private_bytes)} con {g.count} procesos",
            "Cada pestaña y extensión es un proceso. Cierra las pestañas que no uses y activa el ahorro de "
            "memoria del navegador (Chrome/Brave: Configuración › Rendimiento / Sistema › Ahorro de memoria; "
            "Edge: Sistema y rendimiento › Pestañas en reposo), que congela las pestañas inactivas.",
            "Reduce el consumo del navegador sin cerrarlo.",
            {"kind": "close", "keys": list(g.keys), "label": f"Cerrar {g.name}"} if avg >= PRESSURE_WARN else {},
        ))

    # 5. Posibles fugas
    for s in suspects[:3]:
        recs.append(Recommendation(
            f"leak:{s.pid}", "warn",
            f"Posible fuga de memoria en {s.name}",
            f"Ha pasado de {_mb_or_gb(s.start_bytes)} a {_mb_or_gb(s.current_bytes)} en {s.minutes:.0f} min, "
            f"creciendo de forma constante ({s.slope_mb_per_min:.0f} MB/min). Si sigue así, "
            "reiniciar el programa devolverá esa memoria. Si ocurre a menudo, actualízalo.",
            "Recupera la memoria acumulada por el programa.",
            {"kind": "close", "keys": [s.name.lower()], "pids": [s.pid], "label": f"Cerrar {s.name}"},
        ))

    # 6. Poca RAM física
    if hw and hw.usable < LOW_RAM_BYTES:
        installed = hw.installed or hw.usable
        mods = hw.modules
        conf = (f" Tienes {len(mods)} módulo{'s' if len(mods) != 1 else ''} de "
                f"{' + '.join(_gb(m.capacity).replace(',0', '') for m in mods)}") if mods else ""
        if mods and hw.free_slots == 0:
            conf += ", sin ranuras libres: ampliar supondría sustituirlos (por ejemplo, por 2 × 8 GB)."
        elif mods and hw.free_slots:
            conf += f" y {hw.free_slots} ranura{'s' if hw.free_slots != 1 else ''} libre{'s' if hw.free_slots != 1 else ''}."
        else:
            conf += "." if conf else ""
        recs.append(Recommendation(
            "low_ram", "warn" if peak >= PRESSURE_WARN else "info",
            f"El equipo tiene {_gb(installed).replace(',0', '')} de RAM",
            f"Muchos juegos actuales recomiendan 16 GB. En esta sesión el uso ha llegado al {peak:.0f} %.{conf} "
            "Esto es una limitación de hardware: ningún ajuste de software añade memoria.",
            "Con 16 GB en doble canal, los juegos y el navegador pueden convivir sin usar el disco como memoria.",
        ))

    # 7. Archivo de paginación configurado a mano y pequeño
    if hw and hw.auto_pagefile is False and mem.commit_limit and mem.commit_limit < hw.usable * 1.5:
        recs.append(Recommendation(
            "pagefile", "warn",
            "El archivo de paginación tiene un tamaño fijo pequeño",
            f"El límite de memoria comprometida es {_gb(mem.commit_limit)}. Con poca RAM, un archivo de "
            "paginación pequeño hace que los programas se cierren por falta de memoria. Recomendado: "
            "«Administrar automáticamente» (Sistema › Configuración avanzada › Rendimiento › Memoria virtual).",
            "Evita cierres por falta de memoria en picos de uso.",
        ))

    if not recs:
        recs.append(Recommendation(
            "ok", "ok", "La memoria está bien",
            f"Uso medio del {avg:.0f} % sin aplicaciones problemáticas detectadas. "
            "La memoria «en caché» no es memoria perdida: Windows la libera al instante cuando hace falta.",
        ))
    order = {"bad": 0, "warn": 1, "info": 2, "ok": 3}
    recs.sort(key=lambda r: order.get(r.level, 9))
    return recs
