"""Información básica del sistema operativo (rápida, sin WMI)."""
from __future__ import annotations

import platform
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class WindowsVersion:
    major: int
    build: int
    display: str

    @property
    def is_supported(self) -> bool:
        return self.major == 10  # Windows 10 y 11 reportan ambos 10.0


def windows_version() -> WindowsVersion:
    if sys.platform != "win32":
        return WindowsVersion(0, 0, platform.platform())
    ver = sys.getwindowsversion()
    # Windows 11 sigue siendo 10.0; se distingue por número de compilación.
    name = "Windows 11" if ver.build >= 22000 else "Windows 10"
    return WindowsVersion(ver.major, ver.build, f"{name} (compilación {ver.build})")
