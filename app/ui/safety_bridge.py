"""Puente entre la capa de seguridad y la interfaz.

Todos los módulos aplican cambios con `SafetyBridge.apply(parent, actions)`, que:
1. muestra el diálogo de confirmación con el cambio exacto,
2. crea (si se marca) un punto de restauración,
3. aplica cada acción en segundo plano a través de SafetyManager,
4. informa del resultado real y avisa al resto de la interfaz (`changed`).
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Sequence

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMessageBox, QWidget

from app.core.safety import restore_point
from app.core.safety.actions import Action, PreconditionError
from app.core.safety.manager import AdminRequired, DriftError, SafetyError, SafetyManager
from app.core.safety.protected import ProtectedError
from app.ui.dialogs import BusyDialog, ConfirmActionsDialog
from app.ui.tasks import run_async
from app.utils.admin import is_admin

log = logging.getLogger(__name__)


def _user_message(exc: Exception) -> str:
    if isinstance(exc, (SafetyError, ProtectedError, PreconditionError, restore_point.RestorePointError)):
        return str(exc)
    return f"Error inesperado: {exc}"


class SafetyBridge(QObject):
    changed = Signal()

    def __init__(self, manager: SafetyManager | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.manager = manager or SafetyManager()

    # ---------------------------------------------------------- utilidades
    def _busy(self, parent: QWidget, text: str, fn: Callable, on_done: Callable, on_error: Callable) -> None:
        dlg = BusyDialog(text, parent)

        def ok(result):
            dlg.finish()
            on_done(result)

        def err(exc):
            dlg.finish()
            on_error(exc)

        run_async(fn, ok, err)
        dlg.open()

    # ------------------------------------------------------------ aplicar
    def apply(self, parent: QWidget, actions: Sequence[Action],
              on_finished: Callable[[int, int], None] | None = None) -> None:
        if not actions:
            return
        dlg = ConfirmActionsDialog(actions, admin=is_admin(), parent=parent)
        if dlg.exec() != ConfirmActionsDialog.DialogCode.Accepted:
            self.manager.journal.log(f"Cancelado por el usuario: {', '.join(a.title for a in actions)}")
            return
        want_rp = dlg.wants_restore_point

        def work():
            notes = []
            if want_rp:
                try:
                    res = restore_point.create(actions[0].title if len(actions) == 1 else f"{len(actions)} cambios")
                    notes.append(res.message)
                    self.manager.journal.log(f"Punto de restauración: {res.message}",
                                             "info" if res.created else "warn")
                except Exception as exc:
                    notes.append(f"No se creó el punto de restauración: {_user_message(exc)}")
                    self.manager.journal.log(notes[-1], "warn")
            ok, failed = [], []
            for a in actions:
                try:
                    ok.append(self.manager.execute(a))
                except Exception as exc:
                    log.warning("Acción fallida %s: %s", a.title, exc)
                    failed.append((a, exc))
            return notes, ok, failed

        def done(result):
            notes, ok, failed = result
            self.changed.emit()
            lines = [*notes]
            if ok:
                lines.append(f"✔ {len(ok)} cambio{'s' if len(ok) != 1 else ''} aplicado{'s' if len(ok) != 1 else ''} y verificado{'s' if len(ok) != 1 else ''}.")
            for a, exc in failed:
                lines.append(f"✖ {_user_message(exc)}")
            if any(op.requires_reboot for op in ok):
                lines.append("Reinicia el equipo para que todos los cambios tengan efecto.")
            box = QMessageBox.warning if failed else QMessageBox.information
            box(parent, "Resultado", "\n\n".join(lines))
            if on_finished:
                on_finished(len(ok), len(failed))

        def error(exc):
            QMessageBox.critical(parent, "Error", _user_message(exc))

        self._busy(parent, "Aplicando cambios de forma segura…", work, done, error)

    # ----------------------------------------------------------- deshacer
    def undo(self, parent: QWidget, op_id: int) -> None:
        op = self.manager.journal.get(op_id)
        if op is None:
            return
        if QMessageBox.question(
            parent, "Deshacer cambio",
            f"¿Deshacer «{op.title}»?\n\nSe restaurará el estado que había antes de aplicarlo.",
        ) != QMessageBox.StandardButton.Yes:
            return
        self._do_undo(parent, op_id, force=False)

    def _do_undo(self, parent: QWidget, op_id: int, force: bool) -> None:
        def done(op):
            self.changed.emit()
            msg = f"«{op.title}» se ha deshecho y se ha comprobado que el valor original está restaurado."
            if op.requires_reboot:
                msg += "\n\nReinicia el equipo para que el cambio tenga efecto completo."
            QMessageBox.information(parent, "Deshecho", msg)

        def error(exc):
            self.changed.emit()
            if isinstance(exc, DriftError):
                ans = QMessageBox.warning(
                    parent, "El valor ha cambiado",
                    f"{exc}\n\nValor actual: {exc.current}\nValor que dejó esta aplicación: {exc.expected}\n\n"
                    "¿Restaurar igualmente el valor original?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if ans == QMessageBox.StandardButton.Yes:
                    self._do_undo(parent, op_id, force=True)
                return
            QMessageBox.warning(parent, "No se pudo deshacer", _user_message(exc))

        run_async(lambda: self.manager.undo(op_id, force=force), done, error)

    def undo_all(self, parent: QWidget) -> None:
        ops = self.manager.applied()
        if not ops:
            QMessageBox.information(parent, "Restaurar todo", "No hay cambios aplicados que deshacer.")
            return
        if QMessageBox.question(
            parent, "Restaurar todo",
            f"Se desharán {len(ops)} cambio{'s' if len(ops) != 1 else ''}, del más reciente al más antiguo.\n\n"
            "Los valores que hayan cambiado después (por otro programa) también se restaurarán al original.\n\n"
            "¿Continuar?",
        ) != QMessageBox.StandardButton.Yes:
            return

        def done(result):
            ok, errors = result
            self.changed.emit()
            lines = [f"✔ {len(ok)} cambio{'s' if len(ok) != 1 else ''} deshecho{'s' if len(ok) != 1 else ''}."]
            lines += [f"✖ {op.title}: {_user_message(exc)}" for op, exc in errors]
            if any(op.requires_reboot for op in ok):
                lines.append("Reinicia el equipo para completar la restauración.")
            (QMessageBox.warning if errors else QMessageBox.information)(parent, "Restaurar todo", "\n\n".join(lines))

        self._busy(parent, "Restaurando todos los cambios…", lambda: self.manager.undo_all(force=True), done,
                   lambda e: QMessageBox.critical(parent, "Error", _user_message(e)))

    # ------------------------------------------------- punto de restauración
    def create_restore_point(self, parent: QWidget) -> None:
        if not is_admin():
            QMessageBox.information(parent, "Punto de restauración",
                                    "Crear un punto de restauración requiere permisos de administrador.\n"
                                    "Usa «Reiniciar como admin» en el menú lateral.")
            return

        def done(res):
            self.manager.journal.log(f"Punto de restauración manual: {res.message}", "info" if res.created else "warn")
            self.changed.emit()
            (QMessageBox.information if res.created else QMessageBox.warning)(parent, "Punto de restauración", res.message)

        def error(exc):
            self.manager.journal.log(f"Punto de restauración manual falló: {exc}", "error")
            self.changed.emit()
            QMessageBox.warning(parent, "Punto de restauración", _user_message(exc))

        self._busy(parent, "Creando punto de restauración de Windows… (puede tardar hasta un minuto)",
                   lambda: restore_point.create("Manual"), done, error)

    def recover(self, parent: QWidget | None) -> None:
        if self.manager.expire_obsolete():
            self.changed.emit()
        msgs = self.manager.recover_pending()
        if msgs:
            self.changed.emit()
            QMessageBox.warning(parent, "Recuperación", "\n\n".join(msgs))


__all__ = ["SafetyBridge", "AdminRequired"]
