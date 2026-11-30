"""Lectura de todas las entradas de inicio y su estado (activo/desactivado)."""
from __future__ import annotations

import ctypes
import logging
import os
import re
import struct
import time
import winreg
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from app.core.safety import registry as R

log = logging.getLogger(__name__)

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"
STORE_ROOT = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\SystemAppData"
STORE_REPO = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"

# Orígenes
SRC_RUN_USER = "run_user"
SRC_RUN_MACHINE = "run_machine"
SRC_RUN_MACHINE32 = "run_machine32"
SRC_FOLDER_USER = "folder_user"
SRC_FOLDER_COMMON = "folder_common"
SRC_STORE = "store"

SOURCE_LABEL = {
    SRC_RUN_USER: "Registro (usuario)",
    SRC_RUN_MACHINE: "Registro (equipo)",
    SRC_RUN_MACHINE32: "Registro (equipo, 32 bits)",
    SRC_FOLDER_USER: "Carpeta Inicio (usuario)",
    SRC_FOLDER_COMMON: "Carpeta Inicio (todos)",
    SRC_STORE: "Microsoft Store",
}

# Estados de las tareas de inicio de la Store
STORE_DISABLED = 0
STORE_DISABLED_BY_USER = 1
STORE_ENABLED = 2
STORE_DISABLED_BY_POLICY = 3
STORE_ENABLED_BY_POLICY = 4

# Identificadores de editor de la Store más comunes
STORE_PUBLISHERS = {
    "AD2F1837": "HP Inc.", "E046963F": "Lenovo", "B9ECED6F": "ASUS", "DellInc": "Dell",
    "AcerIncorporated": "Acer", "SpotifyAB": "Spotify", "5319275A": "WhatsApp", "AnthropicPBC": "Anthropic",
}


@dataclass
class StartupEntry:
    id: str                       # identificador estable: origen + nombre
    name: str                     # nombre del valor / archivo / tarea
    display_name: str
    source: str
    command: str
    exe: str | None
    enabled: bool
    # Dónde se guarda el estado (lo que se modifica al activar/desactivar)
    state_root: str
    state_key: str
    state_value: str
    state_type: str               # REG_BINARY (StartupApproved) o REG_DWORD (Store)
    publisher: str | None = None
    file_exists: bool | None = None
    policy_locked: bool = False   # bloqueado por directiva: no se puede cambiar
    extra: dict = field(default_factory=dict)

    @property
    def requires_admin(self) -> bool:
        return self.state_root == "HKLM"

    @property
    def source_label(self) -> str:
        return SOURCE_LABEL.get(self.source, self.source)


# ---------------------------------------------------------------- utilidades
def approval_enabled(data: bytes | None) -> bool:
    """StartupApproved: sin valor = activo; primer byte par (02, 06) = activo; impar (03, 07) = desactivado."""
    if not data:
        return True
    return (data[0] & 1) == 0


def filetime_now() -> bytes:
    # FILETIME: intervalos de 100 ns desde 1601-01-01
    return struct.pack("<Q", int((time.time() + 11644473600) * 10_000_000))


def approval_data(enable: bool) -> dict:
    raw = (b"\x02\x00\x00\x00" + b"\x00" * 8) if enable else (b"\x03\x00\x00\x00" + filetime_now())
    return R.to_json(winreg.REG_BINARY, raw)


_EXE_RE = re.compile(r"^(.*?\.(?:exe|com|bat|cmd))(?:\s|$)", re.IGNORECASE)


def parse_command(cmd: str) -> str | None:
    """Ruta del ejecutable de una línea de comandos de inicio."""
    if not cmd:
        return None
    c = os.path.expandvars(cmd.strip())
    if c.startswith('"'):
        end = c.find('"', 1)
        return c[1:end] if end > 0 else c[1:]
    m = _EXE_RE.match(c)
    return m.group(1) if m else c.split(" ")[0]


@lru_cache(maxsize=512)
def version_info(path: str | None) -> tuple[str | None, str | None]:
    """(descripción, editor) del ejecutable."""
    if not path or not os.path.isfile(path):
        return None, None
    try:
        import win32api

        lang, cp = win32api.GetFileVersionInfo(path, "\\VarFileInfo\\Translation")[0]

        def q(name):
            try:
                v = win32api.GetFileVersionInfo(path, f"\\StringFileInfo\\{lang:04x}{cp:04x}\\{name}")
                return v.strip() if v and v.strip() else None
            except Exception:
                return None

        return q("FileDescription") or q("ProductName"), q("CompanyName")
    except Exception:
        return None, None


def resolve_shortcut(path: Path) -> tuple[str, str]:
    """(destino, argumentos) de un acceso directo .lnk."""
    try:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        sc = win32com.client.Dispatch("WScript.Shell").CreateShortcut(str(path))
        return str(sc.TargetPath or ""), str(sc.Arguments or "")
    except Exception as exc:
        log.debug("No se pudo resolver %s: %s", path, exc)
        return "", ""


def _read_approval(root: str, sub: str, name: str) -> bytes | None:
    st = R.read_value(root, f"{APPROVED}\\{sub}", name)
    if not st.get("exists") or st.get("type") != "REG_BINARY":
        return None
    return R.from_json(winreg.REG_BINARY, st["data"])


def _load_indirect(s: str) -> str | None:
    if not s.startswith("@"):
        return s
    buf = ctypes.create_unicode_buffer(512)
    try:
        if ctypes.windll.shlwapi.SHLoadIndirectString(s, buf, 512, None) == 0:
            return buf.value or None
    except (AttributeError, OSError):
        pass
    return None


def store_display_name(family: str) -> str:
    """Nombre visible de una app de la Store a partir de su «package family name»."""
    name_part = family.split("_")[0]
    pub = family.split("_")[-1]
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STORE_REPO) as k:
            i = 0
            while True:
                try:
                    full = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                if full.startswith(name_part + "_") and full.endswith(pub):
                    st = R.read_value("HKCU", f"{STORE_REPO}\\{full}", "DisplayName")
                    if st.get("exists"):
                        raw = str(st["data"])
                        if raw.startswith("ms-resource:"):
                            res = raw[len("ms-resource:"):]
                            if not res.startswith("//"):
                                res = f"//{name_part}/Resources/{res.lstrip('/')}" if "/" not in res \
                                    else f"//{name_part}/{res.lstrip('/')}"
                            raw = f"@{{{full}?ms-resource:{res}}}"
                        nice = _load_indirect(raw)
                        if nice and not nice.startswith("ms-resource"):
                            return nice
    except OSError:
        pass
    # Respaldo: "Editor.NombreApp" -> "NombreApp"
    return name_part.split(".", 1)[-1]


# ------------------------------------------------------------------ fuentes
def _run_entries(root: str, view: int, source: str, approval_sub: str) -> list[StartupEntry]:
    out = []
    for name, value, _t in R.list_values(root, RUN, view):
        if not name:
            continue
        cmd = str(value)
        exe = parse_command(cmd)
        data = _read_approval(root, approval_sub, name)
        desc, company = version_info(exe)
        out.append(StartupEntry(
            id=f"{source}:{name}", name=name, display_name=desc or name, source=source, command=cmd, exe=exe,
            enabled=approval_enabled(data), state_root=root, state_key=f"{APPROVED}\\{approval_sub}",
            state_value=name, state_type="REG_BINARY", publisher=company,
            file_exists=os.path.isfile(exe) if exe else None,
        ))
    return out


def _folder_entries(folder: Path, root: str, source: str) -> list[StartupEntry]:
    out = []
    if not folder.is_dir():
        return out
    for f in sorted(folder.iterdir()):
        if f.name.lower() == "desktop.ini" or not f.is_file():
            continue
        if f.suffix.lower() == ".lnk":
            target, args = resolve_shortcut(f)
            cmd = f'"{target}" {args}'.strip() if target else str(f)
            exe = target or None
        else:
            cmd, exe = str(f), str(f)
        data = _read_approval(root, "StartupFolder", f.name)
        desc, company = version_info(exe)
        out.append(StartupEntry(
            id=f"{source}:{f.name}", name=f.name, display_name=desc or f.stem, source=source, command=cmd, exe=exe,
            enabled=approval_enabled(data), state_root=root, state_key=f"{APPROVED}\\StartupFolder",
            state_value=f.name, state_type="REG_BINARY", publisher=company,
            file_exists=os.path.isfile(exe) if exe else None, extra={"shortcut": str(f)},
        ))
    return out


def _store_entries() -> list[StartupEntry]:
    out = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STORE_ROOT) as root_key:
            i = 0
            while True:
                try:
                    family = winreg.EnumKey(root_key, i)
                except OSError:
                    break
                i += 1
                fam_path = f"{STORE_ROOT}\\{family}"
                try:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, fam_path) as fk:
                        j = 0
                        while True:
                            try:
                                task = winreg.EnumKey(fk, j)
                            except OSError:
                                break
                            j += 1
                            st = R.read_value("HKCU", f"{fam_path}\\{task}", "State")
                            if not st.get("exists") or st.get("type") != "REG_DWORD":
                                continue
                            state = int(st["data"])
                            prefix = family.split(".")[0]
                            publisher = STORE_PUBLISHERS.get(prefix) or (
                                prefix if not re.fullmatch(r"[0-9A-F]{8}", prefix) else None)
                            out.append(StartupEntry(
                                id=f"{SRC_STORE}:{family}\\{task}", name=task,
                                display_name=store_display_name(family), source=SRC_STORE,
                                command=f"{family}!{task}", exe=None,
                                enabled=state in (STORE_ENABLED, STORE_ENABLED_BY_POLICY),
                                state_root="HKCU", state_key=f"{fam_path}\\{task}", state_value="State",
                                state_type="REG_DWORD",
                                publisher="Microsoft" if prefix.startswith("Microsoft") else publisher,
                                policy_locked=state in (STORE_DISABLED_BY_POLICY, STORE_ENABLED_BY_POLICY),
                                extra={"family": family, "state": state},
                            ))
                except OSError:
                    continue
    except OSError:
        pass
    return out


def user_startup_folder() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def common_startup_folder() -> Path:
    return Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "StartUp"


def scan() -> list[StartupEntry]:
    """Todas las entradas de inicio del usuario actual y del equipo."""
    entries: list[StartupEntry] = []
    sources = [
        lambda: _run_entries("HKCU", 64, SRC_RUN_USER, "Run"),
        lambda: _run_entries("HKLM", 64, SRC_RUN_MACHINE, "Run"),
        lambda: _run_entries("HKLM", 32, SRC_RUN_MACHINE32, "Run32"),
        lambda: _folder_entries(user_startup_folder(), "HKCU", SRC_FOLDER_USER),
        lambda: _folder_entries(common_startup_folder(), "HKLM", SRC_FOLDER_COMMON),
        _store_entries,
    ]
    for src in sources:
        try:
            entries.extend(src())
        except Exception as exc:
            log.warning("Error leyendo una fuente de inicio: %s", exc)
    # Evitar duplicados (p. ej. HKLM 64/32 apuntando a la misma clave)
    seen, unique = set(), []
    for e in entries:
        key = (e.state_root, e.state_key.lower(), e.state_value.lower())
        if key not in seen:
            seen.add(key)
            unique.append(e)
    unique.sort(key=lambda e: (not e.enabled, e.display_name.lower()))
    return unique
