# -*- mode: python ; coding: utf-8 -*-
# Configuración de PyInstaller para Optimizador PC (modo carpeta: arranca rápido y da menos
# falsos positivos en antivirus que un único .exe autoextraíble).
#   python -m PyInstaller build/OptimizadorPC.spec --distpath <salida> --workpath <temporal>
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).parent  # noqa: F821  (SPECPATH lo define PyInstaller)

datas = [
    (str(ROOT / "assets" / "app.ico"), "assets"),
    (str(ROOT / "tools" / "presentmon" / "PresentMon-2.6.0-x64.exe"), "tools/presentmon"),
    (str(ROOT / "tools" / "presentmon" / "LICENSE.txt"), "tools/presentmon"),
    (str(ROOT / "tools" / "presentmon" / "LEEME.txt"), "tools/presentmon"),
]

hiddenimports = (
    collect_submodules("app")                     # páginas y tipos de acción se importan bajo demanda
    + collect_submodules("pyqtgraph", filter=lambda n: not n.startswith(("pyqtgraph.examples",
                                                                         "pyqtgraph.opengl",
                                                                         "pyqtgraph.jupyter")))
    + ["win32timezone", "pythoncom", "pywintypes", "win32com.client", "wmi", "pynvml"]
)

excludes = [
    "tkinter", "pytest", "_pytest", "IPython", "matplotlib", "PyQt5", "PyQt6",
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore", "PySide6.QtMultimedia", "PySide6.QtPdf",
    "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtSql", "PySide6.QtTest",
]

a = Analysis(  # noqa: F821
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OptimizadorPC",
    console=False,                  # aplicación de ventana, sin consola
    icon=str(ROOT / "assets" / "app.ico"),
    version=str(ROOT / "build" / "version_info.py"),
    uac_admin=False,                # arranca sin admin; pide elevación solo si el usuario lo elige
    upx=False,                      # UPX dispara falsos positivos en antivirus
)

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    upx=False,
    name="OptimizadorPC",
)
