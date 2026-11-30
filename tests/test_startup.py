"""Etapa 4: aplicaciones de inicio."""
from __future__ import annotations

import uuid
import winreg

import pytest

from app.core.monitor.models import ProcessInfo
from app.core.safety import registry as R
from app.core.safety.manager import SafetyManager
from app.core.safety.protected import ProtectedError
from app.core.startup import advisor as A
from app.core.startup import entries as E
from app.core.startup.actions import StartupToggleAction, toggle_action
from app.core.startup.impact import parse_system_time, running_info

TEST_ROOT = r"Software\OptimizadorPC_Tests"


def _cleanup_tree(path):
    from tests.test_safety import _delete_tree

    _delete_tree(winreg.HKEY_CURRENT_USER, path)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, TEST_ROOT)
    except OSError:
        pass


@pytest.fixture
def key():
    k = f"{TEST_ROOT}\\{uuid.uuid4().hex[:8]}"
    yield k
    _cleanup_tree(k)


@pytest.fixture
def mgr(tmp_path):
    return SafetyManager(tmp_path / "j.db", tmp_path / "b", admin_check=lambda: False)


def entry(**kw) -> E.StartupEntry:
    base = dict(id="run_user:X", name="X", display_name="X", source=E.SRC_RUN_USER, command="x.exe",
                exe=r"C:\Program Files\X\x.exe", enabled=True, state_root="HKCU", state_key="k",
                state_value="X", state_type="REG_BINARY", publisher=None, file_exists=True)
    base.update(kw)
    return E.StartupEntry(**base)


# -------------------------------------------------------------- formatos
@pytest.mark.parametrize("data,enabled", [
    (None, True), (b"", True), (b"\x02" + b"\x00" * 11, True), (b"\x06" + b"\x00" * 11, True),
    (b"\x03" + b"\x00" * 11, False), (b"\x07" + b"\x00" * 11, False),
])
def test_approval_state(data, enabled):
    assert E.approval_enabled(data) is enabled


def test_approval_data_format():
    off = R.from_json(winreg.REG_BINARY, E.approval_data(False))
    on = R.from_json(winreg.REG_BINARY, E.approval_data(True))
    assert len(off) == 12 and off[0] == 3 and off[4:] != b"\x00" * 8  # incluye la fecha
    assert on == b"\x02" + b"\x00" * 11


@pytest.mark.parametrize("cmd,exe", [
    ('"C:\\Program Files\\App\\app.exe" -background', "C:\\Program Files\\App\\app.exe"),
    ("C:\\Tools\\tool.exe /min", "C:\\Tools\\tool.exe"),
    ("C:\\Program Files\\HP\\Host Launcher\\HpseuHostLauncher.exe", "C:\\Program Files\\HP\\Host Launcher\\HpseuHostLauncher.exe"),
])
def test_parse_command(cmd, exe):
    assert E.parse_command(cmd) == exe


def test_parse_command_expands_env(monkeypatch):
    monkeypatch.setenv("WINDIR", r"C:\WINDOWS")
    assert E.parse_command(r"%windir%\system32\SecurityHealthSystray.exe") == r"C:\WINDOWS\system32\SecurityHealthSystray.exe"


def test_parse_system_time():
    dt = parse_system_time("2026-11-29T18:23:45.1234567Z")
    assert dt is not None and dt.year == 2026 and dt.tzinfo is not None


# ------------------------------------------------------- acciones (prueba)
def test_disable_and_undo_run_entry(mgr, key):
    e = entry(state_key=f"{key}\\StartupApproved\\Run", state_value="MiApp")
    op = mgr.execute(toggle_action(e, enable=False))
    data = R.from_json(winreg.REG_BINARY, R.read_value("HKCU", e.state_key, "MiApp")["data"])
    assert not E.approval_enabled(data)
    assert op.category == "Inicio" and "Desactivar" in op.title
    mgr.undo(op.id)
    assert R.read_value("HKCU", e.state_key, "MiApp") == {"exists": False}  # vuelve a «activo»


def test_reenable_disabled_entry_and_undo(mgr, key):
    sk = f"{key}\\StartupApproved\\Run"
    R.write_value("HKCU", sk, "MiApp", "REG_BINARY", {"b64": "AwAAAE8qu7yVf90B"})  # desactivado
    op = mgr.execute(toggle_action(entry(state_key=sk, state_value="MiApp", enabled=False), enable=True))
    assert E.approval_enabled(R.from_json(winreg.REG_BINARY, R.read_value("HKCU", sk, "MiApp")["data"]))
    mgr.undo(op.id)
    assert R.read_value("HKCU", sk, "MiApp")["data"] == {"b64": "AwAAAE8qu7yVf90B"}


def test_store_task_toggle(mgr, key):
    sk = f"{key}\\Pkg_abc\\Task"
    R.write_value("HKCU", sk, "State", "REG_DWORD", E.STORE_ENABLED)
    e = entry(source=E.SRC_STORE, state_key=sk, state_value="State", state_type="REG_DWORD", exe=None)
    op = mgr.execute(toggle_action(e, enable=False))
    assert R.read_value("HKCU", sk, "State")["data"] == E.STORE_DISABLED_BY_USER
    mgr.undo(op.id)
    assert R.read_value("HKCU", sk, "State")["data"] == E.STORE_ENABLED


def test_security_health_cannot_be_disabled_but_can_be_enabled(mgr, key):
    sk = f"{key}\\StartupApproved\\Run"
    sec = entry(name="SecurityHealth", display_name="Windows Security notification icon",
                exe=r"C:\WINDOWS\system32\SecurityHealthSystray.exe", state_key=sk, state_value="SecurityHealth")
    with pytest.raises(ProtectedError):
        mgr.execute(toggle_action(sec, enable=False))
    assert R.read_value("HKCU", sk, "SecurityHealth") == {"exists": False}
    off = entry(**{**sec.__dict__, "enabled": False})
    R.write_value("HKCU", sk, "SecurityHealth", "REG_BINARY", {"b64": "BwAAADKKQ5ZfZt0B"})
    mgr.execute(toggle_action(off, enable=True))
    assert E.approval_enabled(R.from_json(winreg.REG_BINARY, R.read_value("HKCU", sk, "SecurityHealth")["data"]))


def test_policy_locked_entries_cannot_change():
    with pytest.raises(ProtectedError):
        toggle_action(entry(policy_locked=True), enable=False)


def test_action_rebuilds_from_journal_params(key):
    from app.core.safety.actions import action_from

    a = toggle_action(entry(state_key=key, state_value="Z", display_name="Zeta"), enable=False)
    b = action_from(a.action_type, a.params)
    assert isinstance(b, StartupToggleAction) and b.params == a.params and b.title == a.title


# --------------------------------------------- extremo a extremo (real)
def test_end_to_end_real_run_entry(mgr):
    """Crea una entrada real en HKCU\\...\\Run, la detecta, la desactiva y la restaura."""
    name = f"OptimizadorPC_Test_{uuid.uuid4().hex[:6]}"
    approved = f"{E.APPROVED}\\Run"
    winreg_key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, E.RUN)
    try:
        winreg.SetValueEx(winreg_key, name, 0, winreg.REG_SZ, r'"C:\NoExiste\prueba.exe" /min')
        found = [e for e in E.scan() if e.name == name]
        assert len(found) == 1
        e = found[0]
        assert e.enabled and e.source == E.SRC_RUN_USER and e.file_exists is False
        assert A.advise(e).level == A.BROKEN

        op = mgr.execute(toggle_action(e, enable=False))
        assert not next(x for x in E.scan() if x.name == name).enabled  # igual que lo vería Task Manager
        mgr.undo(op.id)
        assert next(x for x in E.scan() if x.name == name).enabled
        assert R.read_value("HKCU", approved, name) == {"exists": False}
    finally:
        try:
            winreg.DeleteValue(winreg_key, name)
        except OSError:
            pass
        winreg.CloseKey(winreg_key)
        R.delete_value("HKCU", approved, name)
    assert R.read_value("HKCU", E.RUN, name) == {"exists": False}


def test_real_scan_runs():
    entries = E.scan()
    assert isinstance(entries, list)
    for e in entries:
        assert e.state_key and e.state_value and e.display_name


@pytest.mark.parametrize("raw,clean", [
    ("exitlag-S-1-5-21-1773544602-538568948-960312723-1001", "exitlag"),
    ("OmenOverlay-sid-S-1-5-21-1773544602-538568948-960312723-1001", "OmenOverlay"),
    ("OneDrive Startup Task-S-1-5-21-1773544602-538568948-960312723-1001", "OneDrive Startup Task"),
    ("HPAudioSwitch", "HPAudioSwitch"),
])
def test_clean_task_name(raw, clean):
    from app.core.startup.tasks import clean_task_name

    assert clean_task_name(raw) == clean


def test_logon_tasks_readable():
    from app.core.startup.tasks import logon_tasks

    tasks = logon_tasks(include_microsoft=True)
    assert isinstance(tasks, list) and tasks  # Windows siempre tiene alguna


# ------------------------------------------------------------- consejos
@pytest.mark.parametrize("kw,level", [
    (dict(name="RtkAudUService", display_name="Realtek HD Audio Universal Service", enabled=False,
          exe=r"C:\WINDOWS\System32\DriverStore\FileRepository\x\RtkAudUService64.exe"), A.ENABLE),
    (dict(name="RtkAudUService", display_name="Realtek HD Audio Universal Service", enabled=True,
          exe=r"C:\WINDOWS\System32\DriverStore\FileRepository\x\RtkAudUService64.exe"), A.KEEP),
    (dict(name="SecurityHealth", exe=r"C:\WINDOWS\system32\SecurityHealthSystray.exe", enabled=False), A.ENABLE),
    (dict(name="Steam", display_name="Steam", exe=r"C:\Steam\steam.exe"), A.DISABLE),
    (dict(name="Gaijin.Net Updater", display_name="Gaijin.Net Updater"), A.DISABLE),
    (dict(name="OneDrive", display_name="Microsoft OneDrive", exe=r"C:\x\OneDrive.exe"), A.OPTIONAL),
    (dict(name="AvastUI", display_name="Avast Antivirus"), A.KEEP),
    (dict(name="x", file_exists=False), A.BROKEN),
    (dict(name="Task", display_name="Microsoft Defender", source=E.SRC_STORE, exe=None,
          extra={"family": "Microsoft.6365217CE6EB4_8wekyb3d8bbwe"}), A.OPTIONAL),
])
def test_advice(kw, level):
    assert A.advise(entry(**kw)).level == level


def test_running_info_matches_exe_and_store_package():
    e1 = entry(id="a", exe=r"C:\Apps\Disc\Discord.exe")
    e2 = entry(id="b", source=E.SRC_STORE, exe=None, extra={"family": "SpotifyAB.SpotifyMusic_zpdnekdrzrea0"})
    procs = [
        ProcessInfo(10, "Discord.exe", 1.0, 100 * 2**20, 0, r"c:\apps\disc\discord.exe", 1),
        ProcessInfo(11, "Discord.exe", 1.0, 50 * 2**20, 0, r"C:\Apps\Disc\Discord.exe", 1),
        ProcessInfo(12, "Spotify.exe", 0.5, 200 * 2**20, 0,
                    r"C:\Program Files\WindowsApps\SpotifyAB.SpotifyMusic_1.2.3.0_x64__zpdnekdrzrea0\Spotify.exe", 1),
    ]
    info = running_info([e1, e2], procs)
    assert info["a"].processes == 2 and info["a"].private_bytes == 150 * 2**20
    assert info["b"].processes == 1


# ------------------------------------------------------------------- UI
def test_startup_page_renders(qapp, tmp_path):
    from app.ui.monitor_service import MonitorService
    from app.ui.pages.registry import AppContext
    from app.ui.pages.startup import StartupPage
    from app.ui.safety_bridge import SafetyBridge

    ctx = AppContext(MonitorService(), SafetyBridge(SafetyManager(tmp_path / "j.db", tmp_path / "b")))
    page = StartupPage(ctx)
    page.entries = E.scan()
    page._render()
    assert page.table.rowCount() == len(page.entries)
    if page.entries:
        assert page.table.cellWidget(0, 5) is not None
    page.resize(1200, 900)
    page.grab()
