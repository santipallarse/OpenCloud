"""Análisis del almacenamiento: unidades, qué ocupa más, Papelera y archivos del sistema.

Solo lectura salvo vaciar la Papelera (con confirmación del usuario). Los
archivos de OneDrive que están «solo en la nube» se cuentan aparte, porque
aparecen en la carpeta pero no ocupan espacio en el disco.
"""
from __future__ import annotations

import ctypes
import logging
import os
import threading
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path

import psutil

log = logging.getLogger(__name__)

FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
CLOUD_ONLY = FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS

MEDIA = {3: "HDD", 4: "SSD", 5: "SCM"}
BUS = {17: "NVMe", 11: "SATA", 7: "USB", 8: "RAID", 10: "SAS", 3: "ATA"}
HEALTH = {0: "Correcto", 1: "Advertencia", 2: "Error", 5: "Desconocido"}


@dataclass
class Drive:
    letter: str
    total: int
    free: int
    fstype: str
    model: str | None = None
    media: str | None = None      # SSD / HDD
    bus: str | None = None        # NVMe / SATA / USB
    health: str | None = None

    @property
    def used(self) -> int:
        return self.total - self.free

    @property
    def percent(self) -> float:
        return self.used / self.total * 100 if self.total else 0.0


def drives() -> list[Drive]:
    out: dict[str, Drive] = {}
    for part in psutil.disk_partitions(all=False):
        if "cdrom" in part.opts or not part.fstype:
            continue
        try:
            u = psutil.disk_usage(part.mountpoint)
        except OSError:
            continue
        letter = part.device[:1].upper()
        out[letter] = Drive(letter, u.total, u.free, part.fstype)
    try:
        import pythoncom
        import wmi

        pythoncom.CoInitialize()
        c = wmi.WMI(namespace="root/Microsoft/Windows/Storage")
        disks = {str(d.DeviceId): d for d in c.MSFT_PhysicalDisk()}
        for p in c.MSFT_Partition():
            dl = p.DriveLetter
            if not dl:
                continue
            letter = chr(dl) if isinstance(dl, int) else str(dl)
            d = disks.get(str(p.DiskNumber))
            if letter in out and d is not None:
                out[letter].model = str(d.FriendlyName or "") or None
                out[letter].media = MEDIA.get(int(d.MediaType or 0))
                out[letter].bus = BUS.get(int(d.BusType or 0))
                out[letter].health = HEALTH.get(int(d.HealthStatus if d.HealthStatus is not None else 5))
    except Exception as exc:
        log.info("No se pudo leer el tipo de disco: %s", exc)
    return sorted(out.values(), key=lambda d: d.letter)


# ------------------------------------------------------------ qué ocupa más
@dataclass
class FolderReport:
    root: str
    total: int = 0
    files: int = 0
    cloud_only_bytes: int = 0         # en OneDrive, no ocupa disco
    dirs: dict[str, int] = field(default_factory=dict)        # carpeta -> bytes (hasta 3 niveles)
    big_files: list[tuple[str, int]] = field(default_factory=list)
    inaccessible: int = 0
    cancelled: bool = False

    def children(self, folder: str) -> list[tuple[str, int]]:
        folder = os.path.normcase(folder.rstrip("\\"))
        out = [(p, s) for p, s in self.dirs.items()
               if os.path.normcase(os.path.dirname(p)) == folder]
        return sorted(out, key=lambda x: -x[1])


BIG_FILE = 200 * 1024 ** 2
MAX_DEPTH = 3


def analyze_folder(root: str, progress: Callable[[int, int], None] | None = None,
                   cancel: threading.Event | None = None) -> FolderReport:
    """Tamaño por carpeta (hasta 3 niveles) y archivos grandes. No sigue enlaces ni uniones."""
    root = os.path.abspath(root)
    rep = FolderReport(root)
    big: list[tuple[str, int]] = []
    root_depth = root.rstrip("\\").count("\\")
    stack = [root]
    while stack:
        if cancel is not None and cancel.is_set():
            rep.cancelled = True
            break
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            rep.inaccessible += 1
            continue
        with it:
            for e in it:
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    rep.inaccessible += 1
                    continue
                attrs = getattr(st, "st_file_attributes", 0)
                if attrs & FILE_ATTRIBUTE_REPARSE_POINT and not (attrs & CLOUD_ONLY):
                    continue  # enlaces/uniones: no se siguen (evita contar dos veces o salir de la carpeta)
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                    continue
                if attrs & CLOUD_ONLY:
                    rep.cloud_only_bytes += st.st_size
                    continue
                size = st.st_size
                rep.total += size
                rep.files += 1
                if size >= BIG_FILE:
                    big.append((e.path, size))
                # Sumar a cada carpeta antecesora hasta 3 niveles por debajo de la raíz
                parent = os.path.dirname(e.path)
                while True:
                    depth = parent.rstrip("\\").count("\\") - root_depth
                    if depth < 1:
                        break
                    if depth <= MAX_DEPTH:
                        rep.dirs[parent] = rep.dirs.get(parent, 0) + size
                    parent = os.path.dirname(parent)
                if progress and rep.files % 5000 == 0:
                    progress(rep.files, rep.total)
    rep.big_files = sorted(big, key=lambda x: -x[1])[:25]
    return rep


# ----------------------------------------------------------------- Papelera
class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]


def recycle_bin() -> tuple[int, int] | None:
    """(bytes, elementos) de la Papelera de todas las unidades."""
    info = _SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(info)
    try:
        if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) != 0:
            return None
    except (AttributeError, OSError):
        return None
    return int(info.i64Size), int(info.i64NumItems)


def empty_recycle_bin() -> None:
    SHERB_NOCONFIRMATION, SHERB_NOPROGRESSUI, SHERB_NOSOUND = 1, 2, 4
    rc = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None,
                                                  SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND)
    # 0 = correcto; 0x8000FFFF (E_UNEXPECTED) cuando ya estaba vacía
    if rc not in (0, -2147418113):
        raise OSError(f"Windows no pudo vaciar la Papelera (código {rc & 0xFFFFFFFF:#x})")


# ---------------------------------------------------------- archivos del sistema
def system_files() -> dict[str, int]:
    """Tamaño de hiberfil.sys, pagefile.sys y swapfile.sys (sin abrirlos: están en uso)."""
    root = os.environ.get("SystemDrive", "C:") + "\\"
    out = {}
    try:
        with os.scandir(root) as it:
            for e in it:
                if e.name.lower() in ("hiberfil.sys", "pagefile.sys", "swapfile.sys"):
                    try:
                        out[e.name.lower()] = e.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
    except OSError:
        pass
    return out


def user_profile() -> str:
    return os.environ.get("USERPROFILE", str(Path.home()))
