"""Biblioteca de juegos: detección en lanzadores, juegos añadidos a mano y detectados al jugar."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import string
import winreg
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.core.monitor.models import ProcessInfo

log = logging.getLogger(__name__)

SRC_STEAM = "Steam"
SRC_EPIC = "Epic Games"
SRC_XBOX = "Xbox / Microsoft Store"
SRC_ROCKSTAR = "Rockstar"
SRC_MANUAL = "Añadido a mano"
SRC_DETECTED = "Detectado al jugar"

# Ejecutables que no son el juego (lanzadores, crash reporters, antitrampas…)
_NOT_GAME = re.compile(r"unins|setup|install|crash|report|launcher|redist|vc_?redist|directx|dxsetup|"
                       r"easyanticheat|battleye|be_service|helper|update|prereq|ue4prereq|dotnet|cefprocess", re.I)

FORTNITE_EXE = "fortniteclient-win64-shipping.exe"


@dataclass
class Game:
    id: str
    name: str
    source: str
    install_dir: str | None
    exe: str | None = None                       # ejecutable principal (si se conoce)
    exe_names: list[str] = field(default_factory=list)   # nombres de proceso que cuentan como «el juego»

    @property
    def is_fortnite(self) -> bool:
        return FORTNITE_EXE in {n.lower() for n in self.exe_names} or "fortnite" in self.name.lower()

    def matches(self, p: ProcessInfo) -> bool:
        if p.name.lower() in {n.lower() for n in self.exe_names}:
            return True
        # Por carpeta solo para juegos de lanzadores (su carpeta es exclusiva del juego)
        if self.source in (SRC_STEAM, SRC_EPIC, SRC_XBOX, SRC_ROCKSTAR) and self.install_dir and p.exe:
            root = os.path.normcase(os.path.abspath(self.install_dir)).rstrip("\\") + "\\"
            exe = os.path.normcase(p.exe)
            return exe.startswith(root) and not _NOT_GAME.search(os.path.basename(exe))
        return False

    def running_pids(self, processes) -> list[int]:
        return [p.pid for p in processes if self.matches(p)]

    @property
    def in_onedrive(self) -> bool:
        path = (self.install_dir or self.exe or "").lower()
        od = (os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer") or "").lower()
        return bool(od) and path.startswith(od)


def game_id(source: str, key: str) -> str:
    return hashlib.sha1(f"{source}|{key.lower()}".encode()).hexdigest()[:12]


# ------------------------------------------------------------------- Steam
def _vdf_values(text: str, key: str) -> list[str]:
    return [m.group(1).replace("\\\\", "\\") for m in re.finditer(rf'"{key}"\s+"([^"]*)"', text, re.I)]


def steam_games() -> list[Game]:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            steam = Path(winreg.QueryValueEx(k, "SteamPath")[0])
    except OSError:
        return []
    vdf = steam / "steamapps" / "libraryfolders.vdf"
    libs = [steam]
    if vdf.is_file():
        libs += [Path(p) for p in _vdf_values(vdf.read_text(encoding="utf-8", errors="replace"), "path")]
    out, seen = [], set()
    for lib in libs:
        apps = lib / "steamapps"
        if not apps.is_dir():
            continue
        for acf in apps.glob("appmanifest_*.acf"):
            text = acf.read_text(encoding="utf-8", errors="replace")
            names, dirs = _vdf_values(text, "name"), _vdf_values(text, "installdir")
            if not names or not dirs:
                continue
            install = apps / "common" / dirs[0]
            if str(install).lower() in seen or not install.is_dir():
                continue
            seen.add(str(install).lower())
            if re.search(r"steamworks|redistributable|proton|runtime", names[0], re.I):
                continue
            out.append(Game(game_id(SRC_STEAM, str(install)), names[0], SRC_STEAM, str(install)))
    return out


# -------------------------------------------------------------------- Epic
def epic_games() -> list[Game]:
    folder = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    out = []
    for item in folder.glob("*.item") if folder.is_dir() else []:
        try:
            data = json.loads(item.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        install = data.get("InstallLocation")
        if not install or not Path(install).is_dir():
            continue
        launch = data.get("LaunchExecutable") or ""
        exe = str(Path(install) / launch) if launch else None
        names = [Path(launch).name] if launch else []
        g = Game(game_id(SRC_EPIC, install), data.get("DisplayName") or Path(install).name, SRC_EPIC, install,
                 exe, names)
        if "fortnite" in g.name.lower():
            g.exe_names = sorted({*g.exe_names, "FortniteClient-Win64-Shipping.exe"})
        out.append(g)
    return out


# ---------------------------------------------------------------- Xbox/Store
def xbox_games() -> list[Game]:
    out = []
    for letter in string.ascii_uppercase:
        root = Path(f"{letter}:\\XboxGames")
        try:
            if not root.is_dir():
                continue
            for d in root.iterdir():
                if (d / "Content").is_dir():
                    out.append(Game(game_id(SRC_XBOX, str(d)), d.name, SRC_XBOX, str(d / "Content")))
        except OSError:
            continue
    return out


# ---------------------------------------------------------------- Rockstar
def rockstar_games() -> list[Game]:
    out = []
    for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Rockstar Games", 0,
                                winreg.KEY_READ | view) as k:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(k, i)
                    except OSError:
                        break
                    i += 1
                    try:
                        with winreg.OpenKey(k, sub) as sk:
                            install = winreg.QueryValueEx(sk, "InstallFolder")[0]
                    except OSError:
                        continue
                    if install and Path(install).is_dir() and not any(g.install_dir == install for g in out):
                        out.append(Game(game_id(SRC_ROCKSTAR, install), sub, SRC_ROCKSTAR, install))
        except OSError:
            continue
    return out


# --------------------------------------------- detección de juegos al jugar
class CandidateDetector:
    """Detecta un juego desconocido: programa en primer plano, con ventana, que usa mucho la gráfica
    de forma sostenida. Así se reconocen juegos que no vienen de un lanzador (p. ej. copias sueltas)."""

    MIN_GPU = 40.0          # %
    MIN_SECONDS = 20.0
    MIN_PRIVATE = 400 * 1024 ** 2

    def __init__(self) -> None:
        self._pid: int | None = None
        self._since: float | None = None

    def update(self, t: float, processes: list[ProcessInfo], gpu_procs: dict, foreground: int | None,
               known: list[Game]) -> ProcessInfo | None:
        from app.core.memory.apps import BROWSERS
        from app.core.safety.protected import is_protected_process

        p = next((x for x in processes if x.pid == foreground), None)
        usage = gpu_procs.get(foreground) if foreground else None
        ok = (p is not None and p.has_window and p.exe and usage is not None
              and usage.util_percent >= self.MIN_GPU and p.private_bytes >= self.MIN_PRIVATE
              and p.name.lower() not in BROWSERS and not is_protected_process(p.name)
              and not _NOT_GAME.search(p.name) and not any(g.matches(p) for g in known))
        if not ok:
            self._pid = self._since = None
            return None
        if self._pid != p.pid:
            self._pid, self._since = p.pid, t
            return None
        since = self._since if self._since is not None else t
        return p if t - since >= self.MIN_SECONDS else None


# ------------------------------------------------------------ almacenamiento
class GameLibrary:
    """Juegos detectados + añadidos a mano/detectados al jugar (guardados en games.json)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.saved: list[Game] = self._load()
        self.detected: list[Game] = []

    def _load(self) -> list[Game]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return [Game(**g) for g in data.get("games", [])]
        except (OSError, ValueError, TypeError):
            return []

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"games": [asdict(g) for g in self.saved]}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self.path)

    def scan(self) -> list[Game]:
        found: list[Game] = []
        for fn in (steam_games, epic_games, xbox_games, rockstar_games):
            try:
                found += fn()
            except Exception as exc:
                log.warning("Error detectando juegos (%s): %s", fn.__name__, exc)
        self.detected = found
        return self.games

    @property
    def games(self) -> list[Game]:
        by_id: dict[str, Game] = {g.id: g for g in self.detected}
        for g in self.saved:
            by_id.setdefault(g.id, g)
        return sorted(by_id.values(), key=lambda g: g.name.lower())

    def get(self, gid: str) -> Game | None:
        return next((g for g in self.games if g.id == gid), None)

    def add_exe(self, exe: str, source: str = SRC_MANUAL, name: str | None = None) -> Game:
        exe = os.path.abspath(exe)
        existing = next((g for g in self.games if g.exe and os.path.normcase(g.exe) == os.path.normcase(exe)), None)
        if existing:
            return existing
        if name is None:
            from app.core.startup.entries import version_info

            name = version_info(exe)[0] or Path(exe).stem
        g = Game(game_id(source, exe), name, source, str(Path(exe).parent), exe, [Path(exe).name])
        self.saved.append(g)
        self._save()
        return g

    def remove(self, gid: str) -> bool:
        before = len(self.saved)
        self.saved = [g for g in self.saved if g.id != gid]
        if len(self.saved) != before:
            self._save()
            return True
        return False

    def running(self, processes: list[ProcessInfo]) -> tuple[Game, list[int]] | None:
        for g in self.games:
            pids = g.running_pids(processes)
            if pids:
                return g, pids
        return None
