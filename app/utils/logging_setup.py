"""Configuración del registro de la aplicación.

- app.log: registro técnico general (rotativo, 5 × 1 MB, máximo ~6 MB en disco).
- El registro de *operaciones* (cada cambio aplicado/deshecho) se guarda además
  en el diario SQLite de la capa de seguridad (etapa 2).
"""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from app.utils.paths import logs_dir

_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    root = logging.getLogger()
    if getattr(root, "_optimizador_configured", False):
        return logging.getLogger("app")

    root.setLevel(level)
    file_handler = RotatingFileHandler(
        logs_dir() / "app.log", maxBytes=1_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(logging.Formatter(_FORMAT))
    root.addHandler(file_handler)

    if sys.stderr is not None:  # en el .exe sin consola, stderr es None
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(console)

    def _excepthook(exc_type, exc, tb):
        logging.getLogger("app").critical("Excepción no controlada", exc_info=(exc_type, exc, tb))
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = _excepthook
    root._optimizador_configured = True  # type: ignore[attr-defined]
    return logging.getLogger("app")
