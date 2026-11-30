"""Efectos visuales reversibles (transparencias y animaciones).

En equipos modernos el ahorro es pequeño; puede notarse en gráficas integradas o con
poca RAM. Se muestra tal cual, sin prometer mejoras.
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
from typing import Any

from app.core.safety.actions import Action, register
from app.core.safety.registry import RegistryValueAction, read_value

PERSONALIZE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
SPI_GETCLIENTAREAANIMATION = 0x1042
SPI_SETCLIENTAREAANIMATION = 0x1043
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02


def get_animations() -> bool:
    v = ctypes.c_int()
    ctypes.windll.user32.SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(v), 0)
    return bool(v.value)


def set_animations(on: bool) -> None:
    # Para SET el valor va en pvParam como entero (no como puntero)
    if not ctypes.windll.user32.SystemParametersInfoW(SPI_SETCLIENTAREAANIMATION, 0, ctypes.c_void_p(int(on)),
                                                      SPIF_UPDATEINIFILE | SPIF_SENDCHANGE):
        raise OSError("Windows no aceptó el cambio de animaciones")


@register
class AnimationsAction(Action):
    action_type = "visual.animations"
    category = "Efectos visuales"

    def __init__(self, enabled: bool = False) -> None:
        self.enabled = enabled
        self.title = "Activar las animaciones de Windows" if enabled else "Desactivar las animaciones de Windows"
        self.description = ("Las ventanas y menús se abren y cierran sin animación (Configuración › Accesibilidad › "
                            "Efectos visuales › Efectos de animación).")
        self.benefit = "Ventanas que responden al instante; ahorro pequeño de gráfica."

    @property
    def params(self) -> dict[str, Any]:
        return {"enabled": self.enabled}

    def capture(self) -> bool:
        return get_animations()

    def apply(self) -> None:
        set_animations(self.enabled)

    def verify(self) -> bool:
        return get_animations() == self.enabled

    def undo(self, before: bool) -> None:
        set_animations(bool(before))

    def describe_state(self, state: Any) -> str:
        return "activadas" if state else "desactivadas"

    def preview(self) -> str:
        return f"Animaciones de Windows\n  Ahora: {self.describe_state(get_animations())}\n  Nuevo: " \
               f"{self.describe_state(self.enabled)}"


def transparency_on() -> bool:
    st = read_value("HKCU", PERSONALIZE, "EnableTransparency")
    return not st.get("exists") or st.get("data") != 0  # sin valor = activadas (valor por defecto)


def transparency_action(on: bool = False) -> RegistryValueAction:
    return RegistryValueAction(
        "HKCU", PERSONALIZE, "EnableTransparency", "REG_DWORD", 1 if on else 0, category="Efectos visuales",
        title="Activar las transparencias" if on else "Desactivar las transparencias",
        description="Efecto translúcido de la barra de tareas, el menú Inicio y algunas ventanas.",
        benefit="Ahorro pequeño de gráfica, más notable con la gráfica integrada.")


@dataclass
class VisualState:
    transparency: bool
    animations: bool


def state() -> VisualState:
    return VisualState(transparency_on(), get_animations())
