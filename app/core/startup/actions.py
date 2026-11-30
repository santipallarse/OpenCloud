"""Acción reversible: activar o desactivar una aplicación de inicio.

Escribe en el mismo sitio que el Administrador de tareas:
- Registro / carpeta Inicio: valor binario en ...\\Explorer\\StartupApproved\\<origen>
  (03 00 00 00 + fecha = desactivado; 02 00 00 00 ... = activado).
- Apps de la Store: valor State de su tarea de inicio (1 = desactivado por el usuario, 2 = activado).
"""
from __future__ import annotations

from typing import Any

from app.core.safety.actions import register
from app.core.safety.protected import ProtectedError
from app.core.safety.registry import RegistryValueAction
from app.core.startup.entries import STORE_DISABLED_BY_USER, STORE_ENABLED, StartupEntry, approval_data

# Entradas que esta aplicación nunca desactiva (sí puede volver a activarlas).
NEVER_DISABLE = {
    "securityhealth",                 # icono y avisos de Seguridad de Windows
    "securityhealthsystray.exe",
    "windowsdefender",
}


def _is_never_disable(name: str, exe: str | None) -> bool:
    n = name.lower()
    e = (exe or "").lower().rsplit("\\", 1)[-1]
    return n in NEVER_DISABLE or e in NEVER_DISABLE


@register
class StartupToggleAction(RegistryValueAction):
    action_type = "startup.toggle"
    category = "Inicio"

    def __init__(self, root: str, key: str, name: str, type: str, data: Any, entry_name: str = "",
                 display_name: str = "", enable: bool = False, exe: str | None = None, **kw) -> None:
        verb = "Activar" if enable else "Desactivar"
        kw.setdefault("title", f"{verb} «{display_name or entry_name}» al iniciar Windows")
        kw.setdefault("description", (
            f"«{display_name or entry_name}» se abrirá automáticamente al iniciar sesión."
            if enable else
            f"«{display_name or entry_name}» dejará de abrirse solo al iniciar sesión. No se desinstala ni se "
            "borra nada: puedes abrirlo a mano cuando quieras y volver a activarlo aquí o en el Administrador "
            "de tareas. El cambio se nota la próxima vez que inicies sesión."
        ))
        kw.setdefault("benefit", "" if enable else
                      "Menos programas compitiendo por CPU, disco y memoria al arrancar, y menos memoria ocupada después.")
        kw.pop("category", None)
        super().__init__(root, key, name, type, data, **kw)
        self.entry_name = entry_name
        self.display_name = display_name
        self.enable = enable
        self.exe = exe

    @property
    def params(self) -> dict[str, Any]:
        p = super().params
        p.pop("category", None)
        p.update(entry_name=self.entry_name, display_name=self.display_name, enable=self.enable, exe=self.exe)
        return p

    def check(self) -> None:
        super().check()
        if not self.enable and _is_never_disable(self.entry_name, self.exe):
            raise ProtectedError(
                f"«{self.display_name or self.entry_name}» forma parte de la seguridad de Windows y no se desactiva.")


def toggle_action(entry: StartupEntry, enable: bool) -> StartupToggleAction:
    if entry.policy_locked:
        raise ProtectedError(f"«{entry.display_name}» está controlado por una directiva del sistema y no se puede cambiar.")
    if entry.state_type == "REG_DWORD":  # Store
        data: Any = STORE_ENABLED if enable else STORE_DISABLED_BY_USER
    else:
        data = approval_data(enable)
    return StartupToggleAction(
        entry.state_root, entry.state_key, entry.state_value, entry.state_type, data,
        entry_name=entry.name, display_name=entry.display_name, enable=enable, exe=entry.exe,
    )
