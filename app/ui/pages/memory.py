"""Página de Memoria RAM: composición, consumo por aplicación, fugas y recomendaciones."""
from __future__ import annotations

import time

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.memory import advisor
from app.core.memory.apps import APP, group_processes, merge_by_product
from app.core.memory.hardware import MemoryHardware
from app.core.memory.leaks import MIN_DURATION_S
from app.core.monitor.models import Snapshot
from app.ui import icons
from app.ui.app_closer import close_apps
from app.ui.format import fmt_bytes, fmt_pct
from app.ui.pages.base import BasePage, Card
from app.ui.theme import C
from app.ui.widgets import LiveChart, ResponsiveGrid, StatRow

SEGMENTS = [
    ("in_use", "En uso", C.RAM, "Memoria que usan ahora los programas y Windows"),
    ("modified", "Modificada", C.WARN, "Datos pendientes de guardarse en disco antes de poder reutilizarse"),
    ("standby", "En espera (caché)", "#4B5B7A", "Caché de archivos usados recientemente. Windows la libera al instante si un programa la necesita"),
    ("free", "Libre", C.BORDER, "Memoria sin ningún uso"),
]
LEVEL_ICON = {"bad": ("alert", C.BAD), "warn": ("alert", C.WARN), "info": ("analysis", C.ACCENT), "ok": ("check", C.OK)}
MAX_ROWS = 30


class CompositionBar(QWidget):
    """Barra horizontal con la composición de la memoria física."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(18)
        self.parts: list[tuple[float, str]] = []

    def set_parts(self, parts: list[tuple[float, str]]) -> None:
        self.parts = parts
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(r, 5, 5)
        p.setClipPath(clip)
        p.fillRect(r, QColor(C.GRID))
        total = sum(v for v, _ in self.parts) or 1
        x = r.left()
        for v, color in self.parts:
            w = r.width() * v / total
            p.fillRect(QRectF(x, r.top(), w, r.height()), QColor(color))
            x += w
        p.end()


class NowCard(Card):
    def __init__(self) -> None:
        super().__init__("Memoria ahora", "memory", C.RAM)
        row = QHBoxLayout()
        self.value = QLabel("—")
        self.value.setObjectName("CardValue")
        self.sub = QLabel("")
        self.sub.setObjectName("Muted")
        row.addWidget(self.value, 0, Qt.AlignmentFlag.AlignBottom)
        row.addWidget(self.sub, 1, Qt.AlignmentFlag.AlignBottom)
        self.body.addLayout(row)
        self.bar = CompositionBar()
        self.body.addWidget(self.bar)
        legend = QGridLayout()
        legend.setHorizontalSpacing(18)
        legend.setVerticalSpacing(4)
        self.legend: dict[str, QLabel] = {}
        for i, (key, label, color, tip) in enumerate(SEGMENTS):
            lbl = QLabel(f"<span style='color:{color}'>■</span> {label}")
            lbl.setTextFormat(Qt.TextFormat.RichText)
            lbl.setObjectName("StatKey")
            lbl.setToolTip(tip)
            val = QLabel("—")
            val.setObjectName("StatVal")
            legend.addWidget(lbl, i // 2, (i % 2) * 2)
            legend.addWidget(val, i // 2, (i % 2) * 2 + 1)
            self.legend[key] = val
        self.body.addLayout(legend)
        self.chart = LiveChart(C.RAM, seconds=120, height=80)
        self.chart.setToolTip("Porcentaje de RAM en uso durante los últimos 2 minutos")
        self.body.addWidget(self.chart)

    def update_from(self, snap: Snapshot, history: list[float]) -> None:
        m = snap.memory
        self.value.setText(fmt_pct(m.percent))
        self.value.setStyleSheet(f"color: {C.for_percent(m.percent, 85, 93)};")
        self.sub.setText(f"{fmt_bytes(m.used)} en uso de {fmt_bytes(m.total)} · {fmt_bytes(m.available)} disponibles")
        modified = m.modified or 0
        in_use = max(0, m.used - modified)
        values = {"in_use": in_use, "modified": modified, "standby": m.standby, "free": m.free}
        parts = [(float(values[k] or 0), color) for k, _, color, _ in SEGMENTS]
        self.bar.set_parts(parts)
        for k, lbl in self.legend.items():
            lbl.setText(fmt_bytes(values[k]) if values[k] is not None else "No disponible")
        self.chart.set_values(history)


class HardwareCard(Card):
    def __init__(self) -> None:
        super().__init__("Tu memoria", "hardware", C.RAM)
        self.rows = {k: StatRow(k) for k in (
            "Instalada", "Utilizable por Windows", "Reservada por el hardware", "Módulos",
            "Comprometida", "Archivo de paginación")}
        for r in self.rows.values():
            self.body.addWidget(r)
        self.body.addStretch(1)

    def update_hw(self, hw: MemoryHardware | None) -> None:
        if hw is None:
            return
        self.rows["Instalada"].set(fmt_bytes(hw.installed, 0) if hw.installed else "No disponible")
        self.rows["Utilizable por Windows"].set(fmt_bytes(hw.usable))
        if hw.reserved is not None:
            self.rows["Reservada por el hardware"].set(
                fmt_bytes(hw.reserved),
                "Memoria que el firmware reserva antes de arrancar Windows, sobre todo para la gráfica "
                "integrada. Es normal en portátiles con gráfica integrada.",
            )
        if hw.modules:
            speeds = {m.configured_mhz or m.speed_mhz for m in hw.modules}
            speed = f" a {'/'.join(str(s) for s in speeds if s)} MHz" if any(speeds) else ""
            slots = f" · {hw.free_slots} ranura{'s' if hw.free_slots != 1 else ''} libre{'s' if hw.free_slots != 1 else ''}" \
                if hw.free_slots is not None else ""
            self.rows["Módulos"].set(
                f"{len(hw.modules)} × {' + '.join(fmt_bytes(m.capacity, 0) for m in hw.modules) if len({m.capacity for m in hw.modules}) > 1 else fmt_bytes(hw.modules[0].capacity, 0)}{speed}{slots}",
                "\n".join(f"{m.slot}: {fmt_bytes(m.capacity, 0)}, {m.configured_mhz or m.speed_mhz or '?'} MHz"
                          for m in hw.modules),
            )
        else:
            self.rows["Módulos"].set("No disponible")
        if hw.pagefiles:
            pf = hw.pagefiles[0]
            mode = "automático" if hw.auto_pagefile else "manual" if hw.auto_pagefile is False else ""
            self.rows["Archivo de paginación"].set(
                f"{fmt_bytes(pf.allocated_mb * 1024**2)} ({mode})" if mode else fmt_bytes(pf.allocated_mb * 1024**2),
                f"{pf.path}\nEn uso: {pf.current_mb} MB · Pico: {pf.peak_mb} MB",
            )
        else:
            self.rows["Archivo de paginación"].set("Sin archivo de paginación" if hw.auto_pagefile is not None else "—")

    def update_snap(self, snap: Snapshot) -> None:
        m = snap.memory
        if m.commit_used and m.commit_limit:
            self.rows["Comprometida"].set(
                f"{fmt_bytes(m.commit_used)} / {fmt_bytes(m.commit_limit)}",
                "Memoria reservada por los programas frente al máximo (RAM + archivo de paginación)",
            )


class RecommendationsCard(Card):
    def __init__(self, page: "MemoryPage") -> None:
        super().__init__("Recomendaciones", "analysis")
        self.page = page
        self.list = QVBoxLayout()
        self.list.setSpacing(10)
        self.body.addLayout(self.list)
        self._key: tuple = ()

    def set_recs(self, recs: list[advisor.Recommendation]) -> None:
        key = tuple((r.id, r.level, r.title) for r in recs)
        if key == self._key:
            return
        self._key = key
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.deleteLater()
        for r in recs:
            self.list.addWidget(self._item(r))

    def _item(self, r: advisor.Recommendation) -> QWidget:
        box = QFrame()
        box.setStyleSheet(f"QFrame {{ background: {C.BG}; border-radius: 10px; }}")
        h = QHBoxLayout(box)
        h.setContentsMargins(14, 12, 14, 12)
        h.setSpacing(12)
        name, color = LEVEL_ICON.get(r.level, ("analysis", C.ACCENT))
        ic = QLabel()
        ic.setPixmap(icons.pixmap(name, color, 20))
        h.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
        v = QVBoxLayout()
        v.setSpacing(4)
        t = QLabel(r.title)
        t.setStyleSheet("font-weight: 600; background: transparent;")
        t.setWordWrap(True)
        v.addWidget(t)
        d = QLabel(r.detail)
        d.setWordWrap(True)
        d.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        v.addWidget(d)
        if r.benefit:
            b = QLabel(f"Beneficio: {r.benefit}")
            b.setWordWrap(True)
            b.setStyleSheet(f"color: {C.TEXT}; font-size: 9pt; background: transparent;")
            v.addWidget(b)
        h.addLayout(v, 1)
        if r.action.get("kind") == "close":
            btn = QPushButton(r.action.get("label", "Cerrar"))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, a=r.action: self.page.close_app(a["keys"], a.get("label", "Cerrar"),
                                                                                a.get("pids")))
            h.addWidget(btn, 0, Qt.AlignmentFlag.AlignVCenter)
        return box


class AppsCard(Card):
    COLS = ["Aplicación", "Tipo", "Procesos", "Memoria privada", "En RAM", "% de la RAM", "Últimos 5 min", ""]
    TIPS = {
        3: "Memoria reservada por la aplicación (incluye la parte que Windows ha movido al disco)",
        4: "Memoria física que ocupa ahora mismo",
        5: "Porcentaje de la RAM física que ocupa ahora mismo",
        6: "Cambio de la memoria privada en los últimos 5 minutos (necesita 1 minuto de datos)",
    }

    def __init__(self, page: "MemoryPage") -> None:
        super().__init__("Aplicaciones por consumo de memoria", "processes", C.RAM)
        self.page = page
        self.show_system = QCheckBox("Incluir sistema y servicios")
        self.show_system.toggled.connect(lambda _: page.refresh_apps(force=True))
        self.title_right.addWidget(self.show_system)
        self.table = QTableWidget(0, len(self.COLS))
        t = self.table
        t.setHorizontalHeaderLabels(self.COLS)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        t.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        t.setShowGrid(False)
        t.setAlternatingRowColors(True)
        t.verticalHeader().setDefaultSectionSize(34)
        t.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        hh = t.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in range(1, 7):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        t.setColumnWidth(7, 90)
        for c in (0, 1):
            t.horizontalHeaderItem(c).setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for c, tip in self.TIPS.items():
            t.horizontalHeaderItem(c).setToolTip(tip)
        self.body.addWidget(t)
        note = QLabel("Memoria privada: la que cada aplicación ha reservado para sí (la columna «Memoria» del "
                      "Administrador de tareas). Los procesos del mismo programa se suman.")
        note.setObjectName("Small")
        note.setWordWrap(True)
        self.body.addWidget(note)
        self.row_keys: list[tuple[str, bool]] = []

    def update_groups(self, groups, total_ram: int, trends: dict[str, int]) -> None:
        groups = groups[:MAX_ROWS]
        t = self.table
        if t.rowCount() != len(groups):
            t.setRowCount(len(groups))
            for r in range(len(groups)):
                btn = QPushButton("Cerrar")
                btn.setObjectName("RowButton")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda _=False, row=r: self._close_row(row))
                t.setCellWidget(r, 7, btn)
            t.setFixedHeight(34 * len(groups) + 36)
        self.row_keys = []
        for r, g in enumerate(groups):
            trend = sum(trends.get(k, 0) for k in g.keys)
            trend_txt = "—" if not any(k in trends for k in g.keys) else (
                f"+{fmt_bytes(trend)}" if trend > 5 * 1024**2 else
                f"−{fmt_bytes(-trend)}" if trend < -5 * 1024**2 else "estable")
            vals = [g.name, g.category, str(g.count), fmt_bytes(g.private_bytes), fmt_bytes(g.working_set),
                    fmt_pct(g.working_set / total_ram * 100, 1) if total_ram else "—", trend_txt]
            for c, v in enumerate(vals):
                it = t.item(r, c)
                if it is None:
                    it = QTableWidgetItem()
                    it.setTextAlignment((Qt.AlignmentFlag.AlignLeft if c < 2 else Qt.AlignmentFlag.AlignRight)
                                        | Qt.AlignmentFlag.AlignVCenter)
                    t.setItem(r, c, it)
                it.setText(v)
            t.item(r, 0).setToolTip(f"{g.key}\n{g.exe or 'Ruta no disponible'}\nPIDs: {', '.join(map(str, g.pids[:20]))}"
                                    f"\nEn RAM física: {fmt_bytes(g.working_set)}")
            closable = g.category == APP and not g.protected
            btn = t.cellWidget(r, 7)
            btn.setEnabled(closable)
            btn.setToolTip("" if closable else "Los procesos del sistema y los servicios no se cierran desde aquí")
            self.row_keys.append((list(g.keys), closable))
            trend_item = t.item(r, 6)
            trend_item.setForeground(QColor(C.WARN if trend_txt.startswith("+") else C.TEXT_DIM))

    def _close_row(self, row: int) -> None:
        if row < len(self.row_keys):
            keys, ok = self.row_keys[row]
            if ok:
                name = self.table.item(row, 0).text()
                self.page.close_app(keys, f"Cerrar {name}")


class LeaksCard(Card):
    def __init__(self) -> None:
        super().__init__("Posibles fugas de memoria", "alert", C.WARN)
        self.status = QLabel("")
        self.status.setObjectName("Muted")
        self.status.setWordWrap(True)
        self.body.addWidget(self.status)
        self.items = QVBoxLayout()
        self.body.addLayout(self.items)
        self._key: tuple = ()

    def update_from(self, detector) -> None:
        observed = detector.observed_seconds
        suspects = detector.suspects()
        if observed < MIN_DURATION_S:
            mins = max(0, int((MIN_DURATION_S - observed) // 60) + 1)
            self.status.setText(
                f"Analizando la evolución de cada programa… Faltan unos {mins} min para tener datos suficientes. "
                "El análisis sigue aunque cambies de página. Se marca un programa solo si su memoria crece de "
                "forma constante durante al menos 10 minutos.")
        elif not suspects:
            self.status.setText(f"Sin fugas detectadas en los últimos {int(min(observed, 1800) // 60)} minutos: "
                                "ningún programa ha crecido de forma sostenida.")
        else:
            self.status.setText("Estos programas no paran de aumentar su memoria. Puede ser una fuga o un uso "
                                "intensivo legítimo (muchas pestañas, un juego cargando). Si no lo esperas, "
                                "reinícialos.")
        key = tuple((s.pid, round(s.current_bytes / 1e7)) for s in suspects)
        if key == self._key:
            return
        self._key = key
        while self.items.count():
            w = self.items.takeAt(0).widget()
            if w:
                w.deleteLater()
        for s in suspects[:5]:
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 4, 0, 4)
            info = QLabel(f"<b>{s.name}</b> (PID {s.pid})<br><span style='color:{C.TEXT_DIM}'>"
                          f"{fmt_bytes(s.start_bytes)} → {fmt_bytes(s.current_bytes)} en {s.minutes:.0f} min · "
                          f"+{s.slope_mb_per_min:.0f} MB/min · constancia {s.r2 * 100:.0f} %</span>")
            info.setTextFormat(Qt.TextFormat.RichText)
            h.addWidget(info, 1)
            chart = LiveChart(C.WARN, seconds=len(s.samples), height=44,
                              y_max=max(v for _, v in s.samples) / 1024**2 * 1.1)
            chart.setFixedWidth(220)
            chart.set_values([v / 1024**2 for _, v in s.samples])
            h.addWidget(chart)
            self.items.addWidget(w)


class MemoryPage(BasePage):
    def __init__(self, ctx) -> None:
        super().__init__("Memoria RAM", "Qué está usando tu memoria, si algo la acapara y cómo reducir el consumo sin trucos dañinos.")
        self.ctx = ctx
        self.monitor = ctx.monitor
        self.ram = ctx.ram
        self.visible_now = False
        self._last_apps = 0.0
        self._last_recs = 0.0
        self._groups = []

        top = ResponsiveGrid(min_item_width=420, max_cols=2)
        self.now = NowCard()
        self.hw = HardwareCard()
        top.add(self.now)
        top.add(self.hw)
        self.content.addWidget(top)

        self.recs = RecommendationsCard(self)
        self.content.addWidget(self.recs)
        self.apps = AppsCard(self)
        self.content.addWidget(self.apps)
        self.leaks = LeaksCard()
        self.content.addWidget(self.leaks)

        why = Card("¿Por qué no hay un botón de «liberar RAM»?", "shield", C.ACCENT)
        txt = QLabel(
            "Los programas que «liberan RAM» vacían la memoria de los procesos y la caché de Windows. El número "
            "baja un momento, pero Windows tiene que volver a leer del disco todo lo que necesitaba, y el equipo "
            "va más lento justo después. La memoria en caché se cede al instante cuando un programa la pide, así "
            "que no es memoria perdida. Lo que de verdad ayuda es que haya menos programas reservando memoria: "
            "cerrar lo que no usas, controlar qué arranca con Windows y detectar programas que la acaparan.")
        txt.setWordWrap(True)
        txt.setObjectName("Muted")
        why.body.addWidget(txt)
        self.content.addWidget(why)
        self.content.addStretch(1)

        self.monitor.updated.connect(self._on_update)
        self.ram.hardware_loaded.connect(self._on_hw)

    # ------------------------------------------------------------- eventos
    def on_show(self) -> None:
        self.visible_now = True
        if self.ram.hardware is None:
            self.ram.load_hardware()
        else:
            self.hw.update_hw(self.ram.hardware)
        if self.monitor.latest:
            self._on_update(self.monitor.latest, force=True)

    def on_hide(self) -> None:
        self.visible_now = False

    def _on_hw(self, hw) -> None:
        self.hw.update_hw(hw)
        if self.visible_now and self.monitor.latest:
            self._on_update(self.monitor.latest, force=True)

    def _on_update(self, snap: Snapshot, force: bool = False) -> None:
        if not self.visible_now:
            return
        hist = [s.memory.percent for s in self.monitor.history]
        self.now.update_from(snap, hist)
        self.hw.update_snap(snap)
        now = time.monotonic()
        if force or now - self._last_apps >= 2:
            self._last_apps = now
            self.refresh_apps(snap=snap)
        if force or now - self._last_recs >= 5:
            self._last_recs = now
            self._groups_all = merge_by_product(group_processes(snap.processes))
            self.recs.set_recs(advisor.recommend(snap.memory, hist, self._groups_all,
                                                 self.ram.hardware, self.ram.detector.suspects()))
            self.leaks.update_from(self.ram.detector)

    def refresh_apps(self, snap: Snapshot | None = None, force: bool = False) -> None:
        snap = snap or self.monitor.latest
        if snap is None:
            return
        groups = merge_by_product(group_processes(snap.processes, include_system=self.apps.show_system.isChecked()))
        self.apps.update_groups(groups, snap.memory.total, self.ram.detector.trend_by_name())

    def close_app(self, keys, label: str, pids=None) -> None:
        close_apps(self, self.ctx.safety.manager.journal, keys, label, pids,
                   on_done=lambda: self.ctx.safety.changed.emit())
