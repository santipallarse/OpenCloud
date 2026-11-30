"""Ajustes de gaming seguros y reversibles.

Cada ajuste:
- explica qué hace y qué puede aportar (sin prometer FPS),
- sabe si ya está aplicado en este equipo,
- indica si es «durante la partida» (se aplica al empezar y se revierte al terminar)
  o «permanente» (se aplica una vez y queda en el Historial para deshacerlo),
- genera acciones que pasan por la capa de seguridad.

Ninguno desactiva protecciones de Windows ni toca el proceso del juego.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass

from app.core.gaming import power
from app.core.gaming.library import Game
from app.core.safety.actions import Action
from app.core.safety.registry import RegistryValueAction, read_value

SESSION = "session"
PERSISTENT = "persistent"

GAMEBAR_KEY = r"Software\Microsoft\GameBar"
GAMECONFIG_KEY = r"System\GameConfigStore"
GAMEDVR_KEY = r"Software\Microsoft\Windows\CurrentVersion\GameDVR"
GPU_PREF_KEY = r"Software\Microsoft\DirectX\UserGpuPreferences"
HAGS_KEY = r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers"


@dataclass
class TweakState:
    applied: bool | None        # None = no se puede saber
    available: bool
    reason: str = ""            # por qué no está disponible / detalle del estado


@dataclass
class Tweak:
    id: str
    name: str
    description: str
    benefit: str
    scope: str
    requires_admin: bool = False
    requires_reboot: bool = False
    default_on: bool = True
    state: Callable[[Game | None, dict], TweakState] = lambda g, ctx: TweakState(None, False)
    build: Callable[[Game | None, dict], list[Action]] = lambda g, ctx: []


def _reg_is(root: str, key: str, name: str, value) -> bool | None:
    st = read_value(root, key, name)
    if not st.get("exists"):
        return None
    return st.get("data") == value


# --------------------------------------------------------------- energía
def _power_state(game, ctx) -> TweakState:
    try:
        plans = power.list_plans()
        active = power.active_plan()
    except Exception as exc:
        return TweakState(None, False, f"No se pudo leer el plan de energía: {exc}")
    best = power.best_high_performance(plans)
    current = next((p for p in plans if p.guid == active), None)
    if current and current.is_high_performance:
        return TweakState(True, True, f"Ya está activo «{current.name}».")
    if best is None:
        return TweakState(False, False, "No hay ningún plan de alto rendimiento en este equipo.")
    note = " Estás usando la batería: consumirá bastante más." if power.on_battery() else ""
    return TweakState(False, True, f"Se cambiará de «{current.name if current else '?'}» a «{best.name}».{note}")


def _power_build(game, ctx) -> list[Action]:
    best = power.best_high_performance()
    active = power.active_plan()
    if best is None or (active and next((p for p in power.list_plans() if p.guid == active and p.is_high_performance), None)):
        return []
    return [power.PowerPlanAction(best.guid, best.name)]


# -------------------------------------------------------------- Modo juego
def _game_mode_state(game, ctx) -> TweakState:
    on = _reg_is("HKCU", GAMEBAR_KEY, "AutoGameModeEnabled", 1)
    # Sin valor = Windows lo trata como activado por defecto
    return TweakState(on is not False, True,
                      "Activado." if on is not False else "Está desactivado en Configuración › Juegos.")


def _game_mode_build(game, ctx) -> list[Action]:
    if _reg_is("HKCU", GAMEBAR_KEY, "AutoGameModeEnabled", 1):
        return []
    return [RegistryValueAction("HKCU", GAMEBAR_KEY, "AutoGameModeEnabled", "REG_DWORD", 1,
                                title="Activar el Modo juego de Windows", category="Gaming",
                                description="Windows da prioridad al juego y evita instalar actualizaciones o "
                                            "mostrar notificaciones de reinicio mientras juegas.",
                                benefit="Menos interrupciones y tareas de fondo durante la partida.")]


# ------------------------------------------------- grabación en segundo plano
def _dvr_state(game, ctx) -> TweakState:
    a = _reg_is("HKCU", GAMECONFIG_KEY, "GameDVR_Enabled", 0)
    b = _reg_is("HKCU", GAMEDVR_KEY, "AppCaptureEnabled", 0)
    off = bool(a) and b is not False
    return TweakState(off, True, "Ya está desactivada." if off else
                      "La Xbox Game Bar puede estar grabando los últimos minutos de juego en segundo plano.")


def _dvr_build(game, ctx) -> list[Action]:
    acts: list[Action] = []
    common = dict(category="Gaming", benefit="Evita que la grabación continua consuma gráfica y disco durante el juego.",
                  description="Desactiva la grabación en segundo plano de la Xbox Game Bar. Puedes seguir "
                              "grabando o haciendo capturas a mano con Win+Alt+R / Win+Alt+ImprPant.")
    if not _reg_is("HKCU", GAMECONFIG_KEY, "GameDVR_Enabled", 0):
        acts.append(RegistryValueAction("HKCU", GAMECONFIG_KEY, "GameDVR_Enabled", "REG_DWORD", 0,
                                        title="Desactivar la grabación en segundo plano (Game DVR)", **common))
    if _reg_is("HKCU", GAMEDVR_KEY, "AppCaptureEnabled", 0) is False:
        acts.append(RegistryValueAction("HKCU", GAMEDVR_KEY, "AppCaptureEnabled", "REG_DWORD", 0,
                                        title="Desactivar la captura de aplicaciones de la Game Bar", **common))
    return acts


# --------------------------------------------------- gráfica dedicada (portátiles)
def _gpu_pref_state(game, ctx) -> TweakState:
    gpus = ctx.get("gpus") or []
    if not (any(g.integrated for g in gpus) and any(not g.integrated for g in gpus)):
        return TweakState(None, False, "Solo útil en equipos con gráfica integrada y dedicada.")
    if game is None or not game.exe:
        return TweakState(None, False, "Hace falta saber el ejecutable del juego (añádelo a mano o juega una vez).")
    st = read_value("HKCU", GPU_PREF_KEY, game.exe)
    val = str(st.get("data", "")) if st.get("exists") else ""
    if "GpuPreference=2" in val:
        return TweakState(True, True, "Ya usa la gráfica dedicada.")
    return TweakState(False, True, "Windows decide qué gráfica usar; se fijará la dedicada para este juego.")


def _gpu_pref_build(game, ctx) -> list[Action]:
    st = _gpu_pref_state(game, ctx)
    if not st.available or st.applied:
        return []
    dgpu = next((g.name for g in ctx.get("gpus") or [] if not g.integrated), "la gráfica dedicada")
    return [RegistryValueAction("HKCU", GPU_PREF_KEY, game.exe, "REG_SZ", "GpuPreference=2;",
                                title=f"Usar {dgpu} para {game.name}", category="Gaming",
                                description="Es el mismo ajuste que Configuración › Pantalla › Gráficos › "
                                            "Alto rendimiento para esta aplicación.",
                                benefit="Evita que el juego arranque por error en la gráfica integrada, mucho más lenta.")]


# ------------------------------------- programación de GPU por hardware (HAGS)
def _hags_state(game, ctx) -> TweakState:
    v = read_value("HKLM", HAGS_KEY, "HwSchMode")
    if not v.get("exists"):
        return TweakState(None, False, "La gráfica o el controlador no ofrecen esta opción.")
    on = v.get("data") == 2
    return TweakState(on, True, "Ya está activada." if on else "Está desactivada.")


def _hags_build(game, ctx) -> list[Action]:
    st = _hags_state(game, ctx)
    if not st.available or st.applied:
        return []
    return [RegistryValueAction("HKLM", HAGS_KEY, "HwSchMode", "REG_DWORD", 2, requires_reboot=True,
                                title="Activar la programación de GPU acelerada por hardware", category="Gaming",
                                description="La gráfica gestiona su propia memoria y cola de trabajo. El efecto "
                                            "depende del juego y del controlador: compáralo con una partida grabada.",
                                benefit="Puede reducir la latencia y la carga del procesador en algunos juegos.")]


# ------------------------------------------- prioridad de programas de fondo
def _bg_priority_state(game, ctx) -> TweakState:
    n = len(ctx.get("background_candidates") or [])
    return TweakState(False, True, f"Se aplicará a {n} programa(s) en segundo plano al empezar la sesión."
                      if n else "Ahora no hay programas en segundo plano a los que aplicarlo.")


def _bg_priority_build(game, ctx) -> list[Action]:
    from app.core.processes.priority import ProcessPriorityAction

    return [ProcessPriorityAction(p.pid, p.create_time, p.name) for p in ctx.get("background_candidates") or []]


TWEAKS: list[Tweak] = [
    Tweak("power_plan", "Plan de energía de alto rendimiento",
          "Mientras juegas, usa un plan de energía de alto rendimiento y al terminar vuelve al que tenías.",
          "Evita que el procesador baje la frecuencia para ahorrar en mitad de la partida.",
          SESSION, state=_power_state, build=_power_build),
    Tweak("bg_priority", "Bajar la prioridad de los programas en segundo plano",
          "Durante la partida, los programas sin ventana (lanzadores, chat, actualizadores…) ceden el procesador "
          "al juego. No se cierran. Al terminar recuperan su prioridad.",
          "Menos competencia por el procesador cuando el juego lo necesita.",
          SESSION, state=_bg_priority_state, build=_bg_priority_build),
    Tweak("game_mode", "Modo juego de Windows",
          "Función oficial de Windows que prioriza el juego y pospone actualizaciones y avisos de reinicio.",
          "Menos interrupciones durante la partida.", PERSISTENT, state=_game_mode_state, build=_game_mode_build),
    Tweak("game_dvr", "Desactivar la grabación en segundo plano",
          "La Xbox Game Bar puede grabar continuamente los últimos minutos para guardarlos si se lo pides.",
          "Libera gráfica y disco que usa esa grabación continua.", PERSISTENT, state=_dvr_state, build=_dvr_build),
    Tweak("gpu_pref", "Usar siempre la gráfica dedicada para este juego",
          "En portátiles con dos gráficas, fija la dedicada para este juego en concreto.",
          "Evita jugar por error con la gráfica integrada.", PERSISTENT, state=_gpu_pref_state, build=_gpu_pref_build),
    Tweak("hags", "Programación de GPU acelerada por hardware",
          "Opción de Windows para gráficas compatibles. Necesita reiniciar.",
          "Puede reducir latencia; el efecto varía según el juego.", PERSISTENT, requires_admin=True,
          requires_reboot=True, default_on=False, state=_hags_state, build=_hags_build),
]


def by_id(tid: str) -> Tweak | None:
    return next((t for t in TWEAKS if t.id == tid), None)


def background_candidates(processes, groups, game_pids: set[int]) -> list:
    """Procesos de programas en segundo plano (sin ventana, cerrables) excluyendo el juego."""
    from app.core.processes.inventory import KIND_BACKGROUND

    keys = {k for g in groups if g.kind == KIND_BACKGROUND and g.closable for k in g.app.keys}
    me = os.getpid()
    return [p for p in processes if p.name.lower() in keys and p.pid not in game_pids and p.pid != me]
