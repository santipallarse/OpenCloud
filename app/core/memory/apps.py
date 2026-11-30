"""Agrupa procesos por aplicación (p. ej. los 30 procesos de un navegador = 1 aplicación)."""
from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache

from app.core.monitor.models import ProcessInfo
from app.core.safety.protected import is_protected_process

# Categorías
SYSTEM = "Sistema"
SERVICE = "Servicio"
APP = "Aplicación"

# Aplicaciones conocidas que suelen quedarse en segundo plano consumiendo memoria.
# Solo se usan para dar recomendaciones; nunca se cierran sin confirmación.
KNOWN_BACKGROUND: dict[str, str] = {
    "discord.exe": "Discord",
    "steam.exe": "Steam",
    "steamwebhelper.exe": "Steam",
    "epicgameslauncher.exe": "Epic Games Launcher",
    "epicwebhelper.exe": "Epic Games Launcher",
    "battle.net.exe": "Battle.net",
    "eadesktop.exe": "EA app",
    "ubisoftconnect.exe": "Ubisoft Connect",
    "upc.exe": "Ubisoft Connect",
    "riotclientservices.exe": "Riot Client",
    "spotify.exe": "Spotify",
    "teams.exe": "Microsoft Teams",
    "ms-teams.exe": "Microsoft Teams",
    "onedrive.exe": "OneDrive",
    "dropbox.exe": "Dropbox",
    "googledrivefs.exe": "Google Drive",
    "whatsapp.exe": "WhatsApp",
    "telegram.exe": "Telegram",
    "skype.exe": "Skype",
    "zoom.exe": "Zoom",
    "slack.exe": "Slack",
    "overwolf.exe": "Overwolf",
    "nvidia overlay.exe": "NVIDIA Overlay",
    "nvidia app.exe": "NVIDIA App",
    "adobe desktop service.exe": "Adobe Creative Cloud",
    "creative cloud.exe": "Adobe Creative Cloud",
    "icue.exe": "Corsair iCUE",
    "lghub.exe": "Logitech G HUB",
    "razer synapse 3.exe": "Razer Synapse",
    "armourycrate.service.exe": "Armoury Crate",
}

BROWSERS: dict[str, str] = {
    "chrome.exe": "Google Chrome",
    "msedge.exe": "Microsoft Edge",
    "brave.exe": "Brave",
    "firefox.exe": "Firefox",
    "opera.exe": "Opera",
    "opera_gx.exe": "Opera GX",
    "vivaldi.exe": "Vivaldi",
}


@lru_cache(maxsize=1024)
def describe_exe(path: str | None) -> str | None:
    """Nombre legible del programa (FileDescription del ejecutable)."""
    if not path:
        return None
    try:
        import win32api

        lang, cp = win32api.GetFileVersionInfo(path, "\\VarFileInfo\\Translation")[0]
        for field_name in ("FileDescription", "ProductName"):
            try:
                v = win32api.GetFileVersionInfo(path, f"\\StringFileInfo\\{lang:04x}{cp:04x}\\{field_name}")
            except Exception:
                v = None
            if v and v.strip():
                return v.strip()
    except Exception:
        return None
    return None


def _windir() -> str:
    return os.environ.get("WINDIR", r"C:\Windows").lower()


def classify(p: ProcessInfo) -> str:
    if is_protected_process(p.name) or p.pid == 4:
        return SYSTEM
    if p.session is None or p.session == 0:
        # Sesión 0 = servicios. Si no se puede saber, se trata como «no es del usuario» (nunca se cierra)
        return SERVICE
    if p.exe and p.exe.lower().startswith(_windir() + "\\"):
        return SYSTEM
    return APP


@dataclass
class AppGroup:
    key: str                    # nombre del ejecutable en minúsculas
    name: str                   # nombre legible
    category: str
    exe: str | None
    pids: list[int] = field(default_factory=list)
    private_bytes: int = 0
    working_set: int = 0
    cpu_percent: float = 0.0
    protected: bool = False
    keys: list[str] = field(default_factory=list)   # todos los ejecutables del grupo

    def __post_init__(self) -> None:
        if not self.keys:
            self.keys = [self.key]

    @property
    def count(self) -> int:
        return len(self.pids)

    @property
    def is_browser(self) -> bool:
        return self.key in BROWSERS

    @property
    def is_known_background(self) -> bool:
        return self.key in KNOWN_BACKGROUND


def group_processes(processes: Iterable[ProcessInfo], include_system: bool = True) -> list[AppGroup]:
    groups: dict[str, AppGroup] = {}
    for p in processes:
        key = p.name.lower()
        cat = classify(p)
        g = groups.get(key)
        if g is None:
            name = BROWSERS.get(key) or KNOWN_BACKGROUND.get(key) or describe_exe(p.exe) or p.name
            g = groups[key] = AppGroup(key=key, name=name, category=cat, exe=p.exe,
                                       protected=is_protected_process(p.name))
        # Si algún proceso del grupo es de sistema/servicio, el grupo hereda la categoría más restrictiva
        if cat == SYSTEM or (cat == SERVICE and g.category == APP):
            g.category = cat
        g.pids.append(p.pid)
        g.private_bytes += p.private_bytes
        g.working_set += p.working_set
        g.cpu_percent += p.cpu_percent
    out = list(groups.values())
    if not include_system:
        out = [g for g in out if g.category == APP]
    out.sort(key=lambda g: g.private_bytes, reverse=True)
    return out


def merge_by_product(groups: list[AppGroup]) -> list[AppGroup]:
    """Une ejecutables del mismo producto (steam.exe + steamwebhelper.exe = Steam; varios
    ejecutables que se describen igual, como «NVIDIA Container», = una sola fila)."""
    merged: dict[tuple[str, bool], AppGroup] = {}
    out: list[AppGroup] = []
    for g in groups:
        product = KNOWN_BACKGROUND.get(g.key) or g.name
        bucket = (product.lower(), g.category == APP)  # nunca mezclar apps con procesos de sistema
        m = merged.get(bucket)
        if m is None:
            if product == g.name and g.key not in KNOWN_BACKGROUND:
                merged[bucket] = g
                out.append(g)
                continue
            m = merged[bucket] = AppGroup(key=g.key, name=product, category=g.category, exe=g.exe)
            out.append(m)
        if g.key not in m.keys:
            m.keys.append(g.key)
        m.protected = m.protected or g.protected
        if g.category != APP:
            m.category = g.category if m.category == APP else m.category
        m.pids += g.pids
        m.private_bytes += g.private_bytes
        m.working_set += g.working_set
        m.cpu_percent += g.cpu_percent
    out.sort(key=lambda g: g.private_bytes, reverse=True)
    return out
