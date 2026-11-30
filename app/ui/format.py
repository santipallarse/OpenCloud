"""Formato de cifras para la interfaz (en español)."""
from __future__ import annotations


def fmt_bytes(n: float | None, decimals: int = 1) -> str:
    if n is None:
        return "—"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            if unit in ("B", "KB"):
                return f"{n:.0f} {unit}"
            return f"{n:.{decimals}f} {unit}".replace(".", ",")
        n /= 1024
    return f"{n:.1f} TB"


def fmt_rate(bps: float | None) -> str:
    if bps is None:
        return "—"
    return f"{fmt_bytes(bps)}/s"


def fmt_pct(p: float | None, decimals: int = 0) -> str:
    if p is None:
        return "—"
    return f"{p:.{decimals}f} %".replace(".", ",")


def fmt_mhz(mhz: float | None) -> str:
    if not mhz:
        return "—"
    return f"{mhz / 1000:.2f} GHz".replace(".", ",")
