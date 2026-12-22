"""Hardware capability checks for the Windows desktop application."""

from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class DeviceCapabilities:
    device: str
    available: bool
    compute_types: tuple[str, ...] = ()
    message: str = ""


_COMPUTE_TYPES = {
    "cpu": ("int8", "int8_float32", "float32"),
    "cuda": ("float16", "int8_float16", "int8", "float32"),
}


def get_device_capabilities(device: str) -> DeviceCapabilities:
    """Return compute types actually supported by the installed CTranslate2 runtime."""
    normalized = str(device).strip().lower()
    if normalized not in _COMPUTE_TYPES:
        return DeviceCapabilities(
            normalized, False, message=f"Unsupported processing device: {device!r}."
        )

    try:
        import ctranslate2
    except ImportError:
        return DeviceCapabilities(
            normalized,
            False,
            message="CTranslate2 is not installed. Reinstall the application dependencies.",
        )

    try:
        supported = set(ctranslate2.get_supported_compute_types(normalized))
    except Exception as exc:
        if normalized == "cuda":
            message = (
                "CUDA is not available. A compatible NVIDIA GPU and the required "
                "CUDA/cuDNN runtime must be installed."
            )
        else:
            message = f"CPU inference is unavailable in the installed runtime: {exc}"
        return DeviceCapabilities(normalized, False, message=message)

    choices = tuple(item for item in _COMPUTE_TYPES[normalized] if item in supported)
    if not choices:
        return DeviceCapabilities(
            normalized,
            False,
            message=f"No supported compute types were reported for {normalized.upper()}.",
        )
    return DeviceCapabilities(normalized, True, choices)


def validate_device_selection(device: str, compute_type: str) -> DeviceCapabilities:
    """Raise a clear error instead of silently falling back to another device."""
    capabilities = get_device_capabilities(device)
    if not capabilities.available:
        raise RuntimeError(capabilities.message)
    if compute_type not in capabilities.compute_types:
        supported = ", ".join(capabilities.compute_types)
        raise RuntimeError(
            f"{compute_type!r} is not supported on {device.upper()}. "
            f"Supported compute types: {supported}."
        )
    return capabilities


def get_total_ram_gb() -> float | None:
    """Return installed physical RAM on Windows, or None when it cannot be read."""
    if os.name != "nt":
        return None

    class MemoryStatusEx(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatusEx()
    status.dwLength = ctypes.sizeof(status)
    try:
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
        return round(status.ullTotalPhys / (1024 ** 3), 1)
    except (AttributeError, OSError):
        return None


def get_model_resource_warning(model_size: str, device: str) -> str:
    """Return an advisory warning for unusually demanding model selections."""
    ram_gb = get_total_ram_gb()
    model = str(model_size).strip().lower()
    device = str(device).strip().lower()

    if device == "cpu" and ram_gb is not None:
        if model in {"medium", "large-v3"} and ram_gb <= 8:
            return (
                f"{model} may put heavy memory pressure on this computer "
                f"({ram_gb:g} GB RAM). Consider closing other applications "
                "before starting. The model will not be changed automatically."
            )
        if model == "large-v3" and ram_gb <= 16:
            return (
                f"large-v3 is a demanding model for CPU processing on "
                f"{ram_gb:g} GB RAM. Processing may be very slow or run out of memory."
            )

    return ""
