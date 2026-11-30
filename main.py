"""Punto de entrada de Optimizador PC."""
from __future__ import annotations

import os

# Antes de cargar numpy (lo usa la librería de gráficos): OpenBLAS reserva un búfer por cada hilo del
# procesador (unos 350 MB de memoria comprometida en un equipo de 12 hilos). La aplicación no hace
# cálculo matricial, así que un hilo basta. Medido: 507 MB -> 153 MB de memoria privada.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")

import ctypes  # noqa: E402
import sys  # noqa: E402

from app import APP_ID, APP_NAME, __version__  # noqa: E402
from app.utils.admin import is_admin  # noqa: E402
from app.utils.logging_setup import setup_logging  # noqa: E402
from app.utils.sysinfo import windows_version  # noqa: E402


def main() -> int:
    log = setup_logging()
    winver = windows_version()
    log.info("Inicio %s %s | %s | admin=%s", APP_NAME, __version__, winver.display, is_admin())

    # Icono propio en la barra de tareas (en vez del de python.exe)
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"{APP_ID}.App")
    except (AttributeError, OSError):
        pass

    from PySide6.QtWidgets import QApplication, QMessageBox

    from app.ui.main_window import MainWindow
    from app.ui.theme import STYLESHEET

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)

    if not winver.is_supported:
        QMessageBox.critical(None, APP_NAME, "Este programa requiere Windows 10 u 11.")
        return 1

    from app.ui import icons
    from PySide6.QtGui import QIcon

    from app.utils.paths import resource_dir

    ico = resource_dir() / "assets" / "app.ico"
    app.setWindowIcon(QIcon(str(ico)) if ico.is_file() else QIcon(icons.pixmap("logo", "#3B82F6", 64)))

    if "--selftest" in sys.argv:
        from app.selftest import run

        idx = sys.argv.index("--selftest")
        out = sys.argv[idx + 1] if idx + 1 < len(sys.argv) else "selftest.json"
        return run(app, out)

    window = MainWindow()
    window.show()
    code = app.exec()
    log.info("Cierre (código %s)", code)
    return code


if __name__ == "__main__":
    sys.exit(main())
