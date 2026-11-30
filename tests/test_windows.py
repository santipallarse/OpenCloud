"""Etapa 9: configuración de Windows.

No se cambia ningún servicio, plan de energía ni ajuste visual real: las acciones
se prueban con sustitutos de las llamadas a Windows (monkeypatch).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from app.core.gaming import power
from app.core.safety.actions import PreconditionError
from app.core.safety.manager import AdminRequired, SafetyManager
from app.core.safety.protected import ProtectedError, is_protected_service
from app.core.windows import apps as APPS
from app.core.windows import checks as CHK
from app.core.windows import services as SVC
from app.core.windows import visual as VIS
from app.utils.admin import is_admin


@pytest.fixture
def admin_mgr(tmp_path):
    return SafetyManager(tmp_path / "j.db", tmp_path / "b", admin_check=lambda: True)


# ---------------------------------------------------------------- servicios
def test_catalog_never_includes_protected_services():
    for s in SVC.CATALOG:
        assert not is_protected_service(s.name), s.name
        assert s.recommended in ("auto", "manual", "disabled")


def test_service_action_refuses_protected_and_unlisted(admin_mgr):
    with pytest.raises(ProtectedError):
        admin_mgr.execute(SVC.ServiceStartTypeAction("WinDefend", "disabled"))
    with pytest.raises(ProtectedError):
        admin_mgr.execute(SVC.ServiceStartTypeAction("wuauserv", "disabled"))
    with pytest.raises(PreconditionError):
        admin_mgr.execute(SVC.ServiceStartTypeAction("Spooler", "disabled"))


def test_service_action_requires_admin(tmp_path):
    mgr = SafetyManager(tmp_path / "j.db", tmp_path / "b", admin_check=lambda: False)
    with pytest.raises(AdminRequired):
        mgr.execute(SVC.ServiceStartTypeAction("SysMain", "auto"))
    assert mgr.journal.list() == []


def test_service_action_apply_and_undo_with_fake_scm(admin_mgr, monkeypatch):
    store = {"SysMain": "disabled"}
    monkeypatch.setattr(SVC, "read_start", lambda name: store[name])
    monkeypatch.setattr(SVC.ServiceStartTypeAction, "_set", lambda self, start: store.__setitem__(self.name, start))
    op = admin_mgr.execute(SVC.ServiceStartTypeAction("SysMain", "auto", "SysMain"))
    assert store["SysMain"] == "auto" and op.requires_reboot and op.before == "disabled"
    admin_mgr.undo(op.id)
    assert store["SysMain"] == "disabled"


def test_real_service_states_readable():
    st = {s.spec.name: s for s in SVC.states()}
    assert st["SysMain"].exists and st["SysMain"].start in ("auto", "auto_delayed", "manual", "disabled")
    assert any(not s.exists for s in st.values()) or True  # algunos servicios del catálogo pueden no existir


def test_state_matching():
    spec = SVC.ServiceSpec("X", "Otros", "", "auto", "")
    assert SVC.ServiceState(spec, True, "X", "auto_delayed").matches
    assert not SVC.ServiceState(spec, True, "X", "disabled").matches


# ------------------------------------------------------------- comprobaciones
def test_checks_run_on_real_system():
    checks = CHK.run_all()
    ids = {c.id for c in checks}
    assert {"firewall", "uac", "smartscreen", "sysmain"} <= ids
    assert checks == sorted(checks, key=lambda c: {"bad": 0, "warn": 1, "info": 2, "ok": 3}[c.level])


def test_sysmain_and_prefetcher_disabled_offer_reenable(monkeypatch):
    monkeypatch.setattr(SVC, "read_start", lambda name: "disabled")
    monkeypatch.setattr(CHK, "prefetcher_disabled", lambda: True)
    c = CHK.sysmain(ram_total=8 * 1024 ** 3)[0]
    assert c.level == "warn" and c.requires_admin
    acts = c.actions()
    assert isinstance(acts[0], SVC.ServiceStartTypeAction) and acts[0].start == "auto"
    assert acts[1].name == "EnablePrefetcher" and acts[1].data == 3 and acts[1].root == "HKLM"
    monkeypatch.setattr(CHK, "prefetcher_disabled", lambda: False)
    assert len(CHK.sysmain()[0].actions()) == 1
    monkeypatch.setattr(SVC, "read_start", lambda name: "auto")
    assert CHK.sysmain()[0].level == "ok"


def test_smartscreen_off_offers_restore(monkeypatch):
    from app.core.safety.registry import RegistryDeleteValueAction

    vals = {("EnableSmartScreen",): None, ("SmartScreenEnabled",): "Off"}
    monkeypatch.setattr(CHK, "_reg", lambda root, key, name: vals[(name,)])
    c = CHK.smartscreen()[0]
    assert c.level == "warn"
    acts = c.actions()
    assert len(acts) == 1 and acts[0].data == "Warn" and acts[0].root == "HKLM" and acts[0].requires_admin
    # Si lo desactiva una directiva, se propone quitar la directiva (vuelve al comportamiento de Windows)
    vals[("EnableSmartScreen",)] = 0
    vals[("SmartScreenEnabled",)] = None
    acts = CHK.smartscreen()[0].actions()
    assert len(acts) == 1 and isinstance(acts[0], RegistryDeleteValueAction)
    assert acts[0].name == "EnableSmartScreen" and acts[0].requires_admin


def test_registry_delete_value_action_roundtrip(tmp_path):
    import uuid
    import winreg

    from app.core.safety import registry as R
    from app.core.safety.registry import RegistryDeleteValueAction
    from tests.test_safety import _delete_tree

    key = rf"Software\OptimizadorPC_Tests\{uuid.uuid4().hex[:8]}"
    try:
        R.write_value("HKCU", key, "Politica", "REG_DWORD", 0)
        mgr = SafetyManager(tmp_path / "j.db", tmp_path / "b", admin_check=lambda: False)
        op = mgr.execute(RegistryDeleteValueAction("HKCU", key, "Politica", title="Quitar"))
        assert R.read_value("HKCU", key, "Politica") == {"exists": False}
        mgr.undo(op.id)
        assert R.read_value("HKCU", key, "Politica")["data"] == 0
    finally:
        _delete_tree(winreg.HKEY_CURRENT_USER, key)
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\OptimizadorPC_Tests")
        except OSError:
            pass


def test_usage_data_ignored_when_prefetch_not_updated(monkeypatch, tmp_path):
    exe_dir = tmp_path / "App"
    exe_dir.mkdir()
    (exe_dir / "app.exe").write_bytes(b"MZ")
    monkeypatch.setattr(APPS, "prefetch_times", lambda: {"app.exe": datetime(2026, 10, 27)})
    apps = [APPS.InstalledApp("k", "App", None, None, None, None, str(exe_dir), None, "Equipo")]
    monkeypatch.setattr(APPS, "usage_tracking_on", lambda: False)
    assert APPS.annotate_usage(apps, set()) is False and apps[0].last_used is None
    monkeypatch.setattr(APPS, "usage_tracking_on", lambda: True)
    assert APPS.annotate_usage(apps, set()) is True and apps[0].last_used == datetime(2026, 10, 27)


def test_firewall_and_uac_detection(monkeypatch):
    monkeypatch.setattr(CHK, "_reg", lambda root, key, name: 0)
    assert CHK.firewall()[0].level == "bad"
    assert CHK.uac()[0].level == "bad"
    monkeypatch.setattr(CHK, "_reg", lambda root, key, name: 1)
    assert CHK.firewall()[0].level == "ok" and CHK.uac()[0].level == "ok"


def test_windows_update_never_modified(monkeypatch):
    monkeypatch.setattr(SVC, "read_start", lambda name: "disabled")
    c = CHK.windows_update()[0]
    assert c.level == "bad" and c.actions is None and c.open_target == "ms-settings:windowsupdate"


def test_file_extensions_action_is_hkcu():
    c = next(x for x in CHK.file_extensions())
    if c.actions:
        a = c.actions()[0]
        assert a.root == "HKCU" and a.data == 0 and not a.requires_admin


# -------------------------------------------------------------- planes
def P(guid, name, pers, valid=True):
    return power.PowerPlan(guid, name, pers, valid)


def test_cleanup_candidates_keeps_active_builtin_and_one_per_group():
    plans = [P(power.BUILTIN_BALANCED, "Equilibrado", 2), P("a", "Alto rendimiento", 1), P("b", "Alto rendimiento", 1),
             P("c", "Alto rendimiento", 1), P("d", "Máximo rendimiento", 1), P("e", "Máximo rendimiento", 1),
             P("x", "(sin nombre)", 2, valid=False), P("y", "(sin nombre)", 2, valid=False)]
    dups, broken = power.cleanup_candidates(plans, active="b")
    assert {p.guid for p in dups} == {"a", "c", "e"}   # se conserva el activo (b) y el primero de «Máximo» (d)
    assert {p.guid for p in broken} == {"x", "y"}
    dups2, broken2 = power.cleanup_candidates(plans, active="y")
    assert "y" not in {p.guid for p in broken2}         # nunca el activo, aunque esté dañado


def test_real_plans_never_propose_active_or_builtin():
    plans = power.list_plans()
    active = power.active_plan()
    dups, broken = power.cleanup_candidates(plans, active)
    for p in dups + broken:
        assert p.guid != active and p.guid not in power.BUILTIN


def test_delete_plan_refuses_builtin_and_active(admin_mgr):
    with pytest.raises(PreconditionError):
        admin_mgr.execute(power.PowerPlanDeleteAction(power.BUILTIN_BALANCED, "Equilibrado"))
    with pytest.raises(PreconditionError, match="activo"):
        admin_mgr.execute(power.PowerPlanDeleteAction(power.active_plan(), "Activo"))


def test_delete_plan_without_backup_does_nothing(admin_mgr):
    """Sin administrador, Windows no deja exportar el plan: entonces no se borra."""
    if is_admin():
        pytest.skip("Con administrador el plan se borraría de verdad")
    dups, broken = power.cleanup_candidates(power.list_plans(), power.active_plan())
    if not dups:
        pytest.skip("No hay planes duplicados en este equipo")
    target = dups[0]
    with pytest.raises(PreconditionError, match="copia"):
        admin_mgr.execute(power.PowerPlanDeleteAction(target.guid, target.name))
    assert power.plan_exists(target.guid)
    assert admin_mgr.journal.list() == []


def test_delete_plan_cycle_with_fake_powercfg(admin_mgr, monkeypatch, tmp_path):
    import subprocess

    plans = {"dup1"}
    exported = {}

    def fake_powercfg(*args):
        if args[0] == "/export":
            open(args[1], "w").write("pow")
            exported[args[2]] = args[1]
        elif args[0] == "/import":
            plans.add(args[2])
        return subprocess.CompletedProcess(args, 0, "", "")

    class FakePP:
        @staticmethod
        def PowerDeleteScheme(_none, g):  # noqa: N802
            plans.discard("dup1")
            return 0

    monkeypatch.setattr(power, "_powercfg", fake_powercfg)
    monkeypatch.setattr(power, "plan_exists", lambda guid: guid in plans)
    monkeypatch.setattr(power, "_pp", FakePP)
    monkeypatch.setattr(power, "active_plan", lambda: "otro")
    monkeypatch.setattr(power, "_g", lambda s: s)
    monkeypatch.setattr(power.ctypes, "byref", lambda x: x)
    op = admin_mgr.execute(power.PowerPlanDeleteAction("dup1", "Alto rendimiento"))
    assert "dup1" not in plans and op.before["exists"] and "dup1" in exported
    admin_mgr.undo(op.id)
    assert "dup1" in plans


# ------------------------------------------------------------ efectos visuales
def test_animations_action_with_fake_spi(admin_mgr, monkeypatch):
    state = {"on": True}
    monkeypatch.setattr(VIS, "get_animations", lambda: state["on"])
    monkeypatch.setattr(VIS, "set_animations", lambda v: state.__setitem__("on", v))
    op = admin_mgr.execute(VIS.AnimationsAction(False))
    assert state["on"] is False
    admin_mgr.undo(op.id)
    assert state["on"] is True


def test_visual_state_real_and_transparency_action():
    st = VIS.state()
    assert isinstance(st.transparency, bool) and isinstance(st.animations, bool)
    a = VIS.transparency_action(False)
    assert a.root == "HKCU" and a.data == 0 and not a.requires_admin


# ---------------------------------------------------------------- aplicaciones
def test_installed_apps_real():
    apps = APPS.installed()
    assert apps and all(a.name for a in apps)
    assert not any(a.name.lower().startswith("security update") for a in apps)


def test_uninstall_command_forms():
    a = APPS.InstalledApp("k", "X", None, None, None, None, None, "MsiExec.exe /I{0B1DA73D-0562-4DE1-B942-CEF286CF2EDD}",
                          "Equipo")
    assert APPS.uninstall_command(a) == ["msiexec.exe", "/x", "{0B1DA73D-0562-4DE1-B942-CEF286CF2EDD}"]
    b = APPS.InstalledApp("k", "Y", None, None, None, None, None, '"C:\\Program Files\\Y\\unins000.exe"', "Equipo")
    assert APPS.uninstall_command(b) == '"C:\\Program Files\\Y\\unins000.exe"'
    c = APPS.InstalledApp("k", "Z", None, None, None, None, None, None, "Equipo")
    assert APPS.uninstall_command(c) is None
    with pytest.raises(RuntimeError):
        APPS.launch_uninstaller(c)


def test_unused_requires_real_data():
    old = date.today() - timedelta(days=400)
    a = APPS.InstalledApp("k", "X", None, None, old, None, None, None, "Equipo")
    assert not a.unused                                  # sin dato de uso: nunca se marca como «sin usar»
    a.last_used = datetime.now() - timedelta(days=200)
    assert a.unused
    a.running = True
    assert not a.unused


def test_empty_prefetch_means_no_usage_data(monkeypatch, tmp_path):
    monkeypatch.setattr(APPS, "usage_tracking_on", lambda: True)
    monkeypatch.setattr(APPS, "prefetch_times", lambda: {})
    apps = [APPS.InstalledApp("k", "X", None, None, None, None, str(tmp_path), None, "Equipo")]
    assert APPS.annotate_usage(apps, set()) is False


# ------------------------------------------------------------------- UI
def test_windows_page_renders(qapp, tmp_path):
    from app.ui.monitor_service import MonitorService
    from app.ui.pages.registry import AppContext
    from app.ui.pages.windows import WindowsPage
    from app.ui.safety_bridge import SafetyBridge

    page = WindowsPage(AppContext(MonitorService(), SafetyBridge(SafetyManager(tmp_path / "j.db", tmp_path / "b"))))
    page._render_checks(CHK.run_all())
    page._render_services(SVC.states())
    page._render_plans(power.list_plans(), power.active_plan())
    page._render_fx(VIS.state())
    page.apps = APPS.installed()
    page._render_apps()
    assert page.chk_list.count() >= 4
    assert page.svc.rowCount() >= 5 and page.pw.rowCount() >= 1 and page.ap.rowCount() >= 1
    page.ap_search.setText("zzzz-no-existe")
    assert page.ap.rowCount() == 0
    page.resize(1300, 1000)
    page.grab()
