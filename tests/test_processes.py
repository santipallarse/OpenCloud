"""Etapa 5: procesos en segundo plano."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from app.core.monitor.dxgi import Adapter
from app.core.monitor.gpu import per_process
from app.core.monitor.models import GpuProcUsage, ProcessInfo
from app.core.processes import detector
from app.core.processes import inventory as I
from app.core.processes.services import ServiceInfo, service_map
from app.core.safety.manager import SafetyManager
from app.core.safety.protected import ProtectedError

MB = 1024 ** 2
GB = 1024 ** 3


def P(pid, name, private_mb=50, session=1, exe=None, window=False, cpu=0.0, io=0.0):
    return ProcessInfo(pid, name, cpu, int(private_mb * MB), int(private_mb * MB), exe, session, 1000.0 + pid,
                       io_read_bps=io, io_write_bps=0.0, has_window=window)


# ---------------------------------------------------------- GPU por proceso
GTX = Adapter("NVIDIA GeForce GTX 1650", "NVIDIA", 0x10DE, 1, "0x00000000_0x0001098E", 4 * GB, 0, False)
IGPU = Adapter("AMD Radeon(TM) Graphics", "AMD", 0x1002, 2, "0x00000000_0x0000FAF7", 512 * MB, 0, True)


def test_gpu_per_process_and_invalid_vram_discarded():
    eng = {
        "pid_100_luid_0x00000000_0x0001098E_phys_0_eng_0_engtype_3D": 81.7,
        "pid_100_luid_0x00000000_0x0001098E_phys_0_eng_9_engtype_Copy": 3.0,
        "pid_200_luid_0x00000000_0x0000FAF7_phys_0_eng_0_engtype_VideoDecode": 12.0,
    }
    mem = {
        "pid_100_luid_0x00000000_0x0001098E_phys_0": 3000 * MB,
        "pid_300_luid_0x00000000_0x0001098E_phys_0": 40906 * MB,   # imposible en 4 GB
    }
    out = per_process(eng, mem, [GTX, IGPU])
    assert out[100] == GpuProcUsage(81.7, GTX.name, 3000 * MB)
    assert out[200].gpu_name == IGPU.name and out[200].util_percent == 12.0
    assert out[300].vram_bytes is None


# ------------------------------------------------------------ inventario
def _build(procs, gpu=None, services=None, own=frozenset()):
    return {g.name: g for g in I.build(procs, gpu or {}, services or {}, set(own))}


def test_classification_window_background_service_system():
    groups = _build([
        P(10, "GTA5.exe", 7000, window=True), P(11, "Discord.exe", 200), P(12, "Discord.exe", 100),
        P(20, "svchost.exe", 30, session=0), P(21, "AMDRSServ.exe", 20, session=0), P(30, "lsass.exe", 10, session=0),
    ])
    assert groups["GTA5.exe"].kind == I.KIND_WINDOW
    assert groups["Discord"].kind == I.KIND_BACKGROUND and groups["Discord"].app.count == 2
    assert groups["AMDRSServ.exe"].kind == I.KIND_SERVICE
    assert groups["lsass.exe"].kind == I.KIND_SYSTEM and not groups["lsass.exe"].closable


def test_window_in_any_process_makes_app_open():
    g = _build([P(1, "brave.exe", 100), P(2, "brave.exe", 300, window=True), P(3, "brave.exe", 50)])["Brave"]
    assert g.kind == I.KIND_WINDOW and I.TAG_BROWSER in g.tags


def test_tags():
    temp = os.path.join(os.environ.get("TEMP", r"C:\Temp"), "raro", "x.exe")
    groups = _build([
        P(1, "EasyAntiCheat_EOS.exe", 20), P(2, "steam.exe", 80), P(3, "x.exe", 10, exe=temp),
        P(4, "MiUpdater.exe", 10), P(5, "python.exe", 60),
    ], own={5})
    assert I.TAG_ANTICHEAT in groups["EasyAntiCheat_EOS.exe"].tags
    assert not groups["EasyAntiCheat_EOS.exe"].closable
    assert I.TAG_LAUNCHER in groups["Steam"].tags
    assert I.TAG_TEMP in groups["x.exe"].tags
    assert I.TAG_UPDATER in groups["MiUpdater.exe"].tags
    assert I.TAG_SELF in groups["python.exe"].tags and not groups["python.exe"].closable


def test_services_attached_to_group():
    svcs = {20: [ServiceInfo("Audiosrv", "Audio de Windows")]}
    g = _build([P(20, "svchost.exe", 30, session=0)], services=svcs)["svchost.exe"]
    assert g.services[0].display_name == "Audio de Windows"


def test_activity_tracker_averages_last_minute():
    tr = I.ActivityTracker(window_s=60)
    for i in range(40):  # 80 s a 2 s por muestra
        cpu = 50.0 if i < 10 else 10.0  # pico al principio que debe salir de la ventana
        groups = I.build([P(1, "Foo.exe", cpu=cpu, io=2 * MB)], {}, {}, set())
        tr.add(i * 2.0, groups)
    tr.annotate(groups)
    g = groups[0]
    assert g.cpu_avg == pytest.approx(10.0, abs=0.5)
    assert g.io_avg == pytest.approx(2 * MB)
    assert 56 <= g.seconds_observed < 60


# -------------------------------------------------------------- detector
def _observed(procs, cpu_avg=0.0, gpu_avg=0.0, io_avg=0.0, seconds=60.0, services=None, own=frozenset()):
    groups = I.build(procs, {}, services or {}, set(own))
    for g in groups:
        g.cpu_avg, g.gpu_avg, g.io_avg, g.seconds_observed = cpu_avg, gpu_avg, io_avg, seconds
    return groups


def test_background_cpu_hog_flagged_with_actions():
    f = detector.find(_observed([P(1, "WallpaperEngine.exe", 100)], cpu_avg=12, gpu_avg=9))
    assert len(f) == 1 and f[0].level == "warn"
    assert "12 % de procesador" in f[0].detail and "9 % de gráfica" in f[0].detail
    assert f[0].can_close and f[0].can_lower_priority


def test_open_apps_are_never_flagged():
    assert detector.find(_observed([P(1, "GTA5.exe", 7000, window=True)], cpu_avg=40, gpu_avg=90)) == []


def test_needs_enough_observation():
    assert detector.find(_observed([P(1, "Foo.exe")], cpu_avg=50, seconds=10)) == []


def test_security_and_anticheat_exempt():
    assert detector.find(_observed([P(1, "EasyAntiCheat_EOS.exe")], cpu_avg=30)) == []


def test_busy_service_is_informative_only():
    svcs = {7: [ServiceInfo("WSearch", "Windows Search")]}
    f = detector.find(_observed([P(7, "SearchIndexerX.exe", 50, session=0)], cpu_avg=25, services=svcs))
    assert len(f) == 1 and f[0].level == "info" and not f[0].can_close
    assert "Windows Search" in f[0].detail


def test_idle_background_memory_is_info():
    f = detector.find(_observed([P(1, "Spotify.exe", 500)], cpu_avg=0.2))
    assert len(f) == 1 and f[0].level == "info" and f[0].can_close and not f[0].can_lower_priority


def test_temp_folder_executable_warned():
    temp = os.path.join(os.environ.get("TEMP", r"C:\Temp"), "abc.exe")
    f = detector.find(_observed([P(1, "abc.exe", 10, exe=temp)], seconds=5))
    assert any("carpeta temporal" in x.title for x in f)


# ----------------------------------------------------------- datos reales
def test_every_process_has_a_known_session():
    """Sin admin, ProcessIdToSessionId falla en los servicios: debe usarse el mapa de sesiones."""
    from app.core.monitor.processes import ProcessCollector, session_map

    m = session_map()
    assert set(psutil.pids()) - set(m) <= {0}  # todos salvo, como mucho, el proceso inactivo
    procs = ProcessCollector().sample()
    unknown = [p.name for p in procs if p.session is None]
    assert unknown == []
    # La mayoría de svchost son de la sesión 0; Windows ejecuta algunos «servicios por usuario» en tu sesión
    assert 0 in {p.session for p in procs if p.name.lower() == "svchost.exe"}


def test_unknown_session_is_never_user_app():
    from app.core.memory.apps import SERVICE, classify

    assert classify(P(99, "ThirdPartyService.exe", session=None)) == SERVICE


def test_service_map_finds_running_services():
    m = service_map()
    assert len(m) > 10
    names = {s.name.lower() for lst in m.values() for s in lst}
    assert "rpcss" in names or "eventlog" in names


def test_window_detection_on_real_window():
    from app.core.processes.windows import top_level_windows

    pyw = Path(sys._base_executable).with_name("pythonw.exe")
    child = subprocess.Popen([str(pyw), "-c", "import tkinter as t; r=t.Tk(); r.title('OptPC ventana'); r.mainloop()"])
    try:
        time.sleep(2.5)
        assert child.pid in top_level_windows({child.pid})
    finally:
        child.kill()


def test_sampler_provides_per_process_metrics():
    from app.core.monitor.sampler import SystemSampler

    s = SystemSampler()
    for _ in range(3):
        time.sleep(1)
        snap = s.sample()
    s.close()
    assert any(p.has_window for p in snap.processes), "debe haber alguna ventana abierta en el escritorio"
    assert all(p.io_read_bps >= 0 and p.io_write_bps >= 0 for p in snap.processes)
    for u in snap.gpu_procs.values():
        assert 0 <= u.util_percent <= 100
        assert u.vram_bytes is None or u.vram_bytes <= 64 * GB


# ----------------------------------------------------------- prioridad
@pytest.fixture
def child():
    p = subprocess.Popen([sys._base_executable, "-c", "import time; time.sleep(60)"],
                         creationflags=subprocess.CREATE_NO_WINDOW)
    time.sleep(0.5)
    yield p
    if p.poll() is None:
        p.kill()


def test_lower_priority_and_undo(tmp_path, child):
    from app.core.processes.priority import ProcessPriorityAction

    mgr = SafetyManager(tmp_path / "j.db", tmp_path / "b", admin_check=lambda: False)
    proc = psutil.Process(child.pid)
    a = ProcessPriorityAction(child.pid, proc.create_time(), proc.name())
    op = mgr.execute(a)
    assert proc.nice() == psutil.BELOW_NORMAL_PRIORITY_CLASS
    assert op.before == {"alive": True, "priority": "normal"}
    mgr.undo(op.id)
    assert proc.nice() == psutil.NORMAL_PRIORITY_CLASS


def test_priority_undo_after_process_closed_is_clean(tmp_path, child):
    from app.core.processes.priority import ProcessPriorityAction
    from app.core.safety import journal as J

    mgr = SafetyManager(tmp_path / "j.db", tmp_path / "b", admin_check=lambda: False)
    proc = psutil.Process(child.pid)
    op = mgr.execute(ProcessPriorityAction(child.pid, proc.create_time(), proc.name()))
    child.kill()
    child.wait(5)
    assert mgr.expire_obsolete() == 1
    assert mgr.journal.get(op.id).status == J.UNDONE


def test_priority_refused_for_protected_and_services(tmp_path):
    from app.core.processes.priority import ProcessPriorityAction

    mgr = SafetyManager(tmp_path / "j.db", tmp_path / "b", admin_check=lambda: False)
    with pytest.raises(ProtectedError):
        mgr.execute(ProcessPriorityAction(1234, 0.0, "lsass.exe"))
    svc_pid = next(pid for pid in service_map() if pid != os.getpid())
    with pytest.raises(ProtectedError, match="servicio"):
        mgr.execute(ProcessPriorityAction(svc_pid, 0.0, "algo.exe"))
    with pytest.raises(ValueError):
        ProcessPriorityAction(1, 0.0, "x.exe", priority="realtime")  # nunca se sube


# ------------------------------------------------------------------- UI
def test_processes_page_renders(qapp):
    from app.core.monitor.sampler import SystemSampler
    from app.ui.monitor_service import MonitorService
    from app.ui.pages.processes import ProcessesPage
    from app.ui.pages.registry import AppContext
    from app.ui.process_service import ProcessService
    from app.ui.safety_bridge import SafetyBridge
    import tempfile

    tmp = Path(tempfile.mkdtemp())
    mon = MonitorService()
    ps = ProcessService(mon)
    ctx = AppContext(mon, SafetyBridge(SafetyManager(tmp / "j.db", tmp / "b")), None, ps)
    page = ProcessesPage(ctx)
    page.on_show()
    s = SystemSampler()
    for _ in range(5):
        time.sleep(1)
        mon._on_sample(s.sample())
    s.close()
    assert ps.groups
    assert page.c_win.value.text().isdigit()
    page._set_filter("all")
    assert page.table.rowCount() > 10
    page.search.setText("svchost")
    assert all("svchost" in page.table.item(r, 0).text().lower() or page.table.item(r, 0).toolTip()
               for r in range(page.table.rowCount()))
    page.resize(1300, 900)
    page.grab()
