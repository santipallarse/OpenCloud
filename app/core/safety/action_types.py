"""Carga todos los tipos de acción para que el diario pueda reconstruirlos.

Deshacer o recuperar un cambio necesita su clase (registrada con @register). Este
módulo importa todas, para que funcione aunque no se haya abierto ninguna página
(por ejemplo, la recuperación al arrancar o el ejecutable empaquetado).
"""
from __future__ import annotations

import importlib
import logging

log = logging.getLogger(__name__)

MODULES = [
    "app.core.safety.registry",
    "app.core.safety.files",
    "app.core.startup.actions",
    "app.core.processes.priority",
    "app.core.gaming.power",
    "app.core.windows.services",
    "app.core.windows.visual",
    "app.core.tweaks.mouse",
]

_loaded = False


def load_all() -> None:
    global _loaded
    if _loaded:
        return
    for name in MODULES:
        try:
            importlib.import_module(name)
        except Exception as exc:  # un módulo roto no debe impedir deshacer los demás
            log.error("No se pudo cargar el tipo de acción %s: %s", name, exc)
    _loaded = True
