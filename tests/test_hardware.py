"""Etapa 8: diagnóstico de hardware."""
from __future__ import annotations

from datetime import date

import pytest

from app.core.hardware import analysis as A
from app.core.hardware.inventory import (
    BatteryInfo, CpuInfo, DiskInfo, DisplayInfo, DriverInfo, GpuInfo, Inventory, ProblemDevice, RamModule,
    SystemInfo, wmi_date,
)
from app.core.hardware.report import to_text

GB = 1024 ** 3
TODAY = date(2026, 11, 30)


def module(slot="Slot 1", bank="P0 CHANNEL A", cap=4 * GB, speed=3200, conf=3200):
    return RamModule(cap, speed, conf, "Kingston", "X", slot, bank, "DDR4")


def base_inv(**kw) -> Inventory:
    inv = Inventory(
        system=SystemInfo("HP", "OMEN", "Portátil", "HP 88FF", "AMI", "F.19", date(2025, 6, 1), "Windows 11", "26H2"),
        cpu=CpuInfo("Ryzen", 6, 12, 3300, 3072, 16384, "FP6"),
        gpus=[GpuInfo("GTX 1650", "NVIDIA", False, 4 * GB, "32.0", date(2026, 11, 1), "621.40", 3, 16, 16)],
        ram=[module(), module("Slot 2", "P0 CHANNEL B")], ram_slots=2, ram_total=16 * GB,
        disks=[DiskInfo("C", "Samsung", "SSD", "NVMe", "Correcto", 500 * GB, 200 * GB)],
        displays=[DisplayInfo("Monitor", "GTX", 1920, 1080, 144, 144, 1920, 1080)],
        battery=BatteryInfo(100, True, 50000, 49000, 20),
    )
    for k, v in kw.items():
        setattr(inv, k, v)
    return inv


def titles(findings, level=None):
    return [f.title for f in findings if level is None or f.level == level]


def test_healthy_machine_has_no_warnings():
    f = A.analyze(base_inv(), today=TODAY)
    assert not [x for x in f if x.level in ("warn", "bad")], titles(f)
    assert any("doble canal" in t.lower() for t in titles(f, "ok"))


def test_single_channel_and_slow_ram():
    inv = base_inv(ram=[module(conf=2666)], ram_total=8 * GB, ram_slots=2)
    f = A.analyze(inv, today=TODAY)
    t = " | ".join(titles(f, "warn"))
    assert "un solo canal" in t and "2666 MHz pudiendo ir a 3200" in t and "Solo 8 GB" in t
    low = next(x for x in f if x.title.startswith("Solo 8 GB"))
    assert "ranuras libres" in low.detail


def test_low_ram_without_free_slots_mentions_replacing():
    inv = base_inv(ram_total=8 * GB)
    low = next(x for x in A.analyze(inv, today=TODAY) if x.title.startswith("Solo"))
    assert "sustituyendo" in low.detail


def test_display_non_native_and_low_refresh():
    inv = base_inv(displays=[DisplayInfo("M", "GTX", 1477, 831, 60, 240, 1920, 1080)])
    f = A.analyze(inv, today=TODAY)
    t = titles(f, "warn")
    assert any("1477×831" in x for x in t) and any("60 Hz pudiendo ir a 240 Hz" in x for x in t)
    refresh = next(x for x in f if "Hz pudiendo" in x.title)
    assert refresh.action["target"] == "ms-settings:display-advanced"


def test_problem_devices_disk_battery_bios_drivers():
    inv = base_inv(
        problems=[ProblemDevice("Adaptador X", 28, "NET")],
        disks=[DiskInfo("C", "WD Blue", "HDD", "SATA", "Advertencia", 1000 * GB, 50 * GB)],
        battery=BatteryInfo(80, False, 50000, 25000, 900),
        system=SystemInfo("HP", "X", "Portátil", bios_version="F.01", bios_date=date(2020, 1, 1)),
        drivers=[DriverInfo("Realtek Audio", "6.0", date(2020, 5, 1), "Realtek", "MEDIA")],
        gpus=[GpuInfo("GTX 1650", "NVIDIA", False, 4 * GB, "27.0", date(2023, 1, 1), pcie_gen=3, pcie_width=8,
                      pcie_max_width=16)],
    )
    f = A.analyze(inv, today=TODAY)
    bad = titles(f, "bad")
    assert any("Adaptador X" in x for x in bad) and any("Advertencia" in x for x in bad)
    warn = titles(f, "warn")
    assert any("disco duro mecánico" in x for x in warn)
    assert any("Poco espacio" in x for x in warn)
    assert any("50 %" in x for x in warn)                        # batería
    assert any("hace 4 año(s)" in x for x in warn)                # controlador gráfica
    info = titles(f, "info")
    assert any("BIOS F.01" in x for x in info)
    assert any("más de 3 años" in x for x in info)
    assert any("x8" in x for x in info)
    assert f[0].level == "bad"  # ordenado por gravedad


def test_device_error_meaning():
    assert "controlador" in ProblemDevice("x", 28, None).meaning.lower()


def test_wmi_date_and_channels():
    assert wmi_date("20230109000000.000000+000") == date(2023, 1, 9)
    assert wmi_date("20060621000000.******+***") == date(2006, 6, 21)
    assert wmi_date(None) is None
    assert base_inv().channels == 2
    assert base_inv(ram=[module(bank="BANK 0"), module(bank="BANK 1")]).channels is None


# --------------------------------------------------------------- partidas
class Sess:
    def __init__(self, gid, name, minutes, **avgs):
        self.game_id, self.game_name, self.minutes = gid, name, minutes
        self.summary = {k: {"avg": v, "max": v} for k, v in avgs.items()}

    def avg(self, k):
        m = self.summary.get(k)
        return m["avg"] if m else None


def test_bottleneck_classification():
    f = A.bottleneck_from_sessions([
        Sess("a", "GPUBound", 30, gpu=97, cpu_core_max=60, ram=70, fps=90),
        Sess("b", "CPUBound", 30, gpu=55, cpu_core_max=98, ram=70, fps=60),
        Sess("c", "RAMBound", 30, gpu=80, cpu_core_max=70, ram=96, fps=50),
        Sess("d", "Capped", 30, gpu=40, cpu_core_max=50, ram=60, fps=60),
        Sess("e", "Corta", 2, gpu=40, cpu_core_max=99, ram=60),
        Sess("a", "GPUBound", 30, gpu=10, cpu_core_max=10, ram=10),  # partida más antigua del mismo juego: se ignora
    ])
    by = {x.title.split(":")[0]: x for x in f}
    assert by["GPUBound"].level == "ok" and "gráfica" in by["GPUBound"].title
    assert by["CPUBound"].level == "warn" and "procesador" in by["CPUBound"].title
    assert by["RAMBound"].level == "warn" and "RAM" in by["RAMBound"].title
    assert by["Capped"].level == "info"
    assert "Corta" not in by and len(f) == 4


def test_hot_gpu_from_sessions():
    s = Sess("a", "Juego", 30, gpu=97, cpu_core_max=50, ram=50)
    s.summary["gpu_temp"] = {"avg": 80, "max": 89}
    f = A.analyze(base_inv(), [s], today=TODAY)
    assert any("89 °C" in x.title for x in f)


def test_recorder_stores_busiest_core():
    from app.core.gaming.recorder import sample_from
    from tests.test_gaming import _snap

    snap = _snap(0.0, 40, 90, 20)
    from dataclasses import replace

    snap = replace(snap, cpu=replace(snap.cpu, per_core=(20.0, 97.0, 10.0)))
    assert sample_from(snap, {7}).values["cpu_core_max"] == 97.0


# ----------------------------------------------------------- equipo real
@pytest.fixture(scope="module")
def real():
    from app.core.hardware.inventory import collect

    return collect()


def test_real_inventory(real):
    assert real.cpu and real.cpu.cores and real.cpu.threads
    assert real.gpus and real.ram and real.displays and real.disks
    assert real.system.os_name and real.system.os_name.startswith("Windows")
    assert set(real.errors) <= {"salud del disco"}, real.errors
    for m in real.displays:
        assert m.native_width >= m.width and m.max_refresh >= m.refresh


def test_display_uses_desktop_mode_not_fullscreen_game_mode():
    """Un juego a pantalla completa cambia el modo actual; el diagnóstico debe usar el del escritorio."""
    import win32api
    import win32con

    from app.core.hardware.inventory import displays

    shown = displays()
    i = 0
    registry = []
    while True:
        try:
            d = win32api.EnumDisplayDevices(None, i)
        except Exception:
            break
        i += 1
        if d.StateFlags & 1:
            r = win32api.EnumDisplaySettings(d.DeviceName, win32con.ENUM_REGISTRY_SETTINGS)
            registry.append((r.PelsWidth, r.PelsHeight))
    assert [(m.width, m.height) for m in shown] == registry


def test_real_report_and_page(real, qapp, tmp_path):
    findings = A.analyze(real)
    text = to_text(real, findings)
    for section in ("== Procesador", "== Gráficas", "== Memoria", "== Diagnóstico"):
        assert section in text
    from app.core.safety.manager import SafetyManager
    from app.ui.monitor_service import MonitorService
    from app.ui.pages.hardware import HardwarePage
    from app.ui.pages.registry import AppContext
    from app.ui.safety_bridge import SafetyBridge

    page = HardwarePage(AppContext(MonitorService(), SafetyBridge(SafetyManager(tmp_path / "j.db", tmp_path / "b"))))
    page.inv, page.findings = real, findings
    page._render()
    assert page.diag_list.count() == len(findings)
    assert page.drv.rowCount() == len(real.drivers)
    page.resize(1300, 1000)
    page.grab()
