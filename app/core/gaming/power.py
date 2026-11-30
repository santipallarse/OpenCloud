"""Planes de energía (API powrprof de Windows; no depende del idioma ni requiere administrador)."""
from __future__ import annotations

import ctypes
import logging
import subprocess
import uuid
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any

from app.core.safety.actions import Action, register

log = logging.getLogger(__name__)

NO_SUBGROUP = "fea3413e-7e05-4911-9a71-700331f1c294"
PERSONALITY = "245d8541-3943-4422-b025-13a784f679b7"
PERSONALITY_SAVER, PERSONALITY_HIGH, PERSONALITY_BALANCED = 0, 1, 2
BUILTIN_HIGH = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
BUILTIN_ULTIMATE = "e9a42b02-d5df-448d-aa00-03f14749eb61"
ACCESS_SCHEME = 16


class _GUID(ctypes.Structure):
    _fields_ = [("b", ctypes.c_ubyte * 16)]


def _g(s: str) -> _GUID:
    g = _GUID()
    ctypes.memmove(g.b, uuid.UUID(s).bytes_le, 16)
    return g


def _s(g: _GUID) -> str:
    return str(uuid.UUID(bytes_le=bytes(bytearray(g.b))))


_pp = ctypes.windll.powrprof


@dataclass(frozen=True)
class PowerPlan:
    guid: str
    name: str
    personality: int | None   # 0 ahorro, 1 alto rendimiento, 2 equilibrado
    valid: bool               # False si Windows la lista pero no tiene nombre (plan dañado)

    @property
    def is_high_performance(self) -> bool:
        return self.personality == PERSONALITY_HIGH


def active_plan() -> str | None:
    p = ctypes.POINTER(_GUID)()
    if _pp.PowerGetActiveScheme(None, ctypes.byref(p)) != 0:
        return None
    try:
        return _s(p.contents)
    finally:
        ctypes.windll.kernel32.LocalFree(p)


def set_active(guid: str) -> None:
    g = _g(guid)
    rc = _pp.PowerSetActiveScheme(None, ctypes.byref(g))
    if rc != 0:
        raise OSError(f"Windows no aceptó el plan de energía (código {rc})")


def _name(guid: str) -> str | None:
    g = _g(guid)
    size = wintypes.DWORD(0)
    if _pp.PowerReadFriendlyName(None, ctypes.byref(g), None, None, None, ctypes.byref(size)) != 0 or not size.value:
        return None
    buf = ctypes.create_string_buffer(size.value)
    if _pp.PowerReadFriendlyName(None, ctypes.byref(g), None, None, buf, ctypes.byref(size)) != 0:
        return None
    return buf.raw[: size.value].decode("utf-16-le", "replace").rstrip("\x00") or None


def _personality(guid: str) -> int | None:
    g, sub, setting = _g(guid), _g(NO_SUBGROUP), _g(PERSONALITY)
    v = wintypes.DWORD()
    if _pp.PowerReadACValueIndex(None, ctypes.byref(g), ctypes.byref(sub), ctypes.byref(setting), ctypes.byref(v)) != 0:
        return None
    return int(v.value)


def list_plans() -> list[PowerPlan]:
    out = []
    i = 0
    while True:
        buf = _GUID()
        size = wintypes.DWORD(ctypes.sizeof(buf))
        if _pp.PowerEnumerate(None, None, None, ACCESS_SCHEME, i, ctypes.byref(buf), ctypes.byref(size)) != 0:
            break
        i += 1
        guid = _s(buf)
        name = _name(guid)
        out.append(PowerPlan(guid, name or "(sin nombre)", _personality(guid), name is not None))
    return out


def best_high_performance(plans: list[PowerPlan] | None = None) -> PowerPlan | None:
    plans = [p for p in (plans or list_plans()) if p.valid and p.is_high_performance]
    if not plans:
        return None
    for preferred in (BUILTIN_HIGH, BUILTIN_ULTIMATE):
        for p in plans:
            if p.guid == preferred:
                return p
    return plans[0]


BUILTIN_BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
BUILTIN_SAVER = "a1841308-3541-4fab-bc81-f71556f20b4a"
BUILTIN = {BUILTIN_BALANCED, BUILTIN_HIGH, BUILTIN_ULTIMATE, BUILTIN_SAVER}


def cleanup_candidates(plans: list[PowerPlan], active: str | None) -> tuple[list[PowerPlan], list[PowerPlan]]:
    """(duplicados, dañados) que se pueden eliminar. Nunca el activo ni los de Windows.

    Duplicado = mismo nombre y mismo tipo que otro plan. De cada grupo se conserva el
    activo, o el original de Windows, o el primero.
    """
    groups: dict[tuple[str, int | None], list[PowerPlan]] = {}
    for p in plans:
        if p.valid:
            groups.setdefault((p.name.strip().lower(), p.personality), []).append(p)
    dups: list[PowerPlan] = []
    for members in groups.values():
        if len(members) < 2:
            continue
        keep = (next((m for m in members if m.guid == active), None)
                or next((m for m in members if m.guid in BUILTIN), None) or members[0])
        dups += [m for m in members if m is not keep and m.guid != active and m.guid not in BUILTIN]
    broken = [p for p in plans if not p.valid and p.guid != active and p.guid not in BUILTIN]
    return dups, broken


def _powercfg(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["powercfg", *args], capture_output=True, text=True, encoding="cp850", errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def plan_exists(guid: str) -> bool:
    return any(p.guid == guid for p in list_plans())


@register
class PowerPlanDeleteAction(Action):
    """Elimina un plan de energía duplicado o dañado, exportándolo antes para poder restaurarlo."""

    action_type = "power.delete_plan"
    category = "Energía"
    requires_admin = True

    def __init__(self, guid: str, name: str = "", reason: str = "duplicado") -> None:
        self.guid, self.name, self.reason = guid, name or "(sin nombre)", reason
        self.title = f"Eliminar el plan de energía {reason} «{self.name}»"
        self.description = (f"Plan {guid}. Se exporta antes a la carpeta de copias de seguridad y se puede "
                            "restaurar desde el Historial.")
        self.benefit = "Lista de planes de energía más clara, sin copias repetidas."
        self.risk = "bajo"

    @property
    def params(self) -> dict[str, Any]:
        return {"guid": self.guid, "name": self.name, "reason": self.reason}

    def check(self) -> None:
        from app.core.safety.actions import PreconditionError

        if self.guid in BUILTIN:
            raise PreconditionError("Los planes de energía originales de Windows no se eliminan.")
        if self.guid == active_plan():
            raise PreconditionError(f"«{self.name}» es el plan activo; activa otro antes de eliminarlo.")

    def capture(self) -> dict[str, Any]:
        if not plan_exists(self.guid):
            return {"exists": False}
        from datetime import datetime

        from app.utils.paths import backups_dir

        target = backups_dir() / f"{datetime.now():%Y%m%d-%H%M%S}_plan_{self.guid}.pow"
        res = _powercfg("/export", str(target), self.guid)
        if res.returncode != 0 or not target.exists():
            from app.core.safety.actions import PreconditionError

            raise PreconditionError(f"No se pudo hacer la copia del plan «{self.name}» antes de eliminarlo "
                                    f"({(res.stdout or res.stderr).strip()}). No se ha eliminado.")
        return {"exists": True, "export": str(target)}

    def apply(self) -> None:
        g = _g(self.guid)
        rc = _pp.PowerDeleteScheme(None, ctypes.byref(g))
        if rc != 0:
            raise OSError(f"Windows no eliminó el plan (código {rc})")

    def verify(self) -> bool:
        return not plan_exists(self.guid)

    def undo(self, before: dict[str, Any]) -> None:
        if before.get("exists") and not plan_exists(self.guid):
            res = _powercfg("/import", before["export"], self.guid)
            if res.returncode != 0:
                raise OSError(f"powercfg /import falló: {(res.stdout or res.stderr).strip()}")

    def is_restored(self, before: dict[str, Any]) -> bool:
        return plan_exists(self.guid) == bool(before.get("exists"))

    def describe_state(self, state: Any) -> str:
        return "existe" if state and state.get("exists") else "eliminado"

    def preview(self) -> str:
        return f"Plan «{self.name}» ({self.guid})\n  Se exporta a la carpeta de copias de seguridad y se elimina."


def on_battery() -> bool | None:
    class SPS(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte),
                    ("BatteryLifePercent", ctypes.c_byte), ("SystemStatusFlag", ctypes.c_byte),
                    ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]

    s = SPS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
        return None
    return {0: True, 1: False}.get(s.ACLineStatus)


@register
class PowerPlanAction(Action):
    action_type = "power.plan"
    category = "Energía"

    def __init__(self, guid: str, name: str = "") -> None:
        self.guid = guid
        self.name = name or guid
        self.title = f"Plan de energía «{self.name}»"
        self.description = ("El procesador y la gráfica mantienen frecuencias altas en vez de bajarlas para ahorrar. "
                            "Más consumo y temperatura, sobre todo con batería.")
        self.benefit = "Respuesta más estable en juegos exigentes (menos caídas por ahorro de energía)."
        self.risk = "bajo"

    @property
    def params(self) -> dict[str, Any]:
        return {"guid": self.guid, "name": self.name}

    def capture(self) -> str | None:
        return active_plan()

    def apply(self) -> None:
        set_active(self.guid)

    def verify(self) -> bool:
        return active_plan() == self.guid

    def undo(self, before: str | None) -> None:
        if before:
            set_active(before)

    def describe_state(self, state: Any) -> str:
        if not state:
            return "(desconocido)"
        return _name(state) or state

    def preview(self) -> str:
        return f"Ahora: {self.describe_state(active_plan())}\n  Nuevo: {self.name}"
