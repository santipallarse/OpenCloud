"""Página Tweaks: catálogo de ajustes de FPS y red."""
from __future__ import annotations

import time

import pytest

from app.core import tweaks as TW
from app.core.safety.manager import SafetyManager
from app.core.safety.registry import RegistryValueAction
from app.core.tweaks import mouse as M


@pytest.fixture
def mgr(tmp_path):
    return SafetyManager(tmp_path / "j.db", tmp_path / "b", admin_check=lambda: False)


def test_dx_settings_merge_keeps_other_values():
    v = TW.parse_dx_settings("GpuPreference=2;VRROptimizeEnable=0;")
    v["SwapEffectUpgradeEnable"] = "1"
    assert TW.format_dx_settings(v) == "GpuPreference=2;VRROptimizeEnable=0;SwapEffectUpgradeEnable=1;"
    assert TW.parse_dx_settings(None) == {} and TW.parse_dx_settings(";;x;") == {}


def test_windowed_build_preserves_existing(monkeypatch):
    monkeypatch.setattr(TW, "_windows_build", lambda: 22631)
    monkeypatch.setattr(TW, "_data", lambda root, key, name, default=None:
                        "VRROptimizeEnable=1;" if name == TW.DX_VALUE else default)
    acts = TW._windowed_build()
    assert len(acts) == 1 and acts[0].data == "VRROptimizeEnable=1;SwapEffectUpgradeEnable=1;"
    assert acts[0].root == "HKCU" and not acts[0].requires_admin
    monkeypatch.setattr(TW, "_windows_build", lambda: 19045)
    assert not TW._windowed_state().available and TW._windowed_build() == []


def test_all_states_readable_and_ids_unique():
    assert len({t.id for t in TW.TWEAKS}) == len(TW.TWEAKS)
    for t in TW.TWEAKS:
        st = TW.safe_state(t)
        assert isinstance(st, TW.TweakState), t.id
        assert t.group in TW.GROUP_NAMES


def test_build_without_admin_skips_admin_tweaks():
    ids = [t.id for t in TW.TWEAKS]
    actions, skipped = TW.build_actions(ids, admin=False)
    assert all(not a.requires_admin for a in actions)
    assert all(a.category in TW.CATEGORIES for a in actions)
    pending_admin = {t.id for t in TW.TWEAKS if t.requires_admin and not TW.safe_state(t).applied
                     and (TW.safe_state(t).available or TW.safe_state(t).applied is not None)}
    assert {t.id for t in skipped} == pending_admin


def test_admin_build_produces_reversible_registry_actions():
    for tid in ("mmcss", "net_throttle", "nagle", "delivery_opt", "hags"):
        for a in TW.by_id(tid).build():
            assert isinstance(a, RegistryValueAction) and a.requires_admin
            assert a.category in TW.CATEGORIES


def test_hku_root_requires_admin():
    a = RegistryValueAction("HKU", TW.DO_KEY, "DownloadMode", "REG_DWORD", 0)
    assert a.requires_admin and a.path.startswith("HKU\\S-1-5-20")


def test_mouse_acceleration_apply_and_undo(mgr):
    original = M.get_mouse()
    target = not M.acceleration_on()
    op = mgr.execute(M.MouseAccelerationAction(target))
    try:
        assert M.acceleration_on() == target
    finally:
        mgr.undo(op.id)
    assert M.get_mouse() == original


def test_tweaks_page_renders(qapp, tmp_path):
    from app.ui.main_window import MainWindow
    from app.ui.safety_bridge import SafetyBridge

    w = MainWindow(start_monitor=False, safety=SafetyBridge(SafetyManager(tmp_path / "j.db", tmp_path / "b")),
                   gaming_dir=tmp_path)
    w.navigate("tweaks", animate=False)
    page = w.pages["tweaks"]
    end = time.time() + 20
    while not page.states and time.time() < end:
        qapp.processEvents()
        time.sleep(0.02)
    assert len(page.states) == len(TW.TWEAKS)
    assert len(page.checks) == len(TW.TWEAKS)
    for t in TW.TWEAKS:
        if page.states[t.id].applied:
            assert not page.checks[t.id].isEnabled()
    page.resize(1300, 1000)
    page.grab()
    w.close()
