"""Etapa 2: capa de seguridad.

Las pruebas de registro usan una clave propia en HKCU\\Software\\OptimizadorPC_Tests
que se elimina al terminar: no tocan ninguna configuración real de Windows.
"""
from __future__ import annotations

import uuid
import winreg

import pytest

from app.core.safety import journal as J
from app.core.safety import protected
from app.core.safety import registry as R
from app.core.safety.journal import Journal
from app.core.safety.manager import ActionFailed, AdminRequired, DriftError, SafetyManager
from app.core.safety.protected import ProtectedError
from app.core.safety.registry import RegistryValueAction

TEST_ROOT = r"Software\OptimizadorPC_Tests"


def _delete_tree(root, path):
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_ALL_ACCESS) as k:
            while True:
                try:
                    sub = winreg.EnumKey(k, 0)
                except OSError:
                    break
                _delete_tree(root, f"{path}\\{sub}")
        winreg.DeleteKey(root, path)
    except FileNotFoundError:
        pass


@pytest.fixture
def key():
    k = f"{TEST_ROOT}\\{uuid.uuid4().hex[:8]}"
    yield k
    _delete_tree(winreg.HKEY_CURRENT_USER, k)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, TEST_ROOT)  # solo si quedó vacía
    except OSError:
        pass


@pytest.fixture
def mgr(tmp_path):
    return SafetyManager(tmp_path / "journal.db", tmp_path / "backups", admin_check=lambda: False)


def _act(key, data=1, type="REG_DWORD", name="Valor", **kw):
    return RegistryValueAction("HKCU", key, name, type, data, title=f"Prueba {name}", **kw)


# ------------------------------------------------------------- protecciones
@pytest.mark.parametrize("svc", ["WinDefend", "wuauserv", "MpsSvc", "BITS", "TrustedInstaller", "WdFilter"])
def test_critical_services_protected(svc):
    assert protected.is_protected_service(svc)
    with pytest.raises(ProtectedError):
        protected.check_service(svc)


@pytest.mark.parametrize("svc", ["Fax", "XblGameSave", "MapsBroker", "RetailDemo"])
def test_optional_services_not_protected(svc):
    assert not protected.is_protected_service(svc)


@pytest.mark.parametrize("path", [
    r"C:\Windows", r"C:\Windows\System32\kernel32.dll", r"C:\Program Files\Algo", r"C:\pagefile.sys",
    r"C:\\", r"D:\\", r"C:\ProgramData\Microsoft\Windows Defender",
])
def test_system_paths_protected(path):
    assert protected.is_protected_path(path)


@pytest.mark.parametrize("path", [r"C:\Windows\Temp\x.tmp", r"C:\Users\x\AppData\Local\Temp\a.tmp"])
def test_temp_paths_allowed(path):
    assert not protected.is_protected_path(path)


@pytest.mark.parametrize("k", [
    r"SOFTWARE\Policies\Microsoft\Windows Defender\Real-Time Protection",
    r"HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU",
    r"SYSTEM\CurrentControlSet\Services\WinDefend",
    r"SYSTEM\ControlSet001\Control\Lsa",
    r"SOFTWARE\WOW6432Node\Microsoft\Windows Defender",
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System",
])
def test_security_registry_protected(k):
    assert protected.is_protected_registry_key(k)


def test_normal_registry_not_protected():
    assert not protected.is_protected_registry_key(
        r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run")


def test_system_processes_protected():
    for p in ("lsass.exe", "csrss.exe", "MsMpEng.exe", "explorer.exe"):
        assert protected.is_protected_process(p)
    assert not protected.is_protected_process("Discord.exe")


# ------------------------------------------------------- aplicar / deshacer
def test_apply_new_value_and_undo_removes_it(mgr, key):
    op = mgr.execute(_act(key, 1))
    assert op.status == J.APPLIED
    assert op.before["exists"] is False
    assert R.read_value("HKCU", key, "Valor")["data"] == 1

    undone = mgr.undo(op.id)
    assert undone.status == J.UNDONE and undone.undone_at
    assert R.read_value("HKCU", key, "Valor") == {"exists": False}
    assert not R.key_exists("HKCU", key), "la clave creada por la app debe eliminarse al deshacer"


def test_existing_value_restored_and_reg_backup_created(mgr, key):
    R.write_value("HKCU", key, "Valor", "REG_DWORD", 5)
    R.write_value("HKCU", key, "Otro", "REG_SZ", "no tocar")
    op = mgr.execute(_act(key, 1))
    assert op.backup_file and op.backup_file.endswith(".reg")
    content = open(op.backup_file, encoding="utf-16").read()
    assert "OptimizadorPC_Tests" in content and '"Valor"=dword:00000005' in content

    mgr.undo(op.id)
    assert R.read_value("HKCU", key, "Valor")["data"] == 5
    assert R.read_value("HKCU", key, "Otro")["data"] == "no tocar"


def test_binary_and_string_values_roundtrip(mgr, key):
    R.write_value("HKCU", key, "Bin", "REG_BINARY", {"b64": "AgAAAAAAAAAAAAAA"})
    op = mgr.execute(_act(key, {"b64": "AwAAAAAAAAAAAAAA"}, type="REG_BINARY", name="Bin"))
    assert R.read_value("HKCU", key, "Bin")["data"] == {"b64": "AwAAAAAAAAAAAAAA"}
    mgr.undo(op.id)
    assert R.read_value("HKCU", key, "Bin")["data"] == {"b64": "AgAAAAAAAAAAAAAA"}

    op2 = mgr.execute(_act(key, "texto", type="REG_SZ", name="Txt"))
    mgr.undo(op2.id)
    assert R.read_value("HKCU", key, "Txt") == {"exists": False}


def test_undo_detects_external_change(mgr, key):
    op = mgr.execute(_act(key, 1))
    R.write_value("HKCU", key, "Valor", "REG_DWORD", 99)  # otro programa lo cambia
    with pytest.raises(DriftError) as info:
        mgr.undo(op.id)
    assert "99" in info.value.current
    assert mgr.journal.get(op.id).status == J.APPLIED  # no se tocó nada
    mgr.undo(op.id, force=True)
    assert R.read_value("HKCU", key, "Valor") == {"exists": False}


def test_failed_verification_rolls_back(mgr, key):
    R.write_value("HKCU", key, "Valor", "REG_DWORD", 7)

    class Broken(RegistryValueAction):
        def verify(self):  # simula que Windows no aceptó el cambio
            return False

    with pytest.raises(ActionFailed):
        mgr.execute(Broken("HKCU", key, "Valor", "REG_DWORD", 1, title="Rota"))
    assert R.read_value("HKCU", key, "Valor")["data"] == 7
    assert mgr.journal.list()[0].status == J.ROLLED_BACK


def test_exception_during_apply_rolls_back(mgr, key):
    class Explodes(RegistryValueAction):
        def apply(self):
            super().apply()
            raise OSError("fallo simulado a mitad")

    with pytest.raises(ActionFailed, match="ningún cambio a medias"):
        mgr.execute(Explodes("HKCU", key, "Valor", "REG_DWORD", 1, title="Explota"))
    assert R.read_value("HKCU", key, "Valor") == {"exists": False}


def test_protected_key_is_refused_and_nothing_written(mgr):
    a = RegistryValueAction("HKCU", r"Software\Policies\Microsoft\Windows Defender", "X", "REG_DWORD", 1)
    with pytest.raises(ProtectedError):
        mgr.execute(a)
    assert mgr.journal.list() == []
    assert any("Bloqueado" in e.message for e in mgr.journal.events())
    assert not R.key_exists("HKCU", r"Software\Policies\Microsoft\Windows Defender")


def test_hklm_requires_admin(mgr):
    a = RegistryValueAction("HKLM", r"SOFTWARE\OptimizadorPC_Tests", "X", "REG_DWORD", 1)
    assert a.requires_admin
    with pytest.raises(AdminRequired):
        mgr.execute(a)
    assert mgr.journal.list() == []


def test_undo_all_reverses_in_order(mgr, key):
    R.write_value("HKCU", key, "Valor", "REG_DWORD", 10)
    mgr.execute(_act(key, 20))
    mgr.execute(_act(key, 30))
    done, errors = mgr.undo_all(force=True)
    assert len(done) == 2 and not errors
    assert R.read_value("HKCU", key, "Valor")["data"] == 10
    assert mgr.applied() == []


def test_interrupted_operation_recovered_on_startup(tmp_path, key):
    """Simula un cierre inesperado: la operación quedó 'pending' con el cambio ya escrito."""
    db = tmp_path / "journal.db"
    a = _act(key, 1)
    j = Journal(db)
    before = a.capture()
    j.create(a.action_type, a.title, a.category, a.params, before, False)
    a.apply()  # ...y la aplicación "se cerró" aquí

    mgr2 = SafetyManager(db, tmp_path / "b", admin_check=lambda: False)
    msgs = mgr2.recover_pending()
    assert msgs and "revertido" in msgs[0]
    assert R.read_value("HKCU", key, "Valor") == {"exists": False}
    assert mgr2.journal.list()[0].status == J.ROLLED_BACK


def test_journal_persists_between_sessions(tmp_path, key):
    db = tmp_path / "journal.db"
    m1 = SafetyManager(db, tmp_path / "b", admin_check=lambda: False)
    op = m1.execute(_act(key, 1))
    m2 = SafetyManager(db, tmp_path / "b", admin_check=lambda: False)
    assert m2.journal.get(op.id).status == J.APPLIED
    m2.undo(op.id)
    assert R.read_value("HKCU", key, "Valor") == {"exists": False}


def test_restore_point_without_admin_is_explained():
    from app.core.safety import restore_point
    from app.utils.admin import is_admin

    if is_admin():
        pytest.skip("Ejecutándose como administrador")
    with pytest.raises(restore_point.RestoreAdminRequired, match="administrador"):
        restore_point.create("prueba")


def test_wmi_time_parsing():
    from app.core.safety.restore_point import _parse_wmi_time

    dt = _parse_wmi_time("20261129193012.123456-000")
    assert dt is not None and dt.year == 2026 and dt.month == 11


# ------------------------------------------------------------------- UI
def test_history_page_lists_operations(qapp, mgr, key):
    from app.ui.pages.history import HistoryPage
    from app.ui.safety_bridge import SafetyBridge

    op = mgr.execute(_act(key, 1))
    page = HistoryPage(SafetyBridge(mgr))
    page.refresh()
    assert page.ops.rowCount() == 1
    assert page.ops.item(0, 1).text().startswith("Prueba")
    assert page.ops.cellWidget(0, 4) is not None  # botón Deshacer
    assert page.btn_all.isEnabled()
    assert page.events.rowCount() >= 2
    mgr.undo(op.id)
    page.refresh()
    assert page.ops.item(0, 3).text() == "Deshecho"
    assert page.ops.cellWidget(0, 4) is None
    assert not page.btn_all.isEnabled()


def test_confirm_dialog_shows_exact_change(qapp, key):
    from PySide6.QtWidgets import QLabel

    from app.ui.dialogs import ConfirmActionsDialog

    R.write_value("HKCU", key, "Valor", "REG_DWORD", 5)
    dlg = ConfirmActionsDialog([_act(key, 1, benefit="Menos procesos al inicio")], admin=False)
    texts = " ".join(lbl.text() for lbl in dlg.findChildren(QLabel))
    assert "Ahora: 5" in texts and "Nuevo: 1" in texts
    assert "Menos procesos" in texts
    assert not dlg.restore_point.isEnabled()  # sin admin no se ofrece
