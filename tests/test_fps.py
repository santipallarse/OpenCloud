"""Medición de FPS con PresentMon."""
from __future__ import annotations

import shutil
import time

import psutil
import pytest

from app.core.gaming import fps as FPS
from app.core.gaming.recorder import Recorder, Sample, compare, summarize


def test_stats_constant_frametimes():
    st = FPS.stats_from([10.0] * 500)
    assert st.fps_avg == pytest.approx(100) and st.fps_1low == pytest.approx(100)
    assert st.frames == 500


def test_stats_detect_stutter_in_1_percent_low():
    ft = [8.0] * 990 + [50.0] * 10   # 10 tirones de 50 ms
    st = FPS.stats_from(ft)
    assert st.fps_avg == pytest.approx(1000 / (sum(ft) / len(ft)))
    assert st.fps_1low == pytest.approx(20, abs=0.5)  # el 1 % más lento = 50 ms
    assert st.frametime_p99_ms >= 8.0


def test_stats_need_enough_frames_and_ignore_garbage():
    assert FPS.stats_from([10.0] * 5) is None
    assert FPS.stats_from([0.0, -1.0, 5000.0] * 10) is None


def test_parse_csv_line():
    header = "Application,ProcessID,SwapChainAddress,PresentRuntime,MsBetweenPresents".split(",")
    assert FPS.parse_line(header, "GTA5.exe,4856,0x1C5,DXGI,11.04") == ("0x1C5", 11.04)
    assert FPS.parse_line(header, "GTA5.exe,4856,0x1C5,DXGI,NA") is None
    assert FPS.parse_line(header, "corta,1") is None


def test_bundled_presentmon_is_verified():
    exe = FPS.find_presentmon()
    assert exe is not None, "tools/presentmon debería contener PresentMon verificado"
    assert FPS._sha256(exe) in FPS.KNOWN_SHA256


def test_tampered_presentmon_is_rejected(tmp_path):
    exe = FPS.find_presentmon()
    if exe is None:
        pytest.skip("PresentMon no presente")
    fake = tmp_path / "PresentMon-falso.exe"
    shutil.copy2(exe, fake)
    with open(fake, "ab") as f:
        f.write(b"\x00")  # un solo byte cambia la huella e invalida la firma
    assert FPS.verified(fake) is False


def _presenting_pid() -> int | None:
    names = {p.info["name"].lower(): p.pid for p in psutil.process_iter(["name"]) if p.info["name"]}
    return names.get("gta5.exe") or names.get("dwm.exe")


def test_live_capture_if_something_presents():
    exe = FPS.find_presentmon()
    pid = _presenting_pid()
    if exe is None or pid is None:
        pytest.skip("Sin PresentMon o sin proceso que presente fotogramas")
    cap = FPS.FpsCapture(exe)
    cap.start(pid)
    try:
        deadline = time.time() + 8
        while time.time() < deadline and cap.current(3.0) is None:
            time.sleep(0.5)
        st = cap.current(3.0)
        if st is None:
            pytest.skip(f"El proceso {pid} no presentó fotogramas (escritorio en reposo); error={cap.error}")
        assert 1 < st.fps_avg < 1000
        assert cap.drain()
    finally:
        cap.stop()
    assert not cap.running


def test_recorder_uses_real_frames_for_summary():
    from tests.test_gaming import _snap

    r = Recorder()
    r.begin("g", "Juego")
    for i in range(70):
        r.add(_snap(float(i), 50, 90, 40), {7}, False, [], fps=100.0, frames=[10.0] * 100)
    res = r.finish()
    s = res["summary"]
    assert s["fps"]["avg"] == pytest.approx(100) and s["fps_1low"]["avg"] == pytest.approx(100)
    assert s["fps"]["n"] == 7000


def test_compare_fps_higher_is_better_with_tolerance(tmp_path):
    from app.core.gaming.recorder import SessionStore

    store = SessionStore(tmp_path / "s.db")

    def rec(fps, low):
        return {"game_id": "g", "game_name": "J", "started": 0, "ended": 600, "gaming_mode": False, "tweaks": [],
                "series": {}, "summary": {**summarize([Sample(0, {"cpu": 50})]),
                                          "fps": {"avg": fps}, "fps_1low": {"avg": low}}}

    a = store.get(store.save(rec(100, 60)))
    b = store.get(store.save(rec(102, 75)))
    rows = {r[0]: r for r in compare(a, b)}
    assert rows["FPS medios"][5] == "igual"          # +2 % está dentro de la variación normal
    assert rows["FPS del 1 % más lento"][5] == "mejor"


def test_status_card_shows_fps_fields(qapp, tmp_path):
    from app.core.safety.manager import SafetyManager
    from app.ui.main_window import MainWindow
    from app.ui.safety_bridge import SafetyBridge

    w = MainWindow(start_monitor=False, safety=SafetyBridge(SafetyManager(tmp_path / "j.db", tmp_path / "b")),
                   gaming_dir=tmp_path)
    page = w.pages["gaming"]
    assert "FPS" in page.status.stats and "1 % más lento" in page.status.stats
    assert page.sess.columnCount() == 10
    w.close()
