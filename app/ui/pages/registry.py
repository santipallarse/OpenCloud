"""Catálogo de páginas del menú lateral.

Cada módulo, al desarrollarse, sustituye su PendingPage por la página real aquí
(asignando `factory`).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from PySide6.QtWidgets import QWidget

from app.ui.pages.base import PendingPage


@dataclass
class AppContext:
    """Servicios compartidos que reciben las páginas."""

    monitor: Any  # MonitorService
    safety: Any   # SafetyBridge
    ram: Any = None  # RamService
    processes: Any = None  # ProcessService
    gaming: Any = None     # GamingService
    navigate: Any = None   # función para ir a otra página (clave)


@dataclass
class PageSpec:
    key: str
    label: str
    icon: str
    section: str
    title: str
    subtitle: str
    stage: int
    features: list[str] = field(default_factory=list)
    factory: Callable[[AppContext], QWidget] | None = None

    def build(self, ctx: AppContext) -> QWidget:
        if self.factory is not None:
            return self.factory(ctx)
        return PendingPage(self.title, self.subtitle, self.icon, self.stage, self.features)


def _dashboard(ctx: AppContext) -> QWidget:
    from app.ui.pages.dashboard import DashboardPage

    return DashboardPage(ctx.monitor)


def _memory(ctx: AppContext) -> QWidget:
    from app.ui.pages.memory import MemoryPage

    return MemoryPage(ctx)


def _startup(ctx: AppContext) -> QWidget:
    from app.ui.pages.startup import StartupPage

    return StartupPage(ctx)


def _processes(ctx: AppContext) -> QWidget:
    from app.ui.pages.processes import ProcessesPage

    return ProcessesPage(ctx)


def _gaming(ctx: AppContext) -> QWidget:
    from app.ui.pages.gaming import GamingPage

    return GamingPage(ctx)


def _tweaks(ctx: AppContext) -> QWidget:
    from app.ui.pages.tweaks import TweaksPage

    return TweaksPage(ctx)


def _cleanup(ctx: AppContext) -> QWidget:
    from app.ui.pages.cleanup import CleanupPage

    return CleanupPage(ctx)


def _hardware(ctx: AppContext) -> QWidget:
    from app.ui.pages.hardware import HardwarePage

    return HardwarePage(ctx)


def _windows(ctx: AppContext) -> QWidget:
    from app.ui.pages.windows import WindowsPage

    return WindowsPage(ctx)


def _analysis(ctx: AppContext) -> QWidget:
    from app.ui.pages.analysis import AnalysisPage

    return AnalysisPage(ctx)


def _history(ctx: AppContext) -> QWidget:
    from app.ui.pages.history import HistoryPage

    return HistoryPage(ctx.safety)


PAGES: list[PageSpec] = [
    PageSpec("dashboard", "Panel", "dashboard", "GENERAL", "Panel principal",
             "Estado del sistema en tiempo real.", 1, factory=_dashboard),
    PageSpec("analysis", "Análisis", "analysis", "GENERAL", "Análisis inteligente",
             "Revisión completa del equipo con recomendaciones explicadas.", 10, factory=_analysis),
    PageSpec("memory", "Memoria RAM", "memory", "OPTIMIZACIÓN", "Memoria RAM",
             "Qué está usando tu memoria y cómo reducirlo sin trucos dañinos.", 3, factory=_memory),
    PageSpec("startup", "Inicio", "startup", "OPTIMIZACIÓN", "Aplicaciones de inicio",
             "Programas que se ejecutan al encender Windows.", 4, factory=_startup),
    PageSpec("processes", "Procesos", "processes", "OPTIMIZACIÓN", "Procesos en segundo plano",
             "Detección y clasificación de lo que se ejecuta en segundo plano.", 5, factory=_processes),
    PageSpec("gaming", "Modo Gaming", "gaming", "OPTIMIZACIÓN", "Modo Gaming",
             "Perfiles por juego, incluido Fortnite.", 6, factory=_gaming),
    PageSpec("tweaks", "Tweaks", "tweaks", "OPTIMIZACIÓN", "Tweaks",
             "Ajustes de FPS y red aplicados de una vez.", 12, factory=_tweaks),
    PageSpec("cleanup", "Limpieza", "cleanup", "OPTIMIZACIÓN", "Limpieza y almacenamiento",
             "Archivos temporales y análisis del disco.", 7, factory=_cleanup),
    PageSpec("windows", "Windows", "windows", "OPTIMIZACIÓN", "Configuración de Windows",
             "Servicios, energía y configuraciones perjudiciales.", 9, factory=_windows),
    PageSpec("hardware", "Hardware", "hardware", "DIAGNÓSTICO", "Diagnóstico de hardware",
             "Componentes, controladores y posibles cuellos de botella.", 8, factory=_hardware),
    PageSpec("history", "Historial", "history", "DIAGNÓSTICO", "Historial y restauración",
             "Registro de cambios y botón de deshacer.", 2, factory=_history),
]
