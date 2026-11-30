"""Detección de permisos de administrador y elevación mediante UAC."""
from __future__ import annotations

import ctypes
import logging
import subprocess
import sys

log = logging.getLogger(__name__)


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def _relaunch_command() -> tuple[str, str]:
    """Ejecutable y parámetros para volver a lanzar esta misma app."""
    if getattr(sys, "frozen", False):
        return sys.executable, subprocess.list2cmdline(sys.argv[1:])
    # En desarrollo: pythonw/python + main.py + argumentos
    return sys.executable, subprocess.list2cmdline([sys.argv[0], *sys.argv[1:]])


def relaunch_as_admin() -> bool:
    """Pide elevación UAC y lanza una nueva instancia como administrador.

    Devuelve True si la nueva instancia se lanzó (el llamante debe cerrarse).
    Devuelve False si el usuario canceló el diálogo de UAC o hubo un error.
    """
    exe, params = _relaunch_command()
    try:
        result = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
    except OSError:
        log.exception("No se pudo solicitar elevación")
        return False
    # ShellExecuteW devuelve > 32 si tiene éxito
    ok = int(result) > 32
    log.info("Solicitud de elevación: %s (código %s)", "aceptada" if ok else "cancelada/fallida", result)
    return ok
