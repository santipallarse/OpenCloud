"""Página de configuración de Windows: seguridad, servicios, energía, efectos visuales y aplicaciones."""
from __future__ import annotations

import os

import psutil
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.gaming import power
from app.core.windows import apps as APPS
from app.core.windows import checks as CHK
from app.core.windows import services as SVC
from app.core.windows import visual as VIS
from app.ui import icons
from app.ui.format import fmt_bytes
from app.ui.pages.base import BasePage, Card
from app.ui.tasks import run_async
from app.ui.theme import C
from app.utils.admin import is_admin

LEVEL_ICON = {"bad": ("alert", C.BAD), "warn": ("alert", C.WARN), "info": ("analysis", C.ACCENT), "ok": ("check", C.OK)}
PERSONALITY = {0: "Ahorro de energía", 1: "Alto rendimiento", 2: "Equilibrado"}


def _table(cols: list[str], stretch: int = 0) -> QTableWidget:
    t = QTableWidget(0, len(cols))
    t.setHorizontalHeaderLabels(cols)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
    t.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    t.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    t.verticalHeader().setDefaultSectionSize(36)
    hh = t.horizontalHeader()
    hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    for c in range(len(cols)):
        hh.setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch if c == stretch
                                else QHeaderView.ResizeMode.ResizeToContents)
    return t


def _item(t: QTableWidget, r: int, c: int, text: str, color: str | None = None, tip: str | None = None):
    it = QTableWidgetItem(text)
    if color:
        it.setForeground(QColor(color))
    if tip:
        it.setToolTip(tip)
    t.setItem(r, c, it)
    return it


def _row_button(text: str, enabled: bool = True, tip: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("RowButton")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setEnabled(enabled)
    b.setToolTip(tip)
    return b


class WindowsPage(BasePage):
    def __init__(self, ctx) -> None:
        super().__init__("Configuración de Windows",
                         "Protecciones, servicios, planes de energía, efectos visuales y aplicaciones instaladas.")
        self.ctx = ctx
        self.bridge = ctx.safety
        self._loaded = False
        self._loading = False
        self.btn_refresh = QPushButton("Actualizar")
        self.btn_refresh.clicked.connect(self.reload)
        self.header_right.addWidget(self.btn_refresh)

        # --- Comprobaciones
        self.chk_card = Card("Seguridad y configuración", "shield", C.ACCENT)
        self.chk_list = QVBoxLayout()
        self.chk_list.setSpacing(8)
        self.chk_card.body.addLayout(self.chk_list)
        self.chk_status = QLabel("Comprobando…")
        self.chk_status.setObjectName("Muted")
        self.chk_card.body.addWidget(self.chk_status)
        self.content.addWidget(self.chk_card)

        # --- Servicios
        self.svc_card = Card("Servicios ajustables", "windows", C.TEXT_DIM)
        n = QLabel("Solo servicios de una lista revisada; los esenciales (Defender, Windows Update, firewall…) no se "
                   "tocan. Se recomienda «Manual» para lo prescindible: Windows lo arranca si de verdad hace falta. "
                   "Los cambios necesitan administrador y tienen efecto al reiniciar.")
        n.setWordWrap(True)
        n.setObjectName("Muted")
        self.svc_card.body.addWidget(n)
        self.svc = _table(["Servicio", "Categoría", "Inicio actual", "Estado", "Recomendado", ""])
        self.svc.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.svc.setColumnWidth(5, 100)
        self.svc_card.body.addWidget(self.svc)
        self.content.addWidget(self.svc_card)

        # --- Planes de energía
        self.pw_card = Card("Planes de energía", "startup", C.WARN)
        self.pw = _table(["Plan", "Tipo", "Estado", "Identificador", ""])
        self.pw.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.pw.setColumnWidth(4, 100)
        self.pw_card.body.addWidget(self.pw)
        pb = QHBoxLayout()
        self.btn_pw_clean = QPushButton("Eliminar duplicados y dañados")
        self.btn_pw_clean.setObjectName("Primary")
        self.btn_pw_clean.clicked.connect(self._clean_plans)
        pb.addWidget(self.btn_pw_clean)
        pb.addStretch(1)
        self.pw_card.body.addLayout(pb)
        self.pw_note = QLabel("")
        self.pw_note.setObjectName("Small")
        self.pw_note.setWordWrap(True)
        self.pw_card.body.addWidget(self.pw_note)
        self.content.addWidget(self.pw_card)

        # --- Efectos visuales
        self.fx_card = Card("Efectos visuales", "dashboard", C.GPU)
        self.fx_rows = QVBoxLayout()
        self.fx_card.body.addLayout(self.fx_rows)
        self.content.addWidget(self.fx_card)

        # --- Aplicaciones
        self.ap_card = Card("Aplicaciones instaladas", "processes", C.RAM)
        top = QHBoxLayout()
        self.ap_note = QLabel("")
        self.ap_note.setObjectName("Muted")
        self.ap_note.setWordWrap(True)
        top.addWidget(self.ap_note, 1)
        self.ap_search = QLineEdit()
        self.ap_search.setPlaceholderText("Buscar aplicación…")
        self.ap_search.setClearButtonEnabled(True)
        self.ap_search.setFixedWidth(240)
        self.ap_search.textChanged.connect(lambda _: self._render_apps())
        top.addWidget(self.ap_search, 0, Qt.AlignmentFlag.AlignTop)
        self.ap_card.body.addLayout(top)
        self.ap = _table(["Aplicación", "Editor", "Instalada", "Tamaño", "Último uso", ""])
        self.ap.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.ap.setColumnWidth(5, 110)
        self.ap_card.body.addWidget(self.ap)
        self.content.addWidget(self.ap_card)
        self.content.addStretch(1)

        self.apps: list[APPS.InstalledApp] = []
        self._usage = False
        self.bridge.changed.connect(self._on_changed)

    # ----------------------------------------------------------------- carga
    def on_show(self) -> None:
        if not self._loaded:
            self._loaded = True
            self.reload()

    def _on_changed(self) -> None:
        if self._loaded:
            self.reload()

    def reload(self) -> None:
        if self._loading:
            return
        self._loading = True
        self.btn_refresh.setEnabled(False)

        def work():
            checks = CHK.run_all()
            svc = SVC.states()
            plans = power.list_plans()
            active = power.active_plan()
            fx = VIS.state()
            apps = APPS.installed()
            exes = {p.exe for p in (self.ctx.monitor.latest.processes if self.ctx.monitor.latest else ()) if p.exe}
            if not exes:
                exes = {p.info["exe"] for p in psutil.process_iter(["exe"]) if p.info["exe"]}
            usage = APPS.annotate_usage(apps, exes)
            return checks, svc, plans, active, fx, apps, usage

        def done(res):
            self._loading = False
            self.btn_refresh.setEnabled(True)
            checks, svc, plans, active, fx, self.apps, self._usage = res
            self._render_checks(checks)
            self._render_services(svc)
            self._render_plans(plans, active)
            self._render_fx(fx)
            self._render_apps()

        def error(exc):
            self._loading = False
            self.btn_refresh.setEnabled(True)
            self.chk_status.setText(f"Error al leer la configuración: {exc}")

        run_async(work, done, error)

    # -------------------------------------------------------- comprobaciones
    def _render_checks(self, checks: list[CHK.Check]) -> None:
        while self.chk_list.count():
            w = self.chk_list.takeAt(0).widget()
            if w:
                w.deleteLater()
        for c in checks:
            self.chk_list.addWidget(self._check_item(c))
        n = sum(1 for c in checks if c.level in ("bad", "warn"))
        self.chk_status.setText(f"{n} aspecto(s) a revisar." if n else "Todo en orden.")

    def _check_item(self, c: CHK.Check) -> QWidget:
        box = QFrame()
        box.setObjectName("CheckBox")
        box.setStyleSheet(f"QFrame#CheckBox {{ background: {C.BG}; border-radius: 10px; }}")
        h = QHBoxLayout(box)
        h.setContentsMargins(14, 8 if c.level == "ok" else 10, 14, 8 if c.level == "ok" else 10)
        name, color = LEVEL_ICON[c.level]
        ic = QLabel()
        ic.setPixmap(icons.pixmap(name, color, 18))
        h.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
        v = QVBoxLayout()
        v.setSpacing(2)
        t = QLabel(f"<span style='color:{C.TEXT_DIM}'>{c.area} ·</span> <b>{c.title}</b>")
        t.setTextFormat(Qt.TextFormat.RichText)
        t.setWordWrap(True)
        v.addWidget(t)
        if c.detail:
            d = QLabel(c.detail)
            d.setWordWrap(True)
            d.setObjectName("Muted")
            v.addWidget(d)
        h.addLayout(v, 1)
        if c.actions:
            b = QPushButton(c.action_label or "Corregir")
            b.setObjectName("Primary")
            need_admin = c.requires_admin and not is_admin()
            if need_admin:
                b.setToolTip("Requiere permisos de administrador")
            b.clicked.connect(lambda _=False, chk=c: self._fix(chk))
            h.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        if c.open_target:
            b = QPushButton(c.open_label or "Abrir")
            b.clicked.connect(lambda _=False, tgt=c.open_target: os.startfile(tgt))  # noqa: S606
            h.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        return box

    def _need_admin(self, what: str) -> bool:
        if is_admin():
            return False
        QMessageBox.information(self, "Permisos de administrador",
                                f"{what} necesita permisos de administrador. Usa «Reiniciar como admin» en el menú "
                                "lateral.")
        return True

    def _fix(self, c: CHK.Check) -> None:
        if c.requires_admin and self._need_admin(c.title):
            return
        self.bridge.apply(self, c.actions())

    # --------------------------------------------------------------- servicios
    def _render_services(self, states: list[SVC.ServiceState]) -> None:
        rows = [s for s in states if s.exists]
        t = self.svc
        t.setRowCount(len(rows))
        for r, s in enumerate(rows):
            _item(t, r, 0, s.display_name or s.spec.name, tip=f"{s.spec.name}\n\n{s.spec.why}\n\n{s.spec.condition}"
                  + (f"\n\n{s.spec.when_off}" if s.spec.when_off else ""))
            _item(t, r, 1, s.spec.category)
            _item(t, r, 2, SVC.START_LABEL.get(s.start or "", "—"))
            _item(t, r, 3, s.state_label)
            rec = SVC.START_LABEL[s.spec.recommended]
            if s.matches:
                _item(t, r, 4, f"{rec} · bien así", C.OK, s.spec.condition)
                t.removeCellWidget(r, 5)
            else:
                _item(t, r, 4, rec, C.WARN if s.spec.recommended == "auto" else C.ACCENT, s.spec.condition)
                b = _row_button("Aplicar", tip=f"Poner en «{rec}». {s.spec.condition}")
                b.clicked.connect(lambda _=False, st=s: self._set_service(st))
                t.setCellWidget(r, 5, b)
        t.setFixedHeight(36 * max(len(rows), 1) + 36)

    def _set_service(self, s: SVC.ServiceState) -> None:
        if self._need_admin("Cambiar servicios"):
            return
        self.bridge.apply(self, [SVC.ServiceStartTypeAction(s.spec.name, s.spec.recommended, s.display_name,
                                                            s.spec.why)])

    # -------------------------------------------------------------------- planes
    def _render_plans(self, plans: list[power.PowerPlan], active: str | None) -> None:
        dups, broken = power.cleanup_candidates(plans, active)
        self._to_clean = [(p, "duplicado") for p in dups] + [(p, "dañado") for p in broken]
        dup_ids, broken_ids = {p.guid for p in dups}, {p.guid for p in broken}
        t = self.pw
        t.setRowCount(len(plans))
        for r, p in enumerate(plans):
            _item(t, r, 0, p.name)
            _item(t, r, 1, PERSONALITY.get(p.personality, "—"))
            if p.guid == active:
                _item(t, r, 2, "Activo", C.OK)
            elif p.guid in broken_ids:
                _item(t, r, 2, "Dañado (sin nombre)", C.WARN)
            elif p.guid in dup_ids:
                _item(t, r, 2, "Duplicado", C.TEXT_DIM)
            else:
                _item(t, r, 2, "—")
            _item(t, r, 3, p.guid)
            if p.guid != active and p.valid:
                b = _row_button("Activar")
                b.clicked.connect(lambda _=False, plan=p: self.bridge.apply(
                    self, [power.PowerPlanAction(plan.guid, plan.name)]))
                t.setCellWidget(r, 4, b)
            else:
                t.removeCellWidget(r, 4)
        t.setFixedHeight(36 * max(len(plans), 1) + 36)
        n = len(self._to_clean)
        self.btn_pw_clean.setVisible(n > 0)
        self.btn_pw_clean.setText(f"Eliminar {n} duplicado(s) y dañado(s)")
        self.pw_note.setText(
            ("Antes de eliminar, cada plan se exporta a la carpeta de copias de seguridad y se puede restaurar desde "
             "el Historial. Se conservan el plan activo y los originales de Windows. Requiere administrador."
             if n else "No hay planes duplicados ni dañados.")
            + " Activar un plan no necesita administrador.")

    def _clean_plans(self) -> None:
        if not self._to_clean or self._need_admin("Eliminar planes de energía"):
            return
        self.bridge.apply(self, [power.PowerPlanDeleteAction(p.guid, p.name, why) for p, why in self._to_clean])

    # ----------------------------------------------------------- efectos visuales
    def _render_fx(self, fx: VIS.VisualState) -> None:
        while self.fx_rows.count():
            w = self.fx_rows.takeAt(0).widget()
            if w:
                w.deleteLater()
        for label, on, why, make in (
            ("Transparencias", fx.transparency, "Barra de tareas y menú Inicio translúcidos.",
             lambda v: VIS.transparency_action(v)),
            ("Animaciones de ventanas y menús", fx.animations, "Animaciones al abrir, cerrar y minimizar.",
             lambda v: VIS.AnimationsAction(v)),
        ):
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 2, 0, 2)
            lab = QLabel(f"<b>{label}</b> <span style='color:{C.TEXT_DIM}'>· {why}</span>")
            lab.setTextFormat(Qt.TextFormat.RichText)
            h.addWidget(lab, 1)
            st = QLabel("Activadas" if on else "Desactivadas")
            st.setStyleSheet(f"color: {C.TEXT if on else C.OK};")
            h.addWidget(st)
            b = QPushButton("Desactivar" if on else "Activar")
            b.clicked.connect(lambda _=False, m=make, v=not on: self.bridge.apply(self, [m(v)]))
            h.addWidget(b)
            self.fx_rows.addWidget(w)
        note = QLabel("En equipos modernos el ahorro es pequeño; se nota más con la gráfica integrada o poca RAM.")
        note.setObjectName("Small")
        self.fx_rows.addWidget(note)

    # ------------------------------------------------------------- aplicaciones
    def _render_apps(self) -> None:
        q = self.ap_search.text().strip().lower()
        apps = [a for a in self.apps if not q or q in a.name.lower() or q in (a.publisher or "").lower()]
        apps.sort(key=lambda a: -(a.size_bytes or 0))
        unused = sum(1 for a in self.apps if a.unused)
        self.ap_note.setText(
            f"{len(self.apps)} aplicaciones. "
            + (f"{unused} sin usar en más de {APPS.UNUSED_DAYS} días. " if self._usage else
               "Sin datos fiables de último uso: Windows no está registrando las ejecuciones porque SysMain o el "
               "Prefetcher están desactivados (ver arriba). ")
            + "«Desinstalar» abre el desinstalador del propio programa.")
        t = self.ap
        t.setRowCount(len(apps))
        for r, a in enumerate(apps):
            _item(t, r, 0, a.name, tip=f"{a.name} {a.version or ''}\n{a.location or ''}")
            _item(t, r, 1, a.publisher or "—")
            _item(t, r, 2, a.install_date.strftime("%d/%m/%Y") if a.install_date else "—")
            _item(t, r, 3, fmt_bytes(a.size_bytes) if a.size_bytes else "—")
            if a.running:
                _item(t, r, 4, "Abierta ahora", C.OK)
            elif a.last_used:
                _item(t, r, 4, f"hace {a.days_unused} días" if a.days_unused else "hoy",
                      C.WARN if a.unused else None)
            else:
                _item(t, r, 4, "Sin datos", C.TEXT_MUTED)
            b = _row_button("Desinstalar", enabled=bool(a.uninstall))
            b.clicked.connect(lambda _=False, app=a: self._uninstall(app))
            t.setCellWidget(r, 5, b)
        t.setFixedHeight(36 * max(len(apps), 1) + 36)

    def _uninstall(self, a: APPS.InstalledApp) -> None:
        if QMessageBox.question(
            self, "Desinstalar",
            f"Se abrirá el desinstalador de «{a.name}». Sigue sus pasos; puedes cancelarlo desde su propia ventana.\n\n"
            "Desinstalar un programa no se puede deshacer desde esta aplicación (tendrías que volver a instalarlo). "
            "¿Abrir el desinstalador?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            APPS.launch_uninstaller(a)
            self.ctx.safety.manager.journal.log(f"Abierto el desinstalador de {a.name}")
            self.ctx.safety.changed.emit()
        except Exception as exc:
            QMessageBox.warning(self, "Desinstalar", f"No se pudo abrir el desinstalador: {exc}")
