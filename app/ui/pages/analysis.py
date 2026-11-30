"""Página de análisis: todas las recomendaciones y la medición antes/después."""
from __future__ import annotations

import time
from datetime import datetime

import psutil
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.analysis import measurement as M
from app.core.analysis import recommendations as R
from app.ui import icons
from app.ui.pages.base import BasePage, Card
from app.ui.tasks import run_async
from app.ui.theme import C
from app.ui.widgets import CellCheckBox, ResponsiveGrid
from app.utils.admin import is_admin
from app.utils.paths import data_dir

LEVEL = {"bad": ("alert", C.BAD, "Importante"), "warn": ("alert", C.WARN, "Recomendable"),
         "info": ("analysis", C.ACCENT, "Informativo")}
MEASURE_SECONDS = 60
LABELS = ["Antes de optimizar", "Después de optimizar", "Otra medición"]


def _fmt(v: float | None, unit: str) -> str:
    if v is None:
        return "—"
    if unit == "MB" and v >= 1024:
        return f"{v / 1024:.2f} GB".replace(".", ",")
    d = 1 if unit in ("%", "°C") else 0
    return (f"{v:.{d}f}".replace(".", ",") + (f" {unit}" if unit else "")).strip()


class CountCard(Card):
    def __init__(self, title, icon_name, color):
        super().__init__(title, icon_name, color)
        self.value = QLabel("—")
        self.value.setObjectName("CardValue")
        self.value.setStyleSheet(f"color: {color};")
        self.sub = QLabel("")
        self.sub.setObjectName("Muted")
        self.sub.setWordWrap(True)
        self.body.addWidget(self.value)
        self.body.addWidget(self.sub)


class AnalysisPage(BasePage):
    def __init__(self, ctx) -> None:
        super().__init__("Análisis inteligente",
                         "Todas las recomendaciones del equipo en un solo sitio, ordenadas por importancia, y medición "
                         "del antes y el después.")
        self.ctx = ctx
        self.store = M.MeasurementStore(data_dir() / "measurements.db")
        self._running = False
        self._snaps: list = []
        self._t0 = 0.0
        self._report: R.Report | None = None

        self.btn_run = QPushButton("Analizar ahora")
        self.btn_run.setObjectName("Primary")
        self.btn_run.clicked.connect(self.run_analysis)
        self.header_right.addWidget(self.btn_run)

        grid = ResponsiveGrid(min_item_width=240, max_cols=3, allowed_cols=(1, 3))
        self.c_bad = CountCard("Importante", "alert", C.BAD)
        self.c_warn = CountCard("Recomendable", "alert", C.WARN)
        self.c_info = CountCard("Informativo", "analysis", C.ACCENT)
        for c in (self.c_bad, self.c_warn, self.c_info):
            grid.add(c)
        self.content.addWidget(grid)

        self.rec_card = Card("Recomendaciones", "analysis", C.ACCENT)
        self.rec_status = QLabel("Pulsa «Analizar ahora» para revisar el equipo (tarda unos segundos).")
        self.rec_status.setObjectName("Muted")
        self.rec_status.setWordWrap(True)
        self.rec_card.body.addWidget(self.rec_status)
        self.rec_list = QVBoxLayout()
        self.rec_list.setSpacing(8)
        self.rec_card.body.addLayout(self.rec_list)
        self.content.addWidget(self.rec_card)

        # --- Medición
        self.m_card = Card("Medición antes y después", "dashboard", C.OK)
        how = QLabel("Mide el equipo en reposo durante 1 minuto antes de optimizar, aplica los cambios (y reinicia si "
                     "alguno lo pide) y vuelve a medir. Para que la comparación sea justa: cierra las mismas "
                     "aplicaciones en ambas mediciones y no uses el equipo mientras mide.")
        how.setWordWrap(True)
        how.setObjectName("Muted")
        self.m_card.body.addWidget(how)
        row = QHBoxLayout()
        self.m_label = QComboBox()
        self.m_label.addItems(LABELS)
        self.m_label.setStyleSheet(f"QComboBox {{ background: {C.BG}; border: 1px solid {C.BORDER}; "
                                   f"border-radius: 8px; padding: 5px 10px; }}")
        self.btn_measure = QPushButton(f"Medir ahora ({MEASURE_SECONDS} s)")
        self.btn_measure.setObjectName("Primary")
        self.btn_measure.clicked.connect(self.start_measure)
        self.btn_cancel = QPushButton("Cancelar")
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self.cancel_measure)
        row.addWidget(self.m_label)
        row.addWidget(self.btn_measure)
        row.addWidget(self.btn_cancel)
        row.addStretch(1)
        self.m_card.body.addLayout(row)
        self.m_progress = QProgressBar()
        self.m_progress.setRange(0, MEASURE_SECONDS)
        self.m_progress.setVisible(False)
        self.m_card.body.addWidget(self.m_progress)
        self.m_status = QLabel("")
        self.m_status.setObjectName("Small")
        self.m_card.body.addWidget(self.m_status)
        self.m_table = QTableWidget(0, 8)
        self.m_table.setHorizontalHeaderLabels(["", "Fecha", "Medición", "CPU", "RAM en uso", "Procesos",
                                                "Al inicio", "En segundo plano"])
        t = self.m_table
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        t.setShowGrid(False)
        t.setAlternatingRowColors(True)
        t.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        t.verticalHeader().setDefaultSectionSize(34)
        hh = t.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        t.setColumnWidth(0, 36)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for c in (1, 3, 4, 5, 6, 7):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.m_card.body.addWidget(t)
        mb = QHBoxLayout()
        self.btn_cmp = QPushButton("Comparar las dos marcadas")
        self.btn_cmp.clicked.connect(self._compare)
        self.btn_del = QPushButton("Eliminar marcadas")
        self.btn_del.clicked.connect(self._delete)
        mb.addWidget(self.btn_cmp)
        mb.addWidget(self.btn_del)
        mb.addStretch(1)
        self.m_card.body.addLayout(mb)
        self.content.addWidget(self.m_card)
        self.content.addStretch(1)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._render_measurements()
        self._first = True

    # ------------------------------------------------------------ análisis
    def on_show(self) -> None:
        if self._first:
            self._first = False
            self.run_analysis()

    def _mem_inputs(self):
        snap = self.ctx.monitor.latest
        ram = self.ctx.ram
        if snap is None or ram is None:
            return None
        from app.core.memory.apps import group_processes, merge_by_product

        hist = [s.memory.percent for s in self.ctx.monitor.history]
        return (snap.memory, hist, merge_by_product(group_processes(snap.processes)), ram.hardware,
                ram.detector.suspects())

    def run_analysis(self) -> None:
        self.btn_run.setEnabled(False)
        self.rec_status.setText("Analizando seguridad, inicio, hardware, memoria, procesos, almacenamiento y juegos…")
        mem = self._mem_inputs()
        procs = self.ctx.processes.findings if self.ctx.processes else []
        games = self.ctx.gaming.library.games if self.ctx.gaming else []
        sessions = self.ctx.gaming.store.list(limit=50) if self.ctx.gaming else []

        def done(rep: R.Report):
            self.btn_run.setEnabled(True)
            self._report = rep
            self._render_report()

        def error(exc):
            self.btn_run.setEnabled(True)
            self.rec_status.setText(f"No se pudo completar el análisis: {exc}")

        run_async(lambda: R.build(mem, procs, games, sessions), done, error)

    def _render_report(self) -> None:
        rep = self._report
        for card, level, sub in ((self.c_bad, "bad", "problemas que conviene resolver"),
                                 (self.c_warn, "warn", "mejoras con efecto claro"),
                                 (self.c_info, "info", "datos útiles, sin urgencia")):
            card.value.setText(str(rep.count(level)))
            card.sub.setText(sub)
        while self.rec_list.count():
            w = self.rec_list.takeAt(0).widget()
            if w:
                w.deleteLater()
        for it in rep.items:
            self.rec_list.addWidget(self._item(it))
        self.rec_status.setText(
            f"Análisis del {datetime.now():%d/%m/%Y %H:%M}. "
            + ("No hay nada que mejorar ahora mismo." if not rep.items else
               f"{len(rep.items)} recomendación(es). Las que se pueden aplicar desde aquí pasan por la confirmación "
               "y quedan en el Historial para deshacerlas.")
            + (f" No se pudo analizar: {', '.join(rep.failed)}." if rep.failed else ""))

    def _item(self, it: R.Item) -> QWidget:
        box = QFrame()
        box.setObjectName("RecItem")
        box.setStyleSheet(f"QFrame#RecItem {{ background: {C.BG}; border-radius: 10px; }}")
        h = QHBoxLayout(box)
        h.setContentsMargins(14, 10, 14, 10)
        name, color, label = LEVEL.get(it.level, LEVEL["info"])
        ic = QLabel()
        ic.setPixmap(icons.pixmap(name, color, 18))
        h.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
        v = QVBoxLayout()
        v.setSpacing(2)
        t = QLabel(f"<span style='color:{color}'>{label}</span> <span style='color:{C.TEXT_DIM}'>· {it.area} ·</span> "
                   f"<b>{it.title}</b>")
        t.setTextFormat(Qt.TextFormat.RichText)
        t.setWordWrap(True)
        d = QLabel(it.detail)
        d.setWordWrap(True)
        d.setObjectName("Muted")
        v.addWidget(t)
        v.addWidget(d)
        h.addLayout(v, 1)
        if it.actions:
            b = QPushButton(it.action_label or "Aplicar")
            b.setObjectName("Primary")
            if it.requires_admin and not is_admin():
                b.setToolTip("Requiere permisos de administrador")
            b.clicked.connect(lambda _=False, item=it: self._apply(item))
            h.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        if it.page and self.ctx.navigate:
            from app.ui.pages.registry import PAGES

            page_label = next((p.label for p in PAGES if p.key == it.page), it.page)
            b = QPushButton(f"Ir a {page_label}")
            b.clicked.connect(lambda _=False, key=it.page: self.ctx.navigate(key))
            h.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        return box

    def _apply(self, it: R.Item) -> None:
        if it.requires_admin and not is_admin():
            QMessageBox.information(self, "Permisos de administrador",
                                    f"«{it.title}» necesita permisos de administrador. Usa «Reiniciar como admin» en "
                                    "el menú lateral.")
            return
        self.ctx.safety.apply(self, it.actions(), on_finished=lambda *_: self.run_analysis())

    # ------------------------------------------------------------ medición
    def start_measure(self) -> None:
        if self._running:
            return
        self._running = True
        self._snaps = []
        self._t0 = time.time()
        self.ctx.monitor.updated.connect(self._collect)
        self.btn_measure.setEnabled(False)
        self.btn_cancel.setVisible(True)
        self.m_progress.setVisible(True)
        self.m_progress.setValue(0)
        self.m_status.setText("Midiendo… no uses el equipo hasta que termine.")
        self._timer.start(1000)

    def _collect(self, snap) -> None:
        self._snaps.append(snap)

    def _stop_collect(self) -> None:
        self._timer.stop()
        try:
            self.ctx.monitor.updated.disconnect(self._collect)
        except (RuntimeError, TypeError):
            pass
        self._running = False
        self.btn_measure.setEnabled(True)
        self.btn_cancel.setVisible(False)
        self.m_progress.setVisible(False)

    def cancel_measure(self) -> None:
        self._stop_collect()
        self.m_status.setText("Medición cancelada.")

    def _tick(self) -> None:
        elapsed = time.time() - self._t0
        self.m_progress.setValue(min(MEASURE_SECONDS, int(elapsed)))
        if elapsed >= MEASURE_SECONDS:
            self._finish()

    def _finish(self) -> None:
        snaps = list(self._snaps)
        self._stop_collect()
        if len(snaps) < 10:
            self.m_status.setText("No se recibieron suficientes datos del monitor; inténtalo de nuevo.")
            return
        label = self.m_label.currentText()
        self.m_status.setText("Contando programas de inicio y servicios…")

        def work():
            m = M.build_measurement(snaps, label, psutil.boot_time(), M.extra_counts())
            self.store.save(m)
            return m

        def done(m: M.Measurement):
            self.ctx.safety.manager.journal.log(f"Medición «{m.label}»: CPU {m.metrics.get('cpu_avg', 0):.1f} %, "
                                                f"RAM en uso {m.metrics.get('ram_used', 0):.0f} MB")
            self.m_status.setText(f"Medición «{m.label}» guardada.")
            self._render_measurements()

        run_async(work, done, lambda e: self.m_status.setText(f"Error al guardar la medición: {e}"))

    def _render_measurements(self) -> None:
        self._meas = self.store.list()
        t = self.m_table
        t.setRowCount(len(self._meas))
        for r, m in enumerate(self._meas):
            t.setCellWidget(r, 0, CellCheckBox())
            vals = [m.when.strftime("%d/%m %H:%M"), m.label, _fmt(m.metrics.get("cpu_avg"), "%"),
                    _fmt(m.metrics.get("ram_used"), "MB"), _fmt(m.metrics.get("processes"), ""),
                    _fmt(m.metrics.get("startup_enabled"), ""), _fmt(m.metrics.get("bg_apps"), "")]
            for c, v in enumerate(vals, start=1):
                t.setItem(r, c, QTableWidgetItem(v))
        t.setFixedHeight(34 * max(len(self._meas), 1) + 36)
        t.setVisible(bool(self._meas))
        self.btn_cmp.setEnabled(len(self._meas) >= 2)
        self.btn_del.setEnabled(bool(self._meas))

    def _checked(self) -> list[M.Measurement]:
        return [m for r, m in enumerate(self._meas)
                if self.m_table.cellWidget(r, 0) is not None and self.m_table.cellWidget(r, 0).isChecked()]

    def _compare(self) -> None:
        ch = self._checked()
        if len(ch) != 2:
            QMessageBox.information(self, "Comparar", "Marca exactamente dos mediciones.")
            return
        a, b = sorted(ch, key=lambda m: m.started)
        CompareDialog(a, b, M.changes_between(self.ctx.safety.manager.journal, a, b), self).exec()

    def _delete(self) -> None:
        ch = self._checked()
        if ch and QMessageBox.question(self, "Eliminar mediciones", f"¿Eliminar {len(ch)} medición(es)?") == \
                QMessageBox.StandardButton.Yes:
            for m in ch:
                self.store.delete(m.id)
            self._render_measurements()


class CompareDialog(QDialog):
    def __init__(self, a: M.Measurement, b: M.Measurement, changes: list, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Comparar mediciones")
        self.setMinimumWidth(760)
        self.setStyleSheet(f"QDialog {{ background: {C.BG}; }}")
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 18)
        head = QLabel(f"<b>A:</b> {a.label} · {a.when:%d/%m/%Y %H:%M}<br><b>B:</b> {b.label} · {b.when:%d/%m/%Y %H:%M}")
        head.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(head)
        rows = M.compare(a, b)
        t = QTableWidget(len(rows), 5)
        t.setHorizontalHeaderLabels(["Métrica", "A", "B", "Diferencia", ""])
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setShowGrid(False)
        t.setAlternatingRowColors(True)
        t.verticalHeader().setDefaultSectionSize(30)
        hh = t.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in range(1, 5):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        for r, row in enumerate(rows):
            t.setItem(r, 0, QTableWidgetItem(row.label))
            t.setItem(r, 1, QTableWidgetItem(_fmt(row.a, row.unit)))
            t.setItem(r, 2, QTableWidgetItem(_fmt(row.b, row.unit)))
            d = row.delta
            t.setItem(r, 3, QTableWidgetItem("—" if d is None else ("+" if d > 0 else "") + _fmt(d, row.unit)))
            it = QTableWidgetItem(row.verdict)
            it.setForeground(QColor({"mejor": C.OK, "peor": C.WARN}.get(row.verdict, C.TEXT_DIM)))
            t.setItem(r, 4, it)
        t.setFixedHeight(30 * len(rows) + 36)
        v.addWidget(t)
        better = sum(1 for r in rows if r.verdict == "mejor")
        worse = sum(1 for r in rows if r.verdict == "peor")
        summary = QLabel(f"{better} métrica(s) mejoran, {worse} empeoran y el resto se mantiene dentro de la variación "
                         "normal.")
        summary.setStyleSheet("font-weight: 600;")
        v.addWidget(summary)
        ch = QLabel("<b>Cambios aplicados entre ambas mediciones:</b><br>" + (
            "<br>".join(f"• {op.title}" for op in changes[:15]) + ("<br>…" if len(changes) > 15 else "")
            if changes else "Ninguno registrado en el Historial (las diferencias se deben a otros factores)."))
        ch.setTextFormat(Qt.TextFormat.RichText)
        ch.setWordWrap(True)
        v.addWidget(ch)
        for c in M.caveats(a, b):
            w = QLabel("⚠ " + c)
            w.setWordWrap(True)
            w.setStyleSheet(f"color: {C.WARN};")
            v.addWidget(w)
        close = QPushButton("Cerrar")
        close.clicked.connect(self.accept)
        v.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
