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


def test_list_cached_models_is_local_only_and_reports_size_and_health(tmp_path, monkeypatch):
    healthy = _make_model(tmp_path / "healthy")
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "model.bin").write_bytes(b"partial")
    calls = []

    def download(name, *, local_files_only):
        calls.append((name, local_files_only))
        if name == "tiny":
            return str(healthy)
        if name == "base":
            return str(broken)
        raise OSError("not installed")

    _fake_faster_whisper(monkeypatch, download)
    inventory = model_manager.list_cached_models(("tiny", "base", "small"))

    assert calls == [("tiny", True), ("base", True), ("small", True)]
    assert inventory[0]["installed"] is True
    assert inventory[0]["healthy"] is True
    assert inventory[0]["size_bytes"] > 0
    assert inventory[1]["installed"] is True
    assert inventory[1]["healthy"] is False
    assert "config.json" in inventory[1]["error"]
    assert inventory[2]["installed"] is False
    assert inventory[2]["size_bytes"] == 0


def test_remove_cached_model_requires_explicit_confirmation(monkeypatch):
    monkeypatch.setattr(model_manager, "_cached_model_path", lambda _name: None)

    with pytest.raises(PermissionError, match="confirmation"):
        model_manager.remove_cached_model("tiny")


def test_remove_cached_model_protects_active_model(monkeypatch):
    monkeypatch.setattr(model_manager, "_cached_model_path", lambda _name: None)

    with pytest.raises(PermissionError, match="currently selected"):
        model_manager.remove_cached_model(
            "small", active_model_size="small", confirmed=True
        )


def test_remove_cached_model_removes_only_expected_repository(tmp_path, monkeypatch):
    import types

    cache_root = tmp_path / "hub"
    repository = cache_root / "models--Systran--faster-whisper-small"
    snapshot = repository / "snapshots" / "revision-1"
    snapshot.mkdir(parents=True)
    (snapshot / "model.bin").write_bytes(b"model")
    monkeypatch.setattr(model_manager, "_cached_model_path", lambda _name: snapshot)

    hub = types.ModuleType("huggingface_hub")
    hub.__path__ = []
    constants = types.ModuleType("huggingface_hub.constants")
    constants.HF_HUB_CACHE = str(cache_root)
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    monkeypatch.setitem(sys.modules, "huggingface_hub.constants", constants)

    assert model_manager.remove_cached_model("small", confirmed=True) is True
    assert not repository.exists()
    assert cache_root.exists()


def test_remove_cached_model_refuses_unexpected_cache_path(tmp_path, monkeypatch):
    import types

    cache_root = tmp_path / "hub"
    outside = tmp_path / "unrelated" / "snapshots" / "revision-1"
    outside.mkdir(parents=True)
    monkeypatch.setattr(model_manager, "_cached_model_path", lambda _name: outside)
    hub = types.ModuleType("huggingface_hub")
    hub.__path__ = []
    constants = types.ModuleType("huggingface_hub.constants")
    constants.HF_HUB_CACHE = str(cache_root)
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    monkeypatch.setitem(sys.modules, "huggingface_hub.constants", constants)

    with pytest.raises(RuntimeError, match="outside"):
        model_manager.remove_cached_model("small", confirmed=True)

    assert outside.exists()
