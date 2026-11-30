"""Gestor de seguridad: la única puerta para modificar el sistema."""
from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from app.core.safety import journal as J
from app.core.safety.actions import Action, action_from
from app.core.safety.journal import Journal, Operation
from app.core.safety.protected import ProtectedError
from app.utils.admin import is_admin

log = logging.getLogger(__name__)


class SafetyError(Exception):
    """Error con mensaje apto para mostrar al usuario."""


class AdminRequired(SafetyError):
    pass


class ActionFailed(SafetyError):
    pass


class DriftError(SafetyError):
    """El elemento cambió después de aplicarse (otro programa o el usuario).

    Deshacer sobrescribiría ese cambio externo, así que se pide confirmación (force=True).
    """

    def __init__(self, message: str, current: str, expected: str) -> None:
        super().__init__(message)
        self.current = current
        self.expected = expected


class SafetyManager:
    def __init__(self, journal_path: Path | None = None, backups_dir: Path | None = None,
                 admin_check: Callable[[], bool] = is_admin) -> None:
        from app.utils.paths import backups_dir as default_backups
        from app.utils.paths import data_dir

        from app.core.safety.action_types import load_all

        load_all()  # para poder deshacer/recuperar cualquier tipo de cambio desde el arranque
        self.journal = Journal(journal_path or data_dir() / "journal.db")
        self.backups_dir = Path(backups_dir or default_backups())
        self._is_admin = admin_check

    # -------------------------------------------------------------- aplicar
    def execute(self, action: Action) -> Operation:
        title = action.title
        try:
            action.check()
        except ProtectedError as exc:
            self.journal.log(f"Bloqueado por protección: {title}. {exc}", "warn")
            raise
        if action.requires_admin and not self._is_admin():
            raise AdminRequired(f"«{title}» necesita permisos de administrador.")

        before = action.capture()
        try:
            backup_file = action.backup(self.backups_dir)
        except Exception as exc:  # la copia .reg es adicional; el estado anterior ya está guardado
            log.warning("Copia de seguridad adicional fallida para %s: %s", title, exc)
            backup_file = None

        op_id = self.journal.create(action.action_type, title, action.category, action.params,
                                    before, action.requires_reboot, backup_file)
        self.journal.log(f"Aplicando: {title}", op_id=op_id)
        try:
            action.apply()
            if not action.verify():
                raise ActionFailed("el cambio no se reflejó en el sistema al comprobarlo")
        except Exception as exc:
            reason = str(exc) or exc.__class__.__name__
            self._rollback(action, op_id, before, reason)
            raise ActionFailed(f"No se pudo aplicar «{title}»: {reason}. No se ha dejado ningún cambio a medias.") from exc

        after = action.capture()
        self.journal.update(op_id, status=J.APPLIED, after=after)
        self.journal.log(f"Aplicado y verificado: {title}"
                         + (" (requiere reiniciar)" if action.requires_reboot else ""), op_id=op_id)
        return self.journal.get(op_id)  # type: ignore[return-value]

    def _rollback(self, action: Action, op_id: int, before, reason: str) -> None:
        try:
            if not action.is_restored(before):
                action.undo(before)
            if action.is_restored(before):
                self.journal.update(op_id, status=J.ROLLED_BACK, error=reason)
                self.journal.log(f"Falló «{action.title}» ({reason}); se revirtió automáticamente.", "warn", op_id)
                return
            raise RuntimeError("el estado no coincide tras revertir")
        except Exception as exc:
            self.journal.update(op_id, status=J.UNDO_FAILED, error=f"{reason}; reversión: {exc}")
            self.journal.log(f"Falló «{action.title}» y NO se pudo revertir: {exc}", "error", op_id)

    # -------------------------------------------------------------- deshacer
    def undo(self, op_id: int, force: bool = False) -> Operation:
        op = self.journal.get(op_id)
        if op is None:
            raise SafetyError(f"No existe la operación {op_id}.")
        if not op.can_undo:
            raise SafetyError(f"«{op.title}» no se puede deshacer (estado: {op.status_text}).")
        action = action_from(op.action_type, op.params)
        if action.requires_admin and not self._is_admin():
            raise AdminRequired(f"Deshacer «{op.title}» necesita permisos de administrador.")

        if action.obsolete():
            self.journal.update(op_id, status=J.UNDONE, undone=True,
                                error="ya no aplicaba: el elemento afectado dejó de existir")
            self.journal.log(f"«{op.title}» ya no tenía efecto (el proceso se cerró); marcado como deshecho.",
                             op_id=op_id)
            return self.journal.get(op_id)  # type: ignore[return-value]

        if op.after is not None and not force:
            current = action.capture()
            if current != op.after:
                raise DriftError(
                    f"«{op.title}» se ha modificado después de aplicarlo (por otro programa o a mano). "
                    "Deshacerlo sobrescribirá ese cambio.",
                    action.describe_state(current), action.describe_state(op.after),
                )
        try:
            action.undo(op.before)
            if not action.is_restored(op.before):
                raise RuntimeError("el estado no coincide con el original al comprobarlo")
        except Exception as exc:
            self.journal.update(op_id, status=J.UNDO_FAILED, error=str(exc))
            self.journal.log(f"No se pudo deshacer «{op.title}»: {exc}", "error", op_id)
            raise ActionFailed(f"No se pudo deshacer «{op.title}»: {exc}") from exc

        self.journal.update(op_id, status=J.UNDONE, undone=True)
        self.journal.log(f"Deshecho: {op.title}" + (" (requiere reiniciar)" if op.requires_reboot else ""),
                         op_id=op_id)
        return self.journal.get(op_id)  # type: ignore[return-value]

    def undo_all(self, force: bool = False) -> tuple[list[Operation], list[tuple[Operation, Exception]]]:
        """Deshace todas las operaciones aplicadas, de la más reciente a la más antigua."""
        done, errors = [], []
        for op in self.journal.list((J.APPLIED, J.UNDO_FAILED)):
            try:
                done.append(self.undo(op.id, force=force))
            except Exception as exc:
                errors.append((op, exc))
        self.journal.log(f"Restaurar todo: {len(done)} deshechos, {len(errors)} con error",
                         "warn" if errors else "info")
        return done, errors

    # -------------------------------------------------------- recuperación
    def recover_pending(self) -> list[str]:
        """Revisa operaciones que quedaron a medias (cierre inesperado) y las revierte."""
        messages = []
        for op in self.journal.list((J.PENDING,)):
            try:
                action = action_from(op.action_type, op.params)
                if action.requires_admin and not self._is_admin():
                    messages.append(f"«{op.title}» quedó a medias; abre la aplicación como administrador para revisarlo.")
                    continue
                if not action.is_restored(op.before):
                    action.undo(op.before)
                if action.is_restored(op.before):
                    self.journal.update(op.id, status=J.ROLLED_BACK, error="interrumpido (cierre inesperado)")
                    msg = f"«{op.title}» se interrumpió en la última sesión y se ha revertido."
                    self.journal.log(msg, "warn", op.id)
                else:
                    raise RuntimeError("el estado no coincide tras revertir")
            except Exception as exc:
                self.journal.update(op.id, status=J.UNDO_FAILED, error=f"recuperación: {exc}")
                msg = f"«{op.title}» se interrumpió y no se pudo revertir automáticamente: {exc}"
                self.journal.log(msg, "error", op.id)
            messages.append(msg)
        return messages

    # ----------------------------------------------------------- consultas
    def applied(self) -> list[Operation]:
        return self.journal.list((J.APPLIED, J.UNDO_FAILED))

    def history(self, limit: int = 500) -> list[Operation]:
        return self.journal.list(limit=limit)

    def expire_obsolete(self) -> int:
        """Marca como deshechas las operaciones que ya no tienen efecto (procesos cerrados)."""
        n = 0
        for op in self.journal.list((J.APPLIED,)):
            try:
                if action_from(op.action_type, op.params).obsolete():
                    self.journal.update(op.id, status=J.UNDONE, undone=True,
                                        error="ya no aplicaba: el elemento afectado dejó de existir")
                    n += 1
            except Exception:
                continue
        if n:
            self.journal.log(f"{n} cambio(s) temporales dejaron de tener efecto (los procesos se cerraron).")
        return n

    def reboot_pending(self) -> bool:
        """Hay cambios que no tendrán efecto completo hasta reiniciar."""
        return any(op.requires_reboot for op in self.journal.list((J.APPLIED,), limit=200))
