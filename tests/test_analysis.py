"""Etapa 10: análisis inteligente y medición antes/después."""
from __future__ import annotations

import time
import uuid
import winreg
from dataclasses import replace

import pytest

from app.core.analysis import measurement as M
from app.core.analysis import recommendations as R
from app.core.monitor.models import CpuStats, DiskStats, GpuStats, MemoryStats, ProcessInfo, Snapshot

GB = 1024 ** 3
MB = 1024 ** 2


def snap(t, cpu=5.0, used_gb=4.0, procs=180, disk=1.0, gpu=2.0, temp=50.0, processes=()):
    mem = MemoryStats(8 * GB, int(used_gb * GB), int((8 - used_gb) * GB), used_gb / 8 * 100, int(10 * GB), 20 * GB, None)
    return Snapshot(t, CpuStats(cpu, (cpu,), None, None, 1, 1), mem, DiskStats(disk, 0, 0, "C:", 1, 1),
                    (GpuStats("GTX", "l", "NVIDIA", False, gpu, {}, 0, 4 * GB, temp),), (), tuple(processes), procs)


# ---------------------------------------------------------------- medición
def test_summarize():
    m = M.summarize([snap(0, cpu=4, used_gb=4), snap(1, cpu=6, used_gb=5)])
    assert m["cpu_avg"] == pytest.approx(5) and m["cpu_max"] == 6
    assert m["ram_used"] == pytest.approx(4.5 * 1024)
    assert m["gpu_temp"] == 50 and m["processes"] == 180


def _meas(label, started, **metrics):
    return M.Measurement(None, started, 60, label, metrics, {"open_apps": ["Brave"], "uptime_min": 120})


def test_compare_verdicts_with_noise_tolerance():
    a = _meas("Antes", 0, cpu_avg=6.0, ram_used=5000, processes=200, startup_enabled=8, bg_apps=12)
    b = _meas("Después", 100, cpu_avg=5.5, ram_used=4300, processes=185, startup_enabled=3, bg_apps=12)
    rows = {r.key: r for r in M.compare(a, b)}
    assert rows["cpu_avg"].verdict == "igual"         # 0,5 puntos: dentro del ruido
    assert rows["ram_used"].verdict == "mejor" and rows["ram_used"].delta == -700
    assert rows["processes"].verdict == "mejor"
    assert rows["startup_enabled"].verdict == "mejor"
    assert rows["bg_apps"].verdict == "igual"
    assert rows["gpu_temp"].verdict == "" and rows["gpu_temp"].a is None   # sin datos: no se inventa
    worse = M.compare(b, a)
    assert {r.key: r for r in worse}["ram_used"].verdict == "peor"


def test_caveats_detect_unfair_comparisons():
    a = M.Measurement(None, 0, 60, "A", {}, {"open_apps": ["Brave", "Discord"], "uptime_min": 5})
    b = M.Measurement(None, 9, 60, "B", {}, {"open_apps": ["Brave"], "uptime_min": 200})
    cv = M.caveats(a, b)
    assert any("Discord" in c for c in cv) and any("encender" in c for c in cv)
    assert M.caveats(a, a) == []


def test_store_roundtrip(tmp_path):
    st = M.MeasurementStore(tmp_path / "m.db")
    mid = st.save(_meas("Antes", time.time(), cpu_avg=3.0))
    got = st.list()
    assert got[0].id == mid and got[0].metrics["cpu_avg"] == 3.0 and got[0].context["open_apps"] == ["Brave"]
    st.delete(mid)
    assert st.list() == []


def test_changes_between_uses_journal(tmp_path):
    from app.core.safety import registry as Rg
    from app.core.safety.manager import SafetyManager
    from app.core.safety.registry import RegistryValueAction
    from tests.test_safety import _delete_tree

    key = rf"Software\OptimizadorPC_Tests\{uuid.uuid4().hex[:8]}"
    mgr = SafetyManager(tmp_path / "j.db", tmp_path / "b", admin_check=lambda: False)
    try:
        a = _meas("Antes", time.time() - 1)
        op = mgr.execute(RegistryValueAction("HKCU", key, "V", "REG_DWORD", 1, title="Cambio de prueba"))
        time.sleep(1.1)
        b = _meas("Después", time.time())
        later = _meas("Mucho después", time.time() + 5)
        assert [o.title for o in M.changes_between(mgr.journal, a, b)] == ["Cambio de prueba"]
        time.sleep(1.1)  # el Historial guarda la hora con precisión de segundos
        mgr.undo(op.id)
        # Deshecho después de la segunda medición: seguía aplicado al medir B
        assert len(M.changes_between(mgr.journal, a, b)) == 1
        # Deshecho antes de la tercera medición: no cuenta entre A y «mucho después»
        assert M.changes_between(mgr.journal, a, later) == []
    finally:
        _delete_tree(winreg.HKEY_CURRENT_USER, key)
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\OptimizadorPC_Tests")
        except OSError:
            pass


def test_build_measurement_from_real_samples():
    import psutil

    from app.core.monitor.sampler import SystemSampler

    s = SystemSampler()
    snaps = []
    for _ in range(4):
        time.sleep(1)
        snaps.append(s.sample())
    s.close()
    m = M.build_measurement(snaps, "Prueba", psutil.boot_time(), M.extra_counts())
    for k in ("cpu_avg", "ram_used", "processes", "bg_apps", "bg_private", "startup_enabled", "services_running"):
        assert k in m.metrics, k
    assert m.seconds >= 2 and m.context["uptime_min"] > 0


# ---------------------------------------------------------- recomendaciones
def test_dedupe_prefers_memory_page_for_low_ram():
    items = [R.Item("mem:low_ram", "warn", "Memoria", "El equipo tiene 8 GB de RAM", ""),
             R.Item("hw:Memoria:Solo 7 GB de RAM", "warn", "Memoria", "Solo 7 GB de RAM", ""),
             R.Item("x", "info", "A", "T", ""), R.Item("y", "info", "A", "T", "")]
    out = R._dedupe(items)
    assert [i.id for i in out] == ["mem:low_ram", "x"]


def test_build_sorts_and_survives_failing_sources(monkeypatch):
    monkeypatch.setattr(R, "_windows", lambda: [R.Item("w", "info", "Windows", "i", "")])
    monkeypatch.setattr(R, "_startup", lambda: [R.Item("s", "warn", "Inicio", "s", "", actions=lambda: [])])
    monkeypatch.setattr(R, "_hardware", lambda sessions: (_ for _ in ()).throw(RuntimeError("WMI caído")))
    monkeypatch.setattr(R, "_cleanup", lambda: [R.Item("c", "bad", "Limpieza", "c", "")])
    rep = R.build()
    assert [i.id for i in rep.items] == ["c", "s", "w"]
    assert rep.failed == ["Hardware"] and rep.count("warn") == 1


def test_build_real_system():
    rep = R.build()
    assert isinstance(rep.items, list)
    assert rep.items == sorted(rep.items, key=lambda i: (R.ORDER[i.level], i.actions is None))
    for i in rep.items:
        assert i.level in R.ORDER and i.title
        if i.actions:
            assert isinstance(i.actions(), list)   # se construyen, no se ejecutan


def test_gaming_onedrive_item(monkeypatch):
    from app.core.gaming.library import SRC_MANUAL, Game

    monkeypatch.setenv("OneDrive", r"C:\Users\x\OneDrive")
    g = Game("g", "GTA", SRC_MANUAL, r"C:\Users\x\OneDrive\Desktop\GTA", None, [])
    assert R._gaming([g])[0].page == "gaming"


# ------------------------------------------------------------------- UI
def test_analysis_page(qapp, tmp_path, monkeypatch):
    from app.core.safety.manager import SafetyManager
    from app.ui.monitor_service import MonitorService
    from app.ui.pages import analysis as AP
    from app.ui.pages.registry import AppContext
    from app.ui.safety_bridge import SafetyBridge

    monkeypatch.setattr(AP, "data_dir", lambda: tmp_path)
    ctx = AppContext(MonitorService(), SafetyBridge(SafetyManager(tmp_path / "j.db", tmp_path / "b")))
    ctx.navigate = lambda key: None
    page = AP.AnalysisPage(ctx)
    page._report = R.Report([R.Item("a", "bad", "Seguridad", "Algo", "detalle", "windows", lambda: [], "Arreglar"),
                             R.Item("b", "info", "Limpieza", "Otro", "detalle", "cleanup")])
    page._render_report()
    assert page.c_bad.value.text() == "1" and page.rec_list.count() == 2
    page.store.save(_meas("Antes", time.time() - 100, cpu_avg=5, ram_used=5000))
    page.store.save(_meas("Después", time.time(), cpu_avg=4, ram_used=4000))
    page._render_measurements()
    assert page.m_table.rowCount() == 2 and page.btn_cmp.isEnabled()
    a, b = sorted(page._meas, key=lambda m: m.started)
    dlg = AP.CompareDialog(a, b, [])
    dlg.grab()
    page.grab()
