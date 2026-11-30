"""Monitorización del sistema en tiempo real.

Todas las métricas proceden de fuentes reales de Windows:
- psutil (CPU, RAM, disco, procesos)
- Contadores de rendimiento PDH (uso de GPU por motor, igual que el Administrador
  de tareas; tiempo activo del disco; zonas térmicas ACPI)
- DXGI (nombres y memoria de los adaptadores gráficos)
- NVML (temperatura y uso de GPUs NVIDIA)

Si una métrica no está disponible en el equipo, el valor es None y la interfaz
muestra "No disponible": nunca se inventa un dato.
"""
from app.core.monitor.models import (  # noqa: F401
    CpuStats,
    DiskStats,
    GpuProcUsage,
    GpuStats,
    HealthIssue,
    MemoryStats,
    ProcessInfo,
    Snapshot,
    Temperature,
)
