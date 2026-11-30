"""Servicios de Windows: lista blanca de servicios ajustables y cambio reversible del tipo de inicio.

- Solo se ofrecen cambios sobre una lista cerrada de servicios conocidos.
- Para servicios prescindibles se recomienda «Manual» (Windows los arranca si de verdad
  hacen falta). Solo la telemetría se puede deshabilitar del todo.
- Los servicios esenciales (Defender, Windows Update, firewall…) están protegidos:
  la acción se niega a tocarlos, también para «activarlos», porque su configuración
  es cosa de Windows.
- Cambiar el tipo de inicio necesita administrador y tiene efecto completo al reiniciar.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import win32service

from app.core.safety.actions import Action, PreconditionError, register
from app.core.safety.protected import check_service

log = logging.getLogger(__name__)

START_TYPES = {"auto": win32service.SERVICE_AUTO_START, "manual": win32service.SERVICE_DEMAND_START,
               "disabled": win32service.SERVICE_DISABLED}
START_NAMES = {v: k for k, v in START_TYPES.items()}
START_LABEL = {"auto": "Automático", "auto_delayed": "Automático (retrasado)", "manual": "Manual",
               "disabled": "Deshabilitado", "boot": "Arranque", "system": "Sistema"}
STATE_LABEL = {1: "Detenido", 2: "Iniciando", 3: "Deteniéndose", 4: "En ejecución", 5: "Reanudando", 6: "En pausa",
               7: "En pausa"}


@dataclass(frozen=True)
class ServiceSpec:
    name: str
    category: str
    why: str             # para qué sirve
    recommended: str     # "manual" | "disabled" | "auto"
    condition: str       # cuándo aplica la recomendación
    when_off: str = ""   # qué pasa si se deja apagado (para servicios que conviene activar)


# Lista blanca. Nada fuera de esta lista se ofrece para cambiar.
CATALOG: list[ServiceSpec] = [
    ServiceSpec("SysMain", "Rendimiento", "Precarga los programas que más usas y gestiona la compresión de memoria.",
                "auto", "Recomendado activado, sobre todo con poca RAM.",
                "Sin él, Windows no comprime la memoria: con poca RAM usa más el disco y hay más tirones."),
    ServiceSpec("DiagTrack", "Telemetría", "Envía a Microsoft datos de uso y diagnóstico.", "disabled",
                "Prescindible: no afecta a ninguna función que uses."),
    ServiceSpec("dmwappushservice", "Telemetría", "Enrutamiento de mensajes de administración de dispositivos (telemetría).",
                "disabled", "Prescindible salvo en equipos gestionados por una empresa."),
    ServiceSpec("HpTouchpointAnalyticsService", "Fabricante", "HP Insights Analytics: recopila datos de uso para HP.",
                "disabled", "Prescindible: es telemetría del fabricante."),
    ServiceSpec("MapsBroker", "Otros", "Descarga y actualiza mapas sin conexión de la app Mapas.", "manual",
                "Manual: solo arranca si usas mapas sin conexión."),
    ServiceSpec("Fax", "Otros", "Envío y recepción de fax.", "manual", "Manual: solo arranca si usas fax."),
    ServiceSpec("RetailDemo", "Otros", "Modo demostración para tiendas.", "manual", "Manual: nunca hace falta en casa."),
    ServiceSpec("wisvc", "Otros", "Programa Windows Insider (versiones de prueba).", "manual",
                "Manual: solo hace falta si participas en Insider."),
    ServiceSpec("lfsvc", "Otros", "Ubicación del equipo para apps (mapas, tiempo).", "manual",
                "Manual: arranca solo cuando una app pide la ubicación."),
    ServiceSpec("RemoteRegistry", "Otros", "Permite modificar el registro desde otro equipo de la red.", "disabled",
                "Deshabilitado: en casa no hace falta y reduce la superficie de ataque."),
    ServiceSpec("XblAuthManager", "Xbox", "Inicio de sesión de Xbox Live.", "manual",
                "Manual: arranca al abrir la app Xbox, Game Pass o un juego que lo use."),
    ServiceSpec("XblGameSave", "Xbox", "Sincroniza partidas guardadas de juegos de Xbox.", "manual",
                "Manual: arranca cuando un juego de Xbox lo necesita."),
    ServiceSpec("XboxNetApiSvc", "Xbox", "Red de Xbox Live para juegos en línea.", "manual",
                "Manual: arranca cuando un juego lo necesita."),
    ServiceSpec("XboxGipSvc", "Xbox", "Accesorios de Xbox (mandos).", "manual", "Manual: arranca al conectar un mando."),
    ServiceSpec("HPOmenCap", "Fabricante", "Servicio de OMEN Gaming Hub (perfiles de rendimiento, ventiladores, luces).",
                "manual", "Si no usas OMEN Gaming Hub, puede ser Manual; si lo usas, déjalo en Automático."),
    ServiceSpec("WerSvc", "Otros", "Informe de errores de Windows (cuando un programa se cierra solo).", "manual",
                "Manual: arranca solo cuando hay un error. Ayuda a Windows a ofrecer soluciones."),
]


@dataclass
class ServiceState:
    spec: ServiceSpec
    exists: bool
    display_name: str = ""
    start: str | None = None        # auto / auto_delayed / manual / disabled
    state: int | None = None

    @property
    def matches(self) -> bool:
        if self.start is None:
            return True
        rec = self.spec.recommended
        cur = "auto" if self.start == "auto_delayed" else self.start
        return cur == rec

    @property
    def state_label(self) -> str:
        return STATE_LABEL.get(self.state or 0, "—")


def _open(name: str, access: int):
    scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
    try:
        return win32service.OpenService(scm, name, access)
    finally:
        win32service.CloseServiceHandle(scm)


def read_start(name: str) -> str | None:
    h = _open(name, win32service.SERVICE_QUERY_CONFIG)
    try:
        start = START_NAMES.get(win32service.QueryServiceConfig(h)[1])
        if start == "auto":
            try:
                if win32service.QueryServiceConfig2(h, win32service.SERVICE_CONFIG_DELAYED_AUTO_START_INFO):
                    start = "auto_delayed"
            except Exception:
                pass
        return start
    finally:
        win32service.CloseServiceHandle(h)


def states() -> list[ServiceState]:
    out = []
    for spec in CATALOG:
        try:
            h = _open(spec.name, win32service.SERVICE_QUERY_CONFIG | win32service.SERVICE_QUERY_STATUS)
        except Exception:
            out.append(ServiceState(spec, False))
            continue
        try:
            cfg = win32service.QueryServiceConfig(h)
            st = win32service.QueryServiceStatus(h)
        finally:
            win32service.CloseServiceHandle(h)
        out.append(ServiceState(spec, True, cfg[8], read_start(spec.name), st[1]))
    return out


@register
class ServiceStartTypeAction(Action):
    action_type = "service.start_type"
    category = "Servicios"
    requires_admin = True
    requires_reboot = True

    def __init__(self, name: str, start: str, display_name: str = "", why: str = "") -> None:
        if start not in ("auto", "auto_delayed", "manual", "disabled"):
            raise ValueError(start)
        self.name, self.start, self.display_name, self.why = name, start, display_name or name, why
        self.title = f"Servicio «{self.display_name}»: inicio {START_LABEL[start].lower()}"
        self.description = (f"{why} Cambia cómo arranca el servicio; no lo desinstala. "
                            "Tiene efecto completo al reiniciar el equipo.")
        self.benefit = ("Windows recupera una función que depende de este servicio." if start.startswith("auto")
                        else "Un servicio menos ocupando memoria y arranque cuando no lo necesitas.")
        self.risk = "bajo"

    @property
    def params(self) -> dict[str, Any]:
        return {"name": self.name, "start": self.start, "display_name": self.display_name, "why": self.why}

    def check(self) -> None:
        check_service(self.name)
        if self.name not in {s.name for s in CATALOG}:
            raise PreconditionError(f"«{self.display_name}» no está en la lista de servicios ajustables.")

    def capture(self) -> str | None:
        return read_start(self.name)

    def _set(self, start: str) -> None:
        h = _open(self.name, win32service.SERVICE_CHANGE_CONFIG | win32service.SERVICE_QUERY_CONFIG)
        try:
            base = "auto" if start == "auto_delayed" else start
            win32service.ChangeServiceConfig(h, win32service.SERVICE_NO_CHANGE, START_TYPES[base],
                                             win32service.SERVICE_NO_CHANGE, None, None, 0, None, None, None, None)
            if base == "auto":
                win32service.ChangeServiceConfig2(h, win32service.SERVICE_CONFIG_DELAYED_AUTO_START_INFO,
                                                  start == "auto_delayed")
        finally:
            win32service.CloseServiceHandle(h)

    def apply(self) -> None:
        self._set(self.start)

    def verify(self) -> bool:
        return self.capture() == self.start

    def undo(self, before: str | None) -> None:
        if before in ("auto", "auto_delayed", "manual", "disabled"):
            self._set(before)

    def describe_state(self, state: Any) -> str:
        return START_LABEL.get(state, str(state))

    def preview(self) -> str:
        try:
            cur = self.describe_state(self.capture())
        except Exception:
            cur = "?"
        return f"Servicio {self.name}\n  Ahora: {cur}\n  Nuevo: {START_LABEL[self.start]}"
