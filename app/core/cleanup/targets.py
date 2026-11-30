"""Qué se puede limpiar y cómo (vista previa y borrado seguro)."""
from __future__ import annotations

import fnmatch
import json
import logging
import os
import stat
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import psutil

from app.core.safety.protected import is_protected_path

log = logging.getLogger(__name__)

DAY = 24 * 3600
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def _local() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))


def _windir() -> Path:
    return Path(os.environ.get("WINDIR", r"C:\Windows"))


def _programdata() -> Path:
    return Path(os.environ.get("ProgramData", r"C:\ProgramData"))


@dataclass
class CleanTarget:
    id: str
    name: str
    description: str
    roots: Callable[[], list[Path]]
    patterns: list[str] = field(default_factory=lambda: ["*"])   # nombres de archivo que cuentan
    min_age_s: float = 0                  # solo archivos sin modificar en este tiempo
    requires_admin: bool = False
    default_on: bool = True
    blocked_by: list[str] = field(default_factory=list)   # procesos que deben estar cerrados
    recursive: bool = True
    note: str = ""                        # aviso que se muestra al usuario


def _browser_cache_dirs(user_data: Path) -> list[Path]:
    out = []
    if user_data.is_dir():
        for profile in user_data.iterdir():
            if profile.is_dir() and (profile.name == "Default" or profile.name.startswith("Profile ")):
                for sub in ("Cache", "Code Cache", "GPUCache"):
                    p = profile / sub
                    if p.is_dir():
                        out.append(p)
    return out


TARGETS: list[CleanTarget] = [
    CleanTarget(
        "user_temp", "Archivos temporales de tu usuario",
        "Archivos que los programas dejan en %TEMP% (instaladores descomprimidos, restos de actualizaciones…). "
        "Solo se borran los que no se han tocado en las últimas 24 horas.",
        lambda: [Path(os.environ.get("TEMP", str(_local() / "Temp")))], min_age_s=DAY),
    CleanTarget(
        "windows_temp", "Archivos temporales de Windows",
        "Temporales de Windows y de instaladores en C:\\Windows\\Temp (solo los de más de 24 horas).",
        lambda: [_windir() / "Temp"], min_age_s=DAY, requires_admin=True),
    CleanTarget(
        "thumbnails", "Caché de miniaturas e iconos",
        "Vistas previas de imágenes y vídeos del Explorador. Se vuelven a crear al abrir las carpetas.",
        lambda: [_local() / "Microsoft" / "Windows" / "Explorer"], patterns=["thumbcache_*.db", "iconcache_*.db"],
        recursive=False, note="Las que estén en uso por el Explorador se omiten."),
    CleanTarget(
        "dx_cache", "Caché de sombreadores de DirectX",
        "Sombreadores precompilados por Windows. Se regeneran solos.",
        lambda: [_local() / "D3DSCache"]),
    CleanTarget(
        "gpu_shader_cache", "Caché de sombreadores de la tarjeta gráfica (NVIDIA/AMD/Intel)",
        "Sombreadores compilados por el controlador para tus juegos.",
        lambda: [p for p in (_local() / "NVIDIA" / "DXCache", _local() / "NVIDIA" / "GLCache",
                             _local() / "AMD" / "DxCache", _local() / "AMD" / "DxcCache", _local() / "AMD" / "VkCache",
                             _local() / "AMD" / "GLCache", _local() / "Intel" / "ShaderCache") if p.is_dir()],
        default_on=False,
        note="No recomendado salvo que un juego tenga fallos gráficos: al borrarla, los juegos vuelven a "
             "compilar los sombreadores y pueden dar tirones en las primeras partidas."),
    CleanTarget(
        "error_reports", "Informes de errores de Windows",
        "Informes que Windows guarda cuando un programa se cierra inesperadamente.",
        lambda: [_local() / "Microsoft" / "Windows" / "WER", _programdata() / "Microsoft" / "Windows" / "WER"],
        requires_admin=False),
    CleanTarget(
        "minidumps", "Volcados de pantallazos azules",
        "Archivos que Windows crea tras un error grave (pantalla azul).",
        lambda: [_windir() / "Minidump"], requires_admin=True, default_on=False,
        note="Sirven para diagnosticar pantallazos azules. Bórralos solo si ya no los necesitas."),
    CleanTarget(
        "browser_cache", "Caché de navegadores (Chrome, Edge, Brave)",
        "Copias de páginas web visitadas. No borra contraseñas, historial, marcadores ni sesiones iniciadas.",
        lambda: (_browser_cache_dirs(_local() / "Google" / "Chrome" / "User Data")
                 + _browser_cache_dirs(_local() / "Microsoft" / "Edge" / "User Data")
                 + _browser_cache_dirs(_local() / "BraveSoftware" / "Brave-Browser" / "User Data")),
        default_on=False, blocked_by=["chrome.exe", "msedge.exe", "brave.exe"],
        note="Cierra el navegador antes. Las primeras páginas cargarán algo más lentas."),
]


def by_id(tid: str) -> CleanTarget | None:
    return next((t for t in TARGETS if t.id == tid), None)


# ---------------------------------------------------------------- exclusiones
def default_exclusions() -> list[str]:
    temp = Path(os.environ.get("TEMP", str(_local() / "Temp")))
    return [str(temp / "claude")]  # datos de trabajo de las sesiones de Claude Code


class Exclusions:
    """Carpetas que nunca se limpian (por defecto + las que añada el usuario)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        try:
            self.user: list[str] = json.loads(self.path.read_text(encoding="utf-8")).get("folders", [])
        except (OSError, ValueError):
            self.user = []

    @property
    def all(self) -> list[str]:
        return default_exclusions() + self.user

    def add(self, folder: str) -> None:
        folder = os.path.abspath(folder)
        if folder not in self.user:
            self.user.append(folder)
            self._save()

    def remove(self, folder: str) -> None:
        if folder in self.user:
            self.user.remove(folder)
            self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"folders": self.user}, ensure_ascii=False, indent=1), encoding="utf-8")


def _excluded(path: str, exclusions: list[str]) -> bool:
    p = os.path.normcase(os.path.abspath(path)).rstrip("\\")
    for e in exclusions:
        e = os.path.normcase(os.path.abspath(e)).rstrip("\\")
        if p == e or p.startswith(e + "\\"):
            return True
    return False


# ---------------------------------------------------------------- escaneo
@dataclass
class ScanResult:
    target_id: str
    files: list[tuple[str, int]] = field(default_factory=list)   # (ruta, bytes)
    skipped_recent: int = 0
    skipped_excluded: int = 0
    blocked: str | None = None        # proceso abierto que impide limpiar
    biggest: list[tuple[str, int]] = field(default_factory=list)

    @property
    def size(self) -> int:
        return sum(s for _, s in self.files)

    @property
    def count(self) -> int:
        return len(self.files)


def _is_reparse(entry: os.DirEntry) -> bool:
    try:
        st = entry.stat(follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT) or entry.is_symlink()
    except OSError:
        return True


def _walk(root: Path, recursive: bool):
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    if _is_reparse(e):
                        continue  # nunca seguir enlaces ni uniones: podrían apuntar fuera
                    if e.is_dir(follow_symlinks=False):
                        if recursive:
                            stack.append(Path(e.path))
                    elif e.is_file(follow_symlinks=False):
                        yield e
        except OSError:
            continue


def running_names() -> set[str]:
    out = set()
    for p in psutil.process_iter(["name"]):
        if p.info["name"]:
            out.add(p.info["name"].lower())
    return out


def scan(target: CleanTarget, exclusions: list[str], now: float | None = None,
         running: set[str] | None = None) -> ScanResult:
    now = now or time.time()
    res = ScanResult(target.id)
    if target.blocked_by:
        running = running if running is not None else running_names()
        open_ = [n for n in target.blocked_by if n.lower() in running]
        if open_:
            res.blocked = open_[0]
    for root in target.roots():
        if not root.is_dir() or _excluded(str(root), exclusions):
            continue
        for e in _walk(root, target.recursive):
            if not any(fnmatch.fnmatch(e.name.lower(), p.lower()) for p in target.patterns):
                continue
            if _excluded(e.path, exclusions):
                res.skipped_excluded += 1
                continue
            if is_protected_path(e.path):
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if target.min_age_s and now - st.st_mtime < target.min_age_s:
                res.skipped_recent += 1
                continue
            res.files.append((e.path, st.st_size))
    res.biggest = sorted(res.files, key=lambda x: -x[1])[:5]
    return res


# ---------------------------------------------------------------- borrado
@dataclass
class CleanResult:
    target_id: str
    deleted: int = 0
    deleted_bytes: int = 0
    in_use: int = 0
    errors: int = 0
    deleted_paths: list[str] = field(default_factory=list)


def clean(target: CleanTarget, scan_result: ScanResult, exclusions: list[str]) -> CleanResult:
    """Borra los archivos de una vista previa, volviendo a comprobar cada uno antes."""
    res = CleanResult(target.id)
    roots = [os.path.normcase(os.path.abspath(r)).rstrip("\\") + "\\" for r in target.roots()]
    for path, _size in scan_result.files:
        norm = os.path.normcase(os.path.abspath(path))
        # Comprobaciones de nuevo (el disco puede haber cambiado desde la vista previa)
        if not any(norm.startswith(r) for r in roots) or _excluded(path, exclusions) or is_protected_path(path):
            res.errors += 1
            continue
        try:
            st = os.lstat(path)
            if getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT or stat.S_ISLNK(st.st_mode):
                continue
            if target.min_age_s and time.time() - st.st_mtime < target.min_age_s:
                continue
            if getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_READONLY:
                os.chmod(path, stat.S_IWRITE)
            os.remove(path)
            res.deleted += 1
            res.deleted_bytes += st.st_size
            res.deleted_paths.append(path)
        except FileNotFoundError:
            continue
        except PermissionError:
            res.in_use += 1
        except OSError:
            res.errors += 1
    # Quitar carpetas que hayan quedado vacías (nunca las carpetas raíz)
    if target.recursive:
        for root in target.roots():
            if root.is_dir():
                for d in sorted(_subdirs(root), key=lambda p: -len(p)):   # las más profundas primero
                    if _excluded(d, exclusions):
                        continue
                    try:
                        if not os.listdir(d):
                            os.rmdir(d)
                    except OSError:
                        pass
    return res


def _subdirs(root: Path) -> list[str]:
    """Subcarpetas reales (sin seguir enlaces ni uniones de Windows, que os.walk sí sigue)."""
    out, stack = [], [root]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False) and not _is_reparse(e):
                        out.append(e.path)
                        stack.append(Path(e.path))
        except OSError:
            continue
    return out
