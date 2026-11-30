"""Flujo de cierre de aplicaciones con confirmación (interfaz)."""
from __future__ import annotations

from collections.abc import Callable, Iterable

from PySide6.QtWidgets import QMessageBox, QWidget

from app.core.processes import closer
from app.ui.format import fmt_bytes
from app.ui.tasks import run_async


def close_apps(parent: QWidget, journal, keys: Iterable[str], label: str,
               pids: Iterable[int] | None = None, on_done: Callable[[], None] | None = None) -> None:
    keys = list(keys)
    targets, skipped = closer.find_targets(keys, pids)
    if not targets:
        msg = "No hay procesos que se puedan cerrar."
        if skipped:
            msg += "\n\n" + "\n".join(sorted(set(skipped)))
        QMessageBox.information(parent, label, msg)
        return

    total = sum(t.private_bytes for t in targets)
    if QMessageBox.question(
        parent, label,
        f"¿Cerrar {targets[0].name} ({len(targets)} proceso{'s' if len(targets) != 1 else ''}, "
        f"{fmt_bytes(total)} de memoria privada)?\n\n"
        "Se le pedirá que se cierre igual que al pulsar la X: si tiene algo sin guardar, te lo preguntará.\n"
        "No cambia ninguna configuración; puedes volver a abrirlo cuando quieras.",
    ) != QMessageBox.StandardButton.Yes:
        return

    def report(res: closer.CloseResult, forced: bool) -> None:
        how = "forzado" if forced else "normal"
        if res.closed:
            journal.log(f"Cierre {how} de {targets[0].name}: {len(res.closed)} procesos, "
                        f"{fmt_bytes(res.freed_private_bytes)} de memoria privada liberada")
        for e in res.errors:
            journal.log(f"Cierre de {targets[0].name}: {e}", "warn")

    def after_graceful(res: closer.CloseResult) -> None:
        report(res, False)
        if res.still_running:
            reason = ("no tenía ventanas abiertas (funciona en segundo plano o en la bandeja)"
                      if res.windows_signalled == 0
                      else "se minimizó a la bandeja o está esperando que respondas a un aviso")
            ans = QMessageBox.warning(
                parent, label,
                f"{targets[0].name} sigue abierto: {reason}.\n\n"
                f"Se cerraron {len(res.closed)} de {len(targets)} procesos.\n\n"
                "¿Forzar el cierre? Se perderá cualquier cosa que no esté guardada en ese programa.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
            )
            if ans == QMessageBox.StandardButton.Yes:
                rest = res.still_running
                run_async(lambda: closer.force_close(rest),
                          lambda r: after_force(r, res), lambda e: error(e))
                return
        finish(res)

    def after_force(res: closer.CloseResult, first: closer.CloseResult) -> None:
        report(res, True)
        merged = closer.CloseResult(first.closed + res.closed, res.still_running, first.errors + res.errors)
        finish(merged)

    def finish(res: closer.CloseResult) -> None:
        lines = []
        if res.closed:
            lines.append(f"✔ Cerrados {len(res.closed)} procesos. Tenían {fmt_bytes(res.freed_private_bytes)} "
                         "de memoria privada reservada.")
        if res.still_running:
            lines.append(f"Siguen abiertos {len(res.still_running)} procesos.")
        lines += [f"✖ {e}" for e in res.errors]
        QMessageBox.information(parent, label, "\n\n".join(lines) or "Sin cambios.")
        if on_done:
            on_done()

    def error(exc: Exception) -> None:
        QMessageBox.warning(parent, label, f"No se pudo cerrar: {exc}")

    run_async(lambda: closer.close_gracefully(targets), after_graceful, error)
