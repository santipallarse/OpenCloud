"""Página de Modo Gaming: biblioteca, perfiles, ajustes, Fortnite y partidas grabadas."""
from __future__ import annotations

import os
import time
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.gaming import fortnite as F
from app.core.gaming import tweaks as T
from app.core.gaming.library import SRC_DETECTED, SRC_MANUAL, Game
from app.core.gaming.recorder import compare
from app.ui.format import fmt_bytes
from app.ui.pages.base import BasePage, Card
from app.ui.theme import C
from app.ui.widgets import CellCheckBox, LiveChart, StatRow
from app.utils.admin import is_admin


def _num(v: float | None, unit: str = "", d: int = 0) -> str:
    if v is None:
        return "—"
    return f"{v:.{d}f}".replace(".", ",") + (f" {unit}" if unit else "")


class StatusCard(Card):
    def __init__(self, page: "GamingPage") -> None:
        super().__init__("Ahora", "gaming", C.ACCENT)
        self.page = page
        top = QHBoxLayout()
        col = QVBoxLayout()
        self.title = QLabel("Ningún juego en ejecución")
        self.title.setStyleSheet("font-size: 14pt; font-weight: 600;")
        self.sub = QLabel("")
        self.sub.setObjectName("Muted")
        self.sub.setWordWrap(True)
        col.addWidget(self.title)
        col.addWidget(self.sub)
        top.addLayout(col, 1)
        self.btn = QPushButton("Activar modo gaming")
        self.btn.setObjectName("Primary")
        self.btn.clicked.connect(page.toggle_session)
        top.addWidget(self.btn, 0, Qt.AlignmentFlag.AlignTop)
        self.body.addLayout(top)
        stats = QHBoxLayout()
        stats.setSpacing(24)
        self.stats: dict[str, StatRow] = {}
        for k in ("FPS", "1 % más lento", "CPU", "Gráfica", "Temp. gráfica", "RAM", "Memoria del juego"):
            r = StatRow(k)
            self.stats[k] = r
            stats.addWidget(r)
        self.body.addLayout(stats)
        self.chart = LiveChart(C.GPU, seconds=120, height=60)
        self.chart.setToolTip("Uso de la gráfica (últimos 2 minutos)")
        self.body.addWidget(self.chart)


class GamingPage(BasePage):
    def __init__(self, ctx) -> None:
        super().__init__("Modo Gaming",
                         "Ajustes seguros por juego, que se activan uno a uno, y partidas grabadas para comparar con datos "
                         "reales.")
        self.ctx = ctx
        self.svc = ctx.gaming
        self.selected: Game | None = None
        self.visible_now = False

        self.status = StatusCard(self)
        self.content.addWidget(self.status)

        # --- Biblioteca + perfil
        row = QHBoxLayout()
        row.setSpacing(16)
        lib = Card("Tus juegos", "gaming", C.ACCENT)
        self.games = QListWidget()
        self.games.setStyleSheet(f"QListWidget {{ background: transparent; border: none; }}"
                                 f"QListWidget::item {{ padding: 8px; border-radius: 6px; }}"
                                 f"QListWidget::item:selected {{ background: {C.ACCENT_SOFT}; color: {C.TEXT}; }}")
        self.games.setMinimumHeight(220)
        self.games.currentItemChanged.connect(self._select)
        lib.body.addWidget(self.games)
        self.lib_empty = QLabel("No se ha detectado ningún juego todavía. Añádelo a mano o juega un rato: los juegos "
                                "que usan mucho la gráfica se detectan solos.")
        self.lib_empty.setObjectName("Muted")
        self.lib_empty.setWordWrap(True)
        lib.body.addWidget(self.lib_empty)
        b = QHBoxLayout()
        add = QPushButton("Añadir juego…")
        add.clicked.connect(self._add_game)
        self.btn_remove = QPushButton("Quitar")
        self.btn_remove.clicked.connect(self._remove_game)
        rescan = QPushButton("Buscar de nuevo")
        rescan.clicked.connect(lambda: self.svc.startup())
        b.addWidget(add)
        b.addWidget(self.btn_remove)
        b.addWidget(rescan)
        b.addStretch(1)
        lib.body.addLayout(b)
        row.addWidget(lib, 2)

        self.profile = Card("Perfil del juego", "analysis", C.ACCENT)
        self.prof_title = QLabel("Selecciona un juego")
        self.prof_title.setStyleSheet("font-size: 12pt; font-weight: 600;")
        self.prof_path = QLabel("")
        self.prof_path.setObjectName("Small")
        self.prof_path.setWordWrap(True)
        self.prof_warn = QLabel("")
        self.prof_warn.setWordWrap(True)
        self.prof_warn.setStyleSheet(f"color: {C.WARN};")
        self.profile.body.addWidget(self.prof_title)
        self.profile.body.addWidget(self.prof_path)
        self.profile.body.addWidget(self.prof_warn)
        self.tweak_box = QVBoxLayout()
        self.tweak_box.setSpacing(8)
        self.profile.body.addLayout(self.tweak_box)
        self.auto = QCheckBox("Activar el modo gaming automáticamente al abrir este juego")
        self.auto.toggled.connect(self._toggle_auto)
        self.profile.body.addWidget(self.auto)
        pb = QHBoxLayout()
        self.btn_persist = QPushButton("Aplicar ajustes permanentes")
        self.btn_persist.clicked.connect(self._apply_persistent)
        pb.addWidget(self.btn_persist)
        pb.addStretch(1)
        self.profile.body.addLayout(pb)
        self.profile.body.addStretch(1)
        row.addWidget(self.profile, 3)
        holder = QWidget()
        holder.setLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        self.content.addWidget(holder)

        # --- Fortnite
        self.fn_card = Card("Fortnite · ajustes de vídeo", "gaming", C.GPU)
        self.fn_info = QLabel("")
        self.fn_info.setObjectName("Muted")
        self.fn_info.setWordWrap(True)
        self.fn_card.body.addWidget(self.fn_info)
        self.fn_table = QTableWidget(0, 4)
        self.fn_table.setHorizontalHeaderLabels(["Ajuste", "Ahora", "Recomendado", "Por qué"])
        self._setup_table(self.fn_table, stretch=3)
        self.fn_card.body.addWidget(self.fn_table)
        self.btn_fn = QPushButton("Aplicar los recomendados")
        self.btn_fn.setObjectName("Primary")
        self.btn_fn.clicked.connect(self._apply_fortnite)
        self.fn_card.body.addWidget(self.btn_fn, 0, Qt.AlignmentFlag.AlignLeft)
        self.content.addWidget(self.fn_card)

        # --- Partidas
        self.sess_card = Card("Partidas grabadas", "history", C.OK)
        note = QLabel("Cada vez que juegas a un juego de tu biblioteca se graba la partida (más de 1 minuto), con o sin "
                      "modo gaming, incluidos los FPS medidos con PresentMon. Marca dos y pulsa «Comparar» para ver la "
                      "diferencia con datos medidos.")
        note.setObjectName("Muted")
        note.setWordWrap(True)
        self.sess_card.body.addWidget(note)
        self.sess = QTableWidget(0, 10)
        self.sess.setHorizontalHeaderLabels(["", "Fecha", "Juego", "Duración", "Modo gaming", "FPS medios",
                                             "1 % más lento", "CPU media", "Gráfica media", "Temp. gráfica máx."])
        self._setup_table(self.sess, stretch=2)
        self.sess.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.sess.setColumnWidth(0, 34)
        self.sess_card.body.addWidget(self.sess)
        self.sess_empty = QLabel("Aún no hay partidas grabadas.")
        self.sess_empty.setObjectName("Muted")
        self.sess_card.body.addWidget(self.sess_empty)
        sb = QHBoxLayout()
        self.btn_cmp = QPushButton("Comparar")
        self.btn_cmp.setObjectName("Primary")
        self.btn_cmp.clicked.connect(self._compare)
        self.btn_del = QPushButton("Eliminar marcadas")
        self.btn_del.clicked.connect(self._delete_sessions)
        sb.addWidget(self.btn_cmp)
        sb.addWidget(self.btn_del)
        sb.addStretch(1)
        self.sess_card.body.addLayout(sb)
        self.content.addWidget(self.sess_card)
        self.content.addStretch(1)

        self.svc.changed.connect(self.refresh)
        self.svc.running_changed.connect(lambda _: self._render_status())
        self.svc.session_saved.connect(lambda _: self._render_sessions())
        self.svc.notify.connect(self._notify)
        ctx.monitor.updated.connect(self._on_snapshot)
        ctx.safety.changed.connect(self._render_profile)

    # ------------------------------------------------------------ utilidades
    @staticmethod
    def _setup_table(t: QTableWidget, stretch: int) -> None:
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        t.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        t.setShowGrid(False)
        t.setAlternatingRowColors(True)
        t.setWordWrap(True)
        t.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        t.verticalHeader().setDefaultSectionSize(32)
        hh = t.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for c in range(t.columnCount()):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch if c == stretch
                                    else QHeaderView.ResizeMode.ResizeToContents)

    @staticmethod
    def _item(t: QTableWidget, r: int, c: int, text: str, color: str | None = None) -> QTableWidgetItem:
        it = QTableWidgetItem(text)
        if color:
            it.setForeground(QColor(color))
        t.setItem(r, c, it)
        return it

    def _notify(self, title: str, msg: str) -> None:
        if self.window() and self.window().isVisible():
            QMessageBox.information(self.window(), title, msg)

    # --------------------------------------------------------------- eventos
    def on_show(self) -> None:
        self.visible_now = True
        self.refresh()

    def on_hide(self) -> None:
        self.visible_now = False

    def refresh(self) -> None:
        self._render_library()
        self._render_status()
        self._render_sessions()

    def _on_snapshot(self, snap) -> None:
        if self.visible_now:
            self._render_live(snap)

    # ---------------------------------------------------------------- estado
    def _render_status(self) -> None:
        s = self.status
        g = self.svc.running
        active = self.svc.session.active
        if g:
            mins = (time.time() - (self.svc.running_since or time.time())) / 60
            s.title.setText(f"Jugando a {g.name}")
            warn = self.svc.fps_status
            s.sub.setText(f"Desde hace {mins:.0f} min · grabando la partida · modo gaming "
                          + ("ACTIVO" if active else "desactivado") + (f"\n{warn}" if warn else ""))
        else:
            s.title.setText("Ningún juego en ejecución")
            s.sub.setText("Al abrir un juego de tu biblioteca se grabará la partida automáticamente."
                          + (f" Modo gaming ACTIVO para {self.svc.session.state.get('game_name')}." if active else ""))
        s.btn.setText("Desactivar modo gaming" if active else "Activar modo gaming")
        target = g or self.selected
        s.btn.setEnabled(active or target is not None)
        s.btn.setToolTip("" if (active or target) else "Selecciona un juego de la lista")

    def _render_live(self, snap) -> None:
        dgpu = next((x for x in snap.gpus if not x.integrated), snap.gpus[0] if snap.gpus else None)
        s = self.status
        fps = self.svc.fps_now if self.svc.running else None
        s.stats["FPS"].set(_num(fps.fps_avg if fps else None),
                           "Fotogramas por segundo (últimos 2 s), medidos con PresentMon")
        s.stats["1 % más lento"].set(_num(fps.fps_1low if fps else None),
                                     "FPS del 1 % de fotogramas más lentos: si es muy bajo frente a la media, hay tirones")
        s.stats["CPU"].set(_num(snap.cpu.percent, "%"))
        s.stats["Gráfica"].set(_num(dgpu.util_percent if dgpu else None, "%"))
        s.stats["Temp. gráfica"].set(_num(dgpu.temp_c if dgpu else None, "°C"))
        s.stats["RAM"].set(_num(snap.memory.percent, "%"))
        game_ws = sum(p.working_set for p in snap.processes if p.pid in self.svc.running_pids)
        s.stats["Memoria del juego"].set(fmt_bytes(game_ws) if self.svc.running else "—")
        hist = list(self.ctx.monitor.history)
        s.chart.set_values([next((x.util_percent or 0 for x in h.gpus if not x.integrated), 0) for h in hist])
        if self.svc.running:
            self._render_status()

    def toggle_session(self) -> None:
        if self.svc.session.active:
            self.svc.stop_session(self)
            return
        game = self.svc.running or self.selected
        if game:
            self.svc.start_session(self, game)

    # ------------------------------------------------------------ biblioteca
    def _render_library(self) -> None:
        games = self.svc.library.games
        current = self.selected.id if self.selected else None
        self.games.blockSignals(True)
        self.games.clear()
        for g in games:
            it = QListWidgetItem(f"{g.name}\n{g.source}")
            it.setData(Qt.ItemDataRole.UserRole, g.id)
            it.setToolTip(g.exe or g.install_dir or "")
            self.games.addItem(it)
            if g.id == current:
                self.games.setCurrentItem(it)
        self.games.blockSignals(False)
        self.lib_empty.setVisible(not games)
        if games and self.games.currentItem() is None:
            self.games.setCurrentRow(0)
        else:
            self._render_profile()

    def _select(self, item, _prev=None) -> None:
        self.selected = self.svc.library.get(item.data(Qt.ItemDataRole.UserRole)) if item else None
        self._render_profile()
        self._render_status()

    def _add_game(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Elige el ejecutable del juego", os.path.expanduser("~"),
                                              "Programas (*.exe)")
        if path:
            g = self.svc.library.add_exe(path, SRC_MANUAL)
            self.selected = g
            self._render_library()

    def _remove_game(self) -> None:
        if not self.selected:
            return
        if self.selected.source not in (SRC_MANUAL, SRC_DETECTED):
            QMessageBox.information(self, "Quitar juego", "Este juego se detecta desde su lanzador. Para quitarlo "
                                    "de la lista, desinstálalo desde ese lanzador.")
            return
        if QMessageBox.question(self, "Quitar juego", f"¿Quitar «{self.selected.name}» de la lista? No se borra "
                                "nada del disco.") == QMessageBox.StandardButton.Yes:
            self.svc.library.remove(self.selected.id)
            self.selected = None
            self._render_library()

    # ---------------------------------------------------------------- perfil
    def _render_profile(self) -> None:
        while self.tweak_box.count():
            w = self.tweak_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        g = self.selected
        self.btn_remove.setEnabled(g is not None)
        self.auto.setEnabled(g is not None)
        self.btn_persist.setEnabled(g is not None)
        show_fn = bool(g and g.is_fortnite) or F.settings_path().is_file()
        self.fn_card.setVisible(show_fn)
        if show_fn:
            self._render_fortnite()
        if g is None:
            self.prof_title.setText("Selecciona un juego")
            self.prof_path.setText("")
            self.prof_warn.setText("")
            return
        prof = self.svc.profiles.get(g.id)
        self.prof_title.setText(g.name)
        self.prof_path.setText(f"{g.source} · {g.exe or g.install_dir or 'ruta desconocida'}")
        warns = []
        if g.in_onedrive:
            warns.append("El juego está dentro de OneDrive. Si OneDrive sincroniza o libera espacio de esos archivos "
                         "(«solo en línea»), puede haber tirones o cargas lentas. Lo recomendable es moverlo a una "
                         "carpeta fuera de OneDrive (por ejemplo C:\\Juegos).")
        self.prof_warn.setText("\n".join(warns))
        self.prof_warn.setVisible(bool(warns))
        self.auto.blockSignals(True)
        self.auto.setChecked(prof.auto)
        self.auto.blockSignals(False)
        ctx = self.svc.tweak_context(g)
        for t in T.TWEAKS:
            self.tweak_box.addWidget(self._tweak_row(t, g, prof, ctx))

    def _tweak_row(self, t: T.Tweak, g: Game, prof, ctx) -> QWidget:
        box = QFrame()
        box.setStyleSheet(f"QFrame#TweakRow {{ background: {C.BG}; border-radius: 8px; }}")
        box.setObjectName("TweakRow")
        v = QVBoxLayout(box)
        v.setContentsMargins(12, 8, 12, 8)
        v.setSpacing(2)
        top = QHBoxLayout()
        cb = QCheckBox(t.name)
        cb.setStyleSheet(f"color: {C.TEXT}; font-weight: 600;")
        cb.setChecked(prof.enabled(t.id))
        try:
            st = t.state(g, ctx)
        except Exception as exc:
            st = T.TweakState(None, False, f"No se pudo comprobar: {exc}")
        cb.setEnabled(st.available)
        cb.toggled.connect(lambda on, tid=t.id: self._toggle_tweak(tid, on))
        top.addWidget(cb, 1)
        scope = "Durante la partida" if t.scope == T.SESSION else "Permanente"
        extra = (" · admin" if t.requires_admin else "") + (" · reinicio" if t.requires_reboot else "")
        badge = QLabel(scope + extra)
        badge.setObjectName("Small")
        top.addWidget(badge)
        v.addLayout(top)
        d = QLabel(t.description)
        d.setWordWrap(True)
        d.setObjectName("Small")
        v.addWidget(d)
        if st.applied:
            color, text = C.OK, "✓ " + (st.reason or "Ya aplicado")
        elif not st.available:
            color, text = C.TEXT_MUTED, "No disponible: " + st.reason
        else:
            color, text = C.ACCENT, st.reason
        if t.requires_admin and not is_admin() and st.available and not st.applied:
            color, text = C.WARN, text + " (requiere administrador)"
        s = QLabel(text)
        s.setWordWrap(True)
        s.setStyleSheet(f"color: {color}; font-size: 9pt;")
        v.addWidget(s)
        return box

    def _toggle_tweak(self, tid: str, on: bool) -> None:
        if not self.selected:
            return
        prof = self.svc.profiles.get(self.selected.id)
        prof.tweaks[tid] = on
        self.svc.profiles.save(prof)

    def _toggle_auto(self, on: bool) -> None:
        if not self.selected:
            return
        if on:
            ans = QMessageBox.question(
                self, "Modo gaming automático",
                f"Cuando abras {self.selected.name}, se aplicarán sin preguntar los ajustes marcados como «Durante la "
                "partida» de este perfil, y se revertirán al cerrar el juego. Todos quedan en el Historial.\n\n"
                "Nunca se cierran programas automáticamente. ¿Activarlo?")
            if ans != QMessageBox.StandardButton.Yes:
                self.auto.blockSignals(True)
                self.auto.setChecked(False)
                self.auto.blockSignals(False)
                return
        prof = self.svc.profiles.get(self.selected.id)
        prof.auto = on
        self.svc.profiles.save(prof)

    def _apply_persistent(self) -> None:
        if not self.selected:
            return
        acts = self.svc.persistent_actions(self.selected)
        if not acts:
            QMessageBox.information(self, "Ajustes permanentes",
                                    "Los ajustes permanentes marcados ya están aplicados o no están disponibles en "
                                    "este equipo" + ("" if is_admin() else " (algunos requieren administrador)") + ".")
            return
        self.ctx.safety.apply(self, acts, on_finished=lambda *_: self._render_profile())

    # --------------------------------------------------------------- Fortnite
    def _render_fortnite(self) -> None:
        path = F.settings_path()
        t = self.fn_table
        if not path.is_file():
            self.fn_info.setText("No se encuentra el archivo de ajustes de Fortnite. Fortnite lo crea la primera vez "
                                 "que se abre: juega una partida y vuelve aquí.")
            t.setVisible(False)
            self.btn_fn.setVisible(False)
            return
        import psutil

        dgpu = next((x for x in self.svc.gpus() if not x.integrated), None)
        vram = dgpu.dedicated_vram if dgpu else None
        cur = F.current(path)
        rec = F.recommended(vram, psutil.virtual_memory().total)
        self._fn_changes = F.diff(cur, rec)
        t.setVisible(True)
        t.setRowCount(len(F.SETTINGS))
        for r, s in enumerate(F.SETTINGS):
            self._item(t, r, 0, s.label)
            self._item(t, r, 1, F.describe(s.key, cur.get(s.key)))
            change = self._fn_changes.get(s.key)
            self._item(t, r, 2, F.describe(s.key, change) if change else "Sin cambios",
                       C.ACCENT if change else C.TEXT_DIM)
            self._item(t, r, 3, s.why)
        t.setFixedHeight(32 * len(F.SETTINGS) + 36)
        self.fn_info.setText(
            "Recomendación para tu equipo" + (f" ({dgpu.name}, {fmt_bytes(vram, 0)} de VRAM)" if dgpu else "")
            + ". Solo se bajan opciones, nunca se suben, y no se cambian la resolución ni el límite de FPS. "
              "Para el mayor rendimiento, elige además en el juego: Vídeo › Modo de renderizado › Rendimiento.")
        self.btn_fn.setVisible(True)
        self.btn_fn.setEnabled(bool(self._fn_changes))
        self.btn_fn.setText("Aplicar los recomendados" if self._fn_changes else "Ya está ajustado")

    def _apply_fortnite(self) -> None:
        if getattr(self, "_fn_changes", None):
            self.ctx.safety.apply(self, [F.build_action(self._fn_changes)],
                                  on_finished=lambda *_: self._render_fortnite())

    # --------------------------------------------------------------- partidas
    def _render_sessions(self) -> None:
        recs = self.svc.store.list(limit=100)
        self._sessions = recs
        t = self.sess
        t.setRowCount(len(recs))
        for r, s in enumerate(recs):
            t.setCellWidget(r, 0, CellCheckBox())
            self._item(t, r, 1, datetime.fromtimestamp(s.started).strftime("%d/%m %H:%M"))
            self._item(t, r, 2, s.game_name)
            self._item(t, r, 3, f"{s.minutes:.0f} min")
            self._item(t, r, 4, "Sí" if s.gaming_mode else "No", C.OK if s.gaming_mode else C.TEXT_DIM)
            self._item(t, r, 5, _num(s.avg("fps")))
            self._item(t, r, 6, _num(s.avg("fps_1low")))
            self._item(t, r, 7, _num(s.avg("cpu"), "%"))
            self._item(t, r, 8, _num(s.avg("gpu"), "%"))
            gt = s.summary.get("gpu_temp")
            self._item(t, r, 9, _num(gt["max"] if gt else None, "°C"))
        t.setFixedHeight(32 * max(len(recs), 1) + 36)
        t.setVisible(bool(recs))
        self.sess_empty.setVisible(not recs)
        self.btn_cmp.setEnabled(len(recs) >= 2)
        self.btn_del.setEnabled(bool(recs))

    def _checked_sessions(self):
        return [s for r, s in enumerate(self._sessions)
                if self.sess.cellWidget(r, 0) is not None and self.sess.cellWidget(r, 0).isChecked()]

    def _compare(self) -> None:
        chosen = self._checked_sessions()
        if len(chosen) != 2:
            QMessageBox.information(self, "Comparar", "Marca exactamente dos partidas.")
            return
        a, b = sorted(chosen, key=lambda s: s.started)
        CompareDialog(a, b, self).exec()

    def _delete_sessions(self) -> None:
        chosen = self._checked_sessions()
        if not chosen:
            return
        if QMessageBox.question(self, "Eliminar partidas",
                                f"¿Eliminar {len(chosen)} partida(s) grabada(s)? Solo se borran estos datos de la "
                                "aplicación.") == QMessageBox.StandardButton.Yes:
            for s in chosen:
                self.svc.store.delete(s.id)
            self._render_sessions()


class CompareDialog(QDialog):
    def __init__(self, a, b, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Comparar partidas")
        self.setMinimumWidth(720)
        self.setStyleSheet(f"QDialog {{ background: {C.BG}; }}")
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 18)

        def label(s):
            return (f"{s.game_name} · {datetime.fromtimestamp(s.started):%d/%m %H:%M} · {s.minutes:.0f} min · "
                    f"modo gaming {'sí' if s.gaming_mode else 'no'}")

        head = QLabel(f"<b>A:</b> {label(a)}<br><b>B:</b> {label(b)}")
        head.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(head)
        if a.game_id != b.game_id:
            w = QLabel("Son juegos distintos: la comparación orienta poco.")
            w.setStyleSheet(f"color: {C.WARN};")
            v.addWidget(w)
        rows = compare(a, b)
        t = QTableWidget(len(rows), 5)
        t.setHorizontalHeaderLabels(["Métrica (media)", "A", "B", "Diferencia", ""])
        GamingPage._setup_table(t, stretch=0)
        for r, (lab, unit, va, vb, d, verdict) in enumerate(rows):
            GamingPage._item(t, r, 0, lab)
            GamingPage._item(t, r, 1, _num(va, unit, 1))
            GamingPage._item(t, r, 2, _num(vb, unit, 1))
            GamingPage._item(t, r, 3, ("+" if d and d > 0 else "") + _num(d, unit, 1) if d is not None else "—")
            GamingPage._item(t, r, 4, verdict, {"mejor": C.OK, "peor": C.WARN}.get(verdict, C.TEXT_DIM))
        t.setFixedHeight(32 * len(rows) + 36)
        v.addWidget(t)
        n = QLabel("«Mejor/peor» se indica en FPS (más es mejor; diferencias menores del 3 % se consideran iguales), "
                   "temperaturas, RAM y carga del resto de programas (menos es mejor). Un uso de gráfica más alto no es "
                   "bueno ni malo por sí solo. Para comparar bien, juega el mismo modo y mapa un tiempo parecido.")
        n.setWordWrap(True)
        n.setObjectName("Muted")
        v.addWidget(n)
        close = QPushButton("Cerrar")
        close.clicked.connect(self.accept)
        v.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
