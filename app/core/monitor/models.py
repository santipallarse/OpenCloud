"""Estructuras de datos de la monitorización (inmutables, sin dependencias)."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CpuStats:
    percent: float                 # uso total 0-100
    per_core: tuple[float, ...]    # uso por procesador lógico
    freq_mhz: float | None         # frecuencia actual (None si Windows no la da)
    freq_max_mhz: float | None
    logical: int
    physical: int | None


@dataclass(frozen=True)
class MemoryStats:
    total: int          # bytes
    used: int           # en uso (total - disponible)
    available: int
    percent: float
    commit_used: int | None    # memoria comprometida (RAM + archivo de paginación)
    commit_limit: int | None
    cached: int | None         # caché del sistema (memoria reutilizable)
    standby: int | None = None     # en espera: caché que se libera al instante si hace falta
    modified: int | None = None    # modificada: pendiente de escribir a disco
    free: int | None = None        # libre de verdad (sin uso)


@dataclass(frozen=True)
class DiskStats:
    active_percent: float | None   # % de tiempo activo (todos los discos físicos)
    read_bps: float                # bytes/s
    write_bps: float
    system_drive: str
    system_total: int
    system_free: int


@dataclass(frozen=True)
class GpuStats:
    name: str
    luid: str                      # identificador del adaptador en Windows
    vendor: str                    # NVIDIA / AMD / Intel / Desconocido
    integrated: bool
    util_percent: float | None     # uso (motor más cargado, como el Administrador de tareas)
    engine_util: dict[str, float]  # uso por tipo de motor: 3D, Copy, VideoDecode...
    vram_used: int | None          # memoria dedicada en uso (bytes)
    vram_total: int | None
    temp_c: float | None


@dataclass(frozen=True)
class Temperature:
    label: str
    celsius: float
    source: str      # de dónde sale el dato (para ser transparentes)
    note: str = ""


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    name: str
    cpu_percent: float   # normalizado 0-100 respecto al total del equipo
    private_bytes: int   # memoria privada (la que de verdad "es" del proceso)
    working_set: int     # memoria física que ocupa ahora mismo
    exe: str | None = None       # ruta del ejecutable (None si Windows no la da)
    session: int | None = None   # 0 = servicios de Windows; >0 = sesión del usuario
    create_time: float = 0.0     # para distinguir un PID reutilizado
    io_read_bps: float = 0.0     # lectura de disco/red (bytes/s)
    io_write_bps: float = 0.0
    has_window: bool = False     # tiene una ventana visible en el escritorio


@dataclass(frozen=True)
class GpuProcUsage:
    util_percent: float          # uso del motor de GPU más cargado por este proceso
    gpu_name: str | None         # en qué tarjeta
    vram_bytes: int | None       # memoria de vídeo dedicada (None si Windows da un valor no válido)


@dataclass(frozen=True)
class HealthIssue:
    level: str        # "ok" | "warn" | "bad"
    title: str
    detail: str


@dataclass(frozen=True)
class Snapshot:
    timestamp: float
    cpu: CpuStats
    memory: MemoryStats
    disk: DiskStats
    gpus: tuple[GpuStats, ...]
    temperatures: tuple[Temperature, ...]
    processes: tuple[ProcessInfo, ...]   # puede venir del muestreo anterior (se actualiza cada 2 s)
    process_count: int
    health: tuple[HealthIssue, ...] = field(default_factory=tuple)
    gpu_procs: dict = field(default_factory=dict)     # {pid: GpuProcUsage}
    foreground_pid: int | None = None

    @property
    def health_level(self) -> str:
        levels = {i.level for i in self.health}
        if "bad" in levels:
            return "bad"
        if "warn" in levels:
            return "warn"
        return "ok"
