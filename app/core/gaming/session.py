"""Sesión de modo gaming: aplica los ajustes «durante la partida» y los revierte al terminar.

El estado se guarda en disco: si la aplicación se cierra de golpe durante una
sesión, al volver a abrirla se revierten los cambios que quedaron aplicados.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

from app.core.safety.actions import Action
from app.core.safety.manager import DriftError, SafetyManager

log = logging.getLogger(__name__)


@dataclass
class SessionReport:
    applied: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    reverted: list[str] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)     # no revertidos porque el usuario los cambió después


class GamingSession:
    def __init__(self, manager: SafetyManager, state_path: Path) -> None:
        self.manager = manager
        self.state_path = Path(state_path)
        self.state: dict | None = self._load()

    @property
    def active(self) -> bool:
        return self.state is not None

    @property
    def game_id(self) -> str | None:
        return self.state.get("game_id") if self.state else None

    def _load(self) -> dict | None:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _save(self) -> None:
        if self.state is None:
            try:
                self.state_path.unlink()
            except FileNotFoundError:
                pass
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state), encoding="utf-8")
        tmp.replace(self.state_path)

    def start(self, game_id: str, game_name: str, actions: list[Action], tweak_ids: list[str]) -> SessionReport:
        if self.active:
            raise RuntimeError("Ya hay una sesión de modo gaming activa.")
        report = SessionReport()
        self.state = {"game_id": game_id, "game_name": game_name, "started": time.time(),
                      "tweaks": tweak_ids, "op_ids": []}
        self._save()  # antes de aplicar nada: si se cae a mitad, se sabe qué revertir
        for a in actions:
            try:
                op = self.manager.execute(a)
                self.state["op_ids"].append(op.id)
                self._save()
                report.applied.append(a.title)
            except Exception as exc:
                report.failed.append(f"{a.title}: {exc}")
        self.manager.journal.log(f"Modo gaming activado para {game_name}: {len(report.applied)} ajuste(s)"
                                 + (f", {len(report.failed)} fallido(s)" if report.failed else ""))
        return report

    def stop(self) -> SessionReport:
        report = SessionReport()
        if not self.active:
            return report
        for op_id in reversed(self.state.get("op_ids", [])):
            op = self.manager.journal.get(op_id)
            if op is None or not op.can_undo:
                continue
            try:
                self.manager.undo(op_id)
                report.reverted.append(op.title)
            except DriftError:
                # Lo cambió el usuario (u otro programa) durante la partida: se respeta su elección
                report.kept.append(op.title)
                self.manager.journal.log(f"No se revirtió «{op.title}»: se cambió durante la partida.", "warn", op_id)
            except Exception as exc:
                report.failed.append(f"{op.title}: {exc}")
        name = self.state.get("game_name", "")
        self.manager.journal.log(f"Modo gaming desactivado ({name}): {len(report.reverted)} ajuste(s) revertido(s)")
        self.state = None
        self._save()
        return report

    def recover(self) -> SessionReport | None:
        """Llamar al iniciar la aplicación: revierte una sesión que quedó abierta."""
        if not self.active:
            return None
        log.warning("Sesión de modo gaming sin cerrar: revirtiendo")
        return self.stop()
