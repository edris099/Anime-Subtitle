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
