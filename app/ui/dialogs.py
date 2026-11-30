"""Diálogos de confirmación y espera."""
from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.core.safety.actions import Action
from app.ui import icons
from app.ui.theme import C

RISK_COLOR = {"bajo": C.OK, "medio": C.WARN, "alto": C.BAD}


class ConfirmActionsDialog(QDialog):
    """Muestra exactamente qué se va a cambiar antes de hacerlo.

    Cada acción enseña: qué hace, beneficio, riesgo, el cambio exacto (antes → después),
    si necesita reinicio y que es reversible.
    """

    def __init__(self, actions: Sequence[Action], *, admin: bool, parent: QWidget | None = None,
                 title: str = "Confirmar cambios") -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(620)
        self.setStyleSheet(f"QDialog {{ background: {C.BG}; }}")

        v = QVBoxLayout(self)
        v.setContentsMargins(24, 22, 24, 20)
        v.setSpacing(14)

        head = QLabel(f"Se van a aplicar {len(actions)} cambio{'s' if len(actions) != 1 else ''}")
        head.setStyleSheet("font-size: 14pt; font-weight: 600;")
        v.addWidget(head)
        sub = QLabel("Revisa cada cambio. Todos quedan registrados en el Historial y se pueden deshacer.")
        sub.setObjectName("Muted")
        sub.setWordWrap(True)
        v.addWidget(sub)

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(10)
        for a in actions:
            bl.addWidget(self._action_card(a))
        bl.addStretch(1)
        body.setObjectName("DialogBody")
        body.setStyleSheet("#DialogBody { background: transparent; }")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        scroll.viewport().setObjectName("DialogViewport")
        scroll.viewport().setStyleSheet("#DialogViewport { background: transparent; }")
        scroll.setMaximumHeight(420)
        v.addWidget(scroll)

        self.restore_point = QCheckBox("Crear antes un punto de restauración de Windows (recomendado)")
        if admin:
            self.restore_point.setChecked(any(a.risk != "bajo" or a.requires_reboot for a in actions))
        else:
            self.restore_point.setEnabled(False)
            self.restore_point.setToolTip("Requiere permisos de administrador")
        v.addWidget(self.restore_point)

        if any(a.requires_reboot for a in actions):
            note = QLabel("Algunos cambios no tendrán efecto completo hasta reiniciar el equipo.")
            note.setStyleSheet(f"color: {C.WARN};")
            note.setWordWrap(True)
            v.addWidget(note)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancelar")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("Aplicar cambios")
        ok.setObjectName("Primary")
        ok.clicked.connect(self.accept)
        cancel.setDefault(True)  # Enter no aplica cambios por accidente
        buttons.addWidget(cancel)
        buttons.addWidget(ok)
        v.addLayout(buttons)

    def _action_card(self, a: Action) -> QWidget:
        card = QFrame()
        card.setObjectName("Card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        top = QHBoxLayout()
        t = QLabel(a.title)
        t.setStyleSheet("font-weight: 600;")
        t.setWordWrap(True)
        top.addWidget(t, 1)
        risk = QLabel(f"Riesgo {a.risk}")
        risk.setStyleSheet(f"color: {RISK_COLOR.get(a.risk, C.TEXT_DIM)}; font-weight: 600; font-size: 9pt;")
        top.addWidget(risk)
        lay.addLayout(top)
        if a.description:
            d = QLabel(a.description)
            d.setWordWrap(True)
            lay.addWidget(d)
        if a.benefit:
            b = QLabel(f"<span style='color:{C.TEXT_DIM}'>Beneficio:</span> {a.benefit}")
            b.setWordWrap(True)
            lay.addWidget(b)
        try:
            preview = a.preview()
        except Exception as exc:
            preview = f"(no se pudo leer el estado actual: {exc})"
        if preview and preview != a.description:
            p = QLabel(preview)
            p.setStyleSheet(f"font-family: Consolas, monospace; font-size: 9pt; color: {C.TEXT_DIM};"
                            f"background: {C.BG}; border-radius: 6px; padding: 8px;")
            p.setWordWrap(True)
            p.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            lay.addWidget(p)
        tags = ["Reversible"]
        if a.requires_admin:
            tags.append("Requiere administrador")
        if a.requires_reboot:
            tags.append("Requiere reinicio")
        tg = QLabel(" · ".join(tags))
        tg.setObjectName("Small")
        lay.addWidget(tg)
        return card

    @property
    def wants_restore_point(self) -> bool:
        return self.restore_point.isEnabled() and self.restore_point.isChecked()


class BusyDialog(QDialog):
    """Ventana de espera para operaciones largas (no se puede cerrar a medias)."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Trabajando…")
        self.setModal(True)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        self.setStyleSheet(f"QDialog {{ background: {C.BG}; }}")
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 20)
        row = QHBoxLayout()
        ic = QLabel()
        ic.setPixmap(icons.pixmap("shield", C.ACCENT, 24))
        row.addWidget(ic)
        self.label = QLabel(text)
        self.label.setWordWrap(True)
        row.addWidget(self.label, 1)
        v.addLayout(row)
        bar = QProgressBar()
        bar.setRange(0, 0)  # indeterminado
        v.addWidget(bar)
        self.setMinimumWidth(420)

    def reject(self) -> None:  # Esc no cierra mientras trabaja
        pass

    def finish(self) -> None:
        super().accept()
