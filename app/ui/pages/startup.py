"""Página de aplicaciones de inicio."""
from __future__ import annotations

from datetime import datetime

import psutil
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.safety.protected import ProtectedError
from app.core.startup import advisor as A
from app.core.startup.actions import toggle_action
from app.core.startup.entries import StartupEntry, scan
from app.core.startup.impact import BootLogAccessDenied, RunningInfo, boot_history, running_info
from app.core.startup.tasks import logon_tasks
from app.ui import icons
from app.ui.format import fmt_bytes
from app.ui.pages.base import BasePage, Card
from app.ui.tasks import run_async
from app.ui.theme import C
from app.ui.widgets import ResponsiveGrid
from app.utils.admin import is_admin

ADVICE_COLOR = {A.KEEP: C.OK, A.ENABLE: C.WARN, A.DISABLE: C.ACCENT, A.OPTIONAL: C.TEXT_DIM, A.BROKEN: C.TEXT_DIM}


def _secs(ms: int) -> str:
    return f"{ms / 1000:.1f} s".replace(".", ",")


class StatCard(Card):
    def __init__(self, title: str, icon_name: str, color: str) -> None:
        super().__init__(title, icon_name, color)
        self.value = QLabel("—")
        self.value.setObjectName("CardValue")
        self.sub = QLabel("")
        self.sub.setObjectName("Muted")
        self.sub.setWordWrap(True)
        self.body.addWidget(self.value)
        self.body.addWidget(self.sub)
        self.body.addStretch(1)


class StartupPage(BasePage):
    COLS = ["Programa", "Origen", "Estado", "Abierto ahora", "Recomendación", ""]

    def __init__(self, ctx) -> None:
        super().__init__("Aplicaciones de inicio",
                         "Programas que se abren solos al iniciar sesión. Desactivar no desinstala nada: usa el mismo "
                         "mecanismo que el Administrador de tareas.")
        self.ctx = ctx
        self.entries: list[StartupEntry] = []
        self.running: dict[str, RunningInfo] = {}
        self._loading = False

        self.btn_refresh = QPushButton("Actualizar")
        self.btn_refresh.clicked.connect(self.reload)
        self.header_right.addWidget(self.btn_refresh)

        # --- Resumen
        grid = ResponsiveGrid(min_item_width=280, max_cols=3, allowed_cols=(1, 3))
        self.c_count = StatCard("Se inician con Windows", "startup", C.ACCENT)
        self.c_mem = StatCard("Abiertos ahora", "memory", C.RAM)
        self.c_boot = StatCard("Último arranque", "history", C.OK)
        for c in (self.c_count, self.c_mem, self.c_boot):
            grid.add(c)
        self.content.addWidget(grid)

        # --- Atención
        self.attention = Card("Requiere atención", "alert", C.WARN)
        self.att_list = QVBoxLayout()
        self.att_list.setSpacing(8)
        self.attention.body.addLayout(self.att_list)
        self.btn_bulk = QPushButton("")
        self.btn_bulk.setObjectName("Primary")
        self.btn_bulk.clicked.connect(self._apply_all_recommended)
        self.attention.body.addWidget(self.btn_bulk, 0, Qt.AlignmentFlag.AlignLeft)
        self.content.addWidget(self.attention)

        # --- Tabla
        self.list_card = Card("Todas las entradas de inicio", "startup")
        self.table = QTableWidget(0, len(self.COLS))
        t = self.table
        t.setHorizontalHeaderLabels(self.COLS)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        t.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        t.setShowGrid(False)
        t.setAlternatingRowColors(True)
        t.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        t.verticalHeader().setDefaultSectionSize(46)
        hh = t.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in (1, 2, 3, 4):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        t.setColumnWidth(5, 104)
        self.list_card.body.addWidget(t)
        self.empty = QLabel("Cargando…")
        self.empty.setObjectName("Muted")
        self.list_card.body.addWidget(self.empty)
        self.content.addWidget(self.list_card)

        # --- Tareas programadas
        self.tasks_card = Card("Tareas programadas al iniciar (de otros programas)", "history")
        self.tasks_text = QLabel("Cargando…")
        self.tasks_text.setObjectName("Muted")
        self.tasks_text.setWordWrap(True)
        self.tasks_text.setTextFormat(Qt.TextFormat.RichText)
        self.tasks_card.body.addWidget(self.tasks_text)
        self.content.addWidget(self.tasks_card)
        self.content.addStretch(1)

        ctx.safety.changed.connect(self.reload)
        ctx.monitor.updated.connect(self._on_snapshot)
        self._loaded_once = False

    # ---------------------------------------------------------------- carga
    def on_show(self) -> None:
        if not self._loaded_once:
            self._loaded_once = True
            self.reload()
            self._load_boot()
            self._load_tasks()

    def reload(self) -> None:
        if self._loading:
            return
        self._loading = True
        self.btn_refresh.setEnabled(False)

        def done(entries):
            self._loading = False
            self.btn_refresh.setEnabled(True)
            self.entries = entries
            self._update_running()
            self._render()

        def error(exc):
            self._loading = False
            self.btn_refresh.setEnabled(True)
            self.empty.setText(f"No se pudieron leer las entradas de inicio: {exc}")

        run_async(scan, done, error)

    def _on_snapshot(self, snap) -> None:
        if self.entries and self.isVisible():
            before = self.running
            self._update_running(snap)
            if {k: v.private_bytes // 2**20 for k, v in before.items()} != \
               {k: v.private_bytes // 2**20 for k, v in self.running.items()}:
                self._render_running()

    def _update_running(self, snap=None) -> None:
        snap = snap or self.ctx.monitor.latest
        self.running = running_info(self.entries, snap.processes) if snap else {}

    # -------------------------------------------------------------- pintar
    def _render(self) -> None:
        entries = self.entries
        advice = {e.id: A.advise(e) for e in entries}
        self._advice = advice
        active = [e for e in entries if e.enabled]
        self.c_count.value.setText(f"{len(active)} de {len(entries)}")
        self.c_count.sub.setText("activas. Las desactivadas siguen instaladas y se pueden reactivar."
                                 if entries else "No hay entradas de inicio.")
        self._render_running()

        # Atención
        while self.att_list.count():
            w = self.att_list.takeAt(0).widget()
            if w:
                w.deleteLater()
        to_enable = [e for e in entries if not e.enabled and advice[e.id].level == A.ENABLE]
        to_disable = [e for e in entries if e.enabled and advice[e.id].level in (A.DISABLE, A.BROKEN)]
        for e in to_enable + to_disable:
            self.att_list.addWidget(self._attention_item(e, advice[e.id]))
        self._bulk = [(e, True) for e in to_enable] + [(e, False) for e in to_disable]
        self.attention.setVisible(bool(self._bulk))
        n = len(self._bulk)
        self.btn_bulk.setText(f"Aplicar las {n} recomendaciones" if n > 1 else "Aplicar la recomendación")
        self.btn_bulk.setVisible(n > 1)

        # Tabla
        t = self.table
        t.setRowCount(len(entries))
        for r, e in enumerate(entries):
            adv = advice[e.id]
            name = QLabel(f"{e.display_name}<br><span style='color:{C.TEXT_MUTED}; font-size:8.5pt'>"
                          f"{e.publisher or 'Editor desconocido'}</span>")
            name.setTextFormat(Qt.TextFormat.RichText)
            name.setContentsMargins(8, 0, 0, 0)
            name.setToolTip(f"{e.command}\n\nGuardado en: {e.state_root}\\{e.state_key}\\{e.state_value}")
            t.setCellWidget(r, 0, name)
            self._set(r, 1, e.source_label)
            st = self._set(r, 2, "Activo" if e.enabled else "Desactivado")
            st.setForeground(QColor(C.OK if e.enabled else C.TEXT_DIM))
            already_ok = (not e.enabled and adv.level in (A.DISABLE, A.BROKEN)) or (e.enabled and adv.level == A.KEEP)
            ad = self._set(r, 4, "Bien así" if already_ok else adv.text)
            ad.setForeground(QColor(C.OK if already_ok else ADVICE_COLOR[adv.level]))
            ad.setToolTip(adv.reason)
            t.setCellWidget(r, 5, self._toggle_button(e, adv))
        t.setFixedHeight(46 * len(entries) + 36)
        self.empty.setVisible(not entries)
        self.empty.setText("No hay ninguna entrada de inicio." if not entries else "")
        self._render_running()

    def _render_running(self) -> None:
        total = 0
        count = 0
        for r, e in enumerate(self.entries):
            info = self.running.get(e.id)
            if info:
                total += info.private_bytes
                count += 1
            if r < self.table.rowCount():
                self._set(r, 3, fmt_bytes(info.private_bytes) if info else "—").setToolTip(
                    f"{info.processes} proceso(s) en ejecución ahora" if info else "No se está ejecutando ahora")
        self.c_mem.value.setText(fmt_bytes(total) if count else "0")
        self.c_mem.sub.setText(f"Memoria que usan ahora {count} programa{'s' if count != 1 else ''} de la lista "
                               "(estén activos al inicio o abiertos a mano)." if count else
                               "Ningún programa de la lista se está ejecutando ahora.")

    def _set(self, r: int, c: int, text: str) -> QTableWidgetItem:
        it = self.table.item(r, c)
        if it is None:
            it = QTableWidgetItem()
            self.table.setItem(r, c, it)
        it.setText(text)
        return it

    def _toggle_button(self, e: StartupEntry, adv: A.Advice) -> QWidget:
        btn = QPushButton("Desactivar" if e.enabled else "Activar")
        btn.setObjectName("RowButton")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if e.policy_locked:
            btn.setEnabled(False)
            btn.setToolTip("Controlado por una directiva del sistema")
        elif e.enabled and adv.level == A.KEEP and "no lo desactiva" in adv.reason:
            btn.setEnabled(False)
            btn.setToolTip(adv.reason)
        elif e.requires_admin and not is_admin():
            btn.setToolTip("Requiere permisos de administrador (entrada de todo el equipo)")
        btn.clicked.connect(lambda _=False, entry=e: self._toggle([(entry, not entry.enabled)]))
        return btn

    def _attention_item(self, e: StartupEntry, adv: A.Advice) -> QWidget:
        box = QFrame()
        box.setStyleSheet(f"QFrame {{ background: {C.BG}; border-radius: 10px; }}")
        h = QHBoxLayout(box)
        h.setContentsMargins(14, 10, 14, 10)
        ic = QLabel()
        ic.setPixmap(icons.pixmap("alert" if adv.level == A.ENABLE else "startup",
                                  C.WARN if adv.level == A.ENABLE else C.ACCENT, 18))
        h.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
        v = QVBoxLayout()
        title = QLabel(f"<b>{e.display_name}</b> · {'desactivado' if not e.enabled else 'se abre al iniciar'}")
        title.setTextFormat(Qt.TextFormat.RichText)
        title.setStyleSheet("background: transparent;")
        reason = QLabel(adv.reason)
        reason.setWordWrap(True)
        reason.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        v.addWidget(title)
        v.addWidget(reason)
        h.addLayout(v, 1)
        enable = adv.level == A.ENABLE
        btn = QPushButton("Activar" if enable else "Desactivar")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if e.requires_admin and not is_admin():
            btn.setToolTip("Requiere permisos de administrador")
        btn.clicked.connect(lambda _=False, entry=e, en=enable: self._toggle([(entry, en)]))
        h.addWidget(btn, 0, Qt.AlignmentFlag.AlignVCenter)
        return box

    # ------------------------------------------------------------- cambios
    def _toggle(self, items: list[tuple[StartupEntry, bool]]) -> None:
        need_admin = [e.display_name for e, _ in items if e.requires_admin]
        if need_admin and not is_admin():
            QMessageBox.information(
                self, "Permisos de administrador",
                "Estas entradas afectan a todo el equipo y necesitan permisos de administrador:\n\n• "
                + "\n• ".join(need_admin) + "\n\nUsa «Reiniciar como admin» en el menú lateral.")
            items = [(e, en) for e, en in items if not e.requires_admin]
            if not items:
                return
        actions, blocked = [], []
        for e, en in items:
            try:
                actions.append(toggle_action(e, en))
            except ProtectedError as exc:
                blocked.append(str(exc))
        if blocked:
            QMessageBox.information(self, "No se puede cambiar", "\n\n".join(blocked))
        if actions:
            self.ctx.safety.apply(self, actions)

    def _apply_all_recommended(self) -> None:
        self._toggle(list(self._bulk))

    # ---------------------------------------------------- datos adicionales
    def _load_boot(self) -> None:
        boot = datetime.fromtimestamp(psutil.boot_time())
        self.c_boot.value.setText(boot.strftime("%d/%m %H:%M"))
        if not is_admin():
            self.c_boot.sub.setText("Encendido del equipo. Ver cuánto tarda en arrancar requiere permisos de "
                                    "administrador (lo registra Windows en el visor de eventos).")
            return

        def done(records):
            if not records:
                self.c_boot.sub.setText("Windows no ha registrado la duración de los arranques recientes.")
                return
            last = records[0]
            self.c_boot.value.setText(_secs(last.main_ms))
            avg = sum(r.main_ms for r in records) / len(records)
            self.c_boot.sub.setText(
                f"Hasta el escritorio el {last.when:%d/%m %H:%M}" + (f" · {_secs(last.post_ms)} más hasta "
                f"terminar de cargar lo de inicio" if last.post_ms else "")
                + f". Media de los últimos {len(records)}: {_secs(avg)}. (Dato de Windows)")

        def error(exc):
            msg = str(exc) if isinstance(exc, BootLogAccessDenied) else f"No se pudo leer: {exc}"
            self.c_boot.sub.setText(msg)

        run_async(boot_history, done, error)

    def _load_tasks(self) -> None:
        def done(tasks):
            if not tasks:
                self.tasks_text.setText("Ningún programa de terceros usa tareas programadas para iniciarse al "
                                        "arrancar o al iniciar sesión.")
                return
            rows = [f"<b>{t.name}</b> <span style='color:{C.TEXT_DIM}'>· {t.trigger} · "
                    f"{'activa' if t.enabled else 'desactivada'}</span><br>"
                    f"<span style='color:{C.TEXT_MUTED}; font-size:8.5pt'>{t.action or t.path}</span>"
                    for t in tasks]
            self.tasks_text.setText(
                "Estos programas se inician mediante el Programador de tareas (no aparecen en el Administrador de "
                "tareas). Se muestran para que sepas que existen; su gestión llegará con el módulo de Windows.<br><br>"
                + "<br><br>".join(rows))

        run_async(logon_tasks, done, lambda e: self.tasks_text.setText(f"No se pudieron leer: {e}"))
