"""Elementos que la aplicación NUNCA modifica, cierra ni borra.

Estas listas son deliberadamente amplias: es preferible no optimizar algo a
romper la seguridad o la estabilidad de Windows. Cualquier acción que intente
tocar algo de aquí es rechazada por SafetyManager antes de ejecutarse.
"""
from __future__ import annotations

import os
from pathlib import PureWindowsPath


class ProtectedError(PermissionError):
    """Se intentó modificar un elemento protegido."""


# ------------------------------------------------------------------ servicios
# Nombres de servicio (no nombres visibles), en minúsculas.
PROTECTED_SERVICES: dict[str, str] = {
    # Seguridad
    "windefend": "Antivirus de Microsoft Defender",
    "wdnissvc": "Inspección de red de Defender",
    "sense": "Protección contra amenazas avanzada de Defender",
    "securityhealthservice": "Seguridad de Windows",
    "wscsvc": "Centro de seguridad",
    "mpssvc": "Firewall de Windows Defender",
    "bfe": "Motor de filtrado base (firewall)",
    "samss": "Administrador de cuentas de seguridad",
    "keyiso": "Aislamiento de claves CNG",
    "vaultsvc": "Administrador de credenciales",
    "cryptsvc": "Servicios de cifrado",
    "bdesvc": "Cifrado de unidad BitLocker",
    "efs": "Sistema de cifrado de archivos",
    "appidsvc": "Identidad de aplicación",
    "wbiosrvc": "Servicio biométrico (Windows Hello)",
    "ngcsvc": "Microsoft Passport",
    "ngcctnrsvc": "Contenedor de Microsoft Passport",
    "lsm": "Administrador de sesión local",
    # Actualizaciones
    "wuauserv": "Windows Update",
    "usosvc": "Orquestador de actualizaciones",
    "waasmedicsvc": "Reparación de Windows Update",
    "bits": "Transferencia inteligente en segundo plano",
    "trustedinstaller": "Instalador de módulos de Windows",
    "dosvc": "Optimización de distribución (descarga de actualizaciones)",
    # Núcleo del sistema
    "rpcss": "Llamada a procedimiento remoto (RPC)",
    "rpceptmapper": "Asignador de extremos RPC",
    "dcomlaunch": "Iniciador de procesos DCOM",
    "brokerinfrastructure": "Infraestructura de agentes",
    "power": "Energía",
    "plugplay": "Plug and Play",
    "profsvc": "Servicio de perfil de usuario",
    "eventlog": "Registro de eventos de Windows",
    "schedule": "Programador de tareas",
    "systemeventsbroker": "Agente de eventos del sistema",
    "coremessagingregistrar": "CoreMessaging",
    "gpsvc": "Directiva de grupo",
    "winmgmt": "Instrumental de administración de Windows",
    "dhcp": "Cliente DHCP",
    "dnscache": "Cliente DNS",
    "nsi": "Interfaz de almacenamiento en red",
    "netprofm": "Servicio de lista de redes",
    "nlasvc": "Reconocimiento de ubicación de red",
    "lanmanworkstation": "Estación de trabajo",
    "audiosrv": "Audio de Windows",
    "audioendpointbuilder": "Compilador de extremo de audio",
    "themes": "Temas",
    "fontcache": "Caché de fuentes",
    "shellhwdetection": "Detección de hardware shell",
    "staterepository": "Repositorio de estado",
    "tokenbroker": "Administrador de cuentas web",
    "usermanager": "Administrador de usuarios",
    "vss": "Instantáneas de volumen (puntos de restauración)",
    "swprv": "Proveedor de instantáneas de software",
    "srservice": "Restaurar sistema",
    "wininit": "Inicio de Windows",
    "msiserver": "Windows Installer",
    "appinfo": "Información de la aplicación (UAC)",
    "camsvc": "Administrador de funcionalidades (privacidad)",
    "timebrokersvc": "Agente de hora",
    "w32time": "Hora de Windows",
    "wlansvc": "Configuración automática de WLAN",
    "netsetupsvc": "Configuración de red",
    "devicesetupmanager": "Instalación de dispositivos",
    "displayenhancementservice": "Mejora de pantalla",
}

# Prefijos de servicios de controladores críticos (no se tocan nunca)
PROTECTED_SERVICE_PREFIXES = ("nvdisplay", "amd", "intel", "wd", "mpssvc")


def is_protected_service(name: str) -> bool:
    n = name.strip().lower()
    return n in PROTECTED_SERVICES or any(n.startswith(p) for p in PROTECTED_SERVICE_PREFIXES)


# ------------------------------------------------------------------ procesos
PROTECTED_PROCESSES: frozenset[str] = frozenset({
    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe",
    "services.exe", "lsass.exe", "lsaiso.exe", "svchost.exe", "fontdrvhost.exe",
    "dwm.exe", "explorer.exe", "sihost.exe", "ctfmon.exe", "memory compression",
    "secure system", "msmpeng.exe", "nissrv.exe", "securityhealthservice.exe",
    "securityhealthsystray.exe", "smartscreen.exe", "mpdefendercoreservice.exe",
    "spoolsv.exe", "audiodg.exe", "conhost.exe", "taskhostw.exe", "runtimebroker.exe",
    "startmenuexperiencehost.exe", "shellexperiencehost.exe", "searchhost.exe",
    "textinputhost.exe", "dllhost.exe", "wudfhost.exe", "trustedinstaller.exe",
    "tiworker.exe", "wuauclt.exe", "musnotification.exe", "usocoreworker.exe",
    "memory compression", "system idle process", "wmiprvse.exe", "searchindexer.exe",
    "lsm.exe", "sgrmbroker.exe", "applicationframehost.exe", "systemsettings.exe",
    # Antitrampas de juegos: cerrarlos expulsa de la partida o bloquea la cuenta
    "easyanticheat.exe", "easyanticheat_eos.exe", "easyanticheat_eos_setup.exe",
    "beservice.exe", "beservice_x64.exe", "vgc.exe", "vgtray.exe", "faceit.exe",
    "faceitservice.exe", "eac_launcher.exe",
})


def is_protected_process(name: str) -> bool:
    return name.strip().lower() in PROTECTED_PROCESSES


# --------------------------------------------------------------------- rutas
def _env_path(var: str, default: str) -> PureWindowsPath:
    return PureWindowsPath(os.environ.get(var, default))


def protected_roots() -> list[PureWindowsPath]:
    windir = _env_path("WINDIR", r"C:\Windows")
    return [
        windir,  # todo Windows (salvo Windows\Temp, ver abajo)
        _env_path("ProgramFiles", r"C:\Program Files"),
        _env_path("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        _env_path("ProgramData", r"C:\ProgramData") / "Microsoft",
        PureWindowsPath(_env_path("SystemDrive", "C:").as_posix() + "\\") / "System Volume Information",
        PureWindowsPath(_env_path("SystemDrive", "C:").as_posix() + "\\") / "Recovery",
        PureWindowsPath(_env_path("SystemDrive", "C:").as_posix() + "\\") / "Boot",
    ]


def allowed_exceptions() -> list[PureWindowsPath]:
    """Subcarpetas de rutas protegidas que sí pueden limpiarse (temporales)."""
    windir = _env_path("WINDIR", r"C:\Windows")
    programdata = _env_path("ProgramData", r"C:\ProgramData")
    return [
        windir / "Temp",
        windir / "Minidump",                                     # volcados de pantallazos azules
        programdata / "Microsoft" / "Windows" / "WER",           # informes de errores
    ]


PROTECTED_FILE_NAMES = frozenset({"pagefile.sys", "hiberfil.sys", "swapfile.sys", "bootmgr", "ntldr"})


def _is_within(path: PureWindowsPath, root: PureWindowsPath) -> bool:
    p, r = str(path).lower().rstrip("\\"), str(root).lower().rstrip("\\")
    return p == r or p.startswith(r + "\\")


def is_protected_path(path: str | os.PathLike) -> bool:
    p = PureWindowsPath(os.path.abspath(os.fspath(path)))
    if p.name.lower() in PROTECTED_FILE_NAMES:
        return True
    # La raíz de una unidad nunca se borra entera
    if str(p).rstrip("\\").endswith(":"):
        return True
    if any(_is_within(p, ex) for ex in allowed_exceptions()):
        return False
    return any(_is_within(p, r) for r in protected_roots())


# ------------------------------------------------------------------ registro
# Claves cuyo contenido no se modifica nunca (se comparan en minúsculas, sin raíz HKLM/HKCU).
PROTECTED_REGISTRY_FRAGMENTS: tuple[str, ...] = (
    r"software\policies\microsoft\windows defender",
    r"software\microsoft\windows defender",
    r"software\policies\microsoft\windows\windowsupdate",
    r"software\microsoft\windows\currentversion\windowsupdate",
    r"software\microsoft\windowsupdate",
    r"system\currentcontrolset\control\lsa",
    r"system\currentcontrolset\control\securityproviders",
    r"system\currentcontrolset\control\deviceguard",
    r"system\currentcontrolset\control\ci",            # integridad de código
    r"system\currentcontrolset\control\safeboot",
    r"software\microsoft\windows nt\currentversion\winlogon",
    r"software\microsoft\windows nt\currentversion\image file execution options\lsass",
    r"software\microsoft\windows nt\currentversion\systemrestore",
    r"software\policies\microsoft\windows nt\systemrestore",
    r"software\microsoft\windows\currentversion\policies\system",  # UAC
    r"system\currentcontrolset\services\windefend",
    r"system\currentcontrolset\services\wuauserv",
    r"system\currentcontrolset\services\mpssvc",
    r"system\currentcontrolset\services\securityhealthservice",
    r"software\microsoft\security center",
)


def is_protected_registry_key(key: str) -> bool:
    k = key.strip().lower().replace("/", "\\")
    for prefix in ("hkey_local_machine\\", "hkey_current_user\\", "hklm\\", "hkcu\\"):
        if k.startswith(prefix):
            k = k[len(prefix):]
            break
    k = k.replace("\\wow6432node\\", "\\")
    if k.startswith("system\\controlset00"):
        k = "system\\currentcontrolset" + k[len("system\\controlset001"):]
    return any(k == f or k.startswith(f + "\\") for f in PROTECTED_REGISTRY_FRAGMENTS)


def check_registry_key(key: str) -> None:
    if is_protected_registry_key(key):
        raise ProtectedError(f"La clave de registro «{key}» está protegida y no se modificará.")


def check_service(name: str) -> None:
    if is_protected_service(name):
        label = PROTECTED_SERVICES.get(name.lower(), name)
        raise ProtectedError(f"El servicio «{label}» es esencial para Windows y no se modificará.")


def check_path(path: str | os.PathLike) -> None:
    if is_protected_path(path):
        raise ProtectedError(f"La ruta «{path}» pertenece al sistema y no se modificará.")


def check_process(name: str) -> None:
    if is_protected_process(name):
        raise ProtectedError(f"El proceso «{name}» es del sistema y no se cerrará.")
