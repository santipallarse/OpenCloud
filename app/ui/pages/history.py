"""Historial de cambios, deshacer, puntos de restauración y registro de actividad."""
from __future__ import annotations

import os
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from app.core.safety import journal as J
from app.core.safety import restore_point
from app.core.safety.actions import action_from
from app.core.safety.protected import PROTECTED_REGISTRY_FRAGMENTS, PROTECTED_SERVICES
from app.ui.pages.base import BasePage, Card
from app.ui.safety_bridge import SafetyBridge
from app.ui.tasks import run_async
from app.ui.theme import C
from app.utils.admin import is_admin

STATUS_COLOR = {
    J.APPLIED: C.OK, J.UNDONE: C.TEXT_DIM, J.FAILED: C.TEXT_DIM, J.ROLLED_BACK: C.WARN,
    J.UNDO_FAILED: C.BAD, J.PENDING: C.WARN,
}
LEVEL_COLOR = {"info": C.ACCENT, "warn": C.WARN, "error": C.BAD}


def _fmt_ts(ts: str | None) -> str:
    if not ts:
        return ""
    try:
        return datetime.fromisoformat(ts).strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return ts


def _table(cols: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(cols))
    t.setHorizontalHeaderLabels(cols)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
    t.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    t.setWordWrap(False)
    t.verticalHeader().setDefaultSectionSize(36)
    t.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    return t


class HistoryPage(BasePage):
    def __init__(self, bridge: SafetyBridge) -> None:
        super().__init__("Historial y restauración",
                         "Todo lo que esta aplicación cambia queda aquí, con el valor anterior guardado para poder deshacerlo.")
        self.bridge = bridge
        self.manager = bridge.manager

        self.btn_rp = QPushButton("Crear punto de restauración")
        self.btn_rp.clicked.connect(lambda: self.bridge.create_restore_point(self))
        self.btn_all = QPushButton("Restaurar todo")
        self.btn_all.setObjectName("Primary")
        self.btn_all.clicked.connect(lambda: self.bridge.undo_all(self))
        self.header_right.addWidget(self.btn_rp)
        self.header_right.addWidget(self.btn_all)

        self.reboot_note = QLabel("Hay cambios que no tendrán efecto completo hasta que reinicies el equipo.")
        self.reboot_note.setStyleSheet(f"color: {C.WARN}; font-weight: 600;")
        self.reboot_note.setVisible(False)
        self.content.addWidget(self.reboot_note)

        # --- Cambios
        self.ops_card = Card("Cambios realizados", "history")
        self.ops_empty = QLabel("Todavía no se ha aplicado ningún cambio. Cuando optimices algo desde cualquier "
                                "módulo aparecerá aquí, con su valor anterior, y podrás deshacerlo con un clic.")
        self.ops_empty.setObjectName("Muted")
        self.ops_empty.setWordWrap(True)
        self.ops_card.body.addWidget(self.ops_empty)
        self.ops = _table(["Fecha", "Cambio", "Categoría", "Estado", ""])
        hh = self.ops.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.ops.setColumnWidth(4, 110)
        self.ops_card.body.addWidget(self.ops)
        self.content.addWidget(self.ops_card)

        # --- Puntos de restauración + protecciones
        row = QHBoxLayout()
        row.setSpacing(16)
        self.rp_card = Card("Puntos de restauración de Windows", "shield_check", C.OK)
        self.rp_text = QLabel("Cargando…")
        self.rp_text.setObjectName("Muted")
        self.rp_text.setWordWrap(True)
        self.rp_text.setTextFormat(Qt.TextFormat.RichText)
        self.rp_card.body.addWidget(self.rp_text)
        self.rp_card.body.addStretch(1)
        row.addWidget(self.rp_card, 1)

        prot = Card("Protecciones activas", "shield", C.ACCENT)
        items = [
            f"{len(PROTECTED_SERVICES)} servicios esenciales bloqueados (Defender, Windows Update, Firewall, cifrado…).",
            "Nunca se desactiva Windows Defender, Windows Update ni el control de cuentas (UAC).",
            "Nunca se borran archivos de Windows, Program Files ni archivos del sistema.",
            f"{len(PROTECTED_REGISTRY_FRAGMENTS)} zonas del registro de seguridad bloqueadas.",
            "Cada cambio guarda el valor anterior y una copia .reg antes de aplicarse.",
            "Si un cambio falla a medias, se revierte automáticamente.",
        ]
        for it in items:
            lbl = QLabel(f"<span style='color:{C.OK}'>✓</span>&nbsp; {it}")
            lbl.setWordWrap(True)
            lbl.setTextFormat(Qt.TextFormat.RichText)
            prot.body.addWidget(lbl)
        open_btn = QPushButton("Abrir carpeta de copias de seguridad")
        open_btn.clicked.connect(lambda: os.startfile(str(self.manager.backups_dir)))  # noqa: S606
        prot.body.addWidget(open_btn, 0, Qt.AlignmentFlag.AlignLeft)
        row.addWidget(prot, 1)
        holder = QWidget()
        holder.setLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        self.content.addWidget(holder)

        # --- Registro de actividad
        self.ev_card = Card("Registro de actividad", "processes")
        self.events = _table(["Fecha", "", "Evento"])
        eh = self.events.horizontalHeader()
        eh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        eh.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        eh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.events.setColumnWidth(1, 24)
        self.events.verticalHeader().setDefaultSectionSize(28)
        self.events.setMinimumHeight(240)
        self.ev_card.body.addWidget(self.events)
        self.ev_empty = QLabel("Sin actividad registrada todavía.")
        self.ev_empty.setObjectName("Muted")
        self.ev_card.body.addWidget(self.ev_empty)
        self.content.addWidget(self.ev_card)
        self.content.addStretch(1)

        bridge.changed.connect(self.refresh)
        self._rp_loaded = False

    # ----------------------------------------------------------------- datos
    def on_show(self) -> None:
        self.refresh()
        self._load_restore_points()

    def refresh(self) -> None:
        ops = self.manager.history(limit=300)
        self.ops_empty.setVisible(not ops)
        self.ops.setVisible(bool(ops))
        self.ops.setRowCount(len(ops))
        for r, op in enumerate(ops):
            self._set(self.ops, r, 0, _fmt_ts(op.created_at))
            item = self._set(self.ops, r, 1, op.title + ("  ⟳" if op.requires_reboot else ""))
            item.setToolTip(self._op_tooltip(op))
            self._set(self.ops, r, 2, op.category)
            st = self._set(self.ops, r, 3, op.status_text)
            st.setForeground(self._qcolor(STATUS_COLOR.get(op.status, C.TEXT)))
            if op.can_undo:
                btn = QPushButton("Deshacer")
                btn.setObjectName("RowButton")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda _=False, i=op.id: self.bridge.undo(self, i))
                self.ops.setCellWidget(r, 4, btn)
            else:
                self.ops.removeCellWidget(r, 4)
        self.ops.setFixedHeight(min(36 * max(len(ops), 1) + 36, 36 * 10 + 36))
        self.btn_all.setEnabled(any(op.can_undo for op in ops))
        self.reboot_note.setVisible(self.manager.reboot_pending())

        evs = self.manager.journal.events(limit=150)
        self.ev_empty.setVisible(not evs)
        self.events.setVisible(bool(evs))
        self.events.setRowCount(len(evs))
        for r, ev in enumerate(evs):
            self._set(self.events, r, 0, _fmt_ts(ev.ts))
            dot = self._set(self.events, r, 1, "●")
            dot.setForeground(self._qcolor(LEVEL_COLOR.get(ev.level, C.TEXT_DIM)))
            self._set(self.events, r, 2, ev.message).setToolTip(ev.message)

    @staticmethod
    def _qcolor(hex_color: str):
        from PySide6.QtGui import QColor

        return QColor(hex_color)

    @staticmethod
    def _set(table: QTableWidget, r: int, c: int, text: str) -> QTableWidgetItem:
        item = table.item(r, c)
        if item is None:
            item = QTableWidgetItem()
            table.setItem(r, c, item)
        item.setText(text)
        return item

    def _op_tooltip(self, op) -> str:
        lines = [op.title, f"Estado: {op.status_text}"]
        try:
            action = action_from(op.action_type, op.params)
            if action.description:
                lines.append(action.description)
            lines.append(f"Antes: {action.describe_state(op.before)}")
            if op.after is not None:
                lines.append(f"Después: {action.describe_state(op.after)}")
        except Exception:
            pass
        if op.backup_file:
            lines.append(f"Copia de seguridad: {op.backup_file}")
        if op.undone_at:
            lines.append(f"Deshecho: {_fmt_ts(op.undone_at)}")
        if op.error:
            lines.append(f"Detalle: {op.error}")
        if op.requires_reboot:
            lines.append("Requiere reiniciar para tener efecto completo")
        return "\n".join(lines)

    def _load_restore_points(self) -> None:
        if not is_admin():
            self.rp_text.setText(
                "Para ver y crear puntos de restauración se necesitan permisos de administrador. "
                "Usa «Reiniciar como admin» en el menú lateral.<br><br>"
                "Un punto de restauración permite devolver Windows a un estado anterior desde "
                "Configuración › Sistema › Recuperación, incluso si esta aplicación no se abre."
            )
            self.btn_rp.setToolTip("Requiere permisos de administrador")
            return
        self.rp_text.setText("Cargando puntos de restauración…")

        def done(points):
            if not points:
                self.rp_text.setText("No hay puntos de restauración. Puede que la Protección del sistema esté "
                                     "desactivada en C:, o que aún no se haya creado ninguno.")
                return
            rows = [f"<b>{p.description}</b><br><span style='color:{C.TEXT_DIM}'>"
                    f"{p.created:%d/%m/%Y %H:%M} · {p.kind}</span>" if p.created else f"<b>{p.description}</b>"
                    for p in points[:6]]
            extra = f"<br><span style='color:{C.TEXT_MUTED}'>y {len(points) - 6} más</span>" if len(points) > 6 else ""
            self.rp_text.setText("<br><br>".join(rows) + extra)

        def error(exc):
            self.rp_text.setText(f"No se pudieron leer: {exc}")

        run_async(restore_point.list_points, done, error)
