"""Cierre seguro de aplicaciones.

1. Cierre normal: se envía WM_CLOSE a las ventanas visibles de la aplicación, igual
   que pulsar la X. El programa puede pedir guardar cambios.
2. Si sigue abierta (muchas apps se esconden en la bandeja al pulsar la X, o no
   tienen ventana), se informa y el usuario puede elegir forzar el cierre.

Nunca se cierran procesos protegidos (sistema, antivirus, antitrampas), servicios
de Windows (sesión 0), procesos de otra sesión ni esta propia aplicación.
Cerrar una aplicación no se puede "deshacer", pero no cambia ninguna
configuración: basta con volver a abrirla.
"""
from __future__ import annotations

import logging
import os
from collections.abc import Iterable
from dataclasses import dataclass, field

import psutil

from app.core.monitor.processes import session_of
from app.core.safety.protected import is_protected_process

log = logging.getLogger(__name__)

WM_CLOSE = 0x0010


@dataclass
class CloseTarget:
    pid: int
    name: str
    private_bytes: int


@dataclass
class CloseResult:
    closed: list[CloseTarget] = field(default_factory=list)
    still_running: list[CloseTarget] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    windows_signalled: int = 0

    @property
    def freed_private_bytes(self) -> int:
        """Memoria privada que tenían los procesos que se han cerrado (medida justo antes)."""
        return sum(t.private_bytes for t in self.closed)


def find_targets(keys: Iterable[str], pids: Iterable[int] | None = None) -> tuple[list[CloseTarget], list[str]]:
    """Procesos cerrables de las aplicaciones indicadas, y motivos de exclusión."""
    keys = {k.lower() for k in keys}
    only = set(pids) if pids else None
    me = os.getpid()
    my_session = session_of(me)
    targets, skipped = [], []
    for p in psutil.process_iter(["pid", "name"]):
        name = (p.info["name"] or "")
        if name.lower() not in keys or (only is not None and p.pid not in only):
            continue
        if p.pid == me:
            continue
        if is_protected_process(name):
            skipped.append(f"{name} es un proceso protegido")
            continue
        sess = session_of(p.pid)
        if sess is None or sess == 0 or sess != my_session:
            # Si no se puede confirmar que es de tu sesión, no se toca
            skipped.append(f"{name} (PID {p.pid}) es un servicio, de otro usuario o no se pudo comprobar")
            continue
        try:
            mem = p.memory_info()
            private = int(getattr(mem, "private", 0) or 0)
        except (psutil.Error, OSError):
            private = 0
        targets.append(CloseTarget(p.pid, name, private))
    return targets, skipped


def visible_windows(pids: set[int]) -> list[int]:
    from app.core.processes.windows import top_level_windows

    return [h for hwnds in top_level_windows(pids).values() for h in hwnds]


def _wait(targets: list[CloseTarget], timeout: float) -> CloseResult:
    res = CloseResult()
    procs = {}
    for t in targets:
        try:
            procs[t.pid] = psutil.Process(t.pid)
        except psutil.NoSuchProcess:
            res.closed.append(t)
    gone, alive = psutil.wait_procs(list(procs.values()), timeout=timeout)
    alive_pids = {p.pid for p in alive}
    for t in targets:
        if t.pid in procs:
            (res.still_running if t.pid in alive_pids else res.closed).append(t)
    return res


def close_gracefully(targets: list[CloseTarget], timeout: float = 8.0) -> CloseResult:
    import win32api

    pids = {t.pid for t in targets}
    hwnds = visible_windows(pids)
    for h in hwnds:
        try:
            win32api.PostMessage(h, WM_CLOSE, 0, 0)
        except Exception as exc:
            log.debug("WM_CLOSE falló en %s: %s", h, exc)
    res = _wait(targets, timeout if hwnds else 0.5)
    res.windows_signalled = len(hwnds)
    return res


def force_close(targets: list[CloseTarget], timeout: float = 5.0) -> CloseResult:
    errors = []
    for t in targets:
        if is_protected_process(t.name):  # doble comprobación
            errors.append(f"{t.name} está protegido")
            continue
        try:
            psutil.Process(t.pid).terminate()
        except psutil.NoSuchProcess:
            pass
        except (psutil.AccessDenied, OSError) as exc:
            errors.append(f"{t.name} (PID {t.pid}): sin permiso para cerrarlo ({exc.__class__.__name__})")
    res = _wait(targets, timeout)
    res.errors += errors
    return res
