"""Etapa 6: modo gaming."""
from __future__ import annotations

import json
import time
import uuid
import winreg
from pathlib import Path

import pytest

from app.core.gaming import fortnite as F
from app.core.gaming import power
from app.core.gaming import tweaks as T
from app.core.gaming.library import (
    SRC_EPIC,
    SRC_MANUAL,
    CandidateDetector,
    Game,
    GameLibrary,
    _vdf_values,
    epic_games,
)
from app.core.gaming.recorder import Recorder, SessionStore, compare, downsample, summarize, Sample
from app.core.gaming.session import GamingSession
from app.core.monitor.models import (
    CpuStats, DiskStats, GpuProcUsage, GpuStats, MemoryStats, ProcessInfo, Snapshot,
)
from app.core.safety import journal as J
from app.core.safety import registry as R
from app.core.safety.actions import PreconditionError
from app.core.safety.files import IniFileAction, read_ini, set_ini_values
from app.core.safety.manager import SafetyManager
from app.core.safety.registry import RegistryValueAction

GB = 1024 ** 3
MB = 1024 ** 2
TEST_ROOT = r"Software\OptimizadorPC_Tests"


@pytest.fixture
def mgr(tmp_path):
    return SafetyManager(tmp_path / "j.db", tmp_path / "b", admin_check=lambda: False)


@pytest.fixture
def key():
    from tests.test_safety import _delete_tree

    k = f"{TEST_ROOT}\\{uuid.uuid4().hex[:8]}"
    yield k
    _delete_tree(winreg.HKEY_CURRENT_USER, k)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, TEST_ROOT)
    except OSError:
        pass


# ------------------------------------------------------------------ .ini
INI = ("[/Script/FortniteGame.FortGameUserSettings]\r\nbUseVSync=True\r\nFrameRateLimit=60.000000\r\n"
       "; comentario\r\n\r\n[ScalabilityGroups]\r\nsg.ShadowQuality=3\r\nsg.EffectsQuality=2\r\n"
       "sg.TextureQuality=3\r\nsg.FoliageQuality=2\r\nsg.ResolutionQuality=100.000000\r\n")


def test_set_ini_values_preserves_file():
    out = set_ini_values(INI, {"ScalabilityGroups": {"sg.ShadowQuality": "0", "sg.NewKey": "1"},
                               "Nueva": {"a": "b"}})
    assert "\r\n" in out and "; comentario" in out
    assert "sg.ShadowQuality=0" in out and "sg.EffectsQuality=2" in out
    assert "sg.NewKey=1" in out and "[Nueva]\r\na=b" in out
    assert out.count("sg.ShadowQuality") == 1


@pytest.mark.parametrize("enc,bom", [("utf-8", b""), ("utf-16", b""), ("utf-8-sig", b"")])
def test_ini_action_apply_verify_undo_exact_bytes(mgr, tmp_path, enc, bom):
    p = tmp_path / "GameUserSettings.ini"
    p.write_bytes(INI.encode(enc))
    original = p.read_bytes()
    a = IniFileAction(str(p), {"ScalabilityGroups": {"sg.ShadowQuality": "0"}}, ["NoExiste_OptPC.exe"], title="x")
    op = mgr.execute(a)
    assert read_ini(p)["ScalabilityGroups"]["sg.ShadowQuality"] == "0"
    assert p.read_bytes()[:2] == original[:2]  # misma codificación/BOM
    assert op.backup_file and Path(op.backup_file).read_bytes() == original
    mgr.undo(op.id)
    assert p.read_bytes() == original


def test_ini_action_refuses_while_owner_running(mgr, tmp_path):
    import psutil

    p = tmp_path / "x.ini"
    p.write_text(INI)
    me = psutil.Process().name()  # el propio proceso de pruebas hace de «juego abierto»
    with pytest.raises(PreconditionError, match="Cierra"):
        mgr.execute(IniFileAction(str(p), {"ScalabilityGroups": {"sg.ShadowQuality": "0"}}, [me]))
    assert mgr.journal.list() == []


def test_ini_action_missing_file(mgr, tmp_path):
    with pytest.raises(PreconditionError, match="Abre el juego"):
        mgr.execute(IniFileAction(str(tmp_path / "no.ini"), {"a": {"b": "c"}}, []))


# -------------------------------------------------------------- Fortnite
def test_fortnite_recommendation_low_end():
    rec = F.recommended(4 * GB, 8 * GB)
    assert rec["sg.ShadowQuality"] == "0" and rec["sg.TextureQuality"] == "1" and rec["bUseVSync"] == "False"
    assert "sg.ResolutionQuality" not in rec and "FrameRateLimit" not in rec  # preferencia personal


def test_fortnite_diff_never_raises_quality_nor_invents_keys():
    cur = {"sg.ShadowQuality": "3", "sg.TextureQuality": "0", "bUseVSync": "True", "sg.EffectsQuality": None}
    d = F.diff(cur, F.recommended(4 * GB, 8 * GB))
    assert d["sg.ShadowQuality"] == "0"
    assert "sg.TextureQuality" not in d       # ya está por debajo: no se sube
    assert "sg.EffectsQuality" not in d       # no existe en el archivo: no se inventa
    assert d["bUseVSync"] == "False"


def test_fortnite_action_end_to_end(mgr, tmp_path):
    p = tmp_path / "GameUserSettings.ini"
    p.write_bytes(INI.encode("utf-8"))
    changes = F.diff(F.current(p), F.recommended(4 * GB, 8 * GB))
    op = mgr.execute(F.build_action(changes, p))
    cur = F.current(p)
    assert cur["sg.ShadowQuality"] == "0" and cur["bUseVSync"] == "False" and cur["FrameRateLimit"] == "60.000000"
    assert F.describe("sg.ShadowQuality", "0") == "Baja" and F.describe("FrameRateLimit", "0") == "Sin límite"
    mgr.undo(op.id)
    assert F.current(p)["sg.ShadowQuality"] == "3"


# ----------------------------------------------------------------- energía
def test_power_plans_readable():
    plans = power.list_plans()
    assert plans and any(p.personality == power.PERSONALITY_BALANCED for p in plans)
    assert power.active_plan() in {p.guid for p in plans}


def test_power_plan_switch_and_restore(mgr):
    """Cambia el plan real a Equilibrado y lo devuelve (menos de un segundo)."""
    original = power.active_plan()
    balanced = next(p for p in power.list_plans() if p.valid and p.personality == power.PERSONALITY_BALANCED)
    try:
        op = mgr.execute(power.PowerPlanAction(balanced.guid, balanced.name))
        assert power.active_plan() == balanced.guid
        mgr.undo(op.id, force=True)
        assert power.active_plan() == original
    finally:
        if power.active_plan() != original:
            power.set_active(original)


# ----------------------------------------------------------------- ajustes
def _gpu(name, integrated):
    return GpuStats(name, name, "X", integrated, 0, {}, 0, 4 * GB, None)


def test_tweak_states_do_not_crash():
    ctx = {"gpus": [_gpu("GTX", False), _gpu("Radeon", True)], "background_candidates": []}
    g = Game("x", "Juego", SRC_MANUAL, r"C:\OptPCTest", r"C:\OptPCTest\juego.exe", ["juego.exe"])
    for t in T.TWEAKS:
        st = t.state(g, ctx)
        assert isinstance(st.available, bool)


def test_gpu_preference_only_on_dual_gpu(mgr):
    g = Game("x", "Juego de prueba", SRC_MANUAL, r"C:\OptPCTest", fr"C:\OptPCTest\juego_{uuid.uuid4().hex[:6]}.exe",
             ["juego.exe"])
    single = {"gpus": [_gpu("GTX", False)]}
    assert T.by_id("gpu_pref").state(g, single).available is False
    dual = {"gpus": [_gpu("GTX", False), _gpu("Radeon", True)]}
    acts = T.by_id("gpu_pref").build(g, dual)
    assert len(acts) == 1 and acts[0].data == "GpuPreference=2;"
    op = mgr.execute(acts[0])  # valor real de prueba en UserGpuPreferences, se elimina al deshacer
    try:
        assert T.by_id("gpu_pref").state(g, dual).applied
    finally:
        mgr.undo(op.id)
    assert R.read_value("HKCU", T.GPU_PREF_KEY, g.exe) == {"exists": False}


def test_background_candidates_exclude_game_and_self():
    from app.core.processes.inventory import build

    procs = [ProcessInfo(10, "Discord.exe", 1, 100 * MB, 0, None, 1, 1.0),
             ProcessInfo(11, "juego.exe", 50, 3000 * MB, 0, None, 1, 1.0, has_window=True)]
    groups = build(procs, {}, {}, set())
    c = T.background_candidates(procs, groups, {11})
    assert [p.pid for p in c] == [10]


# --------------------------------------------------------------- biblioteca
def test_vdf_parsing():
    text = '"libraryfolders" { "0" { "path" "C:\\\\Program Files (x86)\\\\Steam" } "1" { "path" "D:\\\\SteamLibrary" } }'
    assert _vdf_values(text, "path") == [r"C:\Program Files (x86)\Steam", r"D:\SteamLibrary"]


def test_epic_manifests(tmp_path, monkeypatch):
    man = tmp_path / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    man.mkdir(parents=True)
    inst = tmp_path / "Fortnite"
    inst.mkdir()
    (man / "a.item").write_text(json.dumps({"DisplayName": "Fortnite", "InstallLocation": str(inst),
                                            "LaunchExecutable": "FortniteGame/Binaries/Win64/FortniteLauncher.exe"}))
    monkeypatch.setenv("ProgramData", str(tmp_path))
    games = epic_games()
    assert len(games) == 1 and games[0].source == SRC_EPIC and games[0].is_fortnite
    assert "FortniteClient-Win64-Shipping.exe" in games[0].exe_names


def test_library_manual_add_persist_remove(tmp_path):
    lib = GameLibrary(tmp_path / "games.json")
    exe = tmp_path / "Mi juego" / "GTA5.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    g = lib.add_exe(str(exe))
    assert lib.add_exe(str(exe)).id == g.id  # sin duplicados
    lib2 = GameLibrary(tmp_path / "games.json")
    assert lib2.get(g.id).exe_names == ["GTA5.exe"]
    assert lib2.remove(g.id) and lib2.get(g.id) is None


def test_game_matching_rules(tmp_path):
    p_game = ProcessInfo(1, "GTA5.exe", 0, 0, 0, r"C:\X\GTA5.exe", 1, 0)
    p_other = ProcessInfo(2, "notepad.exe", 0, 0, 0, r"C:\X\notepad.exe", 1, 0)
    manual = Game("m", "GTA", SRC_MANUAL, r"C:\X", r"C:\X\GTA5.exe", ["GTA5.exe"])
    assert manual.matches(p_game) and not manual.matches(p_other)  # a mano: solo por nombre
    epic = Game("e", "Juego", SRC_EPIC, r"C:\X", None, [])
    assert epic.matches(p_other)  # lanzador: cualquier exe de su carpeta…
    assert not epic.matches(ProcessInfo(3, "UnityCrashHandler64.exe", 0, 0, 0, r"C:\X\UnityCrashHandler64.exe", 1, 0))


def test_onedrive_warning(monkeypatch):
    monkeypatch.setenv("OneDrive", r"C:\Users\x\OneDrive")
    g = Game("g", "GTA", SRC_MANUAL, r"C:\Users\x\OneDrive\Desktop\GTA V", None, [])
    assert g.in_onedrive


def test_candidate_detector_needs_sustained_gpu():
    d = CandidateDetector()
    game = ProcessInfo(50, "GTA5.exe", 20, 2 * GB, 2 * GB, r"C:\X\GTA5.exe", 1, 0, has_window=True)
    browser = ProcessInfo(51, "brave.exe", 20, 2 * GB, 2 * GB, r"C:\B\brave.exe", 1, 0, has_window=True)
    gpu = {50: GpuProcUsage(85, "GTX", 3 * GB), 51: GpuProcUsage(85, "GTX", 1 * GB)}
    assert d.update(0, [game], gpu, 50, []) is None
    assert d.update(10, [game], gpu, 50, []) is None
    assert d.update(21, [game], gpu, 50, []).pid == 50
    d2 = CandidateDetector()
    for t in (0, 30):
        assert d2.update(t, [browser], gpu, 51, []) is None
    low = {50: GpuProcUsage(10, "GTX", 1 * GB)}
    d3 = CandidateDetector()
    for t in (0, 30):
        assert d3.update(t, [game], low, 50, []) is None


# ------------------------------------------------------------------ sesión
def test_session_applies_and_reverts(mgr, key, tmp_path):
    R.write_value("HKCU", key, "V", "REG_DWORD", 1)
    s = GamingSession(mgr, tmp_path / "session.json")
    rep = s.start("g", "Juego", [RegistryValueAction("HKCU", key, "V", "REG_DWORD", 9, title="t")], ["x"])
    assert rep.applied and s.active and (tmp_path / "session.json").exists()
    assert R.read_value("HKCU", key, "V")["data"] == 9
    rep2 = s.stop()
    assert rep2.reverted and not s.active and not (tmp_path / "session.json").exists()
    assert R.read_value("HKCU", key, "V")["data"] == 1


def test_session_recovered_after_crash(mgr, key, tmp_path):
    R.write_value("HKCU", key, "V", "REG_DWORD", 1)
    GamingSession(mgr, tmp_path / "session.json").start(
        "g", "Juego", [RegistryValueAction("HKCU", key, "V", "REG_DWORD", 9, title="t")], [])
    # La aplicación «se cierra de golpe»; al abrir de nuevo:
    again = GamingSession(mgr, tmp_path / "session.json")
    assert again.active
    rep = again.recover()
    assert rep and rep.reverted and R.read_value("HKCU", key, "V")["data"] == 1


def test_session_respects_user_change_during_game(mgr, key, tmp_path):
    R.write_value("HKCU", key, "V", "REG_DWORD", 1)
    s = GamingSession(mgr, tmp_path / "session.json")
    s.start("g", "Juego", [RegistryValueAction("HKCU", key, "V", "REG_DWORD", 9, title="t")], [])
    R.write_value("HKCU", key, "V", "REG_DWORD", 5)  # el usuario lo cambia a mano durante la partida
    rep = s.stop()
    assert rep.kept and R.read_value("HKCU", key, "V")["data"] == 5


# --------------------------------------------------------------- grabación
def _snap(t, cpu, gpu_util, game_cpu, temps=70.0):
    mem = MemoryStats(8 * GB, 6 * GB, 2 * GB, 75.0, None, None, None)
    disk = DiskStats(1.0, 0, 0, "C:", 1, 1)
    gpus = (GpuStats("GTX", "l", "NVIDIA", False, gpu_util, {}, 3 * GB, 4 * GB, temps),)
    procs = (ProcessInfo(7, "game.exe", game_cpu, 4 * GB, 3 * GB, None, 1, 0),)
    return Snapshot(t, CpuStats(cpu, (cpu,), None, None, 1, 1), mem, disk, gpus, (), procs, 1)


def test_recorder_summary_and_min_length():
    r = Recorder()
    r.begin("g", "Juego")
    for i in range(30):
        r.add(_snap(float(i), 50, 90, 40), {7}, False, [])
    assert r.finish() is None  # menos de 1 minuto
    r.begin("g", "Juego")
    for i in range(90):
        r.add(_snap(float(i), 50, 90, 40), {7}, i > 30, ["power_plan"])
    res = r.finish()
    assert res and res["gaming_mode"] and res["tweaks"] == ["power_plan"]
    s = res["summary"]
    assert s["cpu"]["avg"] == pytest.approx(50) and s["other_cpu"]["avg"] == pytest.approx(10)
    assert s["game_ram"]["max"] == pytest.approx(3 * 1024)
    assert s["gpu_temp"]["max"] == 70.0


def test_downsample_limits_points():
    samples = [Sample(float(i), {"cpu": float(i % 10)}) for i in range(10000)]
    ds = downsample(samples, max_points=500)
    assert len(ds["cpu"]) <= 500


def test_store_and_compare(tmp_path):
    store = SessionStore(tmp_path / "s.db")
    def rec(cpu, other, temp, mode):
        return {"game_id": "g", "game_name": "Juego", "started": time.time(), "ended": time.time() + 600,
                "gaming_mode": mode, "tweaks": [], "series": {},
                "summary": summarize([Sample(0, {"cpu": cpu, "other_cpu": other, "gpu_temp": temp})])}
    a = store.get(store.save(rec(60, 15, 78, False)))
    b = store.get(store.save(rec(55, 8, 76, True)))
    rows = {r[0]: r for r in compare(a, b)}
    assert rows["Procesador usado por el resto"][5] == "mejor"
    assert rows["Temperatura de la gráfica"][5] == "mejor"
    assert rows["Gráfica (uso)"][2] is None  # sin datos: no se inventa
    assert len(store.list()) == 2
    store.delete(a.id)
    assert len(store.list()) == 1


# ------------------------------------------------------------------- UI
def test_gaming_page_renders(qapp, tmp_path, monkeypatch):
    from app.ui.main_window import MainWindow
    from app.ui.safety_bridge import SafetyBridge

    ini = tmp_path / "GameUserSettings.ini"
    ini.write_text(INI)
    monkeypatch.setattr(F, "settings_path", lambda: ini)
    w = MainWindow(start_monitor=False, safety=SafetyBridge(SafetyManager(tmp_path / "j.db", tmp_path / "b")),
                   gaming_dir=tmp_path)
    exe = tmp_path / "Juego" / "juego.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ")
    w.gaming.library.add_exe(str(exe))
    w.navigate("gaming", animate=False)
    page = w.pages["gaming"]
    assert page.games.count() >= 1 and page.selected is not None
    assert page.tweak_box.count() == len(T.TWEAKS)
    assert page.fn_card.isVisibleTo(page) and page.fn_table.rowCount() == len(F.SETTINGS)
    assert page.btn_fn.isEnabled()
    # Sin ninguna muestra del monitor, el perfil ya debe conocer las gráficas del equipo
    gpus = w.gaming.gpus()
    assert gpus
    if any(g.integrated for g in gpus) and any(not g.integrated for g in gpus):
        st = T.by_id("gpu_pref").state(page.selected, w.gaming.tweak_context(page.selected))
        assert st.available, st.reason
    page.resize(1300, 1000)
    page.grab()
    w.close()
