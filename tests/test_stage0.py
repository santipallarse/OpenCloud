"""Etapa 0: utilidades, iconos y navegación de la ventana."""
from __future__ import annotations

from app.utils import admin, paths, sysinfo


def test_paths_are_created():
    assert paths.data_dir().is_dir()
    assert paths.logs_dir().is_dir()
    assert paths.backups_dir().is_dir()


def test_windows_version_supported():
    v = sysinfo.windows_version()
    assert v.is_supported
    assert v.build > 10000
    assert v.display.startswith("Windows 1")


def test_is_admin_returns_bool():
    assert isinstance(admin.is_admin(), bool)


def test_logging_writes_file():
    import logging

    from app.utils.logging_setup import setup_logging

    setup_logging().info("prueba etapa 0")
    for h in logging.getLogger().handlers:
        h.flush()
    assert (paths.logs_dir() / "app.log").exists()


def test_all_icons_render(qapp):
    from app.ui import icons

    for name in icons.names():
        img = icons.pixmap(name, "#3B82F6", 20).toImage()
        assert any(
            img.pixelColor(x, y).alpha() > 0
            for x in range(0, img.width(), 2)
            for y in range(0, img.height(), 2)
        ), name


def test_main_window_navigation(qapp):
    from app.ui.main_window import MainWindow
    from app.ui.pages.registry import PAGES

    w = MainWindow(start_monitor=False)
    assert len(w.pages) == len(PAGES)
    for spec in PAGES:
        w.navigate(spec.key, animate=False)
        assert w.stack.currentWidget() is w.pages[spec.key]
        assert w.nav_buttons[spec.key].isChecked()
    w.close()
