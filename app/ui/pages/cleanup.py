"""Página de limpieza y almacenamiento."""
from __future__ import annotations

import os
import subprocess
import threading
from datetime import datetime

import psutil
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.cleanup import storage as S
from app.core.cleanup import targets as T
from app.ui.dialogs import BusyDialog
from app.ui.format import fmt_bytes
from app.ui.pages.base import BasePage, Card
from app.ui.tasks import run_async
from app.ui.theme import C
from app.ui.widgets import Bar, CellCheckBox
from app.utils.admin import is_admin
from app.utils.paths import data_dir, logs_dir

BIG_FOLDER_HINT = 10 * 1024 ** 3


def _open_location(path: str) -> None:
    subprocess.Popen(["explorer", "/select,", path])  # noqa: S603,S607


class ExclusionsDialog(QDialog):
    def __init__(self, exclusions: T.Exclusions, parent=None) -> None:
        super().__init__(parent)
        self.ex = exclusions
        self.setWindowTitle("Carpetas excluidas de la limpieza")
        self.setMinimumWidth(560)
        self.setStyleSheet(f"QDialog {{ background: {C.BG}; }}")
        v = QVBoxLayout(self)
        info = QLabel("Nada dentro de estas carpetas se borrará nunca. Las de Optimizador PC vienen por defecto: "
                      "%TEMP%\\claude contiene los datos de trabajo de las sesiones de Claude Code.")
        info.setWordWrap(True)
        info.setObjectName("Muted")
        v.addWidget(info)
        self.list = QListWidget()
        v.addWidget(self.list)
        b = QHBoxLayout()
        add = QPushButton("Añadir carpeta…")
        add.clicked.connect(self._add)
        self.rm = QPushButton("Quitar")
        self.rm.clicked.connect(self._remove)
        close = QPushButton("Cerrar")
        close.clicked.connect(self.accept)
        b.addWidget(add)
        b.addWidget(self.rm)
        b.addStretch(1)
        b.addWidget(close)
        v.addLayout(b)
        self._fill()

    def _fill(self) -> None:
        self.list.clear()
        for f in T.default_exclusions():
            self.list.addItem(f"{f}   (por defecto)")
        for f in self.ex.user:
            self.list.addItem(f)

    def _add(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Carpeta que no se limpiará nunca")
        if d:
            self.ex.add(d)
            self._fill()

    def _remove(self) -> None:
        it = self.list.currentItem()
        if it and not it.text().endswith("(por defecto)"):
            self.ex.remove(it.text())
            self._fill()


class CleanupPage(BasePage):
    analysis_progress = Signal(int, int)

    def __init__(self, ctx) -> None:
        super().__init__("Limpieza y almacenamiento",
                         "Archivos temporales que se pueden borrar con seguridad y qué es lo que más ocupa en tu disco.")
        self.ctx = ctx
        self.journal = ctx.safety.manager.journal
        self.exclusions = T.Exclusions(data_dir() / "cleanup_exclusions.json")
        self.scans: dict[str, T.ScanResult] = {}
        self._loaded = False
        self._cancel: threading.Event | None = None

        # --- Unidades
        self.drives_card = Card("Unidades", "disk", C.DISK)
        self.drives_box = QVBoxLayout()
        self.drives_card.body.addLayout(self.drives_box)
        self.content.addWidget(self.drives_card)

        # --- Limpieza
        self.clean_card = Card("Archivos temporales y cachés", "cleanup", C.ACCENT)
        intro = QLabel("Solo carpetas que Windows y los programas recrean solos. Nunca documentos ni archivos del "
                       "sistema. Borrar no se puede deshacer, por eso se muestra antes lo que se va a eliminar.")
        intro.setWordWrap(True)
        intro.setObjectName("Muted")
        self.clean_card.body.addWidget(intro)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["", "Qué", "Tamaño", "Archivos", "Estado"])
        t = self.table
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        t.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        t.setShowGrid(False)
        t.setAlternatingRowColors(True)
        t.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        t.verticalHeader().setDefaultSectionSize(40)
        hh = t.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        t.setColumnWidth(0, 36)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for c in (2, 3, 4):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.clean_card.body.addWidget(t)
        b = QHBoxLayout()
        self.btn_clean = QPushButton("Limpiar lo seleccionado")
        self.btn_clean.setObjectName("Primary")
        self.btn_clean.clicked.connect(self._clean)
        self.btn_rescan = QPushButton("Volver a analizar")
        self.btn_rescan.clicked.connect(self._scan)
        self.btn_ex = QPushButton("Carpetas excluidas…")
        self.btn_ex.clicked.connect(self._edit_exclusions)
        b.addWidget(self.btn_clean)
        b.addWidget(self.btn_rescan)
        b.addWidget(self.btn_ex)
        b.addStretch(1)
        self.clean_card.body.addLayout(b)
        self.clean_status = QLabel("")
        self.clean_status.setObjectName("Small")
        self.clean_status.setWordWrap(True)
        self.clean_card.body.addWidget(self.clean_status)
        self.content.addWidget(self.clean_card)

        # --- Papelera y archivos del sistema
        self.misc_card = Card("Papelera y archivos del sistema", "windows", C.TEXT_DIM)
        self.misc_text = QLabel("")
        self.misc_text.setWordWrap(True)
        self.misc_text.setTextFormat(Qt.TextFormat.RichText)
        self.misc_card.body.addWidget(self.misc_text)
        mb = QHBoxLayout()
        self.btn_bin = QPushButton("Vaciar la Papelera")
        self.btn_bin.clicked.connect(self._empty_bin)
        sense = QPushButton("Abrir Sensor de almacenamiento de Windows")
        sense.clicked.connect(lambda: os.startfile("ms-settings:storagesense"))  # noqa: S606
        mb.addWidget(self.btn_bin)
        mb.addWidget(sense)
        mb.addStretch(1)
        self.misc_card.body.addLayout(mb)
        self.content.addWidget(self.misc_card)

        # --- Qué ocupa más
        self.an_card = Card("Qué ocupa más espacio", "analysis", C.WARN)
        self.an_text = QLabel("Analiza tu carpeta de usuario para ver qué carpetas y archivos ocupan más. Solo se "
                              "lee: la aplicación nunca borra tus archivos.")
        self.an_text.setWordWrap(True)
        self.an_text.setObjectName("Muted")
        self.an_card.body.addWidget(self.an_text)
        ab = QHBoxLayout()
        self.btn_an = QPushButton("Analizar mi carpeta de usuario")
        self.btn_an.setObjectName("Primary")
        self.btn_an.clicked.connect(lambda: self._analyze(S.user_profile()))
        other = QPushButton("Analizar otra carpeta…")
        other.clicked.connect(self._analyze_other)
        self.btn_stop = QPushButton("Detener")
        self.btn_stop.setVisible(False)
        self.btn_stop.clicked.connect(lambda: self._cancel and self._cancel.set())
        ab.addWidget(self.btn_an)
        ab.addWidget(other)
        ab.addWidget(self.btn_stop)
        ab.addStretch(1)
        self.an_card.body.addLayout(ab)
        self.hints = QLabel("")
        self.hints.setWordWrap(True)
        self.hints.setStyleSheet(f"color: {C.WARN};")
        self.hints.setVisible(False)
        self.an_card.body.addWidget(self.hints)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Carpeta", "Tamaño", "% del total"])
        self.tree.setStyleSheet("QTreeWidget { background: transparent; border: none; }")
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setMinimumHeight(260)
        self.tree.setVisible(False)
        self.tree.setToolTip("Doble clic para abrir la carpeta en el Explorador")
        self.tree.itemDoubleClicked.connect(lambda it, _c: _open_location(it.data(0, Qt.ItemDataRole.UserRole)))
        self.an_card.body.addWidget(self.tree)
        self.big_label = QLabel("Archivos más grandes")
        self.big_label.setObjectName("CardTitle")
        self.big_label.setVisible(False)
        self.an_card.body.addWidget(self.big_label)
        self.big = QTableWidget(0, 3)
        self.big.setHorizontalHeaderLabels(["Archivo", "Tamaño", ""])
        self.big.verticalHeader().setVisible(False)
        self.big.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.big.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.big.setShowGrid(False)
        self.big.setAlternatingRowColors(True)
        self.big.verticalHeader().setDefaultSectionSize(34)
        self.big.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        bh = self.big.horizontalHeader()
        bh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        bh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        bh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        bh.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.big.setColumnWidth(2, 130)
        self.big.setVisible(False)
        self.an_card.body.addWidget(self.big)
        self.content.addWidget(self.an_card)
        self.content.addStretch(1)

        self.analysis_progress.connect(self._on_progress)

    # ------------------------------------------------------------- carga
    def on_show(self) -> None:
        if not self._loaded:
            self._loaded = True
            self._load_drives()
            self._load_misc()
            self._scan()

    def _load_drives(self) -> None:
        def done(drives):
            while self.drives_box.count():
                w = self.drives_box.takeAt(0).widget()
                if w:
                    w.deleteLater()
            for d in drives:
                w = QWidget()
                v = QVBoxLayout(w)
                v.setContentsMargins(0, 4, 0, 4)
                kind = " · ".join(x for x in (d.media, d.bus) if x)
                head = QLabel(f"<b>{d.letter}:</b> {d.model or ''} <span style='color:{C.TEXT_DIM}'>"
                              f"{('· ' + kind) if kind else ''}{(' · estado ' + d.health) if d.health else ''}</span>")
                head.setTextFormat(Qt.TextFormat.RichText)
                bar = Bar(C.BAD if d.percent >= 95 else C.WARN if d.percent >= 88 else C.DISK)
                bar.set_percent(d.percent)
                sub = QLabel(f"{fmt_bytes(d.free)} libres de {fmt_bytes(d.total)} ({100 - d.percent:.0f} % libre)")
                sub.setObjectName("Small")
                v.addWidget(head)
                v.addWidget(bar)
                v.addWidget(sub)
                self.drives_box.addWidget(w)

        run_async(S.drives, done, lambda e: None)

    def _load_misc(self) -> None:
        def done(res):
            rb, sysf = res
            parts = []
            if rb is None:
                parts.append("Papelera: no se pudo leer.")
            else:
                parts.append(f"<b>Papelera:</b> {rb[1]} elemento(s), {fmt_bytes(rb[0])}.")
            self.btn_bin.setEnabled(bool(rb and rb[1]))
            pf = sysf.get("pagefile.sys")
            if pf:
                parts.append(f"<b>Archivo de paginación</b> (pagefile.sys): {fmt_bytes(pf)}. Windows lo usa como "
                             "memoria extra; con poca RAM es necesario y no se debe borrar ni desactivar.")
            hf = sysf.get("hiberfil.sys")
            if hf:
                parts.append(f"<b>Hibernación</b> (hiberfil.sys): {fmt_bytes(hf)}. Se libera desactivando la "
                             "hibernación, pero también desactiva el «inicio rápido» de Windows.")
            elif sysf:
                parts.append("<b>Hibernación:</b> desactivada (no ocupa espacio).")
            self.misc_text.setText("<br><br>".join(parts))

        run_async(lambda: (S.recycle_bin(), S.system_files()), done, lambda e: None)

    # ------------------------------------------------------------ limpieza
    def _scan(self) -> None:
        self.btn_rescan.setEnabled(False)
        self.btn_clean.setEnabled(False)
        self.clean_status.setText("Analizando…")
        ex = self.exclusions.all

        def work():
            running = T.running_names()
            return {t.id: T.scan(t, ex, running=running) for t in T.TARGETS}

        def done(scans):
            self.scans = scans
            self.btn_rescan.setEnabled(True)
            self._render_targets()

        def error(exc):
            self.btn_rescan.setEnabled(True)
            self.clean_status.setText(f"Error al analizar: {exc}")

        run_async(work, done, error)

    def _render_targets(self) -> None:
        t = self.table
        t.setRowCount(len(T.TARGETS))
        admin = is_admin()
        self._checks: dict[str, CellCheckBox] = {}
        for r, target in enumerate(T.TARGETS):
            sc = self.scans.get(target.id)
            box = CellCheckBox()
            status, color = "", C.TEXT_DIM
            ok = sc is not None and sc.count > 0
            if target.requires_admin and not admin:
                status, ok = "Requiere administrador", False
            elif sc and sc.blocked:
                status, ok = f"Cierra {sc.blocked} para limpiarlo", False
                color = C.WARN
            elif sc and sc.count == 0:
                status = "Nada que limpiar"
            elif sc:
                extra = []
                if sc.skipped_recent:
                    extra.append(f"{sc.skipped_recent} recientes se conservan")
                if sc.skipped_excluded:
                    extra.append(f"{sc.skipped_excluded} en carpetas excluidas")
                status, color = "Se puede limpiar" + (f" · {', '.join(extra)}" if extra else ""), C.OK
            if target.note and ok:
                status += " · ⚠"
                color = C.WARN if not target.default_on else color
            box.setEnabled(ok)
            box.setChecked(ok and target.default_on)
            box.toggled.connect(lambda *_: self._update_total())
            self._checks[target.id] = box
            t.setCellWidget(r, 0, box)
            name = QTableWidgetItem(target.name)
            tip = target.description + (f"\n\n⚠ {target.note}" if target.note else "")
            if sc and sc.biggest:
                tip += "\n\nLo más grande:\n" + "\n".join(f"{fmt_bytes(s)}  {p}" for p, s in sc.biggest)
            name.setToolTip(tip)
            t.setItem(r, 1, name)
            t.setItem(r, 2, QTableWidgetItem(fmt_bytes(sc.size) if sc else "—"))
            t.setItem(r, 3, QTableWidgetItem(str(sc.count) if sc else "—"))
            st = QTableWidgetItem(status)
            st.setForeground(QColor(color))
            st.setToolTip(target.note or target.description)
            t.setItem(r, 4, st)
        t.setFixedHeight(40 * len(T.TARGETS) + 36)
        self._update_total()

    def _selected(self) -> list[T.CleanTarget]:
        return [t for t in T.TARGETS if self._checks.get(t.id) and self._checks[t.id].isChecked()]

    def _update_total(self) -> None:
        sel = self._selected()
        total = sum(self.scans[t.id].size for t in sel if t.id in self.scans)
        self.btn_clean.setEnabled(bool(sel) and total > 0)
        self.btn_clean.setText(f"Limpiar lo seleccionado ({fmt_bytes(total)})" if sel else "Limpiar lo seleccionado")
        self.clean_status.setText("Pasa el ratón por encima de cada fila para ver qué incluye y lo más grande que "
                                  "contiene.")

    def _clean(self) -> None:
        sel = self._selected()
        if not sel:
            return
        total = sum(self.scans[t.id].size for t in sel)
        files = sum(self.scans[t.id].count for t in sel)
        lines = "\n".join(f"• {t.name}: {fmt_bytes(self.scans[t.id].size)}" + (f"\n   ⚠ {t.note}" if t.note else "")
                          for t in sel)
        if QMessageBox.question(
            self, "Limpiar archivos",
            f"Se borrarán {files} archivos ({fmt_bytes(total)}):\n\n{lines}\n\n"
            "Son temporales y cachés que se vuelven a crear solos, pero borrar NO se puede deshacer. Los archivos "
            "en uso se omiten. ¿Continuar?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        drive = os.environ.get("SystemDrive", "C:") + "\\"
        ex = self.exclusions.all
        scans = {t.id: self.scans[t.id] for t in sel}

        def work():
            before = psutil.disk_usage(drive).free
            results = [T.clean(t, scans[t.id], ex) for t in sel]
            after = psutil.disk_usage(drive).free
            log_file = logs_dir() / f"limpieza_{datetime.now():%Y%m%d-%H%M%S}.txt"
            with open(log_file, "w", encoding="utf-8") as f:
                for t, r in zip(sel, results):
                    f.write(f"# {t.name}: {r.deleted} archivos, {r.deleted_bytes} bytes, {r.in_use} en uso\n")
                    f.writelines(p + "\n" for p in r.deleted_paths)
            return results, before, after, log_file

        dlg = BusyDialog("Limpiando archivos temporales…", self)

        def done(res):
            dlg.finish()
            results, before, after, log_file = res
            deleted = sum(r.deleted for r in results)
            freed = sum(r.deleted_bytes for r in results)
            in_use = sum(r.in_use for r in results)
            for t, r in zip(sel, results):
                self.journal.log(f"Limpieza «{t.name}»: {r.deleted} archivos ({fmt_bytes(r.deleted_bytes)})"
                                 + (f", {r.in_use} en uso omitidos" if r.in_use else ""))
            self.ctx.safety.changed.emit()
            real = after - before
            QMessageBox.information(
                self, "Limpieza terminada",
                f"✔ Borrados {deleted} archivos ({fmt_bytes(freed)}).\n"
                + (f"Se omitieron {in_use} archivos en uso.\n" if in_use else "")
                + f"\nEspacio libre en {drive[:2]}: {fmt_bytes(before)} → {fmt_bytes(after)} "
                  f"({'+' if real >= 0 else ''}{fmt_bytes(real)} medido).\n"
                  "(La medida real puede variar si otros programas escriben en el disco a la vez.)\n\n"
                  f"Lista de lo borrado: {log_file}")
            self._scan()
            self._load_drives()

        def error(exc):
            dlg.finish()
            QMessageBox.warning(self, "Limpieza", f"Error durante la limpieza: {exc}")
            self._scan()

        run_async(work, done, error)
        dlg.open()

    def _edit_exclusions(self) -> None:
        ExclusionsDialog(self.exclusions, self).exec()
        self._scan()

    def _empty_bin(self) -> None:
        rb = S.recycle_bin()
        if not rb or not rb[1]:
            return
        if QMessageBox.question(
            self, "Vaciar la Papelera",
            f"Se eliminarán definitivamente {rb[1]} elemento(s) ({fmt_bytes(rb[0])}) de la Papelera. "
            "No se podrán recuperar. ¿Continuar?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return

        def done(_):
            self.journal.log(f"Papelera vaciada: {rb[1]} elementos ({fmt_bytes(rb[0])})")
            self.ctx.safety.changed.emit()
            self._load_misc()
            self._load_drives()

        run_async(S.empty_recycle_bin, done, lambda e: QMessageBox.warning(self, "Papelera", str(e)))

    # ------------------------------------------------------------- análisis
    def _analyze_other(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Carpeta a analizar", S.user_profile())
        if d:
            self._analyze(d)

    def _on_progress(self, files: int, total: int) -> None:
        self.an_text.setText(f"Analizando… {files:,} archivos, {fmt_bytes(total)}".replace(",", "."))

    def _analyze(self, root: str) -> None:
        self._cancel = threading.Event()
        self.btn_an.setEnabled(False)
        self.btn_stop.setVisible(True)
        self.an_text.setText(f"Analizando {root}…")
        cancel = self._cancel

        def done(rep: S.FolderReport):
            self.btn_an.setEnabled(True)
            self.btn_stop.setVisible(False)
            self._render_report(rep)

        def error(exc):
            self.btn_an.setEnabled(True)
            self.btn_stop.setVisible(False)
            self.an_text.setText(f"Error al analizar: {exc}")

        run_async(lambda: S.analyze_folder(root, lambda f, t: self.analysis_progress.emit(f, t), cancel), done, error)

    def _render_report(self, rep: S.FolderReport) -> None:
        txt = (f"{rep.root}: {fmt_bytes(rep.total)} en {rep.files:,} archivos".replace(",", ".")
               + (" (análisis detenido: datos parciales)" if rep.cancelled else "")
               + (f". Además, {fmt_bytes(rep.cloud_only_bytes)} están solo en la nube de OneDrive y no ocupan "
                  "disco" if rep.cloud_only_bytes else "")
               + (f". {rep.inaccessible} elementos sin permiso de lectura" if rep.inaccessible else "") + ".")
        self.an_text.setText(txt)
        hints = [f"• {os.path.basename(p) or p} ocupa {fmt_bytes(s)} ({s / rep.total * 100:.0f} %)."
                 for p, s in rep.children(rep.root) if s >= BIG_FOLDER_HINT and rep.total]
        sub_hints = []
        for p, s in rep.children(rep.root):
            for c, cs in rep.children(p)[:3]:
                if cs >= BIG_FOLDER_HINT:
                    sub_hints.append(f"   – {c}: {fmt_bytes(cs)}")
        if hints:
            self.hints.setText("Lo que más ocupa:\n" + "\n".join(hints + sub_hints)
                               + "\n\nRevisa si aún necesitas esas carpetas (por ejemplo, juegos repetidos o "
                                 "instaladores ya usados). La aplicación no borra tus archivos: abre la ubicación y "
                                 "decide tú.")
        self.hints.setVisible(bool(hints))

        self.tree.clear()
        self.tree.setVisible(True)

        def add(parent_item, folder, level):
            for path, size in rep.children(folder)[:15]:
                it = QTreeWidgetItem([os.path.basename(path) or path, fmt_bytes(size),
                                      f"{size / rep.total * 100:.1f} %".replace(".", ",") if rep.total else "—"])
                it.setToolTip(0, path)
                it.setData(0, Qt.ItemDataRole.UserRole, path)
                it.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                it.setTextAlignment(2, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if parent_item is None:
                    self.tree.addTopLevelItem(it)
                else:
                    parent_item.addChild(it)
                if level < S.MAX_DEPTH:
                    add(it, path, level + 1)

        add(None, rep.root, 1)
        if self.tree.topLevelItemCount():
            self.tree.topLevelItem(0).setExpanded(True)

        self.big_label.setVisible(bool(rep.big_files))
        self.big.setVisible(bool(rep.big_files))
        self.big.setRowCount(len(rep.big_files))
        for r, (path, size) in enumerate(rep.big_files):
            it = QTableWidgetItem(path)
            it.setToolTip(path)
            self.big.setItem(r, 0, it)
            self.big.setItem(r, 1, QTableWidgetItem(fmt_bytes(size)))
            b = QPushButton("Abrir ubicación")
            b.setObjectName("RowButton")
            b.clicked.connect(lambda _=False, p=path: _open_location(p))
            self.big.setCellWidget(r, 2, b)
        self.big.setFixedHeight(34 * max(len(rep.big_files), 1) + 36)
