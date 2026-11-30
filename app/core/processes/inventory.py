"""Inventario de procesos: qué es cada programa y cuánto consume de media.

Clasificación (por grupo de procesos del mismo programa):
- Sistema: procesos de Windows protegidos o instalados en la carpeta de Windows.
- Servicio: se ejecutan en la sesión 0 (fuera de tu escritorio).
- Abierta: tiene al menos una ventana visible en tu escritorio.
- Segundo plano: es tuyo (tu sesión), pero no tiene ninguna ventana visible.

Las medias se calculan sobre el último minuto para no juzgar por un pico puntual.
"""
from __future__ import annotations

import os
import re
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.core.memory.apps import (
    APP,
    BROWSERS,
    KNOWN_BACKGROUND,
    SERVICE,
    SYSTEM,
    AppGroup,
    group_processes,
    merge_by_product,
)
from app.core.monitor.models import GpuProcUsage, ProcessInfo
from app.core.processes.services import ServiceInfo
from app.core.safety.protected import is_protected_process

# Tipos
KIND_SYSTEM = "Sistema"
KIND_SERVICE = "Servicio"
KIND_WINDOW = "Abierta"
KIND_BACKGROUND = "Segundo plano"

# Etiquetas
TAG_ANTICHEAT = "Antitrampas"
TAG_SECURITY = "Seguridad"
TAG_UPDATER = "Actualizador"
TAG_OVERLAY = "Superposición"
TAG_LAUNCHER = "Lanzador"
TAG_BROWSER = "Navegador"
TAG_WEBVIEW = "Componente web"
TAG_VENDOR = "Fabricante / controlador"
TAG_SELF = "Esta aplicación"
TAG_TEMP = "Desde carpeta temporal"

_ANTICHEAT = re.compile(r"easyanticheat|beservice|battleye|vgc|vanguard|faceit|eac_", re.I)
_SECURITY = re.compile(r"msmpeng|nissrv|securityhealth|smartscreen|avast|avg|kaspersky|bitdefender|eset|"
                       r"norton|mcafee|malwarebytes|sophos|avira", re.I)
_UPDATER = re.compile(r"update|updater|autoupdate|crashpad|crashhandler", re.I)
_OVERLAY = re.compile(r"overlay|gamebar|xboxgamebar|shadowplay|nvcontainer.*share|rtss|afterburner|"
                      r"steamwebhelper|discordhook", re.I)
_LAUNCHER = re.compile(r"steam|epicgameslauncher|battle\.net|eadesktop|ubisoft|upc\.exe|riotclient|"
                       r"gog ?galaxy|rockstar|socialclub|gaijin", re.I)
_VENDOR = re.compile(r"nvidia|nvcontainer|nvdisplay|amd|radeon|realtek|rtk|intel|igfx|hp |hpsa|omen|"
                     r"lenovo|asus|armoury|dell|msi|razer|corsair|logitech|lghub|synaptics|elan|waves", re.I)


@dataclass
class ProcGroup:
    """Un programa (uno o varios procesos) con su consumo actual y medio."""

    app: AppGroup
    kind: str
    tags: list[str] = field(default_factory=list)
    services: list[ServiceInfo] = field(default_factory=list)
    gpu_now: float = 0.0
    vram: int | None = None
    io_now: float = 0.0
    cpu_avg: float = 0.0          # media del último minuto (% del equipo)
    gpu_avg: float = 0.0
    io_avg: float = 0.0           # bytes/s
    seconds_observed: float = 0.0

    @property
    def key(self) -> str:
        # Nombre + categoría: un programa del usuario y un proceso de sistema pueden llamarse igual
        return f"{self.app.name.lower()}|{self.app.category}"

    @property
    def name(self) -> str:
        return self.app.name

    @property
    def closable(self) -> bool:
        return (self.kind in (KIND_WINDOW, KIND_BACKGROUND) and not self.app.protected
                and TAG_SELF not in self.tags and TAG_ANTICHEAT not in self.tags and TAG_SECURITY not in self.tags)


def _temp_dirs() -> list[str]:
    dirs = [os.environ.get("TEMP", ""), os.environ.get("TMP", ""),
            os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Temp")]
    return [d.lower().rstrip("\\") + "\\" for d in dirs if d]


def tags_for(g: AppGroup, own_pids: set[int]) -> list[str]:
    hay = " ".join([g.name, *g.keys, g.exe or ""])
    tags = []
    if set(g.pids) & own_pids:
        tags.append(TAG_SELF)
    if _ANTICHEAT.search(hay):
        tags.append(TAG_ANTICHEAT)
    elif _SECURITY.search(hay):
        tags.append(TAG_SECURITY)
    if any(k in BROWSERS for k in g.keys):
        tags.append(TAG_BROWSER)
    elif "msedgewebview2" in hay.lower() or "cefsharp" in hay.lower():
        tags.append(TAG_WEBVIEW)
    if _OVERLAY.search(hay):
        tags.append(TAG_OVERLAY)
    if _LAUNCHER.search(hay):
        tags.append(TAG_LAUNCHER)
    elif any(k in KNOWN_BACKGROUND for k in g.keys) and not tags:
        tags.append("Residente")
    if _UPDATER.search(hay):
        tags.append(TAG_UPDATER)
    if _VENDOR.search(hay) and not tags:
        tags.append(TAG_VENDOR)
    if g.exe and any(g.exe.lower().startswith(t) for t in _temp_dirs()):
        tags.append(TAG_TEMP)
    return tags


def classify_group(g: AppGroup, procs_by_pid: dict[int, ProcessInfo]) -> str:
    if g.category == SYSTEM or g.protected:
        return KIND_SYSTEM
    if g.category == SERVICE:
        return KIND_SERVICE
    if any(procs_by_pid[p].has_window for p in g.pids if p in procs_by_pid):
        return KIND_WINDOW
    return KIND_BACKGROUND


def build(processes: Iterable[ProcessInfo], gpu: dict[int, GpuProcUsage],
          services: dict[int, list[ServiceInfo]], own_pids: set[int]) -> list[ProcGroup]:
    procs = list(processes)
    by_pid = {p.pid: p for p in procs}
    out: list[ProcGroup] = []
    for g in merge_by_product(group_processes(procs)):
        pg = ProcGroup(app=g, kind=classify_group(g, by_pid), tags=tags_for(g, own_pids))
        for pid in g.pids:
            pg.services += services.get(pid, [])
            u = gpu.get(pid)
            if u:
                pg.gpu_now = max(pg.gpu_now, u.util_percent)
                if u.vram_bytes is not None:
                    pg.vram = (pg.vram or 0) + u.vram_bytes
            p = by_pid.get(pid)
            if p:
                pg.io_now += p.io_read_bps + p.io_write_bps
        out.append(pg)
    return out


class ActivityTracker:
    """Media móvil (último minuto) de CPU, GPU y E/S por programa."""

    def __init__(self, window_s: float = 60.0) -> None:
        self.window = window_s
        self._series: dict[str, deque[tuple[float, float, float, float]]] = {}

    def add(self, t: float, groups: Iterable[ProcGroup]) -> None:
        seen = set()
        for g in groups:
            dq = self._series.setdefault(g.key, deque())
            dq.append((t, g.app.cpu_percent, g.gpu_now, g.io_now))
            while dq and t - dq[0][0] >= self.window:
                dq.popleft()
            seen.add(g.key)
        for k in list(self._series):
            if k not in seen:
                del self._series[k]

    def annotate(self, groups: Iterable[ProcGroup]) -> None:
        for g in groups:
            dq = self._series.get(g.key)
            if not dq:
                continue
            n = len(dq)
            g.cpu_avg = sum(s[1] for s in dq) / n
            g.gpu_avg = sum(s[2] for s in dq) / n
            g.io_avg = sum(s[3] for s in dq) / n
            g.seconds_observed = dq[-1][0] - dq[0][0]
