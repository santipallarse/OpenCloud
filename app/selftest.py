"""Autoprueba del programa (sobre todo del ejecutable empaquetado).

    OptimizadorPC.exe --selftest C:\\ruta\\resultado.json

Abre la ventana, deja que el monitor tome muestras, recorre TODAS las páginas,
guarda una captura de cada una y escribe un JSON con el resultado. Solo lee: no
aplica ningún cambio. Sale con código 0 si todo fue bien y 1 si algo falló.
Sirve para comprobar que el empaquetado no ha dejado fuera ningún módulo.
"""
from __future__ import annotations

import json
import logging
import sys
import time
import traceback
from pathlib import Path

log = logging.getLogger(__name__)


def run(app, out_json: str) -> int:
    from PySide6.QtCore import QTimer

    from app import __version__
    from app.ui.main_window import MainWindow
    from app.ui.pages.registry import PAGES

    out = Path(out_json)
    shots = out.with_suffix("")
    shots.mkdir(parents=True, exist_ok=True)
    result = {"version": __version__, "frozen": bool(getattr(sys, "frozen", False)), "pages": {}, "errors": [],
              "started": time.time()}
    errors: list[str] = []
    sys.excepthook = lambda *exc: errors.append("".join(traceback.format_exception(*exc)))

    w = MainWindow()
    w.resize(1400, 900)
    w.show()
    keys = [p.key for p in PAGES]

    def visit(i: int = 0) -> None:
        if i > 0:
            key = keys[i - 1]
            try:
                w.grab().save(str(shots / f"{i:02d}_{key}.png"))
                result["pages"][key] = "ok"
            except Exception as exc:
                result["pages"][key] = f"error: {exc}"
        if i < len(keys):
            try:
                w.navigate(keys[i], animate=False)
            except Exception:
                result["pages"][keys[i]] = "error: " + traceback.format_exc()
            QTimer.singleShot(2500, lambda: visit(i + 1))
            return
        finish()

    def finish() -> None:
        snap = w.monitor.latest
        result["monitor_samples"] = len(w.monitor.history)
        result["cpu"] = snap.cpu.percent if snap else None
        result["gpus"] = [g.name for g in snap.gpus] if snap else []
        from app.core.gaming.fps import find_presentmon

        pm = find_presentmon()
        result["presentmon"] = str(pm) if pm else None
        from app.core.safety import actions

        result["action_types"] = sorted(actions._REGISTRY)
        import psutil

        mem = psutil.Process().memory_info()
        result["private_mb"] = round(mem.private / 2**20)
        result["working_set_mb"] = round(mem.rss / 2**20)
        result["errors"] = errors
        ok = (not errors and all(v == "ok" for v in result["pages"].values()) and result["monitor_samples"] > 3
              and len(result["pages"]) == len(keys))
        result["ok"] = ok
        out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        w.close()
        app.exit(0 if ok else 1)

    QTimer.singleShot(5000, visit)  # dar tiempo a que el monitor arranque
    return app.exec()
