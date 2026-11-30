"""Panel principal: estado del sistema en tiempo real."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.monitor.models import GpuStats, Snapshot
from app.ui import icons
from app.ui.format import fmt_bytes, fmt_mhz, fmt_pct, fmt_rate
from app.ui.monitor_service import MonitorService
from app.ui.pages.base import BasePage, Card
from app.ui.theme import C
from app.ui.widgets import Bar, MetricCard, ResponsiveGrid

TOP_N = 8
LEVEL_TEXT = {"ok": "Sistema en buen estado", "warn": "Requiere atención", "bad": "Problema detectado"}
LEVEL_ICON = {"ok": "check", "warn": "alert", "bad": "alert"}


class HealthBanner(Card):
    def __init__(self) -> None:
        super().__init__()
        top = QHBoxLayout()
        self.icon = QLabel()
        top.addWidget(self.icon)
        col = QVBoxLayout()
        col.setSpacing(2)
        self.title = QLabel("Analizando el sistema…")
        self.title.setStyleSheet("font-size: 13pt; font-weight: 600;")
        self.summary = QLabel("Recogiendo las primeras muestras.")
        self.summary.setObjectName("Muted")
        col.addWidget(self.title)
        col.addWidget(self.summary)
        top.addLayout(col, 1)
        self.body.addLayout(top)
        self.issues = QVBoxLayout()
        self.issues.setSpacing(4)
        self.body.addLayout(self.issues)
        self._last: tuple = ()

    def update_from(self, snap: Snapshot) -> None:
        lvl = snap.health_level
        key = tuple((i.level, i.title, i.detail) for i in snap.health)
        self.icon.setPixmap(icons.pixmap(LEVEL_ICON[lvl], C.level(lvl), 28))
        self.title.setText(LEVEL_TEXT[lvl])
        self.title.setStyleSheet(f"font-size: 13pt; font-weight: 600; color: {C.level(lvl)};")
        self.summary.setText(
            f"{snap.process_count} procesos activos · actualizado cada segundo"
        )
        if key == self._last:
            return
        self._last = key
        while self.issues.count():
            w = self.issues.takeAt(0).widget()
            if w:
                w.deleteLater()
        if lvl == "ok":
            return
        for issue in snap.health:
            lbl = QLabel(f"<b style='color:{C.level(issue.level)}'>●</b>&nbsp; <b>{issue.title}.</b> {issue.detail}")
            lbl.setWordWrap(True)
            lbl.setTextFormat(Qt.TextFormat.RichText)
            self.issues.addWidget(lbl)


class CoresCard(Card):
    def __init__(self, n: int) -> None:
        super().__init__("Uso por núcleo", "hardware", C.CPU)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)
        self.bars: list[tuple[Bar, QLabel]] = []
        rows = (n + 1) // 2
        for i in range(n):
            lbl = QLabel(f"{i + 1}")
            lbl.setObjectName("Small")
            lbl.setFixedWidth(16)
            bar = Bar(C.CPU)
            val = QLabel("—")
            val.setObjectName("Small")
            val.setFixedWidth(38)
            val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            r, c = i % rows, (i // rows) * 3
            grid.addWidget(lbl, r, c)
            grid.addWidget(bar, r, c + 1)
            grid.addWidget(val, r, c + 2)
            self.bars.append((bar, val))
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(4, 1)
        self.body.addLayout(grid)
        self.body.addStretch(1)

    def update_from(self, snap: Snapshot) -> None:
        for (bar, val), p in zip(self.bars, snap.cpu.per_core):
            bar.set_percent(p)
            bar.set_color(C.WARN if p >= 90 else C.CPU)
            val.setText(f"{p:.0f} %")


class TempsCard(Card):
    def __init__(self) -> None:
        super().__init__("Temperaturas", "thermo", C.WARN)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(6)
        self.body.addLayout(self.rows)
        note = QLabel(
            "La temperatura interna de la CPU no está disponible: Windows no la ofrece sin "
            "instalar un driver de terceros, y no lo usamos por seguridad."
        )
        note.setObjectName("Small")
        note.setWordWrap(True)
        self.body.addStretch(1)
        self.body.addWidget(note)
        self._labels: dict[str, QLabel] = {}

    def _row(self, key: str, label: str, tooltip: str) -> QLabel:
        if key not in self._labels:
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            k = QLabel(label)
            k.setObjectName("StatKey")
            k.setToolTip(tooltip)
            v = QLabel("—")
            v.setStyleSheet("font-size: 12pt; font-weight: 600;")
            v.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            h.addWidget(k, 1)
            h.addWidget(v)
            self.rows.addWidget(w)
            self._labels[key] = v
        return self._labels[key]

    def update_from(self, snap: Snapshot) -> None:
        any_temp = False
        for g in snap.gpus:
            if g.temp_c is not None:
                any_temp = True
                v = self._row(f"gpu:{g.luid}", g.name, "Sensor de la GPU (NVIDIA NVML)")
                v.setText(f"{g.temp_c:.0f} °C")
                v.setStyleSheet(f"font-size: 12pt; font-weight: 600; color: {C.for_percent(g.temp_c, 80, 87)};")
        for t in snap.temperatures:
            any_temp = True
            v = self._row(f"acpi:{t.label}", t.label, f"{t.source}. {t.note}")
            v.setText(f"{t.celsius:.0f} °C")
        if not any_temp:
            v = self._row("none", "Sin sensores accesibles", "Este equipo no expone temperaturas a Windows")
            v.setText("No disponible")


class GpuListCard(Card):
    """Todas las GPUs (útil en portátiles con gráfica integrada + dedicada)."""

    def __init__(self, gpus: tuple[GpuStats, ...]) -> None:
        super().__init__("Tarjetas gráficas", "gpu", C.GPU)
        self.items: dict[str, tuple[QLabel, Bar, QLabel]] = {}
        for g in gpus:
            name = QLabel(f"{g.name}  <span style='color:{C.TEXT_MUTED}'>· "
                          f"{'integrada' if g.integrated else 'dedicada'}</span>")
            name.setTextFormat(Qt.TextFormat.RichText)
            bar = Bar(C.GPU)
            detail = QLabel("—")
            detail.setObjectName("Small")
            self.body.addWidget(name)
            self.body.addWidget(bar)
            self.body.addWidget(detail)
            self.body.addSpacing(6)
            self.items[g.luid] = (name, bar, detail)
        if not gpus:
            self.body.addWidget(QLabel("No se detectaron adaptadores gráficos."))
        self.body.addStretch(1)

    def update_from(self, snap: Snapshot) -> None:
        for g in snap.gpus:
            if g.luid not in self.items:
                continue
            _, bar, detail = self.items[g.luid]
            bar.set_percent(g.util_percent)
            busiest = max(g.engine_util.items(), key=lambda kv: kv[1], default=None)
            engine = f" · motor {busiest[0]}" if busiest and busiest[1] >= 1 else ""
            vram = f" · VRAM {fmt_bytes(g.vram_used)} / {fmt_bytes(g.vram_total)}" if not g.integrated else ""
            detail.setText(f"{fmt_pct(g.util_percent)}{engine}{vram}")


class ProcessTable(Card):
    def __init__(self, title: str, icon_name: str, color: str, by: str) -> None:
        super().__init__(title, icon_name, color)
        self.by = by
        self.table = QTableWidget(TOP_N, 3)
        self.table.setHorizontalHeaderLabels(["Proceso", "CPU", "Memoria"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        hh = self.table.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.table.horizontalHeaderItem(0).setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setFixedHeight(28 * TOP_N + 34)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body.addWidget(self.table)
        for r in range(TOP_N):
            for c in range(3):
                it = QTableWidgetItem("")
                if c:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, c, it)

    def update_from(self, snap: Snapshot) -> None:
        key = (lambda p: p.cpu_percent) if self.by == "cpu" else (lambda p: p.private_bytes)
        top = sorted(snap.processes, key=key, reverse=True)[:TOP_N]
        for r in range(TOP_N):
            if r < len(top):
                p = top[r]
                vals = (p.name, f"{p.cpu_percent:.1f} %".replace(".", ","), fmt_bytes(p.private_bytes))
                tip = f"PID {p.pid}\nMemoria privada: {fmt_bytes(p.private_bytes)}\nEn RAM física: {fmt_bytes(p.working_set)}"
            else:
                vals, tip = ("", "", ""), ""
            for c, v in enumerate(vals):
                it = self.table.item(r, c)
                it.setText(v)
                it.setToolTip(tip)


class DashboardPage(BasePage):
    def __init__(self, service: MonitorService) -> None:
        super().__init__("Panel principal", "Estado del sistema en tiempo real, con datos medidos en este equipo.")
        self.service = service
        self.visible_now = False
        self._built_details = False

        self.banner = HealthBanner()
        self.content.addWidget(self.banner)

        self.metrics = ResponsiveGrid(min_item_width=260, max_cols=4, allowed_cols=(1, 2, 4))
        self.cpu = MetricCard("Procesador", "hardware", C.CPU, ["Velocidad", "Núcleos / hilos"])
        self.gpu = MetricCard("Gráfica", "gpu", C.GPU, ["Memoria de vídeo", "Motor más cargado"])
        self.ram = MetricCard("Memoria RAM", "memory", C.RAM, ["Disponible", "Comprometida"])
        self.disk = MetricCard("Disco", "disk", C.DISK, ["Lectura / escritura", "Libre en C:"])
        for w in (self.cpu, self.gpu, self.ram, self.disk):
            self.metrics.add(w)
        self.content.addWidget(self.metrics)

        self.details = ResponsiveGrid(min_item_width=330, max_cols=3)
        self.content.addWidget(self.details)

        self.procs = ResponsiveGrid(min_item_width=420, max_cols=2)
        self.top_cpu = ProcessTable("Más uso de procesador", "processes", C.CPU, "cpu")
        self.top_ram = ProcessTable("Más uso de memoria", "memory", C.RAM, "ram")
        self.procs.add(self.top_cpu)
        self.procs.add(self.top_ram)
        self.content.addWidget(self.procs)
        self.content.addStretch(1)

        self.ram.chart.setToolTip("Porcentaje de RAM física en uso")
        self.disk.chart.setToolTip("Porcentaje de tiempo activo del disco")
        service.updated.connect(self._on_update)

    def _build_details(self, snap: Snapshot) -> None:
        self.cores = CoresCard(len(snap.cpu.per_core))
        self.gpu_list = GpuListCard(snap.gpus)
        self.temps = TempsCard()
        for w in (self.cores, self.gpu_list, self.temps):
            self.details.add(w)
        self._built_details = True

    def on_show(self) -> None:
        self.visible_now = True
        if self.service.latest:
            self._on_update(self.service.latest)

    def on_hide(self) -> None:
        self.visible_now = False

    def _on_update(self, snap: Snapshot) -> None:
        if not self._built_details:
            self._build_details(snap)
        if not self.visible_now:
            return
        hist = list(self.service.history)

        # --- CPU
        c = snap.cpu
        self.cpu.set_value(fmt_pct(c.percent), C.for_percent(c.percent, 85, 95))
        self.cpu.sub.setText("")
        self.cpu.chart.set_values([s.cpu.percent for s in hist])
        self.cpu.stats["Velocidad"].set(
            fmt_mhz(c.freq_mhz),
            "Frecuencia efectiva media (igual que el Administrador de tareas)",
        )
        self.cpu.stats["Núcleos / hilos"].set(f"{c.physical or '—'} / {c.logical}")

        # --- GPU (la dedicada si existe)
        if snap.gpus:
            g = snap.gpus[0]
            self.gpu.set_value(fmt_pct(g.util_percent), C.for_percent(g.util_percent, 101, 101))
            self.gpu.sub.setText(g.name.replace("NVIDIA ", "").replace("(TM)", ""))
            self.gpu.chart.set_values([s.gpus[0].util_percent or 0 for s in hist if s.gpus])
            self.gpu.stats["Memoria de vídeo"].set(
                f"{fmt_bytes(g.vram_used)} / {fmt_bytes(g.vram_total)}" if g.vram_used is not None else "No disponible"
            )
            busiest = max(g.engine_util.items(), key=lambda kv: kv[1], default=("—", 0))
            self.gpu.stats["Motor más cargado"].set(
                f"{busiest[0]} ({busiest[1]:.0f} %)" if busiest[1] >= 1 else "En reposo",
                "Uso medido con los contadores 'GPU Engine' de Windows (mismo método que el Administrador de tareas)",
            )
        else:
            self.gpu.set_value("—")
            self.gpu.sub.setText("No se detectó GPU")

        # --- RAM
        m = snap.memory
        self.ram.set_value(fmt_pct(m.percent), C.for_percent(m.percent, 85, 93))
        self.ram.sub.setText(f"{fmt_bytes(m.used)} de {fmt_bytes(m.total)}")
        self.ram.chart.set_values([s.memory.percent for s in hist])
        self.ram.stats["Disponible"].set(
            fmt_bytes(m.available),
            "Memoria que las aplicaciones pueden usar ya (incluye la caché reutilizable"
            + (f": {fmt_bytes(m.cached)}" if m.cached is not None else "") + ")",
        )
        if m.commit_used and m.commit_limit:
            self.ram.stats["Comprometida"].set(
                f"{fmt_bytes(m.commit_used)} / {fmt_bytes(m.commit_limit)}",
                "Memoria reservada por los programas frente al límite (RAM + archivo de paginación)",
            )

        # --- Disco
        d = snap.disk
        self.disk.set_value(fmt_pct(d.active_percent) if d.active_percent is not None else "—",
                            C.for_percent(d.active_percent, 80, 95))
        self.disk.sub.setText("tiempo activo")
        self.disk.chart.set_values([s.disk.active_percent or 0 for s in hist])
        self.disk.stats["Lectura / escritura"].set(f"{fmt_rate(d.read_bps)} / {fmt_rate(d.write_bps)}")
        self.disk.stats["Libre en C:"].set(
            f"{fmt_bytes(d.system_free)} de {fmt_bytes(d.system_total)}" if d.system_total else "—"
        )

        self.banner.update_from(snap)
        self.cores.update_from(snap)
        self.gpu_list.update_from(snap)
        self.temps.update_from(snap)
        self.top_cpu.update_from(snap)
        self.top_ram.update_from(snap)
