"""Comprobación de configuraciones de seguridad y rendimiento perjudiciales.

Solo lectura. Cuando algo se puede corregir de forma reversible, la comprobación
devuelve las acciones (que pasan por la capa de seguridad); si no, un enlace al
panel de Windows correspondiente. Esta aplicación nunca desactiva protecciones:
solo puede ayudar a volver a activarlas.
"""
from __future__ import annotations

import logging
import winreg
from collections.abc import Callable
from dataclasses import dataclass, field

import psutil

from app.core.safety.registry import RegistryDeleteValueAction, RegistryValueAction, read_value

log = logging.getLogger(__name__)

EXPLORER = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer"
POLICY_SYSTEM = r"SOFTWARE\Policies\Microsoft\Windows\System"
FIREWALL = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy"
ADVANCED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"


@dataclass
class Check:
    id: str
    level: str                  # "ok" | "info" | "warn" | "bad"
    area: str
    title: str
    detail: str
    open_target: str | None = None          # ms-settings:, windowsdefender:, …
    open_label: str = ""
    actions: Callable[[], list] | None = None   # acciones reversibles para corregirlo
    action_label: str = ""
    requires_admin: bool = False


def _reg(root, key, name):
    try:
        with winreg.OpenKey(root, key) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def defender() -> list[Check]:
    out = []
    try:
        import pythoncom
        import wmi

        pythoncom.CoInitialize()
        st = wmi.WMI(namespace="root/Microsoft/Windows/Defender").MSFT_MpComputerStatus()[0]
    except Exception as exc:
        log.info("Estado de Defender no disponible: %s", exc)
        # Puede haber otro antivirus: lo dice el Centro de seguridad
        try:
            import wmi

            av = [p.displayName for p in wmi.WMI(namespace="root/SecurityCenter2").AntiVirusProduct()]
        except Exception:
            av = []
        if av:
            out.append(Check("av", "ok", "Seguridad", f"Antivirus: {', '.join(av)}", "Registrado en Seguridad de Windows."))
        return out
    if not st.AntivirusEnabled or not st.RealTimeProtectionEnabled:
        out.append(Check("defender_rt", "bad", "Seguridad", "La protección en tiempo real de Defender está desactivada",
                         "El equipo no analiza los archivos al abrirlos o descargarlos. Actívala en Seguridad de "
                         "Windows › Protección antivirus y contra amenazas.", "windowsdefender://threat",
                         "Abrir Seguridad de Windows"))
    else:
        out.append(Check("defender_rt", "ok", "Seguridad", "Microsoft Defender protege en tiempo real",
                         f"Firmas actualizadas hace {st.AntivirusSignatureAge} día(s)."))
    if st.AntivirusSignatureAge is not None and int(st.AntivirusSignatureAge) > 7:
        out.append(Check("defender_sig", "warn", "Seguridad", f"Firmas del antivirus de hace {st.AntivirusSignatureAge} días",
                         "Busca actualizaciones de seguridad en Windows Update.", "ms-settings:windowsupdate",
                         "Abrir Windows Update"))
    if not getattr(st, "IsTamperProtected", True):
        out.append(Check("tamper", "warn", "Seguridad", "La protección contra alteraciones está desactivada",
                         "Impide que programas maliciosos desactiven Defender. Actívala en Seguridad de Windows › "
                         "Protección antivirus › Administrar la configuración.", "windowsdefender://threatsettings",
                         "Abrir ajustes de Defender"))
    return out


def firewall() -> list[Check]:
    off = []
    for prof, label in (("StandardProfile", "privada"), ("PublicProfile", "pública"), ("DomainProfile", "de dominio")):
        if _reg(winreg.HKEY_LOCAL_MACHINE, rf"{FIREWALL}\{prof}", "EnableFirewall") == 0:
            off.append(label)
    if off:
        return [Check("firewall", "bad", "Seguridad", f"Firewall desactivado en la red {', '.join(off)}",
                      "Sin firewall, otros equipos de la red pueden intentar conectarse al tuyo. Actívalo en "
                      "Seguridad de Windows › Firewall y protección de red.", "windowsdefender://network",
                      "Abrir Firewall")]
    return [Check("firewall", "ok", "Seguridad", "Firewall activo en todas las redes", "")]


def uac() -> list[Check]:
    if _reg(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System", "EnableLUA") == 0:
        return [Check("uac", "bad", "Seguridad", "El Control de cuentas de usuario (UAC) está desactivado",
                      "Cualquier programa puede hacer cambios de administrador sin avisarte. Actívalo en Panel de "
                      "control › Cuentas de usuario › Cambiar configuración de Control de cuentas.",
                      "UserAccountControlSettings.exe", "Abrir configuración de UAC")]
    return [Check("uac", "ok", "Seguridad", "Control de cuentas de usuario (UAC) activo", "")]


def smartscreen() -> list[Check]:
    policy = _reg(winreg.HKEY_LOCAL_MACHINE, POLICY_SYSTEM, "EnableSmartScreen")
    explorer = _reg(winreg.HKEY_LOCAL_MACHINE, EXPLORER, "SmartScreenEnabled")
    explorer_off = isinstance(explorer, str) and explorer.lower() == "off"
    if policy == 0 or explorer_off:
        def fix():
            acts = []
            if policy == 0:
                acts.append(RegistryDeleteValueAction(
                    "HKLM", POLICY_SYSTEM, "EnableSmartScreen", category="Seguridad",
                    title="Quitar la directiva que desactiva SmartScreen",
                    description="Una directiva del sistema (puesta por otro programa o a mano) obliga a tener "
                                "SmartScreen apagado. Al quitarla, Windows vuelve a su comportamiento normal.",
                    benefit="Vuelves a recibir avisos antes de abrir programas descargados peligrosos."))
            if explorer_off:
                acts.append(RegistryValueAction(
                    "HKLM", EXPLORER, "SmartScreenEnabled", "REG_SZ", "Warn", category="Seguridad",
                    title="Volver a activar SmartScreen para aplicaciones y archivos",
                    description="SmartScreen avisa antes de abrir programas descargados que no tienen buena "
                                "reputación. Se activa en modo «Advertir»: puedes seguir abriéndolos si confías.",
                    benefit="Protección frente a programas maliciosos descargados."))
            return acts

        return [Check("smartscreen", "warn", "Seguridad", "SmartScreen está desactivado",
                      "Windows no te avisará antes de ejecutar programas descargados peligrosos o desconocidos."
                      + (" Lo desactiva una directiva del sistema." if policy == 0 else ""),
                      "windowsdefender://appbrowser", "Abrir Control de aplicaciones",
                      fix, "Volver a activarlo", requires_admin=True)]
    return [Check("smartscreen", "ok", "Seguridad", "SmartScreen activo", "")]


def windows_update() -> list[Check]:
    from app.core.windows.services import read_start

    try:
        start = read_start("wuauserv")
    except Exception:
        return []
    if start == "disabled":
        return [Check("wu", "bad", "Seguridad", "El servicio Windows Update está deshabilitado",
                      "El equipo no recibe parches de seguridad. Esta aplicación no modifica Windows Update; para "
                      "repararlo usa Configuración › Windows Update (o el solucionador de problemas de Windows Update).",
                      "ms-settings:windowsupdate", "Abrir Windows Update")]
    return [Check("wu", "ok", "Seguridad", "Windows Update funciona", "")]


PREFETCH = r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters"


def prefetcher_disabled() -> bool:
    return _reg(winreg.HKEY_LOCAL_MACHINE, PREFETCH, "EnablePrefetcher") == 0


def sysmain(ram_total: int | None = None) -> list[Check]:
    from app.core.windows.services import ServiceStartTypeAction, read_start

    try:
        start = read_start("SysMain")
    except Exception:
        return []
    pf_off = prefetcher_disabled()
    ram_total = ram_total or psutil.virtual_memory().total
    if start == "disabled" or pf_off:
        low = ram_total <= 16 * 1024 ** 3
        parts = []
        if start == "disabled":
            parts.append("el servicio SysMain está deshabilitado")
        if pf_off:
            parts.append("el Prefetcher está apagado (EnablePrefetcher = 0)")

        def fix():
            acts = []
            if start == "disabled":
                acts.append(ServiceStartTypeAction("SysMain", "auto", "SysMain",
                                                   "Reactiva la compresión de memoria y la precarga de programas."))
            if pf_off:
                acts.append(RegistryValueAction(
                    "HKLM", PREFETCH, "EnablePrefetcher", "REG_DWORD", 3, category="Rendimiento", requires_reboot=True,
                    title="Volver a activar el Prefetcher (valor de Windows: 3)",
                    description="Windows vuelve a recordar qué carga cada programa al abrirse para precargarlo.",
                    benefit="Programas y juegos que abren antes."))
            return acts

        return [Check("sysmain", "warn" if low else "info", "Rendimiento", "Precarga y compresión de memoria desactivadas",
                      f"En este equipo {' y '.join(parts)}. Windows usa SysMain para la compresión de memoria y ambos "
                      "para precargar los programas que más usas. "
                      + ("Con poca RAM, sin compresión de memoria se escribe más en el disco y hay más tirones al "
                         "quedarse sin memoria. " if low else "")
                      + "Desactivarlos era un consejo para discos duros mecánicos; con un SSD no tiene sentido.",
                      actions=fix, action_label="Volver a activarlos", requires_admin=True)]
    return [Check("sysmain", "ok", "Rendimiento", "SysMain activo (compresión de memoria y precarga disponibles)", "")]


def pagefile() -> list[Check]:
    from app.core.monitor.system import performance_info

    pi = performance_info()
    vm = psutil.virtual_memory()
    if pi is not None and pi.CommitLimit * pi.PageSize <= vm.total * 1.02:
        return [Check("pagefile", "bad", "Rendimiento", "No hay archivo de paginación",
                      "Si la memoria se llena, Windows cerrará programas en vez de usar el disco como apoyo. Actívalo en "
                      "Sistema › Configuración avanzada › Rendimiento › Memoria virtual (tamaño automático).",
                      "SystemPropertiesPerformance.exe", "Abrir Opciones de rendimiento")]
    return []


def file_extensions() -> list[Check]:
    st = read_value("HKCU", ADVANCED, "HideFileExt")
    if st.get("exists") and st.get("data") == 0:
        return [Check("ext", "ok", "Seguridad", "Se muestran las extensiones de archivo", "")]
    return [Check("ext", "info", "Seguridad", "Las extensiones de archivo están ocultas",
                  "Un archivo «factura.pdf.exe» aparece como «factura.pdf»: es un truco habitual de los programas "
                  "maliciosos. Mostrar las extensiones ayuda a detectarlo.",
                  actions=lambda: [RegistryValueAction(
                      "HKCU", ADVANCED, "HideFileExt", "REG_DWORD", 0, category="Seguridad",
                      title="Mostrar las extensiones de archivo",
                      description="El Explorador mostrará la extensión (.exe, .pdf, .jpg…) de cada archivo.",
                      benefit="Ver de un vistazo si un archivo es un programa.")],
                  action_label="Mostrar extensiones")]


def power_plans() -> list[Check]:
    from app.core.gaming import power

    try:
        plans = power.list_plans()
        active = power.active_plan()
    except Exception:
        return []
    out = []
    cur = next((p for p in plans if p.guid == active), None)
    if cur and cur.personality == power.PERSONALITY_SAVER and power.on_battery() is False:
        out.append(Check("plan_saver", "warn", "Energía", f"Plan de ahorro de energía activo con el cargador conectado",
                         "Limita el rendimiento aunque el portátil esté enchufado.", "powercfg.cpl",
                         "Opciones de energía"))
    dup, broken = power.cleanup_candidates(plans, active)
    if dup or broken:
        out.append(Check("plan_dup", "info", "Energía",
                         f"{len(plans)} planes de energía: {len(dup)} duplicado(s)" + (f" y {len(broken)} dañado(s)"
                                                                                       if broken else ""),
                         "Copias repetidas de «Alto rendimiento» o «Máximo rendimiento» creadas por otras herramientas. "
                         "No afectan al rendimiento, pero complican elegir el plan correcto. Puedes eliminarlas abajo, "
                         "en Planes de energía."))
    return out


def run_all() -> list[Check]:
    out: list[Check] = []
    for fn in (defender, firewall, uac, smartscreen, windows_update, sysmain, pagefile, file_extensions, power_plans):
        try:
            out += fn()
        except Exception as exc:
            log.warning("Comprobación %s falló: %s", fn.__name__, exc)
    order = {"bad": 0, "warn": 1, "info": 2, "ok": 3}
    out.sort(key=lambda c: order[c.level])
    return out
