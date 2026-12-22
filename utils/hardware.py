"""Hardware capability checks for the Windows desktop application."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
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
    except Exception as exc:
        return DeviceCapabilities(
            normalized,
            False,
            message=(
                "CTranslate2 could not be loaded. Reinstall the application dependencies "
                f"and check for missing runtime libraries ({type(exc).__name__})."
            ),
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


def get_cuda_memory_gb() -> float | None:
    """Read the first NVIDIA GPU's total VRAM through nvidia-smi, when available."""
    try:
        completed = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    if completed.returncode != 0:
        return None
    first_line = next(
        (line.strip() for line in completed.stdout.splitlines() if line.strip()),
        "",
    )
    try:
        return round(float(first_line) / 1024, 1)
    except ValueError:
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

    if device == "cuda":
        vram_gb = get_cuda_memory_gb()
        if vram_gb is not None and (
            (model == "large-v3" and vram_gb < 6)
            or (model == "medium" and vram_gb < 5)
            or (model == "small" and vram_gb < 2.5)
        ):
            return (
                f"The selected {model} model may be too demanding for the "
                f"reported {vram_gb:g} GB GPU memory. Actual usage depends on "
                "compute type and other running applications. Continue only "
                "after checking available VRAM."
            )

    return ""

# Approximate planning figures for the Faster-Whisper model families used here.
# These are advisory estimates, not measured requirements or guarantees.
_MODEL_PROFILES = {
    "tiny": {"download_mb": 75, "quality": "Basic", "speed": "Very fast", "ram_gb": 2, "vram_gb": 1.0},
    "base": {"download_mb": 145, "quality": "Basic–medium", "speed": "Fast", "ram_gb": 3, "vram_gb": 1.5},
    "small": {"download_mb": 490, "quality": "Medium", "speed": "Moderate", "ram_gb": 4, "vram_gb": 2.5},
    "medium": {"download_mb": 1550, "quality": "High", "speed": "Slow", "ram_gb": 8, "vram_gb": 5.0},
    "large-v3": {"download_mb": 3150, "quality": "Highest", "speed": "Very slow", "ram_gb": 12, "vram_gb": 10.0},
}


def get_model_profile(model_size: str) -> dict[str, object]:
    """Return approximate comparison figures; all resource figures are estimates."""
    key = str(model_size).strip().lower()
    if key not in _MODEL_PROFILES:
        raise ValueError(f"Unsupported model size: {model_size!r}")
    return {"model_size": key, **_MODEL_PROFILES[key], "estimates": True}


def assess_model_compatibility(
    model_size: str,
    device: str,
    *,
    ram_gb: float | None = None,
    vram_gb: float | None = None,
    device_available: bool | None = None,
) -> dict[str, object]:
    """Assess a model conservatively using detected resources and advisory estimates."""
    profile = get_model_profile(model_size)
    normalized_device = str(device).strip().lower()
    if normalized_device not in {"cpu", "cuda"}:
        return {"status": "incompatible", "reason": f"Unsupported device: {device}"}

    if device_available is None:
        device_available = get_device_capabilities(normalized_device).available
    if not device_available:
        return {
            "status": "incompatible",
            "reason": (
                "CPU runtime unavailable." if normalized_device == "cpu"
                else "CUDA runtime/GPU is unavailable."
            ),
        }

    if ram_gb is None:
        ram_gb = get_total_ram_gb()
    if ram_gb is not None and ram_gb < float(profile["ram_gb"]):
        return {
            "status": "incompatible",
            "reason": f"Estimated system RAM need: {profile['ram_gb']} GB; detected: {ram_gb:g} GB.",
        }
    if normalized_device == "cuda":
        if vram_gb is None:
            vram_gb = get_cuda_memory_gb()
        if vram_gb is None:
            return {
                "status": "unknown",
                "reason": "GPU memory could not be detected; verify available VRAM manually.",
            }
        if vram_gb < float(profile["vram_gb"]):
            return {
                "status": "incompatible",
                "reason": f"Estimated VRAM need: {profile['vram_gb']:g} GB; detected: {vram_gb:g} GB.",
            }
    elif ram_gb is None:
        return {
            "status": "unknown",
            "reason": "System RAM could not be detected; verify available memory manually.",
        }

    return {
        "status": "compatible",
        "reason": "Detected resources meet the model's approximate planning estimate.",
    }


def recommend_installed_model(
    inventory: list[dict[str, object]],
    device: str,
    compute_type: str,
    *,
    ram_gb: float | None = None,
    vram_gb: float | None = None,
) -> tuple[str | None, dict[str, dict[str, object]]]:
    """Recommend the highest-quality healthy installed model with confirmed compatibility."""
    try:
        validate_device_selection(device, compute_type)
        device_available = True
    except RuntimeError:
        device_available = False

    assessments: dict[str, dict[str, object]] = {}
    candidates: list[str] = []
    for item in inventory:
        model_size = str(item.get("model_size", ""))
        if model_size not in _MODEL_PROFILES:
            continue
        if not item.get("installed") or not item.get("healthy"):
            continue
        assessment = assess_model_compatibility(
            model_size,
            device,
            ram_gb=ram_gb,
            vram_gb=vram_gb,
            device_available=device_available,
        )
        assessments[model_size] = assessment
        if assessment["status"] == "compatible":
            candidates.append(model_size)

    # Model profile order is deliberately from lowest to highest quality.
    recommendation = candidates[-1] if candidates else None
    return recommendation, assessments


def get_disk_space_warning(
    path: str | os.PathLike[str],
    media_size_bytes: int,
    *,
    free_bytes: int | None = None,
) -> str:
    """Return an advisory warning when the project volume looks short on space.

    The estimate is deliberately conservative and heuristic: two times the
    source size plus a 512 MiB working reserve. It is not a guarantee of the
    actual temporary-space requirement.
    """
    if isinstance(media_size_bytes, bool) or not isinstance(media_size_bytes, int):
        raise ValueError("media_size_bytes must be a non-negative integer.")
    if media_size_bytes < 0:
        raise ValueError("media_size_bytes must be a non-negative integer.")
    try:
        available = shutil.disk_usage(path).free if free_bytes is None else int(free_bytes)
    except OSError:
        return "Free disk space could not be checked. Verify that the project drive has enough space."
    required = max(512 * 1024 * 1024, media_size_bytes * 2 + 512 * 1024 * 1024)
    if available >= required:
        return ""
    return (
        "The project drive may not have enough free space. "
        f"Available: {available / (1024 ** 3):.1f} GB; "
        f"estimated working reserve: {required / (1024 ** 3):.1f} GB. "
        "This is a conservative estimate, not a guarantee. Free disk space "
        "or continue only if you have checked the drive."
    )
