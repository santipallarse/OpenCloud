"""Impacto medido de cada entrada de inicio y duración real de los arranques.

- Memoria/procesos: se cruzan las entradas con los procesos que se están ejecutando
  ahora (por ruta del ejecutable). Es un dato medido, no una estimación.
- Duración del arranque: Windows la registra en el registro de eventos
  «Diagnostics-Performance» (evento 100). Leerlo requiere permisos de administrador.
"""
from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone

from app.core.monitor.models import ProcessInfo
from app.core.startup.entries import SRC_STORE, StartupEntry

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RunningInfo:
    processes: int
    private_bytes: int
    cpu_percent: float


def running_info(entries: Iterable[StartupEntry], processes: Iterable[ProcessInfo]) -> dict[str, RunningInfo]:
    by_exe: dict[str, list[ProcessInfo]] = {}
    procs = list(processes)
    for p in procs:
        if p.exe:
            by_exe.setdefault(p.exe.lower(), []).append(p)
    out: dict[str, RunningInfo] = {}
    for e in entries:
        matched: list[ProcessInfo] = []
        if e.exe:
            matched = by_exe.get(e.exe.lower(), [])
        elif e.source == SRC_STORE and e.extra.get("family"):
            fam = e.extra["family"]
            name_part, pub = fam.split("_")[0].lower(), fam.split("_")[-1].lower()
            matched = [p for p in procs if p.exe and "\\windowsapps\\" in p.exe.lower()
                       and name_part + "_" in p.exe.lower() and pub in p.exe.lower()]
        if matched:
            out[e.id] = RunningInfo(len(matched), sum(p.private_bytes for p in matched),
                                    sum(p.cpu_percent for p in matched))
    return out


# ------------------------------------------------------------ arranques
class BootLogAccessDenied(PermissionError):
    pass


@dataclass(frozen=True)
class BootRecord:
    when: datetime | None
    total_ms: int          # desde el encendido hasta que el sistema queda listo (incluye post-arranque)
    main_ms: int           # hasta que aparece el escritorio
    post_ms: int           # tiempo tras el escritorio hasta que se calma la actividad de inicio


_NS = {"e": "http://schemas.microsoft.com/win/2004/08/events/event"}


def parse_system_time(s: str | None) -> datetime | None:
    """'2026-11-29T18:23:45.1234567Z' (UTC, hasta 7 decimales) -> fecha local."""
    if not s:
        return None
    s = s.rstrip("Z")
    if "." in s:
        main, frac = s.split(".", 1)
        s = f"{main}.{frac[:6]}"
    try:
        return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).astimezone()
    except ValueError:
        return None


def _parse_boot(xml: str) -> BootRecord | None:
    try:
        root = ET.fromstring(xml)
        data = {d.get("Name"): (d.text or "") for d in root.findall(".//e:EventData/e:Data", _NS)}
        tc = root.find(".//e:System/e:TimeCreated", _NS)
        when = parse_system_time(tc.get("SystemTime")) if tc is not None else None
        return BootRecord(when, int(data.get("BootTime", 0)), int(data.get("MainPathBootTime", 0)),
                          int(data.get("BootPostBootTime", 0)))
    except (ET.ParseError, ValueError) as exc:
        log.debug("Evento de arranque no válido: %s", exc)
        return None


def boot_history(limit: int = 10) -> list[BootRecord]:
    import win32evtlog

    try:
        q = win32evtlog.EvtQuery("Microsoft-Windows-Diagnostics-Performance/Operational",
                                 win32evtlog.EvtQueryReverseDirection, "*[System[EventID=100]]")
    except Exception as exc:
        if getattr(exc, "winerror", None) == 5 or "denegado" in str(exc).lower() or "denied" in str(exc).lower():
            raise BootLogAccessDenied("Leer la duración de los arranques requiere permisos de administrador.") from exc
        raise
    out: list[BootRecord] = []
    events = win32evtlog.EvtNext(q, limit) or []
    for ev in events:
        rec = _parse_boot(win32evtlog.EvtRender(ev, win32evtlog.EvtRenderEventXml))
        if rec and rec.total_ms > 0:
            out.append(rec)
    return out
