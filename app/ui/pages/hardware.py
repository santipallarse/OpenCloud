"""Página de diagnóstico de hardware."""
from __future__ import annotations

import os
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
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

from app.core.hardware import analysis as A
from app.core.hardware.inventory import Inventory, collect
from app.core.hardware.report import to_text
from app.ui import icons
from app.ui.format import fmt_bytes
from app.ui.pages.base import BasePage, Card
from app.ui.tasks import run_async
from app.ui.theme import C
from app.ui.widgets import ResponsiveGrid, StatRow

LEVEL_ICON = {"bad": ("alert", C.BAD), "warn": ("alert", C.WARN), "info": ("analysis", C.ACCENT), "ok": ("check", C.OK)}


def _d(d) -> str:
    return d.strftime("%d/%m/%Y") if d else "—"


class InfoCard(Card):
    def __init__(self, title: str, icon_name: str, color: str) -> None:
        super().__init__(title, icon_name, color)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(4)
        self.body.addLayout(self.rows)
        self.body.addStretch(1)

    def set_rows(self, rows: list[tuple[str, str]]) -> None:
        while self.rows.count():
            w = self.rows.takeAt(0).widget()
            if w:
                w.deleteLater()
        for k, v in rows:
            r = StatRow(k)
            r.set(v, v)
            self.rows.addWidget(r)


class HardwarePage(BasePage):
    def __init__(self, ctx) -> None:
        super().__init__("Diagnóstico de hardware",
                         "Qué tiene tu equipo, si algo está mal configurado y qué limita el rendimiento.")
        self.ctx = ctx
        self.inv: Inventory | None = None
        self.findings: list[A.Finding] = []
        self._loading = False

        self.btn_refresh = QPushButton("Actualizar")
        self.btn_refresh.clicked.connect(self.reload)
        self.btn_export = QPushButton("Exportar informe…")
        self.btn_export.clicked.connect(self._export)
        self.btn_export.setEnabled(False)
        self.header_right.addWidget(self.btn_refresh)
        self.header_right.addWidget(self.btn_export)

        self.diag = Card("Diagnóstico", "analysis", C.ACCENT)
        self.diag_list = QVBoxLayout()
        self.diag_list.setSpacing(8)
        self.diag.body.addLayout(self.diag_list)
        self.status = QLabel("Leyendo el hardware del equipo…")
        self.status.setObjectName("Muted")
        self.status.setWordWrap(True)
        self.diag.body.addWidget(self.status)
        self.content.addWidget(self.diag)

        grid = ResponsiveGrid(min_item_width=420, max_cols=2)
        self.c_sys = InfoCard("Equipo y sistema", "windows", C.TEXT_DIM)
        self.c_cpu = InfoCard("Procesador", "hardware", C.CPU)
        self.c_gpu = InfoCard("Gráficas", "gpu", C.GPU)
        self.c_ram = InfoCard("Memoria", "memory", C.RAM)
        self.c_disk = InfoCard("Almacenamiento", "disk", C.DISK)
        self.c_disp = InfoCard("Pantalla y batería", "dashboard", C.OK)
        for c in (self.c_sys, self.c_cpu, self.c_gpu, self.c_ram, self.c_disk, self.c_disp):
            grid.add(c)
        self.content.addWidget(grid)

        self.drv_card = Card("Controladores de gráfica, sonido y red", "hardware", C.TEXT_DIM)
        self.drv = QTableWidget(0, 4)
        self.drv.setHorizontalHeaderLabels(["Dispositivo", "Versión", "Fecha", "Fabricante"])
        t = self.drv
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        t.setShowGrid(False)
        t.setAlternatingRowColors(True)
        t.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        t.verticalHeader().setDefaultSectionSize(30)
        hh = t.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in (1, 2, 3):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.drv_card.body.addWidget(t)
        self.content.addWidget(self.drv_card)
        self.content.addStretch(1)
        self._loaded = False

    # ----------------------------------------------------------------- carga
    def on_show(self) -> None:
        if not self._loaded:
            self._loaded = True
            self.reload()

    def reload(self) -> None:
        if self._loading:
            return
        self._loading = True
        self.btn_refresh.setEnabled(False)
        self.status.setText("Leyendo el hardware del equipo… (unos segundos)")
        self.status.setVisible(True)

        def done(inv: Inventory):
            self._loading = False
            self.btn_refresh.setEnabled(True)
            self.btn_export.setEnabled(True)
            self.inv = inv
            sessions = self.ctx.gaming.store.list(limit=50) if getattr(self.ctx, "gaming", None) else []
            self.findings = A.analyze(inv, sessions)
            self._render()

        def error(exc):
            self._loading = False
            self.btn_refresh.setEnabled(True)
            self.status.setText(f"No se pudo leer el hardware: {exc}")

        run_async(collect, done, error)

    # ---------------------------------------------------------------- pintar
    def _render(self) -> None:
        inv = self.inv
        while self.diag_list.count():
            w = self.diag_list.takeAt(0).widget()
            if w:
                w.deleteLater()
        for f in self.findings:
            self.diag_list.addWidget(self._finding(f))
        problems = sum(1 for f in self.findings if f.level in ("bad", "warn"))
        self.status.setText(
            (f"{problems} aspecto(s) a revisar." if problems else "No se han encontrado problemas.")
            + (" Juega una partida con la aplicación abierta para saber qué limita el rendimiento en tus juegos."
               if not any(f.area == "Juegos" for f in self.findings) else "")
            + (f" No se pudo leer: {', '.join(inv.errors)}." if inv.errors else ""))

        s = inv.system
        self.c_sys.set_rows([
            ("Equipo", f"{s.manufacturer or ''} {s.model or ''}".strip() or "—"),
            ("Tipo", s.pc_type or "—"),
            ("Placa base", s.board or "—"),
            ("BIOS", f"{s.bios_version or ''} ({_d(s.bios_date)})"),
            ("Windows", f"{s.os_name or ''} {s.os_version or ''}".strip()),
            ("Compilación", s.os_build or "—"),
            ("Instalado el", _d(s.os_installed)),
            ("Encendido desde", s.last_boot.strftime("%d/%m %H:%M") if s.last_boot else "—"),
        ])
        c = inv.cpu
        self.c_cpu.set_rows([
            ("Modelo", c.name), ("Núcleos / hilos", f"{c.cores} / {c.threads}"),
            ("Frecuencia base", f"{(c.base_mhz or 0) / 1000:.1f} GHz".replace(".", ",")),
            ("Caché L2 / L3", f"{(c.l2_kb or 0) // 1024} MB / {(c.l3_kb or 0) // 1024} MB"),
            ("Zócalo", c.socket or "—"),
        ] if c else [("Procesador", "No se pudo leer")])
        rows = []
        for g in inv.gpus:
            rows.append((g.name, f"{'integrada' if g.integrated else 'dedicada'} · {fmt_bytes(g.vram, 0)}"))
            rows.append(("   Controlador", f"{g.nvidia_driver or g.driver_version} ({_d(g.driver_date)})"))
            if g.pcie_width:
                rows.append(("   Conexión", f"PCIe {g.pcie_gen}.0 x{g.pcie_width} (admite x{g.pcie_max_width})"))
            if g.max_core_mhz:
                rows.append(("   Frecuencia máx.", f"{g.max_core_mhz} MHz núcleo · {g.max_mem_mhz} MHz memoria"))
        self.c_gpu.set_rows(rows or [("Gráficas", "No se pudieron leer")])
        rows = [("Total", fmt_bytes(inv.ram_total, 1)),
                ("Ranuras", f"{len(inv.ram)} ocupadas de {inv.ram_slots or '?'}"),
                ("Canales", "Doble canal" if (inv.channels or 0) >= 2 else "Un canal" if inv.channels == 1 else "—")]
        for m in inv.ram:
            rows.append((m.slot, f"{fmt_bytes(m.capacity, 0)} {m.kind or ''} a {m.configured_mhz} MHz · "
                                 f"{m.manufacturer or ''}"))
        self.c_ram.set_rows(rows)
        rows = []
        for d in inv.disks:
            rows.append((f"{d.letter}:", f"{d.model or ''} · {d.media or '?'} {d.bus or ''}"))
            rows.append(("   Espacio", f"{fmt_bytes(d.free)} libres de {fmt_bytes(d.total)}"))
            rows.append(("   Estado", d.health or "—"))
            if d.temperature_c is not None:
                rows.append(("   Temperatura / desgaste", f"{d.temperature_c} °C / {d.wear_pct} %"))
        if "salud del disco" in inv.errors:
            rows.append(("Temperatura y desgaste", "requiere administrador"))
        self.c_disk.set_rows(rows)
        rows = []
        for m in inv.displays:
            rows.append(("Pantalla", f"{m.width}×{m.height} a {m.refresh} Hz"))
            rows.append(("   Máximo", f"{m.native_width}×{m.native_height} · {m.max_refresh} Hz"))
        b = inv.battery
        if b:
            rows.append(("Batería", f"{b.charge_pct} % · {'enchufado' if b.on_ac else 'con batería'}"))
            if b.health_pct is not None:
                rows.append(("   Salud", f"{b.health_pct:.0f} % de la capacidad original · {b.cycles} ciclos"))
        self.c_disp.set_rows(rows or [("Pantalla", "—")])

        t = self.drv
        t.setRowCount(len(inv.drivers))
        for r, d in enumerate(inv.drivers):
            for col, v in enumerate((d.device, d.version or "—", _d(d.date), d.provider or "—")):
                t.setItem(r, col, QTableWidgetItem(v))
        t.setFixedHeight(30 * max(len(inv.drivers), 1) + 36)

    def _finding(self, f: A.Finding) -> QWidget:
        box = QFrame()
        box.setObjectName("FindingBox")
        box.setStyleSheet(f"QFrame#FindingBox {{ background: {C.BG}; border-radius: 10px; }}")
        h = QHBoxLayout(box)
        h.setContentsMargins(14, 10, 14, 10)
        name, color = LEVEL_ICON[f.level]
        ic = QLabel()
        ic.setPixmap(icons.pixmap(name, color, 18))
        h.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
        v = QVBoxLayout()
        v.setSpacing(2)
        t = QLabel(f"<span style='color:{C.TEXT_DIM}'>{f.area} ·</span> <b>{f.title}</b>")
        t.setTextFormat(Qt.TextFormat.RichText)
        t.setWordWrap(True)
        d = QLabel(f.detail)
        d.setWordWrap(True)
        d.setObjectName("Muted")
        v.addWidget(t)
        v.addWidget(d)
        h.addLayout(v, 1)
        if f.action.get("kind") == "open":
            b = QPushButton(f.action.get("label", "Abrir"))
            b.clicked.connect(lambda _=False, tgt=f.action["target"]: os.startfile(tgt))  # noqa: S606
            h.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        return box

    # --------------------------------------------------------------- informe
    def _export(self) -> None:
        if not self.inv:
            return
        default = os.path.join(os.path.expanduser("~"), "Documents",
                               f"informe_hardware_{datetime.now():%Y%m%d-%H%M}.txt")
        path, _ = QFileDialog.getSaveFileName(self, "Guardar informe", default, "Texto (*.txt)")
        if not path:
            return
        text = to_text(self.inv, self.findings)
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
        except OSError as exc:
            QMessageBox.warning(self, "Exportar informe", f"No se pudo guardar: {exc}")
            return
        QApplication.clipboard().setText(text)
        QMessageBox.information(self, "Exportar informe", f"Informe guardado en:\n{path}\n\nTambién se ha copiado al "
                                                          "portapapeles.")
