"""Network-free tests for Cloudflare HTTP response handling."""

from __future__ import annotations

from pathlib import Path

import pytest

from engines import cloudflare as cloudflare_module
from engines.cloudflare import (
    CloudflareAPIError,
    CloudflareAuthenticationError,
    CloudflareEngine,
)


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self._payload = payload

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.closed = False

    def post(self, url, headers=None, data=None, timeout=None):
        self.calls += 1
        assert url.endswith("/@cf/openai/whisper")
        assert headers["Authorization"] == "Bearer test-token"
        assert data.read() == b"fake-audio"
        return self.responses.pop(0)

    def close(self):
        self.closed = True


def _configured_engine(monkeypatch, session):
    monkeypatch.setattr(
        cloudflare_module,
        "get_credentials",
        lambda: ("test-account", "test-token"),
    )
    return CloudflareEngine(timeout=5, session=session)


def test_send_audio_returns_valid_cloudflare_result(tmp_path: Path, monkeypatch):
    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"fake-audio")
    response = FakeResponse(
        200,
        {"success": True, "result": {"text": "recognized speech", "vtt": "WEBVTT"}},
    )
    session = FakeSession([response])
    engine = _configured_engine(monkeypatch, session)

    result = engine._send_audio(audio)

    assert result["text"] == "recognized speech"
    assert session.calls == 1
    engine.close()
    assert session.closed is True


def test_send_audio_maps_unauthorized_response_to_auth_error(tmp_path: Path, monkeypatch):
    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"fake-audio")
    response = FakeResponse(
        401,
        {"success": False, "errors": [{"message": "invalid token"}]},
    )
    engine = _configured_engine(monkeypatch, FakeSession([response]))

    with pytest.raises(CloudflareAuthenticationError):
        engine._send_audio(audio)


def test_send_audio_preserves_rate_limit_status(tmp_path: Path, monkeypatch):
    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"fake-audio")
    response = FakeResponse(
        429,
        {"success": False, "errors": [{"message": "rate limited"}]},
    )
    engine = _configured_engine(monkeypatch, FakeSession([response]))

    with pytest.raises(CloudflareAPIError) as error:
        engine._send_audio(audio)

    assert error.value.status_code == 429


def test_send_audio_retries_transient_http_status(tmp_path: Path, monkeypatch):
    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"fake-audio")
    session = FakeSession([
        FakeResponse(503, {"success": False, "errors": [{"message": "busy"}]}),
        FakeResponse(200, {"success": True, "result": {"text": "ok"}}),
    ])
    engine = _configured_engine(monkeypatch, session)
    monkeypatch.setattr(cloudflare_module, "TRANSIENT_RETRY_DELAYS", (0.0,))

    result = engine._send_audio(audio)

    assert result["text"] == "ok"
    assert session.calls == 2
    engine.close()


class ProbeSession:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []
        self.closed = False

    def post(self, url, headers=None, data=None, timeout=None):
        self.calls.append({
            "url": url,
            "headers": headers,
            "data": data,
            "timeout": timeout,
        })
        if self.error is not None:
            raise self.error
        return self.response

    def close(self):
        self.closed = True


def test_connection_probe_uses_empty_payload_and_accepts_expected_400(
    monkeypatch,
):
    monkeypatch.setattr(
        cloudflare_module,
        "get_credentials",
        lambda: ("test-account", "test-token"),
    )
    session = ProbeSession(FakeResponse(
        400,
        {"success": False, "errors": [{"message": "missing audio payload"}]},
    ))
    engine = CloudflareEngine(timeout=(3, 7), session=session)

    result = engine.check_connection()

    assert result["connected"] is True
    assert result["ready"] is True
    assert result["status_code"] == 400
    assert "no user audio" in result["message"]
    assert session.calls[0]["data"] == b""
    assert session.calls[0]["timeout"] == (3, 7)
    engine.close()


def test_connection_probe_reports_authentication_failure(monkeypatch):
    monkeypatch.setattr(
        cloudflare_module,
        "get_credentials",
        lambda: ("test-account", "test-token"),
    )
    session = ProbeSession(FakeResponse(
        403,
        {"success": False, "errors": [{"message": "permission denied"}]},
    ))
    engine = CloudflareEngine(session=session)

    with pytest.raises(CloudflareAuthenticationError):
        engine.check_connection()


def test_connection_probe_reports_rate_limit_without_calling_it_ready(monkeypatch):
    monkeypatch.setattr(
        cloudflare_module,
        "get_credentials",
        lambda: ("test-account", "test-token"),
    )
    engine = CloudflareEngine(
        session=ProbeSession(FakeResponse(429, {"success": False, "errors": []}))
    )

    result = engine.check_connection()

    assert result["connected"] is True
    assert result["ready"] is False
    assert result["status_code"] == 429


def test_connection_probe_maps_network_timeout_to_transient_error(monkeypatch):
    monkeypatch.setattr(
        cloudflare_module,
        "get_credentials",
        lambda: ("test-account", "test-token"),
    )
    session = ProbeSession(error=cloudflare_module.requests.Timeout("timeout"))
    engine = CloudflareEngine(session=session)

    with pytest.raises(cloudflare_module.CloudflareTransientError):
        engine.check_connection()


def test_connection_probe_does_not_treat_unrelated_400_as_ready(monkeypatch):
    monkeypatch.setattr(
        cloudflare_module,
        "get_credentials",
        lambda: ("test-account", "test-token"),
    )
    engine = CloudflareEngine(
        session=ProbeSession(FakeResponse(
            400,
            {"success": False, "errors": [{"message": "unknown model identifier"}]},
        ))
    )

    result = engine.check_connection()

    assert result["connected"] is True
    assert result["ready"] is False
    assert "unexpected HTTP 400" in result["message"]


def test_connection_probe_maps_server_error_to_transient_error(monkeypatch):
    monkeypatch.setattr(
        cloudflare_module,
        "get_credentials",
        lambda: ("test-account", "test-token"),
    )
    engine = CloudflareEngine(
        session=ProbeSession(FakeResponse(
            503,
            {"success": False, "errors": [{"message": "service unavailable"}]},
        ))
    )

    with pytest.raises(cloudflare_module.CloudflareTransientError):
        engine.check_connection()
