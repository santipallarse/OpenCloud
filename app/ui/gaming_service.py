"""Servicio de gaming: detecta juegos en ejecución, graba partidas y gestiona el modo gaming."""
from __future__ import annotations

import logging
import time

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMessageBox, QWidget

from app.core.gaming import tweaks as T
from app.core.gaming.library import SRC_DETECTED, CandidateDetector, Game, GameLibrary
from app.core.gaming.profiles import ProfileStore
from app.core.gaming.recorder import Recorder, SessionStore
from app.core.gaming.session import GamingSession, SessionReport
from app.core.monitor.models import Snapshot
from app.ui.dialogs import ConfirmActionsDialog
from app.ui.tasks import run_async
from app.utils.admin import is_admin
from app.utils.paths import data_dir

log = logging.getLogger(__name__)


class GamingService(QObject):
    changed = Signal()                 # biblioteca, perfil o sesión cambiaron
    running_changed = Signal(object)   # Game | None
    session_saved = Signal(int)
    notify = Signal(str, str)          # título, mensaje (para avisos no bloqueantes)

    def __init__(self, ctx, base_dir=None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        base = base_dir or data_dir()
        self.ctx = ctx
        self.library = GameLibrary(base / "games.json")
        self.profiles = ProfileStore(base / "game_profiles.json")
        self.session = GamingSession(ctx.safety.manager, base / "gaming_session.json")
        self.store = SessionStore(base / "sessions.db")
        self.recorder = Recorder()
        self.candidates = CandidateDetector()
        self.running: Game | None = None
        self.running_pids: set[int] = set()
        self.running_since: float | None = None
        self._busy = False
        self._last_procs = None
        self._gpus: list | None = None
        self.presentmon = None          # ruta verificada de PresentMon (None si no hay)
        self.fps_capture = None
        self.fps_now = None             # FpsStats de los últimos 2 s
        ctx.monitor.updated.connect(self._on_snapshot)

    # --------------------------------------------------------------- inicio
    def startup(self) -> None:
        run_async(self.library.scan, lambda _: self.changed.emit(), lambda e: log.warning("Escaneo de juegos: %s", e))
        if self.presentmon is None:
            from app.core.gaming.fps import find_presentmon

            def found(path):
                self.presentmon = path
                log.info("PresentMon: %s", path or "no disponible")
                self.changed.emit()
                if path and self.running is not None and self.fps_capture is None:
                    self._start_fps()

            run_async(find_presentmon, found, lambda e: log.warning("PresentMon: %s", e))
        if self.session.active:
            def done(rep: SessionReport | None):
                self.ctx.safety.changed.emit()
                self.changed.emit()
                if rep:
                    self.notify.emit("Modo gaming", "La última sesión de modo gaming no se cerró bien (la aplicación "
                                     f"se cerró durante la partida). Se han revertido {len(rep.reverted)} ajuste(s).")
            run_async(self.session.recover, done, lambda e: log.error("Recuperación de sesión: %s", e))

    # ------------------------------------------------------------ muestreo
    def _on_snapshot(self, snap: Snapshot) -> None:
        procs_changed = snap.processes is not self._last_procs
        self._last_procs = snap.processes
        if procs_changed and snap.processes:
            found = self.library.running(list(snap.processes))
            if found and (self.running is None or found[0].id != self.running.id):
                self._game_started(found[0], set(found[1]))
            elif found:
                self.running_pids = set(found[1])
            elif self.running is not None:
                self._game_stopped()
            if self.running is None:
                cand = self.candidates.update(snap.timestamp, list(snap.processes), snap.gpu_procs,
                                              snap.foreground_pid, self.library.games)
                if cand is not None:
                    g = self.library.add_exe(cand.exe, SRC_DETECTED)
                    self.changed.emit()
                    self.notify.emit("Juego detectado", f"Se ha añadido «{g.name}» a tu biblioteca: estaba usando "
                                     "mucho la gráfica en primer plano. Desde ahora se grabarán sus partidas.")
        if self.running is not None:
            frames = None
            if self.fps_capture is not None:
                self.fps_now = self.fps_capture.current(2.0)
                frames = self.fps_capture.drain()
            self.recorder.add(snap, self.running_pids, self.session.active,
                              self.session.state.get("tweaks", []) if self.session.state else [],
                              fps=self.fps_now.fps_avg if self.fps_now else None, frames=frames)

    # ------------------------------------------------------------------ FPS
    @property
    def fps_status(self) -> str:
        if self.presentmon is None:
            return "FPS no disponibles: falta PresentMon (carpeta tools\\presentmon)."
        if self.running is None:
            return ""
        if self.fps_capture is not None and self.fps_capture.error:
            return f"PresentMon: {self.fps_capture.error}"
        if self.fps_capture is not None and self.fps_capture.no_data:
            return ("No llegan FPS: el juego no está dibujando fotogramas. Lo normal es que esté en pausa porque su "
                    "ventana no está en primer plano (muchos juegos se pausan al cambiar a otra ventana). Vuelve al "
                    "juego y se medirán. Si sigue sin datos jugando, abre esta aplicación como administrador.")
        return ""

    def _main_game_pid(self) -> int | None:
        snap = self.ctx.monitor.latest
        if not self.running_pids:
            return None
        if snap:
            procs = {p.pid: p for p in snap.processes}
            return max(self.running_pids, key=lambda pid: ((snap.gpu_procs.get(pid).util_percent
                                                             if snap.gpu_procs.get(pid) else 0),
                                                            procs[pid].private_bytes if pid in procs else 0))
        return next(iter(self.running_pids))

    def _start_fps(self) -> None:
        from app.core.gaming.fps import FpsCapture

        pid = self._main_game_pid()
        if self.presentmon is None or pid is None:
            return
        self.fps_capture = FpsCapture(self.presentmon)
        self.fps_capture.start(pid)
        self.fps_now = None

    def _stop_fps(self) -> None:
        cap, self.fps_capture, self.fps_now = self.fps_capture, None, None
        if cap is not None:
            run_async(cap.stop, None, lambda e: log.warning("Parar PresentMon: %s", e))

    def shutdown(self) -> None:
        """Al cerrar la aplicación: parar PresentMon y guardar la partida en curso."""
        if self.running is not None:
            self._game_stopped()
        if self.fps_capture is not None:
            self.fps_capture.stop()
            self.fps_capture = None

    def _game_started(self, game: Game, pids: set[int]) -> None:
        if self.running is not None:
            self._game_stopped()
        self.running, self.running_pids, self.running_since = game, pids, time.time()
        self.recorder.begin(game.id, game.name)
        self._start_fps()
        self.ctx.safety.manager.journal.log(f"Juego detectado en ejecución: {game.name} (grabando la partida"
                                            + (" con FPS)" if self.fps_capture else ")"))
        self.running_changed.emit(game)
        prof = self.profiles.get(game.id)
        if prof.auto and not self.session.active and not self._busy:
            self._start(game, interactive=None)

    def _game_stopped(self) -> None:
        game = self.running
        if self.fps_capture is not None:
            # Últimos fotogramas antes de cerrar la grabación
            self.recorder.frames.extend(self.fps_capture.drain())
        self._stop_fps()
        self.running, self.running_pids, self.running_since = None, set(), None
        result = self.recorder.finish()
        if result:
            sid = self.store.save(result)
            self.ctx.safety.manager.journal.log(f"Partida grabada: {result['game_name']} "
                                                f"({(result['ended'] - result['started']) / 60:.0f} min)")
            self.session_saved.emit(sid)
        self.running_changed.emit(None)
        if game and self.session.active and self.session.game_id == game.id and not self._busy:
            self._stop(interactive=None, reason=f"{game.name} se ha cerrado")

    # ----------------------------------------------------------- acciones
    def tweak_context(self, game: Game | None) -> dict:
        snap = self.ctx.monitor.latest
        procs = list(snap.processes) if snap else []
        groups = self.ctx.processes.groups if self.ctx.processes else []
        game_pids = set(game.running_pids(procs)) if game else set()
        return {"gpus": self.gpus(),
                "background_candidates": T.background_candidates(procs, groups, game_pids)}

    def gpus(self) -> list:
        """Gráficas del equipo (no depende de que el monitor ya tenga una muestra)."""
        if self._gpus is None:
            from app.core.monitor.dxgi import list_adapters

            self._gpus = list_adapters()
        return self._gpus

    def session_actions(self, game: Game) -> tuple[list, list[str]]:
        prof = self.profiles.get(game.id)
        ctx = self.tweak_context(game)
        actions, ids = [], []
        for t in T.TWEAKS:
            if t.scope != T.SESSION or not prof.enabled(t.id):
                continue
            acts = t.build(game, ctx)
            if acts:
                actions += acts
                ids.append(t.id)
        return actions, ids

    def start_session(self, parent: QWidget, game: Game) -> None:
        self._start(game, interactive=parent)

    def _start(self, game: Game, interactive: QWidget | None) -> None:
        if self.session.active:
            return
        actions, ids = self.session_actions(game)
        if interactive is not None:
            if not actions:
                QMessageBox.information(interactive, "Modo gaming",
                                        "Los ajustes de partida de este perfil ya están aplicados o no hay nada que "
                                        "cambiar ahora. La partida se grabará igualmente.")
            else:
                dlg = ConfirmActionsDialog(actions, admin=is_admin(), parent=interactive,
                                           title=f"Modo gaming · {game.name}")
                dlg.restore_point.setChecked(False)
                dlg.restore_point.setVisible(False)  # ajustes temporales de sesión: no hace falta
                if dlg.exec() != ConfirmActionsDialog.DialogCode.Accepted:
                    return
        self._busy = True

        def done(rep: SessionReport):
            self._busy = False
            self.ctx.safety.changed.emit()
            self.changed.emit()
            msg = (f"Modo gaming activo para {game.name}: {len(rep.applied)} ajuste(s) aplicados. Se revertirán "
                   "al cerrar el juego o al desactivarlo.")
            if rep.failed:
                msg += "\n\nNo se pudieron aplicar:\n• " + "\n• ".join(rep.failed)
            self.notify.emit("Modo gaming", msg)

        def error(exc):
            self._busy = False
            self.notify.emit("Modo gaming", f"No se pudo activar: {exc}")

        run_async(lambda: self.session.start(game.id, game.name, actions, ids), done, error)

    def stop_session(self, parent: QWidget | None = None) -> None:
        self._stop(interactive=parent, reason="desactivado a mano")

    def _stop(self, interactive: QWidget | None, reason: str) -> None:
        if not self.session.active:
            return
        self._busy = True

        def done(rep: SessionReport):
            self._busy = False
            self.ctx.safety.changed.emit()
            self.changed.emit()
            msg = f"Modo gaming desactivado ({reason}): {len(rep.reverted)} ajuste(s) revertido(s)."
            if rep.kept:
                msg += ("\n\nNo se revirtieron porque se cambiaron durante la partida (se respeta tu cambio):\n• "
                        + "\n• ".join(rep.kept))
            if rep.failed:
                msg += "\n\nCon error (revísalos en el Historial):\n• " + "\n• ".join(rep.failed)
            self.notify.emit("Modo gaming", msg)

        def error(exc):
            self._busy = False
            self.notify.emit("Modo gaming", f"Error al desactivar: {exc}. Revisa el Historial.")

        run_async(self.session.stop, done, error)

    def persistent_actions(self, game: Game) -> list:
        prof = self.profiles.get(game.id)
        ctx = self.tweak_context(game)
        acts = []
        for t in T.TWEAKS:
            if t.scope == T.PERSISTENT and prof.enabled(t.id):
                if t.requires_admin and not is_admin():
                    continue
                acts += t.build(game, ctx)
        return acts
