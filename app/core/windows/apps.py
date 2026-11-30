"""Aplicaciones instaladas y estimación de uso.

- La lista sale de las mismas claves que usa «Aplicaciones instaladas» de Windows.
- Último uso: Windows lo guarda en la carpeta Prefetch (solo legible con
  administrador). Sin ese dato no se dice que una app «no se usa»: se indica que no
  hay información.
- Desinstalar abre el desinstalador del propio programa (el usuario lo ve y decide
  en cada paso). No se puede deshacer, por eso se pide confirmación antes.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import winreg
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

log = logging.getLogger(__name__)

UNINSTALL = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
UNUSED_DAYS = 90
_SKIP = re.compile(r"^(KB\d+|Security Update|Update for|Hotfix)|redistributable|runtime|\(KB\d+\)", re.I)


@dataclass
class InstalledApp:
    key: str
    name: str
    publisher: str | None
    version: str | None
    install_date: date | None
    size_bytes: int | None
    location: str | None
    uninstall: str | None
    scope: str                      # "Equipo" | "Usuario"
    last_used: datetime | None = None
    running: bool = False

    @property
    def days_unused(self) -> int | None:
        if self.last_used is None:
            return None
        return (datetime.now() - self.last_used).days

    @property
    def unused(self) -> bool:
        old_install = self.install_date is None or (date.today() - self.install_date).days > UNUSED_DAYS
        return (not self.running and self.days_unused is not None and self.days_unused > UNUSED_DAYS and old_install)


def _parse_date(s: str | None) -> date | None:
    if not s:
        return None
    s = str(s).strip()
    for fmt in ("%Y%m%d", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _values(k) -> dict:
    out = {}
    i = 0
    while True:
        try:
            n, v, _t = winreg.EnumValue(k, i)
        except OSError:
            break
        out[n] = v
        i += 1
    return out


def installed() -> list[InstalledApp]:
    sources = [(winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY, "Equipo"),
               (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY, "Equipo"),
               (winreg.HKEY_CURRENT_USER, 0, "Usuario")]
    apps: dict[tuple[str, str], InstalledApp] = {}
    for root, view, scope in sources:
        try:
            base = winreg.OpenKey(root, UNINSTALL, 0, winreg.KEY_READ | view)
        except OSError:
            continue
        with base:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(base, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(base, sub) as k:
                        v = _values(k)
                except OSError:
                    continue
                name = str(v.get("DisplayName") or "").strip()
                if (not name or v.get("SystemComponent") == 1 or v.get("ParentKeyName") or v.get("ReleaseType")
                        or _SKIP.search(name)):
                    continue
                size = v.get("EstimatedSize")
                app = InstalledApp(
                    key=sub, name=name, publisher=(str(v.get("Publisher") or "").strip() or None),
                    version=(str(v.get("DisplayVersion") or "").strip() or None),
                    install_date=_parse_date(v.get("InstallDate")),
                    size_bytes=int(size) * 1024 if isinstance(size, int) and size > 0 else None,
                    location=(str(v.get("InstallLocation") or "").strip().strip('"') or None),
                    uninstall=(str(v.get("UninstallString") or "").strip() or None), scope=scope,
                )
                apps.setdefault((name.lower(), (app.version or "")), app)
    return sorted(apps.values(), key=lambda a: a.name.lower())


# ------------------------------------------------------------- uso (Prefetch)
def prefetch_times() -> dict[str, datetime] | None:
    """{ejecutable en minúsculas: última ejecución}. None si no se puede leer; vacío si Windows no
    está registrando ejecuciones (el Prefetch depende del servicio SysMain)."""
    folder = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Prefetch"
    out: dict[str, datetime] = {}
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return None
    for e in entries:
        if not e.name.lower().endswith(".pf"):
            continue
        exe = e.name.rsplit("-", 1)[0].lower()   # GTA5.EXE-1A2B3C4D.pf -> gta5.exe
        try:
            t = datetime.fromtimestamp(e.stat().st_mtime)
        except OSError:
            continue
        if exe not in out or t > out[exe]:
            out[exe] = t
    return out


def _exes_in(location: str, max_depth: int = 2) -> set[str]:
    out = set()
    root = Path(location)
    if not root.is_dir():
        return out
    stack = [(root, 0)]
    while stack and len(out) < 200:
        d, depth = stack.pop()
        try:
            for e in os.scandir(d):
                if e.is_file(follow_symlinks=False) and e.name.lower().endswith(".exe"):
                    out.add(e.name.lower())
                elif e.is_dir(follow_symlinks=False) and depth < max_depth:
                    stack.append((Path(e.path), depth + 1))
        except OSError:
            continue
    return out


def usage_tracking_on() -> bool:
    """Windows solo actualiza el Prefetch con el Prefetcher y SysMain activos; si no, sus fechas son viejas."""
    from app.core.windows.checks import prefetcher_disabled
    from app.core.windows.services import read_start

    try:
        return not prefetcher_disabled() and read_start("SysMain") != "disabled"
    except Exception:
        return False


def annotate_usage(apps: list[InstalledApp], running_exes: set[str]) -> bool:
    """Añade último uso y si está abierta. Devuelve True si hay datos de uso fiables."""
    pf = prefetch_times() if usage_tracking_on() else None
    running = {p.lower() for p in running_exes}
    for a in apps:
        if not a.location:
            continue
        loc = os.path.normcase(a.location).rstrip("\\") + "\\"
        a.running = any(os.path.normcase(p).startswith(loc) for p in running)
        if pf:
            times = [pf[x] for x in _exes_in(a.location) if x in pf]
            a.last_used = max(times) if times else None
    # Prefetch vacío = Windows no está registrando ejecuciones (p. ej. SysMain deshabilitado): no hay datos
    return bool(pf)


# ----------------------------------------------------------------- desinstalar
def uninstall_command(app: InstalledApp) -> list[str] | str | None:
    """Comando del desinstalador del propio programa (sin intérprete de comandos)."""
    cmd = app.uninstall
    if not cmd:
        return None
    m = re.match(r'(?i)msiexec(\.exe)?\s+/[IX]\s*(\{[0-9A-F-]+\})', cmd)
    if m:
        return ["msiexec.exe", "/x", m.group(2)]   # /x muestra el asistente de desinstalación de Windows Installer
    return cmd  # CreateProcess interpreta la cadena tal cual (comillas incluidas), sin cmd.exe


def launch_uninstaller(app: InstalledApp) -> subprocess.Popen:
    cmd = uninstall_command(app)
    if cmd is None:
        raise RuntimeError(f"{app.name} no indica cómo desinstalarse. Usa Configuración › Aplicaciones.")
    return subprocess.Popen(cmd)  # noqa: S603  (comando registrado por el propio programa)
