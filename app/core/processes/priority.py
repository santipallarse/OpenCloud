"""Acción reversible: cambiar la prioridad de un proceso en ejecución.

Bajar la prioridad de un programa en segundo plano hace que Windows dé
preferencia a otros (por ejemplo, a tu juego) cuando compiten por el procesador.
No cierra nada ni cambia configuraciones: dura hasta que el programa se cierra.

Nunca se aplica a procesos del sistema, servicios, antivirus ni antitrampas.
"""
from __future__ import annotations

import os
from typing import Any

import psutil

from app.core.monitor.processes import session_of
from app.core.safety.actions import Action, register
from app.core.safety.protected import ProtectedError, is_protected_process

PRIORITIES = {
    "idle": psutil.IDLE_PRIORITY_CLASS,
    "below_normal": psutil.BELOW_NORMAL_PRIORITY_CLASS,
    "normal": psutil.NORMAL_PRIORITY_CLASS,
    "above_normal": psutil.ABOVE_NORMAL_PRIORITY_CLASS,
    "high": psutil.HIGH_PRIORITY_CLASS,
    "realtime": psutil.REALTIME_PRIORITY_CLASS,
}
NAMES = {v: k for k, v in PRIORITIES.items()}
LABELS = {"idle": "Baja", "below_normal": "Por debajo de lo normal", "normal": "Normal",
          "above_normal": "Por encima de lo normal", "high": "Alta", "realtime": "Tiempo real"}
ALLOWED_TARGETS = {"below_normal", "idle", "normal"}  # nunca se sube a alta ni tiempo real


def _proc(pid: int, create_time: float) -> psutil.Process | None:
    try:
        p = psutil.Process(pid)
        if abs(p.create_time() - create_time) > 1.0:
            return None  # el PID ahora es de otro proceso
        return p
    except psutil.NoSuchProcess:
        return None


@register
class ProcessPriorityAction(Action):
    action_type = "process.priority"
    category = "Procesos"

    def __init__(self, pid: int, create_time: float, name: str, priority: str = "below_normal") -> None:
        if priority not in ALLOWED_TARGETS:
            raise ValueError(f"Prioridad no permitida: {priority}")
        self.pid, self.create_time, self.name, self.priority = pid, create_time, name, priority
        self.title = f"Prioridad «{LABELS[priority]}» para {name} (PID {pid})"
        self.description = (f"Windows dará preferencia a otros programas frente a {name} cuando compitan por el "
                            "procesador. Sigue funcionando con normalidad, solo cede el turno. "
                            "El cambio dura hasta que se cierre el programa.")
        self.benefit = "Menos interferencia de este programa con lo que estás usando (por ejemplo, un juego)."
        self.risk = "bajo"

    @property
    def params(self) -> dict[str, Any]:
        return {"pid": self.pid, "create_time": self.create_time, "name": self.name, "priority": self.priority}

    def check(self) -> None:
        if is_protected_process(self.name):
            raise ProtectedError(f"{self.name} es un proceso protegido; no se cambia su prioridad.")
        sess = session_of(self.pid)
        if sess is None or sess == 0 or sess != session_of(os.getpid()):
            raise ProtectedError(f"{self.name} es un servicio de Windows o de otro usuario; no se cambia su prioridad.")

    def obsolete(self) -> bool:
        return _proc(self.pid, self.create_time) is None

    def capture(self) -> dict[str, Any]:
        p = _proc(self.pid, self.create_time)
        if p is None:
            return {"alive": False}
        return {"alive": True, "priority": NAMES.get(p.nice(), str(p.nice()))}

    def apply(self) -> None:
        p = _proc(self.pid, self.create_time)
        if p is None:
            raise RuntimeError(f"{self.name} ya no se está ejecutando")
        p.nice(PRIORITIES[self.priority])

    def verify(self) -> bool:
        return self.capture() == {"alive": True, "priority": self.priority}

    def undo(self, before: dict[str, Any]) -> None:
        p = _proc(self.pid, self.create_time)
        if p is None or not before.get("alive"):
            return
        p.nice(PRIORITIES.get(before["priority"], psutil.NORMAL_PRIORITY_CLASS))

    def is_restored(self, before: dict[str, Any]) -> bool:
        cur = self.capture()
        return not cur["alive"] or cur == before

    def describe_state(self, state: Any) -> str:
        if not state or not state.get("alive"):
            return "(proceso cerrado)"
        return LABELS.get(state["priority"], state["priority"])

    def preview(self) -> str:
        return f"{self.name} (PID {self.pid})\n  Ahora: {self.describe_state(self.capture())}\n  Nuevo: {LABELS[self.priority]}"
