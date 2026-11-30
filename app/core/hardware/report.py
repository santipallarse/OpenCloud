"""Informe de texto del hardware y del diagnóstico (para guardar o compartir)."""
from __future__ import annotations

from app import APP_NAME, __version__
from app.core.hardware.analysis import Finding
from app.core.hardware.inventory import Inventory

GB = 1024 ** 3
LEVEL = {"bad": "PROBLEMA", "warn": "MEJORABLE", "info": "INFO", "ok": "BIEN"}


def _gb(n) -> str:
    return f"{n / GB:.1f} GB".replace(".", ",") if n else "—"


def to_text(inv: Inventory, findings: list[Finding]) -> str:
    s = inv.system
    L = [f"Informe de hardware — {APP_NAME} {__version__}", f"Fecha: {inv.collected_at:%d/%m/%Y %H:%M}", ""]
    L += ["== Equipo y sistema",
          f"Equipo: {s.manufacturer or ''} {s.model or ''} ({s.pc_type or '?'})",
          f"Placa base: {s.board or '—'}",
          f"BIOS: {s.bios_vendor or ''} {s.bios_version or ''} ({s.bios_date or '—'})",
          f"Sistema: {s.os_name or ''} {s.os_version or ''} (compilación {s.os_build or '?'})",
          f"Instalado: {s.os_installed or '—'} · Último arranque: {s.last_boot or '—'}", ""]
    if inv.cpu:
        c = inv.cpu
        L += ["== Procesador", f"{c.name}", f"{c.cores} núcleos / {c.threads} hilos · base {c.base_mhz} MHz · "
              f"L2 {c.l2_kb} KB · L3 {c.l3_kb} KB · zócalo {c.socket}", ""]
    L.append("== Gráficas")
    for g in inv.gpus:
        L.append(f"{g.name} ({'integrada' if g.integrated else 'dedicada'}) · VRAM {_gb(g.vram)} · controlador "
                 f"{g.nvidia_driver or g.driver_version} ({g.driver_date or '—'})"
                 + (f" · PCIe {g.pcie_gen}.0 x{g.pcie_width}/x{g.pcie_max_width}" if g.pcie_width else ""))
    L += ["", "== Memoria", f"Total: {_gb(inv.ram_total)} · ranuras: {inv.ram_slots or '?'} · canales: {inv.channels or '?'}"]
    for m in inv.ram:
        L.append(f"  {m.slot} [{m.bank}]: {_gb(m.capacity)} {m.kind or ''} {m.configured_mhz}/{m.speed_mhz} MHz "
                 f"{m.manufacturer or ''} {m.part or ''}")
    L += ["", "== Almacenamiento"]
    for d in inv.disks:
        L.append(f"{d.letter}: {d.model or ''} · {d.media or '?'} {d.bus or ''} · {_gb(d.free)} libres de {_gb(d.total)} "
                 f"· estado {d.health or '?'}")
    L += ["", "== Pantallas"]
    for m in inv.displays:
        L.append(f"{m.name} ({m.adapter}): {m.width}×{m.height} a {m.refresh} Hz (nativa {m.native_width}×"
                 f"{m.native_height}, máx. {m.max_refresh} Hz)")
    if inv.battery:
        b = inv.battery
        L += ["", "== Batería", f"Carga {b.charge_pct} % · salud {b.health_pct:.0f} % · {b.cycles} ciclos"
              if b.health_pct is not None else f"Carga {b.charge_pct} %"]
    L += ["", "== Dispositivos con problemas"] + ([f"{d.name}: {d.meaning} (código {d.code})" for d in inv.problems]
                                                 or ["Ninguno"])
    L += ["", "== Controladores"] + [f"{d.kind:<9} {d.device} · {d.version} ({d.date or '—'}) · {d.provider or ''}"
                                     for d in inv.drivers]
    L += ["", "== Diagnóstico"]
    for f in findings:
        L.append(f"[{LEVEL[f.level]}] {f.area}: {f.title}")
        L.append(f"    {f.detail}")
    if inv.errors:
        L += ["", "== No se pudo leer"] + [f"{k}: {v}" for k, v in inv.errors.items()]
    return "\n".join(L) + "\n"
