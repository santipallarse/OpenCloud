"""Acción reversible sobre archivos de configuración .ini (p. ej. ajustes de un juego).

- Antes de cambiar nada se guarda una copia exacta del archivo (en el diario y en
  la carpeta de copias de seguridad).
- Se editan solo las claves indicadas, conservando el resto del archivo, su
  codificación y sus saltos de línea.
- Deshacer restaura el archivo original byte a byte.
- Si el programa dueño del archivo está abierto, no se toca: al cerrarse lo
  sobrescribiría con sus valores.
"""
from __future__ import annotations

import base64
import hashlib
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

import psutil

from app.core.safety.actions import Action, PreconditionError, register
from app.core.safety.protected import check_path

MAX_INI_BYTES = 2 * 1024 * 1024


def _decode(raw: bytes) -> tuple[str, str]:
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16"), "utf-16"
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8"), "utf-8-sig"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("latin-1"), "latin-1"


def _encode(text: str, enc: str) -> bytes:
    return text.encode(enc)


def read_ini(path: Path) -> dict[str, dict[str, str]]:
    """Lectura tolerante (claves repetidas: gana la última; sin interpolación)."""
    text, _ = _decode(path.read_bytes())
    out: dict[str, dict[str, str]] = {}
    section = ""
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1]
            out.setdefault(section, {})
        elif "=" in s and not s.startswith((";", "#")):
            k, v = s.split("=", 1)
            out.setdefault(section, {})[k.strip()] = v.strip()
    return out


def set_ini_values(text: str, changes: dict[str, dict[str, str]]) -> str:
    """Devuelve el texto con los valores cambiados (añade claves/secciones que falten)."""
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    pending = {sec: dict(kv) for sec, kv in changes.items()}
    out: list[str] = []
    section = None

    def flush(sec):
        for k, v in pending.pop(sec, {}).items():
            out.append(f"{k}={v}")

    for line in lines:
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            if section in pending:
                # insertar claves que faltaban antes de la línea en blanco final de la sección
                trailing = []
                while out and not out[-1].strip():
                    trailing.append(out.pop())
                flush(section)
                out.extend(reversed(trailing))
            section = s[1:-1]
            out.append(line)
            continue
        if section in pending and "=" in s and not s.startswith((";", "#")):
            k = s.split("=", 1)[0].strip()
            if k in pending[section]:
                indent = line[: len(line) - len(line.lstrip())]
                out.append(f"{indent}{k}={pending[section].pop(k)}")
                continue
        out.append(line)
    if section in pending:
        flush(section)
    for sec in list(pending):
        if pending[sec]:
            out.append("")
            out.append(f"[{sec}]")
            flush(sec)
    return nl.join(out) + (nl if text.endswith(("\n", "\r\n")) or not text else "")


@register
class IniFileAction(Action):
    action_type = "file.ini"
    category = "Juegos"

    def __init__(self, path: str, changes: dict[str, dict[str, str]], owner_processes: list[str] | None = None,
                 title: str = "", description: str = "", benefit: str = "", risk: str = "bajo",
                 category: str | None = None) -> None:
        self.path = path
        self.changes = changes
        self.owner_processes = [p.lower() for p in (owner_processes or [])]
        self.title = title or f"Modificar {Path(path).name}"
        self.description = description
        self.benefit = benefit
        self.risk = risk
        if category:
            self.category = category

    @property
    def params(self) -> dict[str, Any]:
        return {"path": self.path, "changes": self.changes, "owner_processes": self.owner_processes,
                "title": self.title, "description": self.description, "benefit": self.benefit,
                "risk": self.risk, "category": self.category}

    def _owner_running(self) -> str | None:
        names = set(self.owner_processes)
        for p in psutil.process_iter(["name"]):
            if (p.info["name"] or "").lower() in names:
                return p.info["name"]
        return None

    def check(self) -> None:
        check_path(self.path)
        p = Path(self.path)
        if not p.is_file():
            raise PreconditionError(f"No existe el archivo de configuración {p}. Abre el juego una vez para que lo cree.")
        if p.stat().st_size > MAX_INI_BYTES:
            raise PreconditionError(f"{p.name} es demasiado grande para ser un archivo de configuración.")
        running = self._owner_running()
        if running:
            raise PreconditionError(f"Cierra {running} antes de aplicar este cambio: al cerrarse sobrescribiría "
                                    "el archivo con sus valores.")

    def capture(self) -> dict[str, Any]:
        raw = Path(self.path).read_bytes()
        return {"sha1": hashlib.sha1(raw).hexdigest(), "b64": base64.b64encode(raw).decode()}

    def backup(self, folder) -> str | None:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{datetime.now():%Y%m%d-%H%M%S}_{Path(self.path).name}"
        shutil.copy2(self.path, target)
        return str(target)

    def apply(self) -> None:
        p = Path(self.path)
        text, enc = _decode(p.read_bytes())
        new = set_ini_values(text, self.changes)
        tmp = p.with_suffix(p.suffix + ".optpc.tmp")
        tmp.write_bytes(_encode(new, enc))
        tmp.replace(p)

    def verify(self) -> bool:
        current = read_ini(Path(self.path))
        return all(current.get(sec, {}).get(k) == v for sec, kv in self.changes.items() for k, v in kv.items())

    def undo(self, before: dict[str, Any]) -> None:
        p = Path(self.path)
        tmp = p.with_suffix(p.suffix + ".optpc.tmp")
        tmp.write_bytes(base64.b64decode(before["b64"]))
        tmp.replace(p)

    def is_restored(self, before: dict[str, Any]) -> bool:
        try:
            return hashlib.sha1(Path(self.path).read_bytes()).hexdigest() == before["sha1"]
        except OSError:
            return False

    def describe_state(self, state: Any) -> str:
        return f"archivo {Path(self.path).name} (huella {state.get('sha1', '?')[:8]})" if state else "—"

    def preview(self) -> str:
        try:
            current = read_ini(Path(self.path))
        except OSError:
            current = {}
        lines = [str(self.path)]
        for sec, kv in self.changes.items():
            for k, v in kv.items():
                lines.append(f"  {k}: {current.get(sec, {}).get(k, '(no existe)')} → {v}")
        return "\n".join(lines)
