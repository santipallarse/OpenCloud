"""Puntos de restauración de Windows (Restaurar sistema).

Es la red de seguridad de último recurso, independiente de la aplicación: si
algo fuera muy mal, Windows puede volver a un punto anterior desde
"Recuperación", incluso sin que esta aplicación arranque.

Limitaciones reales (se informan al usuario, no se ocultan):
- Requiere permisos de administrador.
- La "Protección del sistema" debe estar activada en la unidad C:.
- Por defecto Windows solo crea un punto cada 24 h; si ya hay uno reciente,
  la llamada "tiene éxito" pero no crea otro. Lo detectamos comparando la lista.
- Esta aplicación NO cambia la configuración de Restaurar sistema.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

APPLICATION_INSTALL = 0
MODIFY_SETTINGS = 12
BEGIN_SYSTEM_CHANGE = 100
ERROR_SERVICE_DISABLED = 1058
WBEM_E_ACCESS_DENIED = -2147217405

TYPE_NAMES = {0: "Instalación de aplicación", 1: "Desinstalación de aplicación", 10: "Instalación de controlador",
              12: "Cambio de configuración", 13: "Cancelado", 7: "Punto del sistema"}


class RestorePointError(Exception):
    pass


class RestoreAdminRequired(RestorePointError):
    pass


@dataclass(frozen=True)
class RestorePoint:
    sequence: int
    description: str
    created: datetime | None
    kind: str


@dataclass(frozen=True)
class RestorePointResult:
    created: bool
    message: str
    point: RestorePoint | None = None


def _parse_wmi_time(s: str | None) -> datetime | None:
    # Formato CIM: yyyymmddHHMMSS.ffffff+UUU (UUU = minutos respecto a UTC)
    if not s:
        return None
    try:
        base = datetime.strptime(s[:14], "%Y%m%d%H%M%S")
        offset = int(s[21:25]) if len(s) >= 25 else 0
        return (base - timedelta(minutes=offset)).replace(tzinfo=timezone.utc).astimezone()
    except (ValueError, IndexError):
        return None


def _connect():
    import pythoncom
    import wmi

    pythoncom.CoInitialize()  # cada hilo necesita inicializar COM
    return wmi.WMI(namespace="root/default")


def _is_access_denied(exc: Exception) -> bool:
    com = getattr(exc, "com_error", None)
    code = getattr(com, "hresult", None) if com else None
    return code == WBEM_E_ACCESS_DENIED or "0x80041003" in str(exc) or "access_denied" in type(exc).__name__.lower()


def list_points() -> list[RestorePoint]:
    try:
        conn = _connect()
        points = conn.SystemRestore()
    except Exception as exc:
        if _is_access_denied(exc):
            raise RestoreAdminRequired("Ver los puntos de restauración requiere permisos de administrador.") from exc
        raise RestorePointError(f"No se pudieron leer los puntos de restauración: {exc}") from exc
    out = [
        RestorePoint(
            sequence=int(p.SequenceNumber),
            description=str(p.Description or ""),
            created=_parse_wmi_time(p.CreationTime),
            kind=TYPE_NAMES.get(int(p.RestorePointType or 0), "Otro"),
        )
        for p in points
    ]
    return sorted(out, key=lambda p: p.sequence, reverse=True)


def create(description: str) -> RestorePointResult:
    """Crea un punto de restauración y comprueba de verdad si se creó."""
    desc = f"Optimizador PC - {description}"[:64]
    try:
        before = {p.sequence for p in list_points()}
    except RestoreAdminRequired:
        raise RestoreAdminRequired("Crear un punto de restauración requiere permisos de administrador.") from None

    try:
        conn = _connect()
        result = conn.SystemRestore.CreateRestorePoint(desc, MODIFY_SETTINGS, BEGIN_SYSTEM_CHANGE)
        code = int(result[0]) if isinstance(result, (tuple, list)) else int(result)
    except Exception as exc:
        if _is_access_denied(exc):
            raise RestoreAdminRequired("Crear un punto de restauración requiere permisos de administrador.") from exc
        raise RestorePointError(f"Windows no pudo crear el punto de restauración: {exc}") from exc

    if code == ERROR_SERVICE_DISABLED:
        return RestorePointResult(False, "La Protección del sistema está desactivada en la unidad C:. "
                                         "Actívala en Panel de control › Sistema › Protección del sistema "
                                         "si quieres usar puntos de restauración.")
    if code != 0:
        return RestorePointResult(False, f"Windows rechazó crear el punto de restauración (código {code}).")

    after = list_points()
    new = [p for p in after if p.sequence not in before]
    if new:
        log.info("Punto de restauración creado: %s", new[0])
        return RestorePointResult(True, f"Punto de restauración creado: «{new[0].description}».", new[0])

    latest = after[0] if after else None
    if latest and latest.created and datetime.now().astimezone() - latest.created < timedelta(hours=24):
        return RestorePointResult(
            False,
            "Windows no creó uno nuevo porque ya existe un punto de restauración de las últimas 24 horas "
            f"(«{latest.description}», {latest.created:%d/%m/%Y %H:%M}). Ese punto sigue disponible.",
            latest,
        )
    return RestorePointResult(False, "Windows aceptó la petición pero no aparece ningún punto nuevo. "
                                     "Comprueba que la Protección del sistema esté activada en C:.")
