"""Tema oscuro con acentos azules (paleta + hoja de estilos QSS)."""
from __future__ import annotations


class C:
    """Paleta de colores. Úsala desde widgets y gráficos para mantener coherencia."""

    BG = "#0E1016"          # fondo de la ventana
    SIDEBAR = "#12151D"     # menú lateral
    CARD = "#181C26"        # tarjetas
    CARD_HOVER = "#1E2330"
    BORDER = "#252B38"
    GRID = "#1F2430"
    TEXT = "#E6E9F0"
    TEXT_DIM = "#8B93A7"
    TEXT_MUTED = "#5C6479"
    ACCENT = "#3B82F6"
    ACCENT_HOVER = "#5B9BFF"
    ACCENT_SOFT = "rgba(59, 130, 246, 0.14)"
    OK = "#22C55E"
    WARN = "#F59E0B"
    BAD = "#EF4444"
    # Series de gráficos (CPU, GPU, RAM, disco)
    CPU = "#3B82F6"
    GPU = "#22D3EE"
    RAM = "#A78BFA"
    DISK = "#F59E0B"

    @staticmethod
    def level(level: str) -> str:
        return {"ok": C.OK, "warn": C.WARN, "bad": C.BAD}.get(level, C.TEXT_DIM)

    @staticmethod
    def for_percent(p: float | None, warn: float = 80, bad: float = 92) -> str:
        if p is None:
            return C.TEXT_DIM
        return C.BAD if p >= bad else C.WARN if p >= warn else C.TEXT


FONT_FAMILY = "Segoe UI Variable Text, Segoe UI, sans-serif"

STYLESHEET = f"""
* {{
    font-family: {FONT_FAMILY};
    font-size: 10pt;
    color: {C.TEXT};
}}
QMainWindow, #Root {{ background: {C.BG}; }}

/* ---------- Menú lateral ---------- */
#Sidebar {{
    background: {C.SIDEBAR};
    border-right: 1px solid {C.BORDER};
}}
#Brand {{ font-size: 13pt; font-weight: 600; padding: 4px 0; }}
#BrandSub {{ color: {C.TEXT_MUTED}; font-size: 8.5pt; }}
#NavButton {{
    text-align: left;
    padding: 9px 14px;
    border: none;
    border-radius: 8px;
    color: {C.TEXT_DIM};
    background: transparent;
}}
#NavButton:hover {{ background: {C.CARD}; color: {C.TEXT}; }}
#NavButton:checked {{
    background: {C.ACCENT_SOFT};
    color: {C.TEXT};
    font-weight: 600;
}}
#NavSection {{
    color: {C.TEXT_MUTED};
    font-size: 8pt;
    font-weight: 600;
    letter-spacing: 1px;
    padding: 14px 14px 4px 14px;
}}

/* ---------- Estado de permisos ---------- */
#AdminBox {{
    background: {C.CARD};
    border: 1px solid {C.BORDER};
    border-radius: 10px;
}}
#AdminTitle {{ font-weight: 600; }}
#AdminText {{ color: {C.TEXT_DIM}; font-size: 8.5pt; }}

/* ---------- Páginas ---------- */
#PageTitle {{ font-size: 18pt; font-weight: 600; }}
#PageSubtitle {{ color: {C.TEXT_DIM}; }}

#Card {{
    background: {C.CARD};
    border: 1px solid {C.BORDER};
    border-radius: 12px;
}}
#CardTitle {{ color: {C.TEXT_DIM}; font-size: 8.5pt; font-weight: 600; letter-spacing: 0.5px; }}
#CardValue {{ font-size: 22pt; font-weight: 600; }}
#CardUnit {{ color: {C.TEXT_DIM}; font-size: 11pt; }}
#Muted {{ color: {C.TEXT_DIM}; }}
#Small {{ color: {C.TEXT_DIM}; font-size: 8.5pt; }}
#StatKey {{ color: {C.TEXT_DIM}; font-size: 9pt; }}
#StatVal {{ font-size: 9pt; font-weight: 600; }}

/* ---------- Tablas ---------- */
QTableWidget, QTableView {{
    background: transparent;
    border: none;
    gridline-color: transparent;
    selection-background-color: {C.ACCENT_SOFT};
    selection-color: {C.TEXT};
    alternate-background-color: rgba(255,255,255,0.02);
}}
QTableView::item {{ padding: 4px 8px; border: none; }}
QHeaderView {{ background: transparent; border: none; }}
QTableCornerButton::section {{ background: transparent; border: none; }}
QHeaderView::section {{
    background: transparent;
    color: {C.TEXT_DIM};
    border: none;
    border-bottom: 1px solid {C.BORDER};
    padding: 6px 8px;
    font-size: 8.5pt;
    font-weight: 600;
}}

/* ---------- Barras de progreso ---------- */
QProgressBar {{
    background: {C.BORDER};
    border: none;
    border-radius: 3px;
    max-height: 6px;
    min-height: 6px;
}}
QProgressBar::chunk {{ border-radius: 3px; background: {C.ACCENT}; }}

/* ---------- Botones ---------- */
QPushButton {{
    background: {C.CARD_HOVER};
    border: 1px solid {C.BORDER};
    border-radius: 8px;
    padding: 7px 14px;
}}
QPushButton:hover {{ border-color: {C.ACCENT}; }}
QPushButton:disabled {{ color: {C.TEXT_MUTED}; border-color: {C.BORDER}; }}
QPushButton#Primary {{
    background: {C.ACCENT};
    border: none;
    color: white;
    font-weight: 600;
}}
QPushButton#Primary:hover {{ background: {C.ACCENT_HOVER}; }}
QPushButton#Primary:disabled {{ background: {C.CARD_HOVER}; color: {C.TEXT_MUTED}; border: 1px solid {C.BORDER}; }}
QPushButton#RowButton {{ padding: 2px 10px; margin: 3px 4px; border-radius: 6px; font-size: 9pt; }}

/* ---------- Filtros y búsqueda ---------- */
QPushButton#FilterButton {{
    background: transparent; border: 1px solid {C.BORDER}; border-radius: 14px;
    padding: 4px 12px; color: {C.TEXT_DIM};
}}
QPushButton#FilterButton:hover {{ color: {C.TEXT}; border-color: {C.TEXT_MUTED}; }}
QPushButton#FilterButton:checked {{ background: {C.ACCENT_SOFT}; color: {C.TEXT}; border-color: {C.ACCENT}; }}
QLineEdit {{
    background: {C.BG}; border: 1px solid {C.BORDER}; border-radius: 8px; padding: 6px 10px;
    selection-background-color: {C.ACCENT};
}}
QLineEdit:focus {{ border-color: {C.ACCENT}; }}
QMenu {{ background: {C.CARD_HOVER}; border: 1px solid {C.BORDER}; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: {C.ACCENT_SOFT}; }}
QMenu::item:disabled {{ color: {C.TEXT_MUTED}; }}
QMenu::separator {{ height: 1px; background: {C.BORDER}; margin: 4px 6px; }}

/* ---------- Casillas ---------- */
QCheckBox {{ spacing: 8px; color: {C.TEXT_DIM}; }}
QCheckBox::indicator {{
    width: 16px; height: 16px;
    border: 1px solid {C.TEXT_MUTED};
    border-radius: 4px;
    background: {C.BG};
}}
QCheckBox::indicator:hover {{ border-color: {C.ACCENT}; }}
QCheckBox::indicator:checked {{ background: {C.ACCENT}; border-color: {C.ACCENT}; }}
QCheckBox::indicator:disabled {{ border-color: {C.BORDER}; background: {C.CARD}; }}
QCheckBox:disabled {{ color: {C.TEXT_MUTED}; }}

/* ---------- Barras de desplazamiento ---------- */
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {C.BORDER}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {C.TEXT_MUTED}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {C.BORDER}; border-radius: 4px; min-width: 30px; }}

QToolTip {{
    background: {C.CARD_HOVER};
    color: {C.TEXT};
    border: 1px solid {C.BORDER};
    padding: 6px;
}}
"""
