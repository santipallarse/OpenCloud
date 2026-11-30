"""Ajustes de Fortnite (archivo GameUserSettings.ini del propio juego).

Solo se tocan las opciones de calidad estándar de Unreal Engine (las mismas del
menú Vídeo del juego) y la sincronización vertical. El cambio:
- se hace con el juego cerrado (si no, el juego lo sobrescribiría al salir),
- guarda una copia exacta del archivo y se puede deshacer desde el Historial,
- no afecta a Easy Anti-Cheat: es el archivo de ajustes que el propio juego guarda.

El «modo de renderizado Rendimiento» se recomienda activarlo desde el menú del
juego (Vídeo › Modo de renderizado): no se escribe a mano para no usar claves no
documentadas.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from app.core.safety.files import IniFileAction, read_ini

SECTION_SG = "ScalabilityGroups"
SECTION_USER = "/Script/FortniteGame.FortGameUserSettings"
OWNER_PROCESSES = ["FortniteClient-Win64-Shipping.exe", "FortniteLauncher.exe", "FortniteClient-Win64-Shipping_EAC.exe",
                   "FortniteClient-Win64-Shipping_EAC_EOS.exe"]

QUALITY = {"0": "Baja", "1": "Media", "2": "Alta", "3": "Épica", "4": "Cinemática"}


@dataclass(frozen=True)
class Setting:
    section: str
    key: str
    label: str
    why: str


SETTINGS = [
    Setting(SECTION_SG, "sg.ShadowQuality", "Sombras", "Es la opción que más gráfica consume en Fortnite."),
    Setting(SECTION_SG, "sg.EffectsQuality", "Efectos", "Explosiones, humo y partículas: picos de carga en combates."),
    Setting(SECTION_SG, "sg.PostProcessQuality", "Posprocesado", "Desenfoques y efectos de imagen; poco útiles para jugar."),
    Setting(SECTION_SG, "sg.FoliageQuality", "Vegetación", "Menos hierba también deja ver mejor a los rivales."),
    Setting(SECTION_SG, "sg.AntiAliasingQuality", "Suavizado de bordes", "Cuesta gráfica; en baja se ven bordes más duros."),
    Setting(SECTION_SG, "sg.TextureQuality", "Texturas", "Depende de la memoria de vídeo: con 4 GB, media es el máximo seguro."),
    Setting(SECTION_SG, "sg.ViewDistanceQuality", "Distancia de visión", "Afecta al procesador; media es un buen equilibrio."),
    Setting(SECTION_SG, "sg.ResolutionQuality", "Escala de resolución 3D", "Bajarla gana mucho rendimiento pero emborrona la imagen."),
    Setting(SECTION_USER, "bUseVSync", "Sincronización vertical", "Añade retraso de entrada; mejor limitar FPS en el juego."),
    Setting(SECTION_USER, "FrameRateLimit", "Límite de FPS", "Conviene fijarlo a la frecuencia de tu pantalla."),
]


def settings_path() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", "")) / "FortniteGame" / "Saved" / "Config" / "WindowsClient" / \
        "GameUserSettings.ini"


def describe(key: str, value: str | None) -> str:
    if value is None:
        return "—"
    if key.startswith("sg.") and key != "sg.ResolutionQuality":
        return QUALITY.get(value.split(".")[0], value)
    if key == "sg.ResolutionQuality":
        return f"{float(value):.0f} %" if value.replace(".", "", 1).isdigit() else value
    if key == "bUseVSync":
        return "Activada" if value.lower() == "true" else "Desactivada"
    if key == "FrameRateLimit":
        try:
            v = float(value)
            return "Sin límite" if v == 0 else f"{v:.0f} FPS"
        except ValueError:
            return value
    return value


def current(path: Path | None = None) -> dict[str, str | None]:
    path = path or settings_path()
    data = read_ini(path) if path.is_file() else {}
    return {s.key: data.get(s.section, {}).get(s.key) for s in SETTINGS}


def recommended(vram_bytes: int | None, ram_bytes: int | None) -> dict[str, str]:
    """Ajuste recomendado según el hardware (no toca resolución ni límite de FPS: son preferencia personal)."""
    low_vram = vram_bytes is not None and vram_bytes <= 4.5 * 1024 ** 3
    low_ram = ram_bytes is not None and ram_bytes <= 9 * 1024 ** 3
    rec = {
        "sg.ShadowQuality": "0",
        "sg.EffectsQuality": "0",
        "sg.PostProcessQuality": "0",
        "sg.FoliageQuality": "0",
        "sg.AntiAliasingQuality": "0",
        "sg.TextureQuality": "1" if (low_vram or low_ram) else "2",
        "sg.ViewDistanceQuality": "1" if low_ram else "2",
        "bUseVSync": "False",
    }
    return rec


def diff(cur: dict[str, str | None], rec: dict[str, str]) -> dict[str, str]:
    """Solo los valores que cambian (y nunca subir la calidad respecto a la actual)."""
    out = {}
    for k, v in rec.items():
        c = cur.get(k)
        if c is None:
            continue  # clave que el juego aún no ha escrito: no se inventa
        if k.startswith("sg."):
            try:
                if float(v) >= float(c):
                    continue
            except ValueError:
                continue
        elif c.lower() == v.lower():
            continue
        out[k] = v
    return out


def build_action(changes: dict[str, str], path: Path | None = None) -> IniFileAction:
    path = path or settings_path()
    by_section: dict[str, dict[str, str]] = {}
    for s in SETTINGS:
        if s.key in changes:
            by_section.setdefault(s.section, {})[s.key] = changes[s.key]
    labels = ", ".join(s.label.lower() for s in SETTINGS if s.key in changes)
    return IniFileAction(
        str(path), by_section, OWNER_PROCESSES,
        title="Ajustes de vídeo de Fortnite para más rendimiento",
        description=f"Cambia {labels} en el archivo de ajustes de Fortnite (lo mismo que hacerlo desde el menú "
                    "Vídeo). Para máximo rendimiento, activa además Vídeo › Modo de renderizado › Rendimiento "
                    "dentro del juego.",
        benefit="Menos carga de gráfica y memoria de vídeo. Graba una partida antes y otra después para medir "
                "la diferencia en tu equipo.",
        category="Gaming",
    )
