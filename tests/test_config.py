"""Configuration validation tests."""

from __future__ import annotations

import config


def test_config_accepts_default_values():
    assert config.validate_config() == []


def test_config_rejects_non_finite_chunk_length(monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_CHUNK_LENGTH_SECONDS", float("nan"))
    problems = config.validate_config()
    assert any("CHUNK_LENGTH_SECONDS" in item for item in problems)


def test_config_rejects_infinite_overlap(monkeypatch):
    monkeypatch.setattr(config, "DEFAULT_OVERLAP_SECONDS", float("inf"))
    problems = config.validate_config()
    assert any("OVERLAP_SECONDS" in item for item in problems)
