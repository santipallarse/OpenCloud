"""Medición de FPS con PresentMon (herramienta oficial de Intel, licencia MIT).

Windows no expone los FPS de un juego. PresentMon los obtiene de los eventos de
presentación de fotogramas de DirectX/Vulkan (ETW), sin inyectarse en el juego,
por lo que es compatible con los antitrampas.

- Solo se ejecuta un PresentMon cuya huella SHA-256 sea conocida o que lleve una
  firma digital válida de Intel Corporation.
- Sin permisos de administrador funciona si el usuario está en el grupo
  «Usuarios del registro de rendimiento»; si no llegan datos, se informa.
"""
from __future__ import annotations

import csv
import hashlib
import logging
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from app.utils.paths import data_dir, resource_dir

log = logging.getLogger(__name__)

SESSION_NAME = "OptimizadorPC"
KNOWN_SHA256 = {
    "b2a706bc6ad475749e3b7e3409263aa1e6906d45bdcf993f6dbc0f660188f1af",  # PresentMon-2.6.0-x64.exe
}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_verified: dict[str, bool] = {}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _intel_signature_ok(path: Path) -> bool:
    """Firma Authenticode válida de Intel Corporation (vía PowerShell, solo si la huella no es conocida)."""
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
           f"$s = Get-AuthenticodeSignature -LiteralPath '{path}'; "
           "Write-Output ($s.Status.ToString() + '|' + $s.SignerCertificate.Subject)"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return False
    status, _, subject = out.partition("|")
    return status == "Valid" and "CN=Intel Corporation" in subject


def verified(path: Path) -> bool:
    key = str(path).lower()
    if key not in _verified:
        ok = _sha256(path) in KNOWN_SHA256 or _intel_signature_ok(path)
        if not ok:
            log.warning("PresentMon no verificado, no se usará: %s", path)
        _verified[key] = ok
    return _verified[key]


def find_presentmon() -> Path | None:
    for base in (resource_dir() / "tools" / "presentmon", data_dir() / "tools" / "presentmon"):
        if base.is_dir():
            for exe in sorted(base.glob("PresentMon*.exe"), reverse=True):
                if verified(exe):
                    return exe
    return None


@dataclass(frozen=True)
class FpsStats:
    fps_avg: float
    fps_1low: float          # FPS del 1 % de fotogramas más lentos
    frametime_avg_ms: float
    frametime_p99_ms: float
    frames: int


def stats_from(frame_times_ms: list[float]) -> FpsStats | None:
    ft = [x for x in frame_times_ms if 0 < x < 1000]
    if len(ft) < 10:
        return None
    s = sorted(ft)
    avg = sum(s) / len(s)
    p99 = s[min(len(s) - 1, int(0.99 * (len(s) - 1)))]
    # 1 % low: media de los FPS del 1 % de fotogramas más lentos
    worst = s[int(0.99 * len(s)):] or [s[-1]]
    low = 1000.0 / (sum(worst) / len(worst))
    return FpsStats(1000.0 / avg, low, avg, p99, len(s))


def parse_line(header: list[str], line: str) -> tuple[str, float] | None:
    """(swapchain, ms entre presentaciones) de una línea CSV de PresentMon."""
    try:
        row = next(csv.reader([line]))
    except (csv.Error, StopIteration):
        return None
    if len(row) != len(header):
        return None
    rec = dict(zip(header, row))
    ms = rec.get("MsBetweenPresents") or rec.get("FrameTime")
    try:
        return rec.get("SwapChainAddress", ""), float(ms)
    except (TypeError, ValueError):
        return None


class FpsCapture:
    """Ejecuta PresentMon para un proceso y acumula los tiempos entre fotogramas."""

    def __init__(self, exe: Path) -> None:
        self.exe = exe
        self.proc: subprocess.Popen | None = None
        self.pid: int | None = None
        self._lock = threading.Lock()
        self._recent: deque[tuple[float, str, float]] = deque(maxlen=20000)  # (t, swapchain, ms)
        self._pending: list[float] = []
        self.started_at: float | None = None
        self.error: str | None = None

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, pid: int) -> None:
        self.stop()
        self.pid, self.started_at, self.error = pid, time.monotonic(), None
        with self._lock:
            self._recent.clear()
            self._pending.clear()
        args = [str(self.exe), "--process_id", str(pid), "--output_stdout", "--no_console_stats",
                "--session_name", SESSION_NAME, "--stop_existing_session", "--terminate_on_proc_exit",
                "--no_track_input"]
        try:
            self.proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                         bufsize=1, creationflags=NO_WINDOW)
        except OSError as exc:
            self.error = f"No se pudo iniciar PresentMon: {exc}"
            self.proc = None
            return
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read(self) -> None:
        proc = self.proc
        if proc is None or proc.stdout is None:
            return
        header: list[str] | None = None
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            if header is None:
                if line.startswith("Application,"):
                    header = line.split(",")
                continue
            parsed = parse_line(header, line)
            if parsed:
                sc, ms = parsed
                with self._lock:
                    self._recent.append((time.monotonic(), sc, ms))
                    self._pending.append(ms)

    def _read_err(self) -> None:
        proc = self.proc
        if proc is None or proc.stderr is None:
            return
        for line in proc.stderr:
            line = line.strip()
            if line.lower().startswith("error"):
                self.error = line
                log.warning("PresentMon: %s", line)

    def _main_swapchain(self, items) -> str | None:
        counts: dict[str, int] = {}
        for _, sc, _ms in items:
            counts[sc] = counts.get(sc, 0) + 1
        return max(counts, key=counts.get) if counts else None

    def current(self, window_s: float = 2.0) -> FpsStats | None:
        now = time.monotonic()
        with self._lock:
            items = [x for x in self._recent if now - x[0] <= window_s]
        sc = self._main_swapchain(items)
        return stats_from([ms for _, s, ms in items if s == sc])

    def drain(self) -> list[float]:
        """Tiempos de fotograma nuevos desde la última llamada (para la grabación)."""
        with self._lock:
            out, self._pending = self._pending, []
        return out

    @property
    def no_data(self) -> bool:
        """True si lleva más de 10 s sin recibir fotogramas."""
        return (self.started_at is not None and time.monotonic() - self.started_at > 10
                and not self._recent)

    def stop(self) -> None:
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    self.proc.kill()
                except OSError:
                    pass
            # Cerrar la sesión ETW por si quedó abierta
            try:
                subprocess.run([str(self.exe), "--terminate_existing_session", "--session_name", SESSION_NAME],
                               capture_output=True, timeout=10, creationflags=NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired):
                pass
        self.proc = None
        self.pid = None
