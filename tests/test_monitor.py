"""Etapa 1: motor de monitorización y panel principal."""
from __future__ import annotations

import time

import psutil
import pytest

from app.core.monitor import health
from app.core.monitor.gpu import aggregate_engines
from app.core.monitor.models import CpuStats, DiskStats, GpuStats, MemoryStats

GB = 1024 ** 3


# ----------------------------------------------------------- lógica pura
def test_gpu_engines_sum_processes_and_take_busiest_engine():
    raw = {
        # Dos procesos en el mismo motor 3D de la GPU A -> se suman (30 + 25)
        "pid_100_luid_0x00000000_0x0001098E_phys_0_eng_0_engtype_3D": 30.0,
        "pid_200_luid_0x00000000_0x0001098E_phys_0_eng_0_engtype_3D": 25.0,
        # Motor de copia de la GPU A
        "pid_4_luid_0x00000000_0x0001098E_phys_0_eng_9_engtype_Copy": 10.0,
        # GPU B
        "pid_300_luid_0x00000000_0x0000FAF7_phys_0_eng_3_engtype_VideoDecode": 7.5,
        "basura": 99.0,
    }
    agg = aggregate_engines(raw)
    total_a, types_a = agg["0x00000000_0x0001098E"]
    assert total_a == pytest.approx(55.0)          # el motor más cargado, no la suma de motores
    assert types_a["3D"] == pytest.approx(55.0)
    assert types_a["Copy"] == pytest.approx(10.0)
    assert agg["0x00000000_0x0000FAF7"][0] == pytest.approx(7.5)


def test_gpu_engine_capped_at_100():
    raw = {f"pid_{i}_luid_0x0_0x1_phys_0_eng_0_engtype_3D": 60.0 for i in range(3)}
    total, _ = aggregate_engines(raw)["0x00000000_0x00000001"]
    assert total == 100.0


def _mem(percent, commit=(8 * GB, 20 * GB)):
    total = 8 * GB
    used = int(total * percent / 100)
    return MemoryStats(total, used, total - used, percent, commit[0], commit[1], None)


def _cpu(p):
    return CpuStats(p, (p,), None, None, 1, 1)


def _disk(active=1.0, free=100 * GB, total=500 * GB):
    return DiskStats(active, 0, 0, "C:", total, free)


def test_health_ok_when_nothing_wrong():
    issues = health.evaluate([_cpu(10)] * 10, _mem(50), [_disk()] * 10, [])
    assert [i.level for i in issues] == ["ok"]


def test_health_detects_ram_and_disk_space():
    issues = health.evaluate([_cpu(10)] * 10, _mem(95), [_disk(free=4 * GB)] * 10, [])
    titles = " ".join(i.title for i in issues)
    assert "RAM" in titles and "casi lleno" in titles
    assert all(i.level == "bad" for i in issues)


def test_health_cpu_needs_sustained_load():
    # Un pico aislado no debe alarmar; una media alta sí.
    assert not any("Procesador" in i.title for i in health.evaluate([_cpu(10)] * 9 + [_cpu(100)], _mem(50), [_disk()], []))
    assert any("Procesador" in i.title for i in health.evaluate([_cpu(97)] * 10, _mem(50), [_disk()], []))


def test_health_gpu_temperature_uses_vendor_threshold():
    g = GpuStats("GPU X", "l", "NVIDIA", False, 50, {}, None, None, temp_c=84.0)
    assert any("caliente" in i.title for i in health.evaluate([], _mem(50), [_disk()], [g], {"GPU X": 86.0}))
    assert not any("caliente" in i.title for i in health.evaluate([], _mem(50), [_disk()], [g], {"GPU X": 95.0}))


# --------------------------------------------- integración con el equipo
@pytest.fixture(scope="module")
def snapshots():
    from app.core.monitor.sampler import SystemSampler

    s = SystemSampler()
    snaps = []
    for _ in range(3):
        time.sleep(1)
        snaps.append(s.sample())
    s.close()
    return snaps


def test_snapshot_values_are_real_and_in_range(snapshots):
    snap = snapshots[-1]
    assert 0 <= snap.cpu.percent <= 100
    assert len(snap.cpu.per_core) == psutil.cpu_count()
    vm = psutil.virtual_memory()
    assert snap.memory.total == vm.total
    assert abs(snap.memory.percent - vm.percent) < 10
    assert snap.memory.commit_limit and snap.memory.commit_limit >= snap.memory.total * 0.9
    assert snap.disk.system_total > 0
    assert snap.disk.active_percent is None or 0 <= snap.disk.active_percent <= 100
    assert snap.process_count > 20
    assert len(snap.processes) > 20
    assert snap.health


def test_gpus_detected_with_utilization(snapshots):
    snap = snapshots[-1]
    assert snap.gpus, "debería detectar al menos una GPU"
    for g in snap.gpus:
        assert g.util_percent is None or 0 <= g.util_percent <= 100
    # La dedicada va primero
    assert snap.gpus[0].integrated is False or len(snap.gpus) == 1


def test_nvidia_temperature_matches_nvml(snapshots):
    nv = [g for g in snapshots[-1].gpus if g.vendor == "NVIDIA"]
    if not nv:
        pytest.skip("No hay GPU NVIDIA")
    import pynvml

    pynvml.nvmlInit()
    t = pynvml.nvmlDeviceGetTemperature(pynvml.nvmlDeviceGetHandleByIndex(0), 0)
    assert nv[0].temp_c is not None and abs(nv[0].temp_c - t) <= 5


def test_process_cpu_is_normalized(snapshots):
    assert all(0 <= p.cpu_percent <= 100 for p in snapshots[-1].processes)
    assert sum(p.cpu_percent for p in snapshots[-1].processes) <= 100 * 1.15


def test_dashboard_renders_real_snapshot(qapp, snapshots):
    from app.ui.monitor_service import MonitorService
    from app.ui.pages.dashboard import DashboardPage

    svc = MonitorService()
    page = DashboardPage(svc)
    page.on_show()
    for s in snapshots:
        svc._on_sample(s)  # simula las señales del hilo de muestreo
    snap = snapshots[-1]
    assert page.cpu.value.text().endswith("%")
    assert page.ram.value.text().endswith("%")
    assert page.top_ram.table.item(0, 0).text() != ""
    assert len(page.cores.bars) == len(snap.cpu.per_core)
    page.resize(1300, 900)
    page.grab()  # pinta sin errores
