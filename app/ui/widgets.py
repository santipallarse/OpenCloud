"""Widgets reutilizables: gráficos en vivo, tarjetas de métrica, rejilla adaptable."""
from __future__ import annotations

from collections.abc import Sequence

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.ui.pages.base import Card
from app.ui.theme import C

pg.setConfigOptions(antialias=True, background=None, foreground=C.TEXT_DIM)


class LiveChart(pg.PlotWidget):
    """Gráfico de área 0-100 % con los últimos N segundos."""

    def __init__(self, color: str, seconds: int = 60, height: int = 70, y_max: float = 100.0) -> None:
        super().__init__()
        self.seconds = seconds
        self.setFixedHeight(height)
        self.setBackground(None)
        # El QGraphicsView pinta su propio fondo; se hace transparente para que se vea la tarjeta
        self.setStyleSheet("background: transparent; border: none;")
        self.viewport().setAutoFillBackground(False)
        self.setMouseEnabled(False, False)
        self.setMenuEnabled(False)
        self.hideButtons()
        pi = self.getPlotItem()
        pi.hideAxis("left")
        pi.hideAxis("bottom")
        pi.setContentsMargins(0, 0, 0, 0)
        self.setYRange(0, y_max, padding=0.02)
        self.setXRange(-seconds + 1, 0, padding=0)
        # Línea guía al 50 % y línea base
        for y in (y_max / 2, 0):
            line = pg.InfiniteLine(pos=y, angle=0, pen=pg.mkPen(C.GRID, width=1, style=Qt.PenStyle.DashLine if y else Qt.PenStyle.SolidLine))
            self.addItem(line)
        col = QColor(color)
        fill = QColor(col)
        fill.setAlpha(45)
        self.curve = self.plot([], [], pen=pg.mkPen(col, width=2), fillLevel=0, brush=fill)

    def set_values(self, values: Sequence[float]) -> None:
        vals = list(values)[-self.seconds:]
        xs = list(range(-len(vals) + 1, 1))
        self.curve.setData(xs, vals)


class StatRow(QWidget):
    """Fila clave → valor."""

    def __init__(self, key: str) -> None:
        super().__init__()
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        k = QLabel(key)
        k.setObjectName("StatKey")
        self.val = QLabel("—")
        self.val.setObjectName("StatVal")
        self.val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        h.addWidget(k)
        h.addWidget(self.val, 1)

    def set(self, text: str, tooltip: str | None = None) -> None:
        self.val.setText(text)
        if tooltip is not None:
            self.val.setToolTip(tooltip)


class MetricCard(Card):
    """Tarjeta con valor grande, subtítulo, gráfico en vivo y estadísticas."""

    def __init__(self, title: str, icon_name: str, color: str, stats: Sequence[str]) -> None:
        super().__init__(title, icon_name, color)
        self.color = color
        row = QHBoxLayout()
        row.setSpacing(6)
        self.value = QLabel("—")
        self.value.setObjectName("CardValue")
        row.addWidget(self.value, 0, Qt.AlignmentFlag.AlignBottom)
        self.sub = QLabel("")
        self.sub.setObjectName("Muted")
        self.sub.setWordWrap(False)
        row.addWidget(self.sub, 1, Qt.AlignmentFlag.AlignBottom)
        self.body.addLayout(row)
        self.chart = LiveChart(color)
        self.body.addWidget(self.chart)
        self.stats = {s: StatRow(s) for s in stats}
        for w in self.stats.values():
            self.body.addWidget(w)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_value(self, text: str, color: str | None = None) -> None:
        self.value.setText(text)
        self.value.setStyleSheet(f"color: {color};" if color else "")


class CellCheckBox(QWidget):
    """Casilla centrada para celdas de tabla (un QCheckBox suelto en una celda se recorta)."""

    def __init__(self) -> None:
        from PySide6.QtWidgets import QCheckBox

        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.box = QCheckBox()
        lay.addWidget(self.box)
        self.toggled = self.box.toggled

    def isChecked(self) -> bool:  # noqa: N802
        return self.box.isChecked()

    def setChecked(self, on: bool) -> None:  # noqa: N802
        self.box.setChecked(on)

    def setEnabled(self, on: bool) -> None:  # noqa: N802
        super().setEnabled(on)
        self.box.setEnabled(on)


class Bar(QProgressBar):
    def __init__(self, color: str = C.ACCENT) -> None:
        super().__init__()
        self.setRange(0, 1000)
        self.setTextVisible(False)
        self._color = None
        self.set_color(color)

    def set_color(self, color: str) -> None:
        if color != self._color:
            self._color = color
            self.setStyleSheet(
                f"QProgressBar {{ background: {C.BORDER}; border: none; border-radius: 3px; }}"
                f"QProgressBar::chunk {{ background: {color}; border-radius: 3px; }}"
            )

    def set_percent(self, p: float | None) -> None:
        self.setValue(int(max(0.0, min(100.0, p or 0.0)) * 10))


class ResponsiveGrid(QWidget):
    """Rejilla que reparte los widgets en 1-N columnas según el ancho disponible."""

    def __init__(self, min_item_width: int = 300, max_cols: int = 4, spacing: int = 16,
                 allowed_cols: Sequence[int] | None = None) -> None:
        super().__init__()
        self.min_item_width = min_item_width
        self.max_cols = max_cols
        # Columnas permitidas (p. ej. (1, 2, 4) evita dejar una tarjeta huérfana con 3)
        self.allowed_cols = sorted(allowed_cols) if allowed_cols else list(range(1, max_cols + 1))
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(spacing)
        self.items: list[QWidget] = []
        self._cols = 0

    def add(self, w: QWidget) -> None:
        self.items.append(w)
        self._relayout(force=True)

    def _relayout(self, force: bool = False) -> None:
        width = max(self.width(), 1)
        fit = max(1, min(self.max_cols, width // self.min_item_width, len(self.items) or 1))
        cols = max([c for c in self.allowed_cols if c <= fit] or [1])
        if cols == self._cols and not force:
            return
        self._cols = cols
        for w in self.items:
            self.grid.removeWidget(w)
        for i, w in enumerate(self.items):
            self.grid.addWidget(w, i // cols, i % cols)
        for c in range(self.max_cols):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._relayout()
