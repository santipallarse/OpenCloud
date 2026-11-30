"""Etapa 7: limpieza y almacenamiento.

Todas las pruebas de borrado usan carpetas temporales propias: no se borra nada
de las carpetas reales del usuario.
"""
from __future__ import annotations

import os
import stat
import subprocess
import threading
import time
from pathlib import Path

import pytest

from app.core.cleanup import storage as S
from app.core.cleanup import targets as T
from app.core.safety.protected import is_protected_path

OLD = time.time() - 3 * 24 * 3600


def _file(path: Path, size: int = 100, old: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    if old:
        os.utime(path, (OLD, OLD))
    return path


def _target(root: Path, **kw) -> T.CleanTarget:
    return T.CleanTarget("t", "Prueba", "d", lambda: [root], **kw)


def _junction(link: Path, target: Path) -> None:
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


# --------------------------------------------------------------- escaneo
def test_scan_respects_age_patterns_and_exclusions(tmp_path):
    root = tmp_path / "Temp"
    _file(root / "viejo.tmp")
    _file(root / "sub" / "viejo2.log")
    _file(root / "nuevo.tmp", old=False)
    _file(root / "claude" / "sesion.json")
    res = T.scan(_target(root, min_age_s=T.DAY), [str(root / "claude")])
    names = sorted(Path(p).name for p, _ in res.files)
    assert names == ["viejo.tmp", "viejo2.log"]
    assert res.skipped_recent == 1 and res.size == 200

    only_db = T.scan(_target(root, patterns=["*.log"]), [])
    assert [Path(p).name for p, _ in only_db.files] == ["viejo2.log"]


def test_default_exclusions_protect_claude_sessions(monkeypatch, tmp_path):
    monkeypatch.setenv("TEMP", str(tmp_path / "Temp"))
    assert str(tmp_path / "Temp" / "claude") in T.default_exclusions()
    ex = T.Exclusions(tmp_path / "ex.json")
    ex.add(str(tmp_path / "Mio"))
    assert str(tmp_path / "Mio") in T.Exclusions(tmp_path / "ex.json").all


def test_scan_never_lists_system_files():
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    res = T.scan(_target(windir / "System32", patterns=["*.dll"], recursive=False), [])
    assert res.files == []


def test_protected_exceptions():
    windir = os.environ.get("WINDIR", r"C:\Windows")
    pd = os.environ.get("ProgramData", r"C:\ProgramData")
    assert not is_protected_path(os.path.join(windir, "Minidump", "a.dmp"))
    assert not is_protected_path(os.path.join(pd, "Microsoft", "Windows", "WER", "ReportArchive", "x"))
    assert is_protected_path(os.path.join(windir, "System32", "kernel32.dll"))
    assert is_protected_path(os.path.join(pd, "Microsoft", "Windows Defender", "x"))


def test_blocked_when_browser_open(tmp_path):
    t = _target(tmp_path, blocked_by=["brave.exe"])
    assert T.scan(t, [], running={"brave.exe"}).blocked == "brave.exe"
    assert T.scan(t, [], running=set()).blocked is None


# ---------------------------------------------------------------- borrado
def test_clean_deletes_only_previewed_and_keeps_root(tmp_path):
    root = tmp_path / "Temp"
    a = _file(root / "a.tmp")
    b = _file(root / "deep" / "x" / "b.tmp")
    ro = _file(root / "solo_lectura.tmp")
    os.chmod(ro, stat.S_IREAD)
    t = _target(root, min_age_s=T.DAY)
    sc = T.scan(t, [])
    late = _file(root / "creado_despues.tmp")  # aparece después de la vista previa
    res = T.clean(t, sc, [])
    assert res.deleted == 3 and res.deleted_bytes == 300
    assert not a.exists() and not b.exists() and not ro.exists()
    assert late.exists(), "solo se borra lo que estaba en la vista previa"
    assert root.is_dir() and not (root / "deep").exists()  # carpetas vacías fuera, raíz se conserva


def test_clean_skips_file_touched_after_preview(tmp_path):
    root = tmp_path / "Temp"
    f = _file(root / "a.tmp")
    t = _target(root, min_age_s=T.DAY)
    sc = T.scan(t, [])
    os.utime(f, None)  # un programa lo vuelve a usar
    assert T.clean(t, sc, []).deleted == 0 and f.exists()


def test_clean_skips_files_in_use(tmp_path):
    import msvcrt  # noqa: F401  (solo Windows)

    root = tmp_path / "Temp"
    f = _file(root / "abierto.tmp")
    t = _target(root)
    sc = T.scan(t, [])
    import win32file

    h = win32file.CreateFile(str(f), win32file.GENERIC_READ, 0, None, win32file.OPEN_EXISTING, 0, None)
    try:
        res = T.clean(t, sc, [])
    finally:
        h.Close()
    assert res.in_use == 1 and f.exists()


def test_clean_refuses_paths_outside_target(tmp_path):
    root = tmp_path / "Temp"
    outside = _file(tmp_path / "Documentos" / "importante.docx")
    t = _target(root)
    root.mkdir()
    forged = T.ScanResult("t", files=[(str(outside), 100)])  # vista previa manipulada
    res = T.clean(t, forged, [])
    assert res.deleted == 0 and res.errors == 1 and outside.exists()


def test_junctions_are_never_followed(tmp_path):
    root = tmp_path / "Temp"
    outside = tmp_path / "Fuera"
    precious = _file(outside / "no_borrar.txt")
    (outside / "vacia").mkdir()
    root.mkdir()
    _junction(root / "enlace", outside)
    t = _target(root)
    sc = T.scan(t, [])
    assert all("no_borrar" not in p for p, _ in sc.files)
    T.clean(t, sc, [])
    assert precious.exists() and (outside / "vacia").is_dir()


def test_clean_respects_exclusions_even_if_previewed(tmp_path):
    root = tmp_path / "Temp"
    keep = _file(root / "claude" / "x.json")
    t = _target(root)
    sc = T.ScanResult("t", files=[(str(keep), 100)])
    assert T.clean(t, sc, [str(root / "claude")]).deleted == 0 and keep.exists()


# ----------------------------------------------------------- almacenamiento
def test_analyze_folder_sizes_and_big_files(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "BIG_FILE", 1000)
    _file(tmp_path / "Juegos" / "GTA" / "levels.rpf", 5000)
    _file(tmp_path / "Juegos" / "GTA" / "x" / "y" / "z" / "deep.bin", 300)
    _file(tmp_path / "Docs" / "a.txt", 200)
    rep = S.analyze_folder(str(tmp_path))
    assert rep.total == 5500 and rep.files == 3
    kids = dict(rep.children(str(tmp_path)))
    assert kids[str(tmp_path / "Juegos")] == 5300 and kids[str(tmp_path / "Docs")] == 200
    assert dict(rep.children(str(tmp_path / "Juegos")))[str(tmp_path / "Juegos" / "GTA")] == 5300
    assert rep.big_files[0][0].endswith("levels.rpf")


def test_analyze_does_not_follow_junctions_and_can_cancel(tmp_path):
    _file(tmp_path / "Fuera" / "grande.bin", 4000)
    base = tmp_path / "Base"
    _file(base / "a.bin", 100)
    _junction(base / "enlace", tmp_path / "Fuera")
    rep = S.analyze_folder(str(base))
    assert rep.total == 100
    ev = threading.Event()
    ev.set()
    assert S.analyze_folder(str(base), cancel=ev).cancelled


def test_real_drives_and_system_info():
    ds = S.drives()
    sysd = os.environ.get("SystemDrive", "C:")[0].upper()
    c = next(d for d in ds if d.letter == sysd)
    assert c.total > 0 and 0 <= c.free <= c.total
    rb = S.recycle_bin()
    assert rb is None or (rb[0] >= 0 and rb[1] >= 0)
    assert isinstance(S.system_files(), dict)


def test_real_targets_scan_without_errors():
    """Solo vista previa de los objetivos reales (no borra nada)."""
    ex = T.default_exclusions()
    claude = os.path.normcase(ex[0]).rstrip("\\") + "\\"
    for t in T.TARGETS:
        res = T.scan(t, ex, running=set())
        assert all(not is_protected_path(p) for p, _ in res.files)
        assert all(not os.path.normcase(p).startswith(claude) for p, _ in res.files)


# ------------------------------------------------------------------- UI
def test_cleanup_page_renders(qapp, tmp_path):
    from app.core.safety.manager import SafetyManager
    from app.ui.monitor_service import MonitorService
    from app.ui.pages.cleanup import CleanupPage
    from app.ui.pages.registry import AppContext
    from app.ui.safety_bridge import SafetyBridge

    page = CleanupPage(AppContext(MonitorService(), SafetyBridge(SafetyManager(tmp_path / "j.db", tmp_path / "b"))))
    page.scans = {t.id: T.ScanResult(t.id, files=[("x", 1024 ** 2)]) for t in T.TARGETS}
    page._render_targets()
    assert page.table.rowCount() == len(T.TARGETS)
    default_ids = {t.id for t in T.TARGETS if t.default_on and not t.requires_admin}
    checked = {t.id for t in page._selected()}
    assert "gpu_shader_cache" not in checked and "browser_cache" not in checked
    assert checked <= default_ids
    assert page.btn_clean.isEnabled()
    page._render_report(S.FolderReport(str(tmp_path), total=100, files=1,
                                       dirs={str(tmp_path / "a"): 100}, big_files=[(str(tmp_path / "a" / "f"), 100)]))
    assert page.tree.topLevelItemCount() == 1 and page.big.rowCount() == 1
    page.grab()
