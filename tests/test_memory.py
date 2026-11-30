"""Etapa 3: memoria RAM (agrupación, fugas, recomendaciones, cierre seguro)."""
from __future__ import annotations

import random
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from app.core.memory import advisor, leaks
from app.core.memory.apps import APP, SERVICE, SYSTEM, group_processes, merge_by_product
from app.core.memory.hardware import MemoryHardware, MemoryModule
from app.core.memory.leaks import LeakDetector, evaluate_series, linear_fit
from app.core.monitor.models import MemoryStats, ProcessInfo

MB = 1024 ** 2
GB = 1024 ** 3


def P(pid, name, private_mb, session=1, exe=None):
    return ProcessInfo(pid, name, 0.0, int(private_mb * MB), int(private_mb * MB), exe, session, 1000.0 + pid)


# ------------------------------------------------------------ agrupación
def test_group_by_application_and_classification():
    procs = [P(1, "chrome.exe", 300), P(2, "chrome.exe", 200), P(3, "chrome.exe", 100),
             P(4, "lsass.exe", 20, session=0), P(5, "svchost.exe", 50, session=0),
             P(6, "SomeService.exe", 80, session=0), P(7, "Game.exe", 900)]
    groups = {g.key: g for g in group_processes(procs)}
    chrome = groups["chrome.exe"]
    assert chrome.count == 3 and chrome.private_bytes == 600 * MB and chrome.name == "Google Chrome"
    assert chrome.category == APP and chrome.is_browser
    assert groups["lsass.exe"].category == SYSTEM and groups["lsass.exe"].protected
    assert groups["someservice.exe"].category == SERVICE
    assert list(groups)[0] == "game.exe"  # ordenado por memoria
    only_apps = group_processes(procs, include_system=False)
    assert {g.key for g in only_apps} == {"chrome.exe", "game.exe"}


def test_merge_known_products_keeps_all_executables():
    procs = [P(1, "steam.exe", 100), P(2, "steamwebhelper.exe", 250), P(3, "steamwebhelper.exe", 50)]
    merged = merge_by_product(group_processes(procs))
    assert len(merged) == 1
    steam = merged[0]
    assert steam.name == "Steam" and steam.count == 3 and steam.private_bytes == 400 * MB
    assert set(steam.keys) == {"steam.exe", "steamwebhelper.exe"}


def test_merge_same_description_but_not_system_with_apps(monkeypatch):
    from app.core.memory import apps

    desc = {"a.exe": "NVIDIA Container", "b.exe": "NVIDIA Container", "c.exe": "NVIDIA Container"}
    monkeypatch.setattr(apps, "describe_exe", lambda path: desc.get(path))
    procs = [P(1, "a.exe", 100, exe="a.exe"), P(2, "b.exe", 50, exe="b.exe"),
             P(3, "c.exe", 30, session=0, exe="c.exe")]
    merged = merge_by_product(group_processes(procs))
    user = [g for g in merged if g.category == APP]
    assert len(user) == 1 and set(user[0].keys) == {"a.exe", "b.exe"} and user[0].private_bytes == 150 * MB
    assert any(g.category == SERVICE and g.keys == ["c.exe"] for g in merged)


# --------------------------------------------------------------- fugas
def test_linear_fit():
    slope, r2 = linear_fit([(0, 1), (1, 3), (2, 5), (3, 7)])
    assert slope == pytest.approx(2.0) and r2 == pytest.approx(1.0)


def _series(minutes, fn, step=10):
    return [(t, int(fn(t))) for t in range(0, int(minutes * 60) + 1, step)]


def test_steady_growth_is_suspected():
    s = _series(20, lambda t: 300 * MB + t / 60 * 20 * MB + random.uniform(-2, 2) * MB)  # +20 MB/min
    ok, slope, r2 = evaluate_series(s)
    assert ok and slope == pytest.approx(20, rel=0.1) and r2 > 0.95


def test_growth_that_plateaus_is_not_a_leak():
    # Crece 3 min (carga de caché) y luego se queda estable
    s = _series(20, lambda t: 300 * MB + min(t, 180) / 60 * 100 * MB)
    assert not evaluate_series(s)[0]


def test_noise_and_short_periods_are_not_leaks():
    random.seed(1)
    noisy = _series(20, lambda t: 500 * MB + random.uniform(-80, 80) * MB)
    assert not evaluate_series(noisy)[0]
    short = _series(5, lambda t: 300 * MB + t / 60 * 50 * MB)
    assert not evaluate_series(short)[0], "menos de 10 min no basta"


def test_single_jump_is_not_a_leak():
    s = _series(20, lambda t: 300 * MB if t < 600 else 700 * MB)
    assert not evaluate_series(s)[0]


def test_detector_tracks_processes_and_forgets_closed_ones():
    d = LeakDetector(sample_every=10)
    for i in range(0, 121):  # 20 min
        t = i * 10.0
        procs = [P(10, "leaky.exe", 200 + i * 3), P(11, "stable.exe", 400)]
        if i < 60:
            procs.append(P(12, "closed.exe", 100 + i * 5))
        d.add(t, procs)
    names = [s.name for s in d.suspects()]
    assert names == ["leaky.exe"]
    assert d.observed_seconds == pytest.approx(1200)
    trends = d.trend_by_name(300)
    assert trends["leaky.exe"] > 0 and trends["stable.exe"] == 0
    assert "closed.exe" not in trends


def test_detector_respects_sampling_interval():
    d = LeakDetector(sample_every=10)
    assert d.add(0, [P(1, "a.exe", 10)])
    assert not d.add(3, [P(1, "a.exe", 10)])
    assert d.add(10, [P(1, "a.exe", 10)])


# ------------------------------------------------------- recomendaciones
def _mem(pct, total=7.35 * GB, commit=(10 * GB, 21 * GB)):
    used = int(total * pct / 100)
    return MemoryStats(int(total), used, int(total) - used, pct, commit[0], commit[1], None)


HW_8GB = MemoryHardware(installed=8 * GB, usable=int(7.35 * GB),
                        modules=(MemoryModule(4 * GB, 3200, 3200, "Slot 1"), MemoryModule(4 * GB, 3200, 3200, "Slot 2")),
                        slots_total=2, auto_pagefile=True)


def test_pressure_and_background_apps():
    groups = merge_by_product(group_processes([
        P(11, "GTA5.exe", 6900), P(12, "Discord.exe", 250), P(13, "Discord.exe", 150), P(14, "steam.exe", 80),
        P(15, "steamwebhelper.exe", 120)]))  # (PID 4 es siempre «System» en Windows: no usarlo aquí)
    recs = advisor.recommend(_mem(95), [95] * 60, groups, HW_8GB)
    ids = [r.id for r in recs]
    assert ids[0] == "pressure" and recs[0].level == "bad"
    assert "GTA5" in recs[0].detail
    discord = next(r for r in recs if r.id == "bg:discord.exe")
    assert discord.action["kind"] == "close" and discord.action["keys"] == ["discord.exe"]
    steam = next(r for r in recs if r.id.startswith("bg:steam"))
    assert set(steam.action["keys"]) == {"steam.exe", "steamwebhelper.exe"}


def test_low_ram_mentions_real_module_layout():
    recs = advisor.recommend(_mem(60), [92, 60], [], HW_8GB)
    low = next(r for r in recs if r.id == "low_ram")
    assert "8 GB" in low.title
    assert "sin ranuras libres" in low.detail and "92 %" in low.detail
    assert low.level == "warn"


def test_background_apps_not_flagged_when_memory_is_fine():
    groups = group_processes([P(1, "Discord.exe", 400)])
    big = MemoryHardware(installed=32 * GB, usable=32 * GB, auto_pagefile=True)
    recs = advisor.recommend(_mem(40, total=32 * GB), [40] * 60, groups, big)
    assert [r.id for r in recs] == ["ok"]


def test_manual_small_pagefile_flagged():
    hw = MemoryHardware(installed=8 * GB, usable=8 * GB, auto_pagefile=False)
    recs = advisor.recommend(_mem(50, total=8 * GB, commit=(5 * GB, 9 * GB)), [50], [], hw)
    assert any(r.id == "pagefile" for r in recs)


# ---------------------------------------------------- datos reales
def test_memory_composition_adds_up():
    from app.core.monitor.system import SystemCollector

    c = SystemCollector()
    time.sleep(0.5)
    m = c.sample()[1]
    c.close()
    assert m.standby is not None and m.free is not None and m.modified is not None
    in_use = m.used - m.modified
    total = in_use + m.modified + m.standby + m.free
    assert abs(total - m.total) / m.total < 0.06  # coincide con la RAM total (±6 %)


def test_real_hardware_read():
    from app.core.memory.hardware import read_hardware

    hw = read_hardware()
    assert hw.usable > 0
    assert hw.installed is None or hw.installed >= hw.usable
    assert hw.modules, "WMI debería listar los módulos de RAM"


def test_processes_have_exe_and_session():
    from app.core.monitor.processes import ProcessCollector

    procs = ProcessCollector().sample()
    me = next(p for p in procs if p.pid == psutil.Process().pid)
    assert me.exe and me.exe.lower().endswith(".exe")
    assert me.session is not None and me.session > 0
    assert any(p.session == 0 for p in procs), "debe haber servicios en la sesión 0"


# ------------------------------------------------------------ cierre
def test_protected_processes_are_never_targets():
    from app.core.processes.closer import find_targets

    targets, skipped = find_targets(["lsass.exe", "csrss.exe", "explorer.exe"])
    assert targets == []
    assert skipped


def test_graceful_close_of_window():
    from app.core.processes.closer import close_gracefully, find_targets

    # El pythonw.exe de un entorno virtual es un lanzador que crea otro proceso:
    # se usa el intérprete base para que la ventana sea del proceso que vigilamos.
    pyw = Path(sys._base_executable).with_name("pythonw.exe")
    code = "import tkinter as t; r=t.Tk(); r.title('OptimizadorPC prueba cierre'); r.mainloop()"
    child = subprocess.Popen([str(pyw), "-c", code])
    try:
        time.sleep(2.5)  # que aparezca la ventana
        targets, _ = find_targets(["pythonw.exe"], [child.pid])
        assert len(targets) == 1
        res = close_gracefully(targets, timeout=8)
        assert res.windows_signalled >= 1
        assert [t.pid for t in res.closed] == [child.pid]
        assert child.wait(5) is not None
    finally:
        if child.poll() is None:
            child.kill()


def test_windowless_process_needs_force():
    from app.core.processes.closer import close_gracefully, find_targets, force_close

    child = subprocess.Popen([sys._base_executable, "-c", "import time; time.sleep(60)"],
                             creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        time.sleep(0.5)
        targets, _ = find_targets([Path(sys._base_executable).name], [child.pid])
        assert len(targets) == 1
        res = close_gracefully(targets, timeout=1)
        assert res.windows_signalled == 0 and res.still_running  # sin ventana: no se cierra solo
        res2 = force_close(res.still_running)
        assert [t.pid for t in res2.closed] == [child.pid]
    finally:
        if child.poll() is None:
            child.kill()


# ------------------------------------------------------------------ UI
def test_memory_page_renders_with_real_data(qapp):
    from app.core.monitor.sampler import SystemSampler
    from app.ui.monitor_service import MonitorService
    from app.ui.pages.memory import MemoryPage
    from app.ui.pages.registry import AppContext
    from app.ui.ram_service import RamService
    from app.ui.safety_bridge import SafetyBridge
    from app.core.safety.manager import SafetyManager
    import tempfile

    tmp = Path(tempfile.mkdtemp())
    svc = MonitorService()
    ram = RamService(svc)
    from app.core.memory.hardware import read_hardware
    ram.hardware = read_hardware()
    ctx = AppContext(svc, SafetyBridge(SafetyManager(tmp / "j.db", tmp / "b")), ram)
    page = MemoryPage(ctx)
    page.on_show()
    s = SystemSampler()
    for _ in range(3):
        time.sleep(1)
        svc._on_sample(s.sample())
    s.close()
    page._on_update(svc.latest, force=True)
    assert page.now.value.text().endswith("%")
    assert page.apps.table.rowCount() > 3
    assert page.apps.table.item(0, 3).text()
    assert page.recs.list.count() >= 1
    assert "Analizando" in page.leaks.status.text()
    page.resize(1300, 1000)
    page.grab()
