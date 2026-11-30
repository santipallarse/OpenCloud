"""Acceso seguro al registro de Windows + acción reversible de valor de registro.

`RegistryValueAction` es la pieza básica que usarán los módulos (inicio, gaming,
configuración...). Antes de cambiar nada:
- comprueba que la clave no esté protegida,
- guarda el valor anterior (o que no existía) en el diario,
- exporta la clave completa a un .reg en la carpeta de copias de seguridad.
"""
from __future__ import annotations

import base64
import logging
import subprocess
import winreg
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.safety import protected
from app.core.safety.actions import Action, register

log = logging.getLogger(__name__)

ROOTS = {
    "HKCU": winreg.HKEY_CURRENT_USER,
    "HKLM": winreg.HKEY_LOCAL_MACHINE,
    "HKU": winreg.HKEY_USERS,   # p. ej. S-1-5-20 (servicio de red): ajustes de Optimización de distribución
}
ROOT_LONG = {"HKCU": "HKEY_CURRENT_USER", "HKLM": "HKEY_LOCAL_MACHINE", "HKU": "HKEY_USERS"}

TYPES = {
    "REG_SZ": winreg.REG_SZ,
    "REG_EXPAND_SZ": winreg.REG_EXPAND_SZ,
    "REG_DWORD": winreg.REG_DWORD,
    "REG_QWORD": winreg.REG_QWORD,
    "REG_BINARY": winreg.REG_BINARY,
    "REG_MULTI_SZ": winreg.REG_MULTI_SZ,
}
TYPE_NAMES = {v: k for k, v in TYPES.items()}


# ------------------------------------------------------------ serialización
def to_json(reg_type: int, data: Any) -> Any:
    if reg_type == winreg.REG_BINARY:
        return {"b64": base64.b64encode(bytes(data or b"")).decode()}
    return data


def from_json(reg_type: int, data: Any) -> Any:
    if reg_type == winreg.REG_BINARY:
        if isinstance(data, dict):
            return base64.b64decode(data["b64"])
        if isinstance(data, str):
            return bytes.fromhex(data)
        return bytes(data)
    return data


def _access(view: int, write: bool) -> int:
    acc = winreg.KEY_WRITE | winreg.KEY_READ if write else winreg.KEY_READ
    if view == 64:
        acc |= winreg.KEY_WOW64_64KEY
    elif view == 32:
        acc |= winreg.KEY_WOW64_32KEY
    return acc


# --------------------------------------------------------------- lectura
def key_exists(root: str, key: str, view: int = 64) -> bool:
    try:
        winreg.CloseKey(winreg.OpenKey(ROOTS[root], key, 0, _access(view, False)))
        return True
    except FileNotFoundError:
        return False


def read_value(root: str, key: str, name: str, view: int = 64) -> dict[str, Any]:
    """Estado de un valor: {'exists': bool, 'type': 'REG_DWORD', 'data': ...}."""
    try:
        with winreg.OpenKey(ROOTS[root], key, 0, _access(view, False)) as k:
            data, t = winreg.QueryValueEx(k, name)
            return {"exists": True, "type": TYPE_NAMES.get(t, str(t)), "data": to_json(t, data)}
    except FileNotFoundError:
        return {"exists": False}


def list_values(root: str, key: str, view: int = 64) -> list[tuple[str, Any, int]]:
    out = []
    try:
        with winreg.OpenKey(ROOTS[root], key, 0, _access(view, False)) as k:
            i = 0
            while True:
                try:
                    out.append(winreg.EnumValue(k, i))
                except OSError:
                    break
                i += 1
    except FileNotFoundError:
        pass
    return out


def _key_is_empty(root: str, key: str, view: int) -> bool:
    try:
        with winreg.OpenKey(ROOTS[root], key, 0, _access(view, False)) as k:
            subkeys, values, _ = winreg.QueryInfoKey(k)
            return subkeys == 0 and values == 0
    except FileNotFoundError:
        return False


# ------------------------------------------------------------- escritura
def write_value(root: str, key: str, name: str, type_name: str, data: Any, view: int = 64) -> None:
    protected.check_registry_key(key)
    t = TYPES[type_name]
    with winreg.CreateKeyEx(ROOTS[root], key, 0, _access(view, True)) as k:
        winreg.SetValueEx(k, name, 0, t, from_json(t, data))


def delete_value(root: str, key: str, name: str, view: int = 64) -> None:
    protected.check_registry_key(key)
    try:
        with winreg.OpenKey(ROOTS[root], key, 0, _access(view, True)) as k:
            winreg.DeleteValue(k, name)
    except FileNotFoundError:
        pass


def export_key(root: str, key: str, folder: Path, view: int = 64) -> str | None:
    """Exporta la clave a un archivo .reg (copia de seguridad legible y restaurable a mano)."""
    if not key_exists(root, key, view):
        return None
    folder.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch if ch.isalnum() else "_" for ch in key.split("\\")[-1])[:40] or "clave"
    target = folder / f"{datetime.now():%Y%m%d-%H%M%S}_{root}_{safe}.reg"
    n = 1
    while target.exists():
        target = target.with_name(f"{target.stem}_{n}.reg")
        n += 1
    cmd = ["reg", "export", f"{ROOT_LONG[root]}\\{key}", str(target), "/y", f"/reg:{view}"]
    res = subprocess.run(cmd, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
    if res.returncode != 0 or not target.exists():
        log.warning("No se pudo exportar %s\\%s: %s", root, key, res.stderr.strip())
        return None
    return str(target)


def fmt_state(state: dict[str, Any]) -> str:
    if not state.get("exists"):
        return "(no existe)"
    data = state.get("data")
    if isinstance(data, dict) and "b64" in data:
        raw = base64.b64decode(data["b64"])
        return raw.hex(" ").upper()[:48] + ("…" if len(raw) > 16 else "")
    return f"{data}"


# ----------------------------------------------------------------- acción
@register
class RegistryValueAction(Action):
    """Establece un valor de registro. Al deshacer, restaura el anterior o lo borra si no existía."""

    action_type = "registry.set_value"
    category = "Registro"

    def __init__(self, root: str, key: str, name: str, type: str, data: Any, view: int = 64,
                 title: str = "", description: str = "", benefit: str = "", risk: str = "bajo",
                 requires_reboot: bool = False, category: str | None = None) -> None:
        if root not in ROOTS:
            raise ValueError(f"Raíz de registro no soportada: {root}")
        if type not in TYPES:
            raise ValueError(f"Tipo de registro no soportado: {type}")
        self.root, self.key, self.name, self.type, self.data, self.view = root, key, name, type, data, view
        self.title = title or f"Cambiar {name or '(predeterminado)'}"
        self.description = description or f"Establece {self.path} = {data!r}"
        self.benefit = benefit
        self.risk = risk
        self.requires_reboot = requires_reboot
        self.requires_admin = root != "HKCU"
        if category:
            self.category = category

    @property
    def path(self) -> str:
        return f"{self.root}\\{self.key}\\{self.name or '(predeterminado)'}"

    @property
    def params(self) -> dict[str, Any]:
        return {
            "root": self.root, "key": self.key, "name": self.name, "type": self.type, "data": self.data,
            "view": self.view, "title": self.title, "description": self.description, "benefit": self.benefit,
            "risk": self.risk, "requires_reboot": self.requires_reboot, "category": self.category,
        }

    def check(self) -> None:
        protected.check_registry_key(self.key)

    def capture(self) -> dict[str, Any]:
        state = read_value(self.root, self.key, self.name, self.view)
        state["key_existed"] = key_exists(self.root, self.key, self.view)
        return state

    def backup(self, folder) -> str | None:
        return export_key(self.root, self.key, Path(folder), self.view)

    def apply(self) -> None:
        write_value(self.root, self.key, self.name, self.type, self.data, self.view)

    def _desired(self) -> dict[str, Any]:
        t = TYPES[self.type]
        return {"exists": True, "type": self.type, "data": to_json(t, from_json(t, self.data))}

    def verify(self) -> bool:
        return read_value(self.root, self.key, self.name, self.view) == self._desired()

    def undo(self, before: dict[str, Any]) -> None:
        if before.get("exists"):
            write_value(self.root, self.key, self.name, before["type"], before["data"], self.view)
        else:
            delete_value(self.root, self.key, self.name, self.view)
            # Si la clave la creamos nosotros y ha quedado vacía, se elimina también.
            if not before.get("key_existed", True) and _key_is_empty(self.root, self.key, self.view):
                try:
                    winreg.DeleteKeyEx(ROOTS[self.root], self.key, _access(self.view, True), 0)
                except OSError:
                    pass

    def is_restored(self, before: dict[str, Any]) -> bool:
        # Solo importa el valor; la clave puede seguir existiendo si contiene otros datos.
        current = read_value(self.root, self.key, self.name, self.view)
        return current == {k: v for k, v in before.items() if k != "key_existed"}

    def preview(self) -> str:
        before = read_value(self.root, self.key, self.name, self.view)
        return f"{self.path}\n  Ahora: {fmt_state(before)}\n  Nuevo: {fmt_state(self._desired())}"

    def describe_state(self, state: Any) -> str:
        return fmt_state(state or {})


@register
class RegistryDeleteValueAction(Action):
    """Quita un valor de registro (p. ej. una directiva que desactiva una protección). Deshacer lo restaura."""

    action_type = "registry.delete_value"
    category = "Registro"

    def __init__(self, root: str, key: str, name: str, view: int = 64, title: str = "", description: str = "",
                 benefit: str = "", risk: str = "bajo", category: str | None = None) -> None:
        if root not in ROOTS:
            raise ValueError(root)
        self.root, self.key, self.name, self.view = root, key, name, view
        self.title = title or f"Quitar {name}"
        self.description = description or f"Elimina {root}\\{key}\\{name}"
        self.benefit, self.risk = benefit, risk
        self.requires_admin = root != "HKCU"
        if category:
            self.category = category

    @property
    def params(self) -> dict[str, Any]:
        return {"root": self.root, "key": self.key, "name": self.name, "view": self.view, "title": self.title,
                "description": self.description, "benefit": self.benefit, "risk": self.risk,
                "category": self.category}

    def check(self) -> None:
        protected.check_registry_key(self.key)

    def capture(self) -> dict[str, Any]:
        return read_value(self.root, self.key, self.name, self.view)

    def backup(self, folder) -> str | None:
        return export_key(self.root, self.key, Path(folder), self.view)

    def apply(self) -> None:
        delete_value(self.root, self.key, self.name, self.view)

    def verify(self) -> bool:
        return read_value(self.root, self.key, self.name, self.view) == {"exists": False}

    def undo(self, before: dict[str, Any]) -> None:
        if before.get("exists"):
            write_value(self.root, self.key, self.name, before["type"], before["data"], self.view)

    def describe_state(self, state: Any) -> str:
        return fmt_state(state or {})

    def preview(self) -> str:
        cur = read_value(self.root, self.key, self.name, self.view)
        return f"{self.root}\\{self.key}\\{self.name}\n  Ahora: {fmt_state(cur)}\n  Nuevo: (se elimina)"
