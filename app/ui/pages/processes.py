"""Página de procesos: qué se ejecuta, qué está en segundo plano y qué consume."""
from __future__ import annotations

import os
import subprocess

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.processes import inventory as I
from app.core.processes.priority import ProcessPriorityAction
from app.ui import icons
from app.ui.app_closer import close_apps
from app.ui.format import fmt_bytes, fmt_rate
from app.ui.pages.base import BasePage, Card
from app.ui.theme import C
from app.ui.widgets import ResponsiveGrid

FILTERS = [("bg", "Segundo plano"), ("win", "Abiertas"), ("svc", "Servicios"), ("sys", "Sistema"), ("all", "Todo")]
FILTER_KINDS = {"bg": {I.KIND_BACKGROUND}, "win": {I.KIND_WINDOW}, "svc": {I.KIND_SERVICE},
                "sys": {I.KIND_SYSTEM}, "all": None}
KIND_COLOR = {I.KIND_WINDOW: C.OK, I.KIND_BACKGROUND: C.ACCENT, I.KIND_SERVICE: C.TEXT_DIM, I.KIND_SYSTEM: C.TEXT_MUTED}
MAX_ROWS = 60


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


class ProcessesPage(BasePage):
    COLS = ["Programa", "Tipo", "Procesos", "CPU (1 min)", "GPU", "Memoria", "E/S", ""]

    def __init__(self, ctx) -> None:
        super().__init__("Procesos en segundo plano",
                         "Qué se está ejecutando, qué funciona sin ninguna ventana abierta y cuánto consume de media.")
        self.ctx = ctx
        self.svc = ctx.processes
        self.visible_now = False
        self.filter = "bg"
        self._findings_key: tuple = ()

        grid = ResponsiveGrid(min_item_width=240, max_cols=4, allowed_cols=(1, 2, 4))
        self.c_win = StatCard("Abiertas", "dashboard", C.OK)
        self.c_bg = StatCard("En segundo plano", "processes", C.ACCENT)
        self.c_svc = StatCard("Servicios", "windows", C.TEXT_DIM)
        self.c_gpu = StatCard("Uso de la gráfica", "gpu", C.GPU)
        for c in (self.c_win, self.c_bg, self.c_svc, self.c_gpu):
            grid.add(c)
        self.content.addWidget(grid)

        self.find_card = Card("Consumo sin que lo estés usando", "alert", C.WARN)
        self.find_list = QVBoxLayout()
        self.find_list.setSpacing(8)
        self.find_card.body.addLayout(self.find_list)
        self.find_empty = QLabel("Analizando el último minuto de actividad…")
        self.find_empty.setObjectName("Muted")
        self.find_empty.setWordWrap(True)
        self.find_card.body.addWidget(self.find_empty)
        self.content.addWidget(self.find_card)

        # --- Tabla con filtros
        self.table_card = Card("Programas en ejecución", "processes")
        bar = QHBoxLayout()
        self.filter_group = QButtonGroup(self)
        for key, label in FILTERS:
            b = QPushButton(label)
            b.setObjectName("FilterButton")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setChecked(key == self.filter)
            b.clicked.connect(lambda _=False, k=key: self._set_filter(k))
            self.filter_group.addButton(b)
            bar.addWidget(b)
        bar.addStretch(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar programa…")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(240)
        self.search.textChanged.connect(lambda _: self._render_table())
        bar.addWidget(self.search)
        self.table_card.body.addLayout(bar)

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
        t.verticalHeader().setDefaultSectionSize(34)
        hh = t.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in range(1, 7):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        t.setColumnWidth(7, 100)
        for c in (0, 1):
            t.horizontalHeaderItem(c).setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        t.horizontalHeaderItem(3).setToolTip("Media del último minuto, en % del procesador completo")
        t.horizontalHeaderItem(4).setToolTip("Uso del motor de la gráfica más cargado por este programa (ahora)")
        t.horizontalHeaderItem(6).setToolTip("Lectura + escritura (disco, red y dispositivos), media del último minuto")
        self.table_card.body.addWidget(t)
        self.table_note = QLabel("")
        self.table_note.setObjectName("Small")
        self.table_card.body.addWidget(self.table_note)
        self.content.addWidget(self.table_card)
        self.content.addStretch(1)

        self.row_keys: list[str] = []
        self.svc.updated.connect(self._on_update)

    # ------------------------------------------------------------- eventos
    def on_show(self) -> None:
        self.visible_now = True
        self._on_update()

    def on_hide(self) -> None:
        self.visible_now = False

    def _set_filter(self, key: str) -> None:
        self.filter = key
        self._render_table()

    def _on_update(self) -> None:
        if not self.visible_now:
            return
        groups = self.svc.groups
        if not groups:
            return
        by_kind: dict[str, list[I.ProcGroup]] = {}
        for g in groups:
            by_kind.setdefault(g.kind, []).append(g)
        win = by_kind.get(I.KIND_WINDOW, [])
        bg = by_kind.get(I.KIND_BACKGROUND, [])
        svc = by_kind.get(I.KIND_SERVICE, [])
        self.c_win.value.setText(str(len(win)))
        self.c_win.sub.setText(", ".join(g.name for g in sorted(win, key=lambda g: -g.app.private_bytes)[:4])
                               or "Ningún programa con ventana")
        self.c_bg.value.setText(str(len(bg)))
        cpu_bg = f"{sum(g.cpu_avg for g in bg):.1f}".replace(".", ",")
        self.c_bg.sub.setText(f"Programas sin ventana: {cpu_bg} % de CPU de media y "
                              f"{fmt_bytes(sum(g.app.private_bytes for g in bg))} de memoria")
        n_services = sum(len(g.services) for g in groups)
        self.c_svc.value.setText(str(n_services))
        self.c_svc.sub.setText("servicios de Windows y de controladores en ejecución. La aplicación los muestra "
                               "pero no los cierra.")
        top_gpu = max(groups, key=lambda g: g.gpu_now, default=None)
        if top_gpu and top_gpu.gpu_now >= 1:
            self.c_gpu.value.setText(f"{top_gpu.gpu_now:.0f} %")
            vram = f" · {fmt_bytes(top_gpu.vram)} de VRAM" if top_gpu.vram else ""
            self.c_gpu.sub.setText(f"{top_gpu.name}{vram}")
        else:
            self.c_gpu.value.setText("0 %")
            self.c_gpu.sub.setText("Ningún programa usa la gráfica ahora")
        self._render_findings()
        self._render_table()

    # ------------------------------------------------------------ avisos
    def _render_findings(self) -> None:
        findings = self.svc.findings
        key = tuple((f.key, f.title) for f in findings)
        observed = max((g.seconds_observed for g in self.svc.groups), default=0)
        if not findings:
            self.find_empty.setText(
                "Analizando el último minuto de actividad…" if observed < 30 else
                "Ningún programa en segundo plano está consumiendo procesador, gráfica o disco de forma notable.")
        self.find_empty.setVisible(not findings)
        if key == self._findings_key:
            return
        self._findings_key = key
        while self.find_list.count():
            w = self.find_list.takeAt(0).widget()
            if w:
                w.deleteLater()
        for f in findings[:8]:
            box = QFrame()
            box.setStyleSheet(f"QFrame {{ background: {C.BG}; border-radius: 10px; }}")
            h = QHBoxLayout(box)
            h.setContentsMargins(14, 10, 14, 10)
            ic = QLabel()
            ic.setPixmap(icons.pixmap("alert" if f.level == "warn" else "analysis",
                                      C.WARN if f.level == "warn" else C.ACCENT, 18))
            h.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
            v = QVBoxLayout()
            t = QLabel(f.title)
            t.setStyleSheet("font-weight: 600; background: transparent;")
            d = QLabel(f.detail)
            d.setWordWrap(True)
            d.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
            v.addWidget(t)
            v.addWidget(d)
            h.addLayout(v, 1)
            if f.can_lower_priority:
                b = QPushButton("Bajar prioridad")
                b.clicked.connect(lambda _=False, k=f.key: self._lower_priority(k))
                h.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
            if f.can_close:
                b = QPushButton("Cerrar")
                b.clicked.connect(lambda _=False, k=f.key: self._close(k))
                h.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
            self.find_list.addWidget(box)

    # ------------------------------------------------------------- tabla
    def _render_table(self) -> None:
        kinds = FILTER_KINDS[self.filter]
        q = self.search.text().strip().lower()
        groups = [g for g in self.svc.groups if (kinds is None or g.kind in kinds)
                  and (not q or q in g.name.lower() or any(q in k for k in g.app.keys)
                       or any(q in s.display_name.lower() or q in s.name.lower() for s in g.services))]
        groups.sort(key=lambda g: (g.cpu_avg + g.gpu_now, g.app.private_bytes), reverse=True)
        total = len(groups)
        groups = groups[:MAX_ROWS]
        t = self.table
        if t.rowCount() != len(groups):
            t.setRowCount(len(groups))
            for r in range(len(groups)):
                b = QPushButton("Acciones ▾")
                b.setObjectName("RowButton")
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(lambda _=False, row=r: self._row_menu(row))
                t.setCellWidget(r, 7, b)
            t.setFixedHeight(34 * max(len(groups), 1) + 36)
        self.row_keys = [g.key for g in groups]
        for r, g in enumerate(groups):
            kind_txt = g.kind + (f" · {', '.join(x for x in g.tags if x != I.TAG_SELF)}"
                                 if any(x != I.TAG_SELF for x in g.tags) else "")
            if I.TAG_SELF in g.tags:
                kind_txt = f"{g.kind} · {I.TAG_SELF}"
            vals = [g.name, kind_txt, str(g.app.count), f"{g.cpu_avg:.1f} %".replace(".", ","),
                    f"{g.gpu_now:.0f} %" if g.gpu_now >= 0.5 else "—",
                    fmt_bytes(g.app.private_bytes), fmt_rate(g.io_avg) if g.io_avg >= 1024 else "—"]
            for c, v in enumerate(vals):
                it = t.item(r, c)
                if it is None:
                    it = QTableWidgetItem()
                    it.setTextAlignment((Qt.AlignmentFlag.AlignLeft if c < 2 else Qt.AlignmentFlag.AlignRight)
                                        | Qt.AlignmentFlag.AlignVCenter)
                    t.setItem(r, c, it)
                it.setText(v)
            t.item(r, 1).setForeground(QColor(KIND_COLOR.get(g.kind, C.TEXT)))
            t.item(r, 3).setForeground(QColor(C.WARN if g.cpu_avg >= 5 else C.TEXT))
            t.item(r, 0).setToolTip(self._tooltip(g))
        self.table_note.setText(
            (f"Mostrando {len(groups)} de {total}. " if total > len(groups) else "")
            + "Los procesos del mismo programa se suman. CPU y E/S son medias del último minuto.")

    def _tooltip(self, g: I.ProcGroup) -> str:
        lines = [g.name, f"Ejecutable: {g.app.exe or 'no disponible'}",
                 f"PID: {', '.join(map(str, g.app.pids[:15]))}{'…' if len(g.app.pids) > 15 else ''}",
                 f"Memoria en RAM física: {fmt_bytes(g.app.working_set)}"]
        if g.vram:
            lines.append(f"Memoria de vídeo: {fmt_bytes(g.vram)}")
        if g.services:
            names = sorted({s.display_name for s in g.services})
            lines.append("Servicios: " + ", ".join(names[:12]) + ("…" if len(names) > 12 else ""))
        return "\n".join(lines)

    # ----------------------------------------------------------- acciones
    def _row_menu(self, row: int) -> None:
        if row >= len(self.row_keys):
            return
        g = self.svc.group(self.row_keys[row])
        if g is None:
            return
        menu = QMenu(self)
        a_close = menu.addAction("Cerrar…")
        a_close.setEnabled(g.closable)
        a_prio = menu.addAction("Bajar prioridad…")
        a_prio.setEnabled(g.closable)
        menu.addSeparator()
        a_loc = menu.addAction("Abrir ubicación del archivo")
        a_loc.setEnabled(bool(g.app.exe and os.path.isfile(g.app.exe)))
        if not g.closable:
            reason = ("procesos del sistema" if g.kind == I.KIND_SYSTEM else
                      "servicios de Windows" if g.kind == I.KIND_SERVICE else
                      "esta aplicación" if I.TAG_SELF in g.tags else "programas de seguridad o antitrampas")
            a_close.setText(f"Cerrar… (no disponible para {reason})")
        btn = self.table.cellWidget(row, 7)
        chosen = menu.exec(btn.mapToGlobal(btn.rect().bottomLeft()))
        if chosen is a_close:
            self._close(g.key)
        elif chosen is a_prio:
            self._lower_priority(g.key)
        elif chosen is a_loc:
            subprocess.Popen(["explorer", "/select,", g.app.exe])  # noqa: S603,S607

    def _close(self, key: str) -> None:
        g = self.svc.group(key)
        if g is None or not g.closable:
            return
        close_apps(self, self.ctx.safety.manager.journal, g.app.keys, f"Cerrar {g.name}", g.app.pids,
                   on_done=lambda: self.ctx.safety.changed.emit())

    def _lower_priority(self, key: str) -> None:
        g = self.svc.group(key)
        if g is None or not g.closable:
            return
        procs = {p.pid: p for p in (self.ctx.monitor.latest.processes if self.ctx.monitor.latest else ())}
        actions = [ProcessPriorityAction(pid, procs[pid].create_time, procs[pid].name)
                   for pid in g.app.pids if pid in procs]
        if not actions:
            QMessageBox.information(self, "Bajar prioridad", f"{g.name} ya no se está ejecutando.")
            return
        self.ctx.safety.apply(self, actions)
