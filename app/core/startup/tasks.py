"""Tareas programadas que se ejecutan al arrancar o iniciar sesión (solo lectura).

Algunos programas se inician así en vez de con el registro, y no aparecen en el
Administrador de tareas. Se listan para que sean visibles; las de Microsoft se
omiten porque forman parte de Windows.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

log = logging.getLogger(__name__)

TRIGGER_BOOT = 8
TRIGGER_LOGON = 9


@dataclass(frozen=True)
class LogonTask:
    path: str
    name: str
    author: str
    trigger: str        # "Al arrancar" / "Al iniciar sesión"
    action: str         # ejecutable o descripción
    enabled: bool


_SID_SUFFIX = re.compile(r"[-_ ]?(?:sid[-_])?S-1-5-21(?:-\d+){3,4}$", re.IGNORECASE)


def clean_task_name(name: str) -> str:
    """Quita el identificador de usuario (SID) que muchos programas añaden al nombre de la tarea."""
    return _SID_SUFFIX.sub("", name).strip() or name


def logon_tasks(include_microsoft: bool = False) -> list[LogonTask]:
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    svc = win32com.client.Dispatch("Schedule.Service")
    svc.Connect()
    out: list[LogonTask] = []

    def walk(folder) -> None:
        if not include_microsoft and folder.Path.lower().startswith("\\microsoft"):
            return
        for task in folder.GetTasks(1):  # 1 = incluir ocultas
            try:
                d = task.Definition
                kinds = {d.Triggers.Item(i).Type for i in range(1, d.Triggers.Count + 1)}
                if not kinds & {TRIGGER_BOOT, TRIGGER_LOGON}:
                    continue
                action = ""
                if d.Actions.Count:
                    a = d.Actions.Item(1)
                    action = getattr(a, "Path", "") or ""
                out.append(LogonTask(
                    path=task.Path, name=clean_task_name(task.Name), author=str(d.RegistrationInfo.Author or ""),
                    trigger="Al arrancar" if TRIGGER_BOOT in kinds else "Al iniciar sesión",
                    action=action, enabled=bool(task.Enabled),
                ))
            except Exception as exc:
                log.debug("Tarea ilegible: %s", exc)
        for sub in folder.GetFolders(0):
            walk(sub)

    walk(svc.GetFolder("\\"))
    return sorted(out, key=lambda t: t.name.lower())
