"""Rutas de datos de la aplicación.

Los datos del usuario (logs, diario de cambios, copias de seguridad, perfiles)
viven en %LOCALAPPDATA%\\OptimizadorPC, nunca junto al ejecutable: así funcionan
igual instalados en Program Files (sin permiso de escritura) que en portable.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from app import APP_ID


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    path = Path(base) / APP_ID
    path.mkdir(parents=True, exist_ok=True)
    return path


def logs_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def backups_dir() -> Path:
    path = data_dir() / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def resource_dir() -> Path:
    """Carpeta de recursos empaquetados (funciona con PyInstaller y en desarrollo)."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[2]
