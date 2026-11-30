"""Aceleración del ratón («Mejorar la precisión del puntero»), reversible.

Se cambia con SystemParametersInfo (efecto inmediato y guardado en el perfil), igual
que la casilla de Configuración › Bluetooth y dispositivos › Mouse.
"""
from __future__ import annotations

import ctypes
from typing import Any

from app.core.safety.actions import Action, register

SPI_GETMOUSE = 0x0003
SPI_SETMOUSE = 0x0004
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02
WINDOWS_DEFAULT = [6, 10, 1]   # umbral 1, umbral 2, aceleración activada


def get_mouse() -> list[int]:
    arr = (ctypes.c_int * 3)()
    if not ctypes.windll.user32.SystemParametersInfoW(SPI_GETMOUSE, 0, arr, 0):
        raise OSError("No se pudo leer la configuración del ratón")
    return list(arr)


def set_mouse(values: list[int]) -> None:
    arr = (ctypes.c_int * 3)(*[int(v) for v in values])
    if not ctypes.windll.user32.SystemParametersInfoW(SPI_SETMOUSE, 0, arr, SPIF_UPDATEINIFILE | SPIF_SENDCHANGE):
        raise OSError("Windows no aceptó el cambio del ratón")


def acceleration_on() -> bool:
    return get_mouse()[2] != 0


@register
class MouseAccelerationAction(Action):
    action_type = "tweaks.mouse_acceleration"
    category = "Tweaks · FPS"

    def __init__(self, enabled: bool = False) -> None:
        self.enabled = enabled
        self.title = ("Activar" if enabled else "Desactivar") + " la aceleración del ratón"
        self.description = ("Casilla «Mejorar la precisión del puntero». Sin aceleración, mover el ratón la misma "
                            "distancia gira siempre lo mismo, rápido o despacio.")
        self.benefit = "Puntería más constante y predecible (no cambia los FPS)."

    @property
    def params(self) -> dict[str, Any]:
        return {"enabled": self.enabled}

    def capture(self) -> list[int]:
        return get_mouse()

    def apply(self) -> None:
        set_mouse(WINDOWS_DEFAULT if self.enabled else [0, 0, 0])

    def verify(self) -> bool:
        return acceleration_on() == self.enabled

    def undo(self, before: list[int]) -> None:
        set_mouse(before)

    def is_restored(self, before: Any) -> bool:
        return get_mouse() == list(before)

    def describe_state(self, state: Any) -> str:
        return "aceleración activada" if state and state[2] else "aceleración desactivada"

    def preview(self) -> str:
        return (f"Ratón · Mejorar la precisión del puntero\n  Ahora: {self.describe_state(get_mouse())}\n"
                f"  Nuevo: {'aceleración activada' if self.enabled else 'aceleración desactivada'}")
