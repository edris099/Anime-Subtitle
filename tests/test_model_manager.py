from __future__ import annotations

import sys
import types

import pytest

from utils import model_manager


def _fake_faster_whisper(monkeypatch, download):
    package = types.ModuleType("faster_whisper")
    package.__path__ = []
    utilities = types.ModuleType("faster_whisper.utils")
    utilities.download_model = download
    monkeypatch.setitem(sys.modules, "faster_whisper", package)
    monkeypatch.setitem(sys.modules, "faster_whisper.utils", utilities)


def _make_model(path):
    path.mkdir(parents=True)
    (path / "model.bin").write_bytes(b"model")
    (path / "config.json").write_text(
        '{"lang_ids": {}, "suppress_ids": [], "suppress_ids_begin": []}',
        encoding="utf-8",
    )
    (path / "tokenizer.json").write_text('{"model": {}}', encoding="utf-8")
    return path


def test_find_cached_model_is_local_only_and_validates_files(tmp_path, monkeypatch):
    model_path = _make_model(tmp_path / "cached")
    calls = []

    def download(name, *, local_files_only):
        calls.append((name, local_files_only))
        return str(model_path)

    _fake_faster_whisper(monkeypatch, download)

    assert model_manager.find_cached_model("tiny") == model_path.resolve()
    assert calls == [("tiny", True)]


def test_find_cached_model_returns_none_when_not_installed(monkeypatch):
    def download(_name, *, local_files_only):
        assert local_files_only is True
        raise OSError("not present in local cache")

    _fake_faster_whisper(monkeypatch, download)
    assert model_manager.find_cached_model("small") is None


def test_find_cached_model_rejects_incomplete_cached_model(tmp_path, monkeypatch):
    incomplete = tmp_path / "incomplete"
    incomplete.mkdir()
    (incomplete / "config.json").write_text("{}", encoding="utf-8")

    def download(_name, *, local_files_only):
        return str(incomplete)

    _fake_faster_whisper(monkeypatch, download)
    with pytest.raises(RuntimeError, match="model.bin"):
        model_manager.find_cached_model("base")


def test_explicit_download_uses_network_only_after_caller_invokes_it(tmp_path, monkeypatch):
    model_path = _make_model(tmp_path / "downloaded")
    calls = []

    def download(name, *, local_files_only):
        calls.append((name, local_files_only))
        return str(model_path)

    _fake_faster_whisper(monkeypatch, download)

    assert model_manager.download_model_with_consent("medium") == model_path.resolve()
    assert calls == [("medium", False)]



def test_find_cached_model_rejects_invalid_whisper_metadata(tmp_path, monkeypatch):
    incomplete = _make_model(tmp_path / "invalid")
    (incomplete / "config.json").write_text("{}", encoding="utf-8")

    def download(_name, *, local_files_only):
        return str(incomplete)

    _fake_faster_whisper(monkeypatch, download)
    with pytest.raises(RuntimeError, match="required Whisper metadata"):
        model_manager.find_cached_model("tiny")
