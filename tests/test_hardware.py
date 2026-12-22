"""Tests for explicit hardware selection and compatibility warnings."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from utils.hardware import get_device_capabilities, validate_device_selection


def test_cuda_selection_reports_available_compute_types(monkeypatch):
    fake_ct2 = SimpleNamespace(
        get_supported_compute_types=lambda device: {"float16", "int8_float16"}
    )
    monkeypatch.setitem(sys.modules, "ctranslate2", fake_ct2)

    capabilities = get_device_capabilities("cuda")

    assert capabilities.available is True
    assert capabilities.compute_types == ("float16", "int8_float16")


def test_unavailable_cuda_is_reported_without_cpu_fallback(monkeypatch):
    def unavailable(_device):
        raise RuntimeError("CUDA runtime is missing")

    monkeypatch.setitem(
        sys.modules, "ctranslate2",
        SimpleNamespace(get_supported_compute_types=unavailable),
    )

    capabilities = get_device_capabilities("cuda")

    assert capabilities.available is False
    assert "CUDA" in capabilities.message
    assert capabilities.device == "cuda"


def test_unsupported_compute_type_is_rejected(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "ctranslate2",
        SimpleNamespace(get_supported_compute_types=lambda _device: {"int8"}),
    )

    with pytest.raises(RuntimeError, match="not supported"):
        validate_device_selection("cpu", "float16")


def test_supported_selection_is_returned_unchanged(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "ctranslate2",
        SimpleNamespace(get_supported_compute_types=lambda _device: {"int8"}),
    )

    selected = validate_device_selection("cpu", "int8")

    assert selected.device == "cpu"
    assert selected.compute_types == ("int8",)

def test_model_profiles_expose_estimated_comparison_values():
    from utils.hardware import get_model_profile

    profile = get_model_profile("small")

    assert profile["download_mb"] > 0
    assert profile["ram_gb"] > 0
    assert profile["vram_gb"] > 0
    assert profile["quality"] == "Medium"
    assert profile["estimates"] is True


def test_model_compatibility_rejects_insufficient_cpu_ram():
    from utils.hardware import assess_model_compatibility

    result = assess_model_compatibility(
        "large-v3", "cpu", ram_gb=8, device_available=True
    )

    assert result["status"] == "incompatible"
    assert "12 GB" in result["reason"]


def test_cuda_model_compatibility_is_unknown_when_vram_cannot_be_read():
    from utils.hardware import assess_model_compatibility

    result = assess_model_compatibility(
        "small", "cuda", ram_gb=16, vram_gb=None, device_available=True
    )

    assert result["status"] == "unknown"
    assert "manually" in result["reason"]


def test_recommend_installed_model_selects_best_compatible_only(monkeypatch):
    from utils.hardware import recommend_installed_model

    monkeypatch.setattr(
        "utils.hardware.validate_device_selection",
        lambda _device, _compute: None,
    )
    inventory = [
        {"model_size": "tiny", "installed": True, "healthy": True},
        {"model_size": "small", "installed": True, "healthy": True},
        {"model_size": "medium", "installed": True, "healthy": True},
        {"model_size": "large-v3", "installed": False, "healthy": False},
    ]

    recommendation, assessments = recommend_installed_model(
        inventory, "cpu", "int8", ram_gb=8
    )

    assert recommendation == "medium"
    assert assessments["medium"]["status"] == "compatible"
    assert "large-v3" not in assessments


def test_disk_space_warning_is_empty_when_reserve_is_available():
    from utils.hardware import get_disk_space_warning

    assert get_disk_space_warning("unused", 100, free_bytes=2 * 1024**3) == ""


def test_disk_space_warning_reports_low_free_space():
    from utils.hardware import get_disk_space_warning

    warning = get_disk_space_warning("unused", 1024**3, free_bytes=512 * 1024**2)

    assert "not have enough free space" in warning
    assert "conservative estimate" in warning


def test_disk_space_warning_rejects_negative_media_size():
    from utils.hardware import get_disk_space_warning

    with pytest.raises(ValueError, match="non-negative"):
        get_disk_space_warning("unused", -1, free_bytes=1024**3)
