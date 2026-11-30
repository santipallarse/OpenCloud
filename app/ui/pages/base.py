"""Página base: cabecera (título + subtítulo) y contenido desplazable."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from app.ui import icons
from app.ui.theme import C


class BasePage(QWidget):
    def __init__(self, title: str, subtitle: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(32, 28, 32, 24)
        outer.setSpacing(18)

        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(4)
        t = QLabel(title)
        t.setObjectName("PageTitle")
        s = QLabel(subtitle)
        s.setObjectName("PageSubtitle")
        s.setWordWrap(True)
        titles.addWidget(t)
        titles.addWidget(s)
        header.addLayout(titles, 1)
        self.header_right = QHBoxLayout()
        header.addLayout(self.header_right)
        outer.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("PageBody")
        body.setStyleSheet("#PageBody { background: transparent; }")
        self.content = QVBoxLayout(body)
        self.content.setContentsMargins(0, 0, 6, 0)
        self.content.setSpacing(16)
        scroll.setWidget(body)
        # Con selector: un estilo sin selector se heredaría a todos los widgets de la página
        scroll.viewport().setObjectName("PageViewport")
        scroll.viewport().setStyleSheet("#PageViewport { background: transparent; }")
        outer.addWidget(scroll, 1)

    def on_show(self) -> None:
        """Se llama al entrar en la página (para arrancar actualizaciones)."""

    def on_hide(self) -> None:
        """Se llama al salir de la página (para pausar actualizaciones)."""


class Card(QFrame):
    def __init__(self, title: str | None = None, icon_name: str | None = None,
                 icon_color: str = C.ACCENT, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(18, 16, 18, 16)
        self.body.setSpacing(8)
        if title:
            row = QHBoxLayout()
            row.setSpacing(8)
            if icon_name:
                ic = QLabel()
                ic.setPixmap(icons.pixmap(icon_name, icon_color, 16))
                row.addWidget(ic)
            lbl = QLabel(title.upper())
            lbl.setObjectName("CardTitle")
            row.addWidget(lbl, 1)
            self.title_right = QHBoxLayout()
            row.addLayout(self.title_right)
            self.body.addLayout(row)


class PendingPage(BasePage):
    """Página de un módulo que aún no se ha desarrollado.

    No muestra botones ni datos falsos: solo indica en qué etapa llega y qué hará.
    """

    def __init__(self, title: str, subtitle: str, icon_name: str, stage: int, features: list[str]) -> None:
        super().__init__(title, subtitle)
        card = Card()
        row_icon = QLabel()
        row_icon.setPixmap(icons.pixmap(icon_name, C.ACCENT, 40))
        card.body.addWidget(row_icon)

        head = QLabel(f"Módulo en desarrollo · etapa {stage}")
        head.setStyleSheet("font-size: 13pt; font-weight: 600;")
        card.body.addWidget(head)

        desc = QLabel("Cuando esté terminado, este módulo incluirá:")
        desc.setObjectName("Muted")
        card.body.addWidget(desc)

        for f in features:
            item = QLabel(f"•  {f}")
            item.setWordWrap(True)
            card.body.addWidget(item)

        self.content.addWidget(card)
        self.content.addStretch(1)
