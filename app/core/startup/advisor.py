"""Clasificación de cada entrada de inicio y su recomendación.

Las reglas son conservadoras: ante la duda, se dice «opcional» y se explica, en
vez de recomendar desactivar algo que pueda ser necesario (audio, touchpad,
seguridad).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

from app.core.memory.apps import BROWSERS, KNOWN_BACKGROUND
from app.core.startup.actions import _is_never_disable
from app.core.startup.entries import SRC_STORE, StartupEntry

# Niveles
KEEP = "keep"                  # mantener activo
ENABLE = "enable"              # está desactivado y conviene activarlo
DISABLE = "disable"            # se recomienda desactivar
OPTIONAL = "optional"          # según el uso
BROKEN = "broken"              # el programa ya no existe

LEVEL_TEXT = {KEEP: "Mantener", ENABLE: "Conviene activar", DISABLE: "Recomendado desactivar",
              OPTIONAL: "Opcional", BROKEN: "Programa no encontrado"}

_HARDWARE = re.compile(
    r"realtek|rtkaud|rtkngui|waves|maxx|dolby|dts|nahimic|synaptics|elan|alps|touchpad|smartaudio|"
    r"conexant|igfx|intel.*graphics|amd.*(?:noise|link)|hotkey|fnkey|bluetooth|wacom|thunderbolt",
    re.IGNORECASE,
)
_SECURITY = re.compile(
    r"avast|avg|kaspersky|bitdefender|eset|norton|mcafee|malwarebytes|sophos|panda|trend ?micro|"
    r"webroot|f-secure|avira|comodo|windows defender|securityhealth",
    re.IGNORECASE,
)
_UPDATER = re.compile(r"update|updater|autoupdate|launcher.*update", re.IGNORECASE)
_LAUNCHERS = re.compile(
    r"steam|epic|gaijin|enlisted|battle\.net|ubisoft|uplay|origin|ea ?app|eadesktop|riot|rockstar|gog galaxy|"
    r"wallpaper ?engine|free download manager|utorrent|bittorrent|qbittorrent|edgeautolaunch|"
    r"spotify|discord|teams|skype|zoom|slack|telegram|whatsapp|cortana|power automate|to ?do|terminal",
    re.IGNORECASE,
)
_CLOUD = re.compile(r"onedrive|dropbox|google ?drive|googledrivefs|icloud|mega ?sync|box ?drive", re.IGNORECASE)
_OEM = re.compile(r"\bhp\b|omen|lenovo|vantage|asus|armoury|dell|acer|msi|alienware|razer|corsair|logitech",
                  re.IGNORECASE)


@dataclass(frozen=True)
class Advice:
    level: str
    reason: str

    @property
    def text(self) -> str:
        return LEVEL_TEXT[self.level]


def _haystack(e: StartupEntry) -> str:
    return " ".join(filter(None, [e.name, e.display_name, e.exe or "", e.publisher or "",
                                  e.extra.get("family", "")]))


def advise(e: StartupEntry) -> Advice:
    hay = _haystack(e)
    exe_lower = (e.exe or "").lower()
    windir = os.environ.get("WINDIR", r"C:\Windows").lower()

    # Seguridad de Windows: nunca desactivar
    if _is_never_disable(e.name, e.exe):
        if e.enabled:
            return Advice(KEEP, "Muestra el icono y los avisos de Seguridad de Windows. Esta aplicación no lo desactiva.")
        return Advice(ENABLE, "Está desactivado: Microsoft Defender sigue protegiendo, pero no verás sus avisos "
                              "(amenazas detectadas, protección desactivada…) en la bandeja. Conviene activarlo.")
    # App de Microsoft 365 llamada «Microsoft Defender» (no es el antivirus)
    if "6365217ce6eb4" in hay.lower():
        return Advice(OPTIONAL, "App de Microsoft 365 para proteger otros dispositivos. No es el antivirus de "
                                "Windows: el antivirus funciona igual aunque esté desactivada.")
    # Programa que ya no existe
    if e.file_exists is False:
        return Advice(BROKEN, "El archivo de esta entrada ya no existe (programa desinstalado). Desactivarla no tiene "
                              "ningún efecto negativo.")
    # Antivirus de terceros
    if _SECURITY.search(hay):
        return Advice(KEEP, "Software de seguridad. Mantenlo activo para que proteja desde el arranque.")
    # Controladores y hardware (audio, touchpad, teclas especiales)
    if _HARDWARE.search(hay) or (exe_lower.startswith(windir) and "driverstore" in exe_lower):
        if e.enabled:
            return Advice(KEEP, "Componente de un controlador de hardware (audio, touchpad, teclas…). "
                                "Desactivarlo puede hacer que deje de funcionar alguna función del dispositivo.")
        return Advice(ENABLE, "Componente de un controlador de hardware que está desactivado. Si notas fallos "
                              "(no detecta auriculares o micrófono, teclas de función que no responden…), actívalo.")
    exe_name = os.path.basename(exe_lower)
    # Nube antes que «segundo plano»: desactivarla sin pensar puede dejar archivos sin copia
    if _CLOUD.search(hay):
        return Advice(OPTIONAL, "Sincroniza archivos con la nube. Si lo usas para guardar copias, mantenlo; si no, "
                                "puedes desactivarlo.")
    # Lanzadores, chat, música, actualizadores: no hacen falta desde el arranque
    if (exe_name in KNOWN_BACKGROUND or exe_name in BROWSERS or _LAUNCHERS.search(hay)
            or _UPDATER.search(hay)):
        return Advice(DISABLE, "No necesita estar abierto desde el arranque: puedes abrirlo cuando lo vayas a usar. "
                               "Los actualizadores buscan actualizaciones igualmente al abrir el programa.")
    if _OEM.search(hay):
        return Advice(OPTIONAL, "Utilidad del fabricante del equipo (perfiles de energía, ventiladores, teclas…). "
                                "Si usas sus funciones, mantenla; si no, puedes desactivarla.")
    if e.source == SRC_STORE:
        return Advice(OPTIONAL, "App de la Microsoft Store que puede abrirse al iniciar sesión. Desactívala si no "
                                "necesitas que esté abierta desde el principio.")
    return Advice(OPTIONAL, "Desactívalo si no necesitas que esté abierto desde que enciendes el equipo.")
