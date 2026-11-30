"""Tweaks de FPS y de red que se aplican de una vez.

Criterios para entrar en esta lista:
- es un ajuste documentado de Windows (no «trucos» de foros sin efecto o dañinos),
- se puede deshacer exactamente desde el Historial (cada valor anterior queda guardado),
- no desactiva protecciones (Defender, firewall, actualizaciones, UAC, VBS…).

Cada tweak dice con honestidad qué puede aportar: muchos solo se notan en ciertos
juegos o equipos. La forma de saberlo es medir con Modo Gaming › grabar partida.
"""
from __future__ import annotations

import logging
import sys
import winreg
from collections.abc import Callable
from dataclasses import dataclass, field

from app.core.gaming import power
from app.core.safety.actions import Action
from app.core.safety.registry import RegistryValueAction, read_value

log = logging.getLogger(__name__)

FPS = "fps"
NET = "net"
GROUP_NAMES = {FPS: "FPS y respuesta", NET: "Red y latencia"}
CAT_FPS = "Tweaks · FPS"
CAT_NET = "Tweaks · Red"
CATEGORIES = (CAT_FPS, CAT_NET)

GAMEBAR_KEY = r"Software\Microsoft\GameBar"
GAMECONFIG_KEY = r"System\GameConfigStore"
GAMEDVR_KEY = r"Software\Microsoft\Windows\CurrentVersion\GameDVR"
DX_KEY = r"Software\Microsoft\DirectX\UserGpuPreferences"
DX_VALUE = "DirectXUserGlobalSettings"
HAGS_KEY = r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers"
PERSONALIZE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
MM_KEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile"
MM_GAMES = MM_KEY + r"\Tasks\Games"
TCPIP_IFACES = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
DO_KEY = r"S-1-5-20\Software\Microsoft\Windows\CurrentVersion\DeliveryOptimization\Settings"
THROTTLING_OFF = 0xFFFFFFFF


@dataclass
class TweakState:
    applied: bool | None          # None = no se puede saber
    available: bool = True
    detail: str = ""


@dataclass
class Tweak:
    id: str
    group: str
    name: str
    description: str
    benefit: str
    requires_admin: bool = False
    requires_reboot: bool = False
    default_on: bool = True
    state: Callable[[], TweakState] = field(default=lambda: TweakState(None, False))
    build: Callable[[], list[Action]] = field(default=lambda: [])


# ---------------------------------------------------------------- utilidades
def _read(root: str, key: str, name: str) -> dict:
    try:
        return read_value(root, key, name)
    except OSError as exc:   # p. ej. sin permiso para leer HKU\S-1-5-20
        return {"exists": False, "error": str(exc)}


def _data(root: str, key: str, name: str, default=None):
    st = _read(root, key, name)
    return st.get("data") if st.get("exists") else default


def _reg(root, key, name, type_, data, title, description, benefit, category, reboot=False) -> RegistryValueAction:
    return RegistryValueAction(root, key, name, type_, data, title=title, description=description, benefit=benefit,
                               category=category, requires_reboot=reboot)


def _windows_build() -> int:
    return sys.getwindowsversion().build


# ------------------------------------------------------------- plan de energía
def _power_state() -> TweakState:
    try:
        plans = power.list_plans()
        active = power.active_plan()
    except Exception as exc:
        return TweakState(None, False, f"No se pudo leer el plan de energía: {exc}")
    current = next((p for p in plans if p.guid == active), None)
    if current and current.is_high_performance:
        return TweakState(True, True, f"Activo: «{current.name}».")
    best = power.best_high_performance(plans)
    if best is None:
        return TweakState(False, False, "No hay ningún plan de alto rendimiento en este equipo.")
    note = " Ahora mismo usas la batería." if power.on_battery() else ""
    return TweakState(False, True, f"Ahora: «{current.name if current else '?'}» → «{best.name}».{note}")


def _power_build() -> list[Action]:
    if _power_state().applied is not False:
        return []
    best = power.best_high_performance()
    if best is None:
        return []
    a = power.PowerPlanAction(best.guid, best.name)
    a.category = CAT_FPS
    return [a]


# -------------------------------------------------------------- Modo juego
def _game_mode_state() -> TweakState:
    v = _data("HKCU", GAMEBAR_KEY, "AutoGameModeEnabled")
    return TweakState(v != 0, True, "Activado." if v != 0 else "Está desactivado.")


def _game_mode_build() -> list[Action]:
    if _data("HKCU", GAMEBAR_KEY, "AutoGameModeEnabled") == 1:
        return []
    return [_reg("HKCU", GAMEBAR_KEY, "AutoGameModeEnabled", "REG_DWORD", 1, "Activar el Modo juego de Windows",
                 "Windows da prioridad al juego y evita instalar actualizaciones o avisar de reinicios mientras juegas.",
                 "Menos interrupciones y tareas de fondo durante la partida.", CAT_FPS)]


# -------------------------------------------------- grabación en segundo plano
def _dvr_state() -> TweakState:
    a = _data("HKCU", GAMECONFIG_KEY, "GameDVR_Enabled")
    b = _data("HKCU", GAMEDVR_KEY, "AppCaptureEnabled")
    off = a == 0 and b != 1
    return TweakState(off, True, "Desactivada." if off else "La Game Bar puede estar grabando en segundo plano.")


def _dvr_build() -> list[Action]:
    acts: list[Action] = []
    desc = ("Desactiva la grabación continua de la Xbox Game Bar. Puedes seguir grabando o haciendo capturas a mano "
            "(Win+Alt+R / Win+Alt+ImprPant).")
    ben = "Libera gráfica y disco que usa esa grabación continua."
    if _data("HKCU", GAMECONFIG_KEY, "GameDVR_Enabled") != 0:
        acts.append(_reg("HKCU", GAMECONFIG_KEY, "GameDVR_Enabled", "REG_DWORD", 0,
                         "Desactivar la grabación en segundo plano (Game DVR)", desc, ben, CAT_FPS))
    if _data("HKCU", GAMEDVR_KEY, "AppCaptureEnabled") == 1:
        acts.append(_reg("HKCU", GAMEDVR_KEY, "AppCaptureEnabled", "REG_DWORD", 0,
                         "Desactivar la captura de aplicaciones de la Game Bar", desc, ben, CAT_FPS))
    return acts


# ------------------------------------- optimizaciones para juegos en ventana
def parse_dx_settings(text: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (text or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip():
                out[k.strip()] = v.strip()
    return out


def format_dx_settings(values: dict[str, str]) -> str:
    return "".join(f"{k}={v};" for k, v in values.items())


def _windowed_state() -> TweakState:
    if _windows_build() < 22000:
        return TweakState(None, False, "Solo existe en Windows 11.")
    on = parse_dx_settings(_data("HKCU", DX_KEY, DX_VALUE, "")).get("SwapEffectUpgradeEnable") == "1"
    return TweakState(on, True, "Activadas." if on else "Desactivadas.")


def _windowed_build() -> list[Action]:
    st = _windowed_state()
    if not st.available or st.applied:
        return []
    values = parse_dx_settings(_data("HKCU", DX_KEY, DX_VALUE, ""))
    values["SwapEffectUpgradeEnable"] = "1"   # se conservan los demás ajustes que ya hubiera
    return [_reg("HKCU", DX_KEY, DX_VALUE, "REG_SZ", format_dx_settings(values),
                 "Activar las optimizaciones para juegos en ventana",
                 "Ajuste de Windows 11 (Configuración › Pantalla › Gráficos) que hace que los juegos DirectX 10/11 en "
                 "ventana o «sin bordes» se presenten como en pantalla completa.",
                 "Menor latencia en juegos en modo ventana o sin bordes.", CAT_FPS)]


# ------------------------------------------------------------------ HAGS
def _hags_state() -> TweakState:
    v = _read("HKLM", HAGS_KEY, "HwSchMode")
    if not v.get("exists"):
        return TweakState(None, False, "La gráfica o el controlador no ofrecen esta opción.")
    return TweakState(v.get("data") == 2, True, "Activada." if v.get("data") == 2 else "Desactivada.")


def _hags_build() -> list[Action]:
    st = _hags_state()
    if not st.available or st.applied:
        return []
    return [_reg("HKLM", HAGS_KEY, "HwSchMode", "REG_DWORD", 2,
                 "Activar la programación de GPU acelerada por hardware",
                 "La gráfica gestiona su propia memoria y cola de trabajo. El efecto depende del juego y del "
                 "controlador.", "Puede reducir la latencia y la carga del procesador.", CAT_FPS, reboot=True)]


# ------------------------------------------------------ prioridad multimedia
MM_TARGETS = [  # (clave, valor, tipo, deseado)
    (MM_KEY, "SystemResponsiveness", "REG_DWORD", 10),
    (MM_GAMES, "GPU Priority", "REG_DWORD", 8),
    (MM_GAMES, "Priority", "REG_DWORD", 6),
    (MM_GAMES, "Scheduling Category", "REG_SZ", "High"),
    (MM_GAMES, "SFIO Priority", "REG_SZ", "High"),
]


def _mm_ok(key: str, name: str, desired) -> bool:
    cur = _data("HKLM", key, name)
    if name == "SystemResponsiveness":
        return isinstance(cur, int) and cur <= desired   # un valor menor ya reserva aún menos
    return cur == desired


def _mm_state() -> TweakState:
    missing = [n for k, n, _, d in MM_TARGETS if not _mm_ok(k, n, d)]
    return TweakState(not missing, True, "Aplicada." if not missing else f"Pendiente: {', '.join(missing)}.")


def _mm_build() -> list[Action]:
    return [_reg("HKLM", k, n, t, d, f"Prioridad multimedia para juegos: {n} = {d}",
                 "Ajusta el planificador multimedia de Windows (MMCSS) para que reserve menos procesador a tareas "
                 "de fondo y dé más prioridad a la categoría «Games».",
                 "Solo se nota en juegos que usan esa categoría de Windows; no empeora los demás.", CAT_FPS, reboot=True)
            for k, n, t, d in MM_TARGETS if not _mm_ok(k, n, d)]


# ------------------------------------------------------------ transparencias
def _transp_state() -> TweakState:
    off = _data("HKCU", PERSONALIZE, "EnableTransparency") == 0
    return TweakState(off, True, "Desactivadas." if off else "Activadas.")


def _transp_build() -> list[Action]:
    if _transp_state().applied:
        return []
    return [_reg("HKCU", PERSONALIZE, "EnableTransparency", "REG_DWORD", 0, "Desactivar las transparencias",
                 "Quita el efecto translúcido de la barra de tareas, el menú Inicio y algunas ventanas.",
                 "Ahorro pequeño de gráfica, más notable con gráfica integrada.", CAT_FPS)]


# --------------------------------------------------------------------- ratón
def _mouse_state() -> TweakState:
    from app.core.tweaks.mouse import acceleration_on

    try:
        on = acceleration_on()
    except OSError as exc:
        return TweakState(None, False, str(exc))
    return TweakState(not on, True, "Sin aceleración." if not on else "«Mejorar la precisión del puntero» activado.")


def _mouse_build() -> list[Action]:
    from app.core.tweaks.mouse import MouseAccelerationAction

    return [] if _mouse_state().applied is not False else [MouseAccelerationAction(False)]


# ----------------------------------------------------- limitación de red (MMCSS)
def _throttle_state() -> TweakState:
    v = _data("HKLM", MM_KEY, "NetworkThrottlingIndex")
    off = v == THROTTLING_OFF
    return TweakState(off, True, "Desactivada." if off else f"Activa (valor {v if v is not None else 'por defecto'}).")


def _throttle_build() -> list[Action]:
    if _throttle_state().applied:
        return []
    return [_reg("HKLM", MM_KEY, "NetworkThrottlingIndex", "REG_DWORD", THROTTLING_OFF,
                 "Quitar la limitación de red durante la reproducción multimedia",
                 "Windows limita los paquetes de red que procesa mientras suena audio o vídeo (por ejemplo música "
                 "o Discord de fondo).", "Evita esa limitación mientras juegas con audio de fondo.", CAT_NET, reboot=True)]


# ------------------------------------------------------- Nagle (TCP sin retardo)
def active_interfaces() -> list[str]:
    """GUID de las interfaces de red con dirección IPv4 asignada."""
    out = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, TCPIP_IFACES) as k:
            i = 0
            while True:
                try:
                    guid = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                sub = f"{TCPIP_IFACES}\\{guid}"
                dhcp = _data("HKLM", sub, "DhcpIPAddress", "")
                static = _data("HKLM", sub, "IPAddress", []) or []
                ips = [dhcp] + (static if isinstance(static, list) else [static])
                if any(ip and ip != "0.0.0.0" for ip in ips):
                    out.append(guid)
    except OSError as exc:
        log.warning("No se pudieron leer las interfaces de red: %s", exc)
    return out


def _nagle_pending() -> list[tuple[str, str]]:
    return [(g, n) for g in active_interfaces() for n in ("TcpAckFrequency", "TCPNoDelay")
            if _data("HKLM", f"{TCPIP_IFACES}\\{g}", n) != 1]


def _nagle_state() -> TweakState:
    ifaces = active_interfaces()
    if not ifaces:
        return TweakState(None, False, "No hay ninguna conexión de red activa.")
    pend = _nagle_pending()
    return TweakState(not pend, True, f"{len(ifaces)} conexión(es) activa(s)" + (", ya aplicado." if not pend else "."))


def _nagle_build() -> list[Action]:
    return [_reg("HKLM", f"{TCPIP_IFACES}\\{g}", n, "REG_DWORD", 1,
                 f"Enviar sin retardo por TCP ({n}) en la conexión {g[:9]}…}}",
                 "Desactiva el algoritmo de Nagle y el retraso de confirmaciones en la conexión de red activa: los "
                 "paquetes pequeños salen al momento en vez de agruparse.",
                 "Menos latencia en juegos que usan TCP (la mayoría de shooters, Fortnite incluido, usan UDP y no "
                 "cambian).", CAT_NET, reboot=True)
            for g, n in _nagle_pending()]


# ------------------------------------------- Optimización de distribución (P2P)
def _do_state() -> TweakState:
    st = _read("HKU", DO_KEY, "DownloadMode")
    if "error" in st:
        return TweakState(None, True, "Hace falta abrir como administrador para comprobarlo.")
    v = st.get("data") if st.get("exists") else None
    off = v == 0
    return TweakState(off, True, "Desactivada." if off else "Windows puede subir actualizaciones a otros equipos.")


def _do_build() -> list[Action]:
    if _do_state().applied:
        return []
    return [_reg("HKU", DO_KEY, "DownloadMode", "REG_DWORD", 0,
                 "No compartir actualizaciones con otros equipos",
                 "Es el ajuste «Permitir descargas de otros equipos» de Windows Update › Opciones avanzadas › "
                 "Optimización de distribución. Las actualizaciones se siguen descargando de Microsoft con normalidad.",
                 "Tu conexión no se usa para enviar actualizaciones a otros equipos mientras juegas.", CAT_NET)]


TWEAKS: list[Tweak] = [
    Tweak("game_mode", FPS, "Modo juego de Windows",
          "Función oficial de Windows que prioriza el juego y pospone actualizaciones y avisos de reinicio.",
          "Menos interrupciones durante la partida.", state=_game_mode_state, build=_game_mode_build),
    Tweak("game_dvr", FPS, "Sin grabación en segundo plano",
          "La Xbox Game Bar puede grabar continuamente los últimos minutos de juego.",
          "Libera gráfica y disco.", state=_dvr_state, build=_dvr_build),
    Tweak("windowed", FPS, "Optimizaciones para juegos en ventana",
          "Juegos DirectX 10/11 en ventana o sin bordes se presentan como en pantalla completa (Windows 11).",
          "Menor latencia en modo ventana o sin bordes.", state=_windowed_state, build=_windowed_build),
    Tweak("hags", FPS, "Programación de GPU por hardware",
          "Opción de Windows para gráficas compatibles. Necesita reiniciar.",
          "Puede reducir la latencia; el efecto varía según el juego.", requires_admin=True, requires_reboot=True,
          state=_hags_state, build=_hags_build),
    Tweak("mmcss", FPS, "Prioridad multimedia para juegos",
          "Ajusta cuánto procesador reserva Windows a tareas de fondo y la prioridad de la categoría «Games».",
          "Efecto pequeño: solo en juegos que usan esa categoría.", requires_admin=True, requires_reboot=True,
          state=_mm_state, build=_mm_build),
    Tweak("transparency", FPS, "Sin transparencias",
          "Quita el efecto translúcido de la barra de tareas y el menú Inicio.",
          "Ahorro pequeño de gráfica.", state=_transp_state, build=_transp_build),
    Tweak("mouse", FPS, "Sin aceleración del ratón",
          "Desactiva «Mejorar la precisión del puntero».",
          "Puntería más constante (no cambia los FPS).", state=_mouse_state, build=_mouse_build),
    Tweak("power_plan", FPS, "Plan de energía de alto rendimiento (siempre)",
          "Deja activo un plan de alto rendimiento de forma permanente. El Modo Gaming ya lo activa solo mientras "
          "juegas, que gasta menos batería.",
          "El procesador no baja la frecuencia para ahorrar.", default_on=False, state=_power_state,
          build=_power_build),
    Tweak("net_throttle", NET, "Sin limitación de red con audio de fondo",
          "Windows limita los paquetes de red mientras se reproduce audio o vídeo.",
          "Útil si juegas con música o Discord de fondo.", requires_admin=True, requires_reboot=True,
          state=_throttle_state, build=_throttle_build),
    Tweak("nagle", NET, "TCP sin retardo (Nagle)",
          "Los paquetes pequeños de la conexión activa salen al momento en vez de agruparse.",
          "Solo afecta a juegos que usan TCP; los que usan UDP (como Fortnite) no cambian.",
          requires_admin=True, requires_reboot=True, state=_nagle_state, build=_nagle_build),
    Tweak("delivery_opt", NET, "No compartir actualizaciones (P2P)",
          "Windows no usa tu conexión para enviar actualizaciones a otros equipos.",
          "Libera subida de internet mientras juegas.", requires_admin=True, state=_do_state, build=_do_build),
]


def by_id(tid: str) -> Tweak | None:
    return next((t for t in TWEAKS if t.id == tid), None)


def safe_state(t: Tweak) -> TweakState:
    try:
        return t.state()
    except Exception as exc:  # un tweak que no se puede leer no debe romper la página
        log.warning("Estado del tweak %s: %s", t.id, exc)
        return TweakState(None, False, f"No se pudo comprobar: {exc}")


def build_actions(ids, admin: bool) -> tuple[list[Action], list[Tweak]]:
    """Acciones para los tweaks elegidos que aún no están aplicados.

    Devuelve (acciones, tweaks omitidos por falta de permisos de administrador).
    """
    actions: list[Action] = []
    skipped: list[Tweak] = []
    for tid in ids:
        t = by_id(tid)
        if t is None:
            continue
        st = safe_state(t)
        if not st.available and st.applied is None or st.applied:
            continue
        if t.requires_admin and not admin:
            skipped.append(t)
            continue
        try:
            actions.extend(t.build())
        except Exception as exc:
            log.warning("No se pudo preparar el tweak %s: %s", t.id, exc)
    return actions, skipped
