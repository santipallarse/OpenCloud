"""Inventario del hardware y del sistema (solo lectura).

Fuentes: WMI (Win32_*, almacenamiento, batería), DXGI, NVML (NVIDIA), registro de
Windows y la API de pantallas. Cada bloque se lee por separado: si uno falla, el
resto se muestra igualmente y el fallo se indica en vez de inventar datos.
"""
from __future__ import annotations

import ctypes
import logging
import winreg
from dataclasses import dataclass, field
from datetime import date, datetime

log = logging.getLogger(__name__)

PC_TYPES = {1: "Sobremesa", 2: "Portátil", 3: "Estación de trabajo", 8: "Tableta"}
MEMORY_TYPES = {20: "DDR", 21: "DDR2", 24: "DDR3", 26: "DDR4", 34: "DDR5", 30: "LPDDR4", 35: "LPDDR5"}
DEVICE_ERRORS = {
    1: "No está bien configurado", 3: "El controlador puede estar dañado", 10: "No se puede iniciar",
    12: "Sin recursos libres suficientes", 14: "Necesita reiniciar el equipo", 18: "Hay que reinstalar el controlador",
    19: "Configuración del registro dañada", 21: "Windows lo está quitando", 22: "Está deshabilitado",
    24: "No está presente o falta su controlador", 28: "No tiene controlador instalado", 31: "No funciona bien",
    32: "Su controlador está deshabilitado", 39: "El controlador está dañado o falta", 43: "Windows lo detuvo por "
    "un fallo", 45: "No está conectado ahora", 48: "Controlador bloqueado por incompatible", 52: "Firma del "
    "controlador no verificada",
}


def wmi_date(s) -> date | None:
    if not s:
        return None
    try:
        return datetime.strptime(str(s)[:8], "%Y%m%d").date()
    except ValueError:
        return None


@dataclass
class CpuInfo:
    name: str
    cores: int | None
    threads: int | None
    base_mhz: int | None
    l2_kb: int | None
    l3_kb: int | None
    socket: str | None


@dataclass
class GpuInfo:
    name: str
    vendor: str
    integrated: bool
    vram: int | None
    driver_version: str | None
    driver_date: date | None
    nvidia_driver: str | None = None
    pcie_gen: int | None = None
    pcie_width: int | None = None
    pcie_max_width: int | None = None
    max_core_mhz: int | None = None
    max_mem_mhz: int | None = None


@dataclass
class RamModule:
    capacity: int
    speed_mhz: int | None
    configured_mhz: int | None
    manufacturer: str | None
    part: str | None
    slot: str
    bank: str
    kind: str | None


@dataclass
class DiskInfo:
    letter: str
    model: str | None
    media: str | None
    bus: str | None
    health: str | None
    total: int
    free: int
    temperature_c: int | None = None
    wear_pct: int | None = None
    power_on_hours: int | None = None


@dataclass
class DisplayInfo:
    name: str
    adapter: str
    width: int
    height: int
    refresh: int
    max_refresh: int
    native_width: int
    native_height: int


@dataclass
class BatteryInfo:
    charge_pct: int | None
    on_ac: bool | None
    design_mwh: int | None
    full_mwh: int | None
    cycles: int | None

    @property
    def health_pct(self) -> float | None:
        if self.design_mwh and self.full_mwh:
            return min(100.0, self.full_mwh / self.design_mwh * 100)
        return None


@dataclass
class DriverInfo:
    device: str
    version: str | None
    date: date | None
    provider: str | None
    kind: str


@dataclass
class ProblemDevice:
    name: str
    code: int
    kind: str | None

    @property
    def meaning(self) -> str:
        return DEVICE_ERRORS.get(self.code, f"Error {self.code}")


@dataclass
class SystemInfo:
    manufacturer: str | None = None
    model: str | None = None
    pc_type: str | None = None
    board: str | None = None
    bios_vendor: str | None = None
    bios_version: str | None = None
    bios_date: date | None = None
    os_name: str | None = None
    os_version: str | None = None
    os_build: str | None = None
    os_installed: date | None = None
    last_boot: datetime | None = None


@dataclass
class Inventory:
    system: SystemInfo = field(default_factory=SystemInfo)
    cpu: CpuInfo | None = None
    gpus: list[GpuInfo] = field(default_factory=list)
    ram: list[RamModule] = field(default_factory=list)
    ram_slots: int | None = None
    ram_total: int | None = None
    disks: list[DiskInfo] = field(default_factory=list)
    displays: list[DisplayInfo] = field(default_factory=list)
    battery: BatteryInfo | None = None
    drivers: list[DriverInfo] = field(default_factory=list)
    problems: list[ProblemDevice] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)   # bloque -> motivo si no se pudo leer
    collected_at: datetime = field(default_factory=datetime.now)

    @property
    def channels(self) -> int | None:
        """Canales de memoria ocupados según la etiqueta del banco (CHANNEL A/B…)."""
        if not self.ram:
            return None
        import re

        chans = set()
        for m in self.ram:
            hit = re.search(r"channel\s*([a-h])", f"{m.bank} {m.slot}", re.I)
            if hit:
                chans.add(hit.group(1).upper())
        return len(chans) if chans else None


# ------------------------------------------------------------- recolección
def _os_from_registry(sysinfo: SystemInfo) -> None:
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
        def q(n):
            try:
                return winreg.QueryValueEx(k, n)[0]
            except OSError:
                return None
        build = q("CurrentBuild")
        ubr = q("UBR")
        name = q("ProductName") or "Windows"
        # El registro sigue diciendo «Windows 10» en Windows 11: se corrige por compilación
        if build and int(build) >= 22000:
            name = name.replace("Windows 10", "Windows 11")
        sysinfo.os_name = name
        sysinfo.os_version = q("DisplayVersion")
        sysinfo.os_build = f"{build}.{ubr}" if build and ubr is not None else build


def displays() -> list[DisplayInfo]:
    import win32api
    import win32con

    try:  # resoluciones físicas reales, no las escaladas por DPI
        ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        pass
    out = []
    i = 0
    while True:
        try:
            d = win32api.EnumDisplayDevices(None, i)
        except Exception:
            break
        i += 1
        if not d.StateFlags & 1:  # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP
            continue
        # La configuración guardada del escritorio, no la actual: un juego a pantalla completa cambia
        # temporalmente la resolución (p. ej. GTA V a 1477×831) y no es la del escritorio.
        try:
            cur = win32api.EnumDisplaySettings(d.DeviceName, win32con.ENUM_REGISTRY_SETTINGS)
            if not cur.PelsWidth:
                raise ValueError
        except Exception:
            try:
                cur = win32api.EnumDisplaySettings(d.DeviceName, win32con.ENUM_CURRENT_SETTINGS)
            except Exception:
                continue
        modes = []
        j = 0
        while True:
            try:
                m = win32api.EnumDisplaySettings(d.DeviceName, j)
            except Exception:
                break
            j += 1
            modes.append((m.PelsWidth, m.PelsHeight, m.DisplayFrequency))
        native = max(((w, h) for w, h, _ in modes), default=(cur.PelsWidth, cur.PelsHeight), key=lambda x: x[0] * x[1])
        max_ref = max((f for w, h, f in modes if (w, h) == (cur.PelsWidth, cur.PelsHeight)), default=cur.DisplayFrequency)
        try:
            mon = win32api.EnumDisplayDevices(d.DeviceName, 0).DeviceString
        except Exception:
            mon = d.DeviceName
        out.append(DisplayInfo(mon, d.DeviceString, cur.PelsWidth, cur.PelsHeight, cur.DisplayFrequency, max_ref,
                               native[0], native[1]))
    return out


def _nvidia_details(gpus: list[GpuInfo]) -> None:
    try:
        import pynvml

        pynvml.nvmlInit()
    except Exception:
        return
    drv = None
    try:
        drv = pynvml.nvmlSystemGetDriverVersion()
        drv = drv.decode() if isinstance(drv, bytes) else drv
    except Exception:
        pass
    for i in range(pynvml.nvmlDeviceGetCount()):
        h = pynvml.nvmlDeviceGetHandleByIndex(i)
        name = pynvml.nvmlDeviceGetName(h)
        name = name.decode() if isinstance(name, bytes) else name
        g = next((x for x in gpus if x.name.strip() == name.strip()), None)
        if g is None:
            continue
        g.nvidia_driver = drv

        def safe(fn, *a):
            try:
                return int(fn(h, *a))
            except Exception:
                return None

        g.pcie_gen = safe(pynvml.nvmlDeviceGetCurrPcieLinkGeneration)
        g.pcie_width = safe(pynvml.nvmlDeviceGetCurrPcieLinkWidth)
        g.pcie_max_width = safe(pynvml.nvmlDeviceGetMaxPcieLinkWidth)
        g.max_core_mhz = safe(pynvml.nvmlDeviceGetMaxClockInfo, pynvml.NVML_CLOCK_GRAPHICS)
        g.max_mem_mhz = safe(pynvml.nvmlDeviceGetMaxClockInfo, pynvml.NVML_CLOCK_MEM)


def collect(include_drivers: bool = True) -> Inventory:
    """Lee todo el inventario. Llamar en un hilo de fondo (tarda unos segundos)."""
    import pythoncom
    import wmi

    pythoncom.CoInitialize()
    inv = Inventory()
    c = wmi.WMI()

    def block(name, fn):
        try:
            fn()
        except Exception as exc:
            log.info("Inventario: no se pudo leer %s: %s", name, exc)
            inv.errors[name] = str(exc)

    def system():
        s = inv.system
        cs = c.Win32_ComputerSystem()[0]
        s.manufacturer, s.model = (cs.Manufacturer or "").strip() or None, (cs.Model or "").strip() or None
        s.pc_type = PC_TYPES.get(int(cs.PCSystemType or 0))
        inv.ram_total = int(cs.TotalPhysicalMemory or 0) or None
        bb = c.Win32_BaseBoard()
        if bb:
            s.board = " ".join(x for x in ((bb[0].Manufacturer or "").strip(), (bb[0].Product or "").strip()) if x)
        bios = c.Win32_BIOS()
        if bios:
            s.bios_vendor, s.bios_version = bios[0].Manufacturer, bios[0].SMBIOSBIOSVersion
            s.bios_date = wmi_date(bios[0].ReleaseDate)
        os_ = c.Win32_OperatingSystem()[0]
        s.os_installed = wmi_date(os_.InstallDate)
        lb = wmi_date(os_.LastBootUpTime)
        if lb and os_.LastBootUpTime:
            try:
                s.last_boot = datetime.strptime(str(os_.LastBootUpTime)[:14], "%Y%m%d%H%M%S")
            except ValueError:
                pass
        _os_from_registry(s)

    def cpu():
        p = c.Win32_Processor()[0]
        inv.cpu = CpuInfo((p.Name or "").strip(), int(p.NumberOfCores or 0) or None,
                          int(p.NumberOfLogicalProcessors or 0) or None, int(p.MaxClockSpeed or 0) or None,
                          int(p.L2CacheSize or 0) or None, int(p.L3CacheSize or 0) or None, p.SocketDesignation)

    def gpus():
        from app.core.monitor.dxgi import list_adapters

        dx = {a.name.strip(): a for a in list_adapters()}
        for v in c.Win32_VideoController():
            name = (v.Name or "").strip()
            a = dx.get(name)
            inv.gpus.append(GpuInfo(name, a.vendor if a else "", a.integrated if a else False,
                                    a.dedicated_vram if a else None, v.DriverVersion, wmi_date(v.DriverDate)))
        inv.gpus.sort(key=lambda g: g.integrated)
        _nvidia_details(inv.gpus)

    def ram():
        for m in c.Win32_PhysicalMemory():
            inv.ram.append(RamModule(int(m.Capacity or 0), int(m.Speed) if m.Speed else None,
                                     int(m.ConfiguredClockSpeed) if m.ConfiguredClockSpeed else None,
                                     (m.Manufacturer or "").strip() or None, (m.PartNumber or "").strip() or None,
                                     str(m.DeviceLocator or ""), str(m.BankLabel or ""),
                                     MEMORY_TYPES.get(int(m.SMBIOSMemoryType or 0))))
        arr = c.Win32_PhysicalMemoryArray()
        if arr:
            inv.ram_slots = sum(int(a.MemoryDevices or 0) for a in arr) or None

    def disks():
        from app.core.cleanup.storage import drives

        for d in drives():
            inv.disks.append(DiskInfo(d.letter, d.model, d.media, d.bus, d.health, d.total, d.free))
        try:  # temperatura y desgaste: solo con administrador
            cs = wmi.WMI(namespace="root/Microsoft/Windows/Storage")
            rel = cs.MSFT_StorageReliabilityCounter()
            if rel and inv.disks:
                r = rel[0]
                inv.disks[0].temperature_c = int(r.Temperature) if r.Temperature else None
                inv.disks[0].wear_pct = int(r.Wear) if r.Wear is not None else None
                inv.disks[0].power_on_hours = int(r.PowerOnHours) if r.PowerOnHours else None
        except Exception:
            inv.errors["salud del disco"] = "La temperatura y el desgaste del disco requieren administrador."

    def battery():
        b = c.Win32_Battery()
        if not b:
            return
        cw = wmi.WMI(namespace="root/wmi")

        def first(fn, attr):
            try:
                v = fn()
                return int(getattr(v[0], attr)) if v else None
            except Exception:
                return None

        from app.core.gaming.power import on_battery

        ob = on_battery()
        inv.battery = BatteryInfo(int(b[0].EstimatedChargeRemaining) if b[0].EstimatedChargeRemaining is not None
                                  else None, None if ob is None else not ob,
                                  first(cw.BatteryStaticData, "DesignedCapacity"),
                                  first(cw.BatteryFullChargedCapacity, "FullChargedCapacity"),
                                  first(cw.BatteryCycleCount, "CycleCount"))

    def problems():
        for d in c.query("SELECT Name, ConfigManagerErrorCode, PNPClass FROM Win32_PnPEntity "
                         "WHERE ConfigManagerErrorCode <> 0"):
            inv.problems.append(ProblemDevice((d.Name or "Dispositivo desconocido").strip(),
                                              int(d.ConfigManagerErrorCode), d.PNPClass))

    def drivers():
        for d in c.query("SELECT DeviceName, DriverVersion, DriverDate, DriverProviderName, DeviceClass "
                         "FROM Win32_PnPSignedDriver WHERE DeviceClass='DISPLAY' OR DeviceClass='MEDIA' OR "
                         "DeviceClass='NET' OR DeviceClass='BLUETOOTH'"):
            name = (d.DeviceName or "").strip()
            if not name or name.startswith("WAN Miniport") or (d.DriverProviderName or "") == "Microsoft" \
                    and d.DeviceClass in ("NET", "MEDIA"):
                continue  # controladores genéricos de Windows: no aportan
            inv.drivers.append(DriverInfo(name, d.DriverVersion, wmi_date(d.DriverDate), d.DriverProviderName,
                                          d.DeviceClass))
        inv.drivers.sort(key=lambda x: (x.kind, x.device))

    for name, fn in (("sistema", system), ("procesador", cpu), ("gráficas", gpus), ("memoria", ram),
                     ("discos", disks), ("batería", battery), ("dispositivos", problems)):
        block(name, fn)
    block("pantallas", lambda: inv.displays.extend(displays()))
    if include_drivers:
        block("controladores", drivers)
    return inv
