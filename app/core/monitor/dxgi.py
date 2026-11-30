"""Enumeración de adaptadores gráficos mediante DXGI (ctypes, sin dependencias).

DXGI da, para cada GPU, su nombre, fabricante, memoria dedicada y su LUID: el mismo
identificador que usan los contadores de rendimiento "GPU Engine". Así podemos
saber qué uso corresponde a qué tarjeta (p. ej. Radeon integrada vs. GeForce).
"""
from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
from dataclasses import dataclass

log = logging.getLogger(__name__)

VENDORS = {0x10DE: "NVIDIA", 0x1002: "AMD", 0x1022: "AMD", 0x8086: "Intel", 0x1414: "Microsoft"}
DXGI_ADAPTER_FLAG_SOFTWARE = 2


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _DXGI_ADAPTER_DESC1(ctypes.Structure):
    _fields_ = [
        ("Description", ctypes.c_wchar * 128),
        ("VendorId", ctypes.c_uint),
        ("DeviceId", ctypes.c_uint),
        ("SubSysId", ctypes.c_uint),
        ("Revision", ctypes.c_uint),
        ("DedicatedVideoMemory", ctypes.c_size_t),
        ("DedicatedSystemMemory", ctypes.c_size_t),
        ("SharedSystemMemory", ctypes.c_size_t),
        ("AdapterLuid", _LUID),
        ("Flags", ctypes.c_uint),
    ]


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


# IID_IDXGIFactory1 = {770aae78-f26f-4dba-a829-253c83d1b387}
_IID_IDXGIFactory1 = _GUID(0x770AAE78, 0xF26F, 0x4DBA,
                           (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))


@dataclass(frozen=True)
class Adapter:
    name: str
    vendor: str
    vendor_id: int
    device_id: int
    luid: str                 # formato "0x00000000_0x0001098E" (igual que PDH)
    dedicated_vram: int       # bytes
    shared_memory: int
    integrated: bool


def _vtable_fn(obj: ctypes.c_void_p, index: int, restype, *argtypes):
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(vtbl[index])


def _release(obj: ctypes.c_void_p) -> None:
    if obj:
        _vtable_fn(obj, 2, ctypes.c_ulong)(obj)


def luid_key(high: int, low: int) -> str:
    return f"0x{high & 0xFFFFFFFF:08X}_0x{low & 0xFFFFFFFF:08X}"


def list_adapters() -> list[Adapter]:
    """Devuelve las GPUs físicas (excluye el adaptador de software de Microsoft)."""
    try:
        dxgi = ctypes.WinDLL("dxgi")
    except OSError:
        log.warning("dxgi.dll no disponible")
        return []

    factory = ctypes.c_void_p()
    hr = dxgi.CreateDXGIFactory1(ctypes.byref(_IID_IDXGIFactory1), ctypes.byref(factory))
    if hr != 0 or not factory:
        log.warning("CreateDXGIFactory1 falló: 0x%08X", hr & 0xFFFFFFFF)
        return []

    adapters: list[Adapter] = []
    try:
        # IDXGIFactory1::EnumAdapters1 está en la posición 12 de la vtable
        enum_adapters1 = _vtable_fn(factory, 12, ctypes.c_long, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))
        i = 0
        while True:
            adapter = ctypes.c_void_p()
            hr = enum_adapters1(factory, i, ctypes.byref(adapter))
            if hr != 0:  # DXGI_ERROR_NOT_FOUND: no hay más
                break
            try:
                desc = _DXGI_ADAPTER_DESC1()
                # IDXGIAdapter1::GetDesc1 está en la posición 10
                get_desc1 = _vtable_fn(adapter, 10, ctypes.c_long, ctypes.POINTER(_DXGI_ADAPTER_DESC1))
                if get_desc1(adapter, ctypes.byref(desc)) == 0 and not (desc.Flags & DXGI_ADAPTER_FLAG_SOFTWARE):
                    vendor = VENDORS.get(desc.VendorId, "Desconocido")
                    adapters.append(Adapter(
                        name=desc.Description.strip(),
                        vendor=vendor,
                        vendor_id=desc.VendorId,
                        device_id=desc.DeviceId,
                        luid=luid_key(desc.AdapterLuid.HighPart, desc.AdapterLuid.LowPart),
                        dedicated_vram=int(desc.DedicatedVideoMemory),
                        shared_memory=int(desc.SharedSystemMemory),
                        # Heurística estándar: las integradas tienen poca VRAM dedicada (<= 1 GB
                        # reservada de la RAM). Intel siempre integrada salvo Arc (>= 2 GB).
                        integrated=desc.DedicatedVideoMemory <= 1024 ** 3,
                    ))
            finally:
                _release(adapter)
            i += 1
    finally:
        _release(factory)
    return adapters
