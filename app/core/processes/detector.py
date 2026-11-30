"""Detección de programas que consumen recursos sin que los estés usando.

Solo se evalúan medias de al menos 30 s (nunca un pico) y solo programas en
segundo plano o servicios. Las aplicaciones que tienes abiertas en el escritorio
no se señalan: si las estás usando, es normal que consuman.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from app.core.processes.inventory import (
    KIND_BACKGROUND,
    KIND_SERVICE,
    TAG_ANTICHEAT,
    TAG_SECURITY,
    TAG_SELF,
    TAG_TEMP,
    ProcGroup,
)

MB = 1024 ** 2
MIN_OBSERVED_S = 30.0
BG_CPU = 5.0        # % del equipo
BG_GPU = 5.0        # %
BG_IO = 5 * MB      # bytes/s
BG_MEM = 300 * MB
SERVICE_CPU = 10.0


@dataclass(frozen=True)
class Finding:
    key: str            # grupo
    level: str          # "warn" | "info"
    title: str
    detail: str
    can_close: bool
    can_lower_priority: bool


def _mb(n: float) -> str:
    return f"{n / MB:.0f} MB" if n < 1024 * MB else f"{n / (1024 * MB):.1f} GB".replace(".", ",")


def _services_text(g: ProcGroup) -> str:
    names = sorted({s.display_name for s in g.services})
    if not names:
        return ""
    shown = ", ".join(names[:4]) + (f" y {len(names) - 4} más" if len(names) > 4 else "")
    return f" Servicios que contiene: {shown}."


def find(groups: Iterable[ProcGroup]) -> list[Finding]:
    out: list[Finding] = []
    for g in groups:
        if TAG_SELF in g.tags:
            continue
        exempt = TAG_ANTICHEAT in g.tags or TAG_SECURITY in g.tags
        # Ejecutable en una carpeta temporal: aviso de seguridad (independiente del consumo)
        if TAG_TEMP in g.tags and g.kind == KIND_BACKGROUND:
            out.append(Finding(g.key, "warn", f"{g.name} se ejecuta desde una carpeta temporal",
                               f"Ruta: {g.app.exe}. Los programas legítimos rara vez se ejecutan desde carpetas "
                               "temporales en segundo plano. Si no lo reconoces, analízalo con tu antivirus.",
                               g.closable, False))
        if g.seconds_observed < MIN_OBSERVED_S or exempt:
            continue
        if g.kind == KIND_BACKGROUND:
            reasons = []
            if g.cpu_avg >= BG_CPU:
                reasons.append(f"{g.cpu_avg:.0f} % de procesador")
            if g.gpu_avg >= BG_GPU:
                reasons.append(f"{g.gpu_avg:.0f} % de gráfica")
            if g.io_avg >= BG_IO:
                reasons.append(f"{_mb(g.io_avg)}/s de lectura/escritura")
            if reasons:
                out.append(Finding(
                    g.key, "warn", f"{g.name} consume en segundo plano",
                    f"Sin ninguna ventana abierta, ha usado de media {', '.join(reasons)} en el último minuto. "
                    "Si no lo necesitas ahora (por ejemplo, mientras juegas), ciérralo o baja su prioridad.",
                    g.closable, g.closable,
                ))
            elif g.app.private_bytes >= BG_MEM:
                out.append(Finding(
                    g.key, "info", f"{g.name} ocupa {_mb(g.app.private_bytes)} en segundo plano",
                    "No está usando procesador ahora, pero mantiene esa memoria reservada sin ninguna ventana "
                    "abierta.", g.closable, False,
                ))
        elif g.kind == KIND_SERVICE and g.cpu_avg >= SERVICE_CPU:
            out.append(Finding(
                g.key, "info", f"Servicio con mucha actividad: {g.name}",
                f"Ha usado de media {g.cpu_avg:.0f} % de procesador en el último minuto.{_services_text(g)} "
                "Los servicios de Windows suelen tener picos temporales (actualizaciones, indexación, análisis "
                "del antivirus). Esta aplicación no los cierra.",
                False, False,
            ))
    order = {"warn": 0, "info": 1}
    out.sort(key=lambda f: order[f.level])
    return out
