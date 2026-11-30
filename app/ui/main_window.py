"""Ventana principal: menú lateral + páginas con transición suave."""
from __future__ import annotations

import logging

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app import APP_NAME, __version__
from app.ui import icons
from app.ui.monitor_service import MonitorService
from app.ui.pages.registry import PAGES, AppContext
from app.ui.gaming_service import GamingService
from app.ui.process_service import ProcessService
from app.ui.ram_service import RamService
from app.ui.safety_bridge import SafetyBridge
from app.ui.theme import C
from app.utils.admin import is_admin, relaunch_as_admin
from app.utils.sysinfo import windows_version

log = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    def __init__(self, start_monitor: bool = True, safety: SafetyBridge | None = None, gaming_dir=None) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.setWindowIcon(QIcon(icons.pixmap("logo", C.ACCENT, 64)))
        self.setMinimumSize(1000, 640)
        self.resize(1320, 860)

        self.monitor = MonitorService(self)
        self.monitor.failed.connect(self._monitor_failed)
        self.safety = safety or SafetyBridge(parent=self)
        self.ram = RamService(self.monitor, self)
        self.processes = ProcessService(self.monitor, self)
        self.ctx = AppContext(monitor=self.monitor, safety=self.safety, ram=self.ram, processes=self.processes)
        self.gaming = GamingService(self.ctx, base_dir=gaming_dir, parent=self)
        self.ctx.gaming = self.gaming
        self.ctx.navigate = lambda key: self.navigate(key)

        root = QWidget()
        root.setObjectName("Root")
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.setCentralWidget(root)

        self.stack = QStackedWidget()
        self.pages: dict[str, QWidget] = {}
        self.nav_buttons: dict[str, QPushButton] = {}

        layout.addWidget(self._build_sidebar())
        layout.addWidget(self.stack, 1)

        for spec in PAGES:
            page = spec.build(self.ctx)
            self.pages[spec.key] = page
            self.stack.addWidget(page)

        self._fade: QPropertyAnimation | None = None
        self.navigate(PAGES[0].key, animate=False)
        if start_monitor:
            self.monitor.start()
            # Revisa cambios que quedaran a medias por un cierre inesperado
            from PySide6.QtCore import QTimer

            QTimer.singleShot(500, lambda: self.safety.recover(self))
            QTimer.singleShot(700, self.gaming.startup)

    # ------------------------------------------------------------------ menú
    def _build_sidebar(self) -> QWidget:
        side = QFrame()
        side.setObjectName("Sidebar")
        side.setFixedWidth(232)
        v = QVBoxLayout(side)
        v.setContentsMargins(14, 20, 14, 16)
        v.setSpacing(2)

        brand_row = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(icons.pixmap("logo", C.ACCENT, 26, stroke=2.2))
        brand_row.addWidget(logo)
        brand_col = QVBoxLayout()
        brand_col.setSpacing(0)
        name = QLabel(APP_NAME)
        name.setObjectName("Brand")
        sub = QLabel(f"v{__version__} · {windows_version().display.split(' (')[0]}")
        sub.setObjectName("BrandSub")
        brand_col.addWidget(name)
        brand_col.addWidget(sub)
        brand_row.addLayout(brand_col, 1)
        v.addLayout(brand_row)
        v.addSpacing(10)

        group = QButtonGroup(self)
        group.setExclusive(True)
        current_section = None
        for spec in PAGES:
            if spec.section != current_section:
                current_section = spec.section
                sec = QLabel(spec.section)
                sec.setObjectName("NavSection")
                v.addWidget(sec)
            btn = QPushButton(f"  {spec.label}")
            btn.setObjectName("NavButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setIcon(icons.icon(spec.icon, C.TEXT_DIM, C.ACCENT))
            btn.setIconSize(QSize(18, 18))
            btn.clicked.connect(lambda _=False, k=spec.key: self.navigate(k))
            group.addButton(btn)
            self.nav_buttons[spec.key] = btn
            v.addWidget(btn)

        v.addStretch(1)
        v.addWidget(self._build_admin_box())
        return side

    def _build_admin_box(self) -> QWidget:
        box = QFrame()
        box.setObjectName("AdminBox")
        v = QVBoxLayout(box)
        v.setContentsMargins(12, 12, 12, 12)
        v.setSpacing(6)

        admin = is_admin()
        head = QHBoxLayout()
        ic = QLabel()
        ic.setPixmap(icons.pixmap("shield_check" if admin else "shield", C.OK if admin else C.WARN, 18))
        head.addWidget(ic)
        title = QLabel("Administrador" if admin else "Modo limitado")
        title.setObjectName("AdminTitle")
        head.addWidget(title, 1)
        v.addLayout(head)

        text = QLabel(
            "Todas las funciones disponibles."
            if admin
            else "Diagnóstico disponible. Los cambios del sistema requieren permisos de administrador."
        )
        text.setObjectName("AdminText")
        text.setWordWrap(True)
        v.addWidget(text)

        if not admin:
            btn = QPushButton("Reiniciar como admin")
            btn.setToolTip("Vuelve a abrir la aplicación con permisos de administrador (UAC)")
            btn.setObjectName("Primary")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(self._elevate)
            v.addWidget(btn)
        return box

    def _elevate(self) -> None:
        if relaunch_as_admin():
            QApplication.quit()
        else:
            QMessageBox.information(
                self,
                "Permisos de administrador",
                "No se concedieron permisos de administrador. La aplicación sigue en modo limitado.",
            )

    def _monitor_failed(self, message: str) -> None:
        QMessageBox.warning(
            self, "Monitorización",
            f"No se pudo iniciar la monitorización del sistema:\n{message}\n\nConsulta el registro para más detalles.",
        )

    # ------------------------------------------------------------ navegación
    def navigate(self, key: str, animate: bool = True) -> None:
        page = self.pages[key]
        old = self.stack.currentWidget()
        if old is page and self.nav_buttons[key].isChecked():
            return
        if old is not None and hasattr(old, "on_hide"):
            old.on_hide()

        self.nav_buttons[key].setChecked(True)
        self.stack.setCurrentWidget(page)
        if hasattr(page, "on_show"):
            page.on_show()
        log.debug("Página: %s", key)

        if animate:
            effect = QGraphicsOpacityEffect(page)
            page.setGraphicsEffect(effect)
            anim = QPropertyAnimation(effect, b"opacity", self)
            anim.setDuration(180)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            # Quitar el efecto al terminar: los efectos gráficos ralentizan el repintado.
            anim.finished.connect(lambda p=page: p.setGraphicsEffect(None))
            anim.start()
            self._fade = anim

    def closeEvent(self, event) -> None:  # noqa: N802
        from app.ui.tasks import wait_all

        self.monitor.stop()
        try:
            self.gaming.shutdown()
        except Exception:
            log.exception("Error cerrando el modo gaming")
        # Nunca cortar a medias un cambio que se esté aplicando o deshaciendo
        if not wait_all(30000):
            log.warning("Se cerró con tareas aún en curso tras 30 s de espera")
        super().closeEvent(event)
