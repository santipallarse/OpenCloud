"""Lista de procesos con uso de CPU y memoria.

- CPU: normalizado a 0-100 % del equipo completo (psutil da hasta 100 × núcleos).
- Memoria privada: la memoria que el proceso ha reservado para sí; es la medida
  correcta para saber "cuánto gasta" (la que muestra el Administrador de tareas
  en la columna Memoria).
- Ruta del ejecutable y sesión: se leen una sola vez por proceso (no cambian).
"""
from __future__ import annotations

import ctypes
import logging
import time

import psutil

from app.core.monitor.models import ProcessInfo

log = logging.getLogger(__name__)

_SKIP_PIDS = {0}  # "Proceso inactivo del sistema": no es un consumo real


def session_map() -> dict[int, int]:
    """{pid: sesión} de TODOS los procesos, sin necesidad de abrirlos (Terminal Services).

    ProcessIdToSessionId falla con los procesos protegidos y de servicio cuando no se
    es administrador; esta API no.
    """
    try:
        import win32ts

        return {int(p[1]): int(p[0]) for p in
                win32ts.WTSEnumerateProcesses(win32ts.WTS_CURRENT_SERVER_HANDLE, 1, 0)}
    except Exception as exc:
        log.debug("WTSEnumerateProcesses falló: %s", exc)
        return {}


def session_of(pid: int) -> int | None:
    """Sesión del proceso, o None si no se puede saber (quien llame debe tratarlo como «no es tuyo»)."""
    sid = ctypes.c_ulong()
    try:
        if ctypes.windll.kernel32.ProcessIdToSessionId(pid, ctypes.byref(sid)):
            return int(sid.value)
    except (AttributeError, OSError):
        pass
    return session_map().get(pid)


class ProcessCollector:
    def __init__(self) -> None:
        self._procs: dict[int, psutil.Process] = {}
        self._static: dict[int, tuple[str | None, int | None, float]] = {}
        self._io_prev: dict[int, tuple[float, int, int]] = {}
        self._ncpu = psutil.cpu_count(logical=True) or 1

    def _static_info(self, pid: int, proc: psutil.Process,
                     sessions: dict[int, int]) -> tuple[str | None, int | None, float]:
        info = self._static.get(pid)
        if info is None:
            try:
                exe = proc.exe() or None
            except (psutil.Error, OSError):
                exe = None
            try:
                ctime = proc.create_time()
            except (psutil.Error, OSError):
                ctime = 0.0
            session = sessions.get(pid)
            if session is None:
                session = session_of(pid)
            info = (exe, session, ctime)
            self._static[pid] = info
        return info

    def sample(self) -> tuple[ProcessInfo, ...]:
        alive: dict[int, psutil.Process] = {}
        result: list[ProcessInfo] = []
        try:
            from app.core.processes.windows import top_level_windows

            window_pids = set(top_level_windows())
        except Exception:
            window_pids = set()
        now = time.monotonic()
        io_next: dict[int, tuple[float, int, int]] = {}
        sessions = session_map()
        for pid in psutil.pids():
            if pid in _SKIP_PIDS:
                continue
            proc = self._procs.get(pid)
            first_time = proc is None
            try:
                if proc is None:
                    proc = psutil.Process(pid)
                with proc.oneshot():
                    cpu = proc.cpu_percent(None)  # 0 la primera vez (necesita dos lecturas)
                    name = proc.name()
                    try:
                        mem = proc.memory_info()
                        private = int(getattr(mem, "private", 0) or getattr(mem, "pagefile", 0))
                        wset = int(mem.rss)
                    except (psutil.AccessDenied, OSError):
                        private = wset = 0
                    exe, session, ctime = self._static_info(pid, proc, sessions)
                    read_bps = write_bps = 0.0
                    try:
                        io = proc.io_counters()
                        io_next[pid] = (now, io.read_bytes, io.write_bytes)
                        prev = self._io_prev.get(pid)
                        if prev and now > prev[0]:
                            dt = now - prev[0]
                            read_bps = max(0.0, (io.read_bytes - prev[1]) / dt)
                            write_bps = max(0.0, (io.write_bytes - prev[2]) / dt)
                    except (psutil.Error, OSError):
                        pass
            except (psutil.NoSuchProcess, psutil.ZombieProcess):
                continue
            except (psutil.AccessDenied, OSError):
                # Procesos protegidos: sin datos (no inventamos)
                continue
            alive[pid] = proc
            result.append(ProcessInfo(
                pid=pid,
                name=name,
                cpu_percent=0.0 if first_time else min(100.0, cpu / self._ncpu),
                private_bytes=private,
                working_set=wset,
                exe=exe,
                session=session,
                create_time=ctime,
                io_read_bps=read_bps,
                io_write_bps=write_bps,
                has_window=pid in window_pids,
            ))
        self._procs = alive
        self._io_prev = io_next
        self._static = {pid: v for pid, v in self._static.items() if pid in alive}
        return tuple(result)
