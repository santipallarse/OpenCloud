"""Ventanas visibles por proceso (para saber qué está «en primer plano» y qué no)."""
from __future__ import annotations

import ctypes
from ctypes import wintypes

DWMWA_CLOAKED = 14


def _is_cloaked(hwnd: int) -> bool:
    """Las apps de la Store suspendidas tienen ventanas «visibles» pero ocultas (cloaked)."""
    cloaked = wintypes.DWORD()
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), DWMWA_CLOAKED,
                                                   ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    except (AttributeError, OSError):
        return False
    return bool(cloaked.value)


def top_level_windows(pids: set[int] | None = None) -> dict[int, list[int]]:
    """{pid: [hwnd, ...]} de ventanas principales visibles con título."""
    import win32con
    import win32gui
    import win32process

    out: dict[int, list[int]] = {}

    def cb(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd) or win32gui.GetWindow(hwnd, win32con.GW_OWNER):
                return True
            if win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE) & win32con.WS_EX_TOOLWINDOW:
                return True
            if not win32gui.GetWindowText(hwnd) or _is_cloaked(hwnd):
                return True
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pids is None or pid in pids:
                out.setdefault(pid, []).append(hwnd)
        except Exception:
            pass
        return True

    win32gui.EnumWindows(cb, None)
    return out


def foreground_pid() -> int | None:
    try:
        import win32gui
        import win32process

        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return None
        return win32process.GetWindowThreadProcessId(hwnd)[1]
    except Exception:
        return None
