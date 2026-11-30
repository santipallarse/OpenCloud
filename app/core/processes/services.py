"""Qué servicios de Windows se ejecutan dentro de cada proceso (p. ej. los svchost.exe)."""
from __future__ import annotations

import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ServiceInfo:
    name: str
    display_name: str


def service_map() -> dict[int, list[ServiceInfo]]:
    """{pid: [servicios]} de los servicios en ejecución. No requiere administrador."""
    try:
        import win32service

        scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_ENUMERATE_SERVICE)
        try:
            svcs = win32service.EnumServicesStatusEx(scm, win32service.SERVICE_WIN32, win32service.SERVICE_ACTIVE)
        finally:
            win32service.CloseServiceHandle(scm)
    except Exception as exc:
        log.warning("No se pudieron enumerar los servicios: %s", exc)
        return {}
    out: dict[int, list[ServiceInfo]] = {}
    for s in svcs:
        pid = int(s.get("ProcessId") or 0)
        if pid:
            out.setdefault(pid, []).append(ServiceInfo(s["ServiceName"], s["DisplayName"]))
    return out
