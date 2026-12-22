"""Tests for preparing imported subtitle files as editable GUI sessions."""

from __future__ import annotations

from gui.subtitle_session import build_subtitle_session


def test_build_subtitle_session_preserves_pgs_ocr_metadata_and_cues(tmp_path):
    subtitle = tmp_path / "episode_pgs.srt"
    subtitle.write_text(
        "1\n00:00:01,250 --> 00:00:02,750\nHello world\n\n"
        "2\n00:00:03,000 --> 00:00:04,000\n你好\n",
        encoding="utf-8",
    )

    result = build_subtitle_session(
        subtitle,
        engine="PGS OCR (RapidOCR)",
        source_type="embedded_pgs_ocr",
        language="eng",
    )

    assert result["engine"] == "PGS OCR (RapidOCR)"
    assert result["source_type"] == "embedded_pgs_ocr"
    assert result["language"] == "eng"
    assert len(result["segments"]) == 2
    assert result["segments"][0] == {
        "start": 1.25, "end": 2.75, "text": "Hello world"
    }
    assert result["segments"][1]["text"] == "你好"
    assert result["source_segments"] == result["segments"]
    assert result["raw_segments"] == result["segments"]
    assert result["source_path"] == str(subtitle.resolve())
    assert result["output_path"] == str(subtitle.resolve())

    result["segments"][0]["text"] = "Corrected"
    assert result["source_segments"][0]["text"] == "Hello world"
    assert result["raw_segments"][0]["text"] == "Hello world"


def test_build_subtitle_session_rejects_malformed_ocr_output(tmp_path):
    subtitle = tmp_path / "invalid.srt"
    subtitle.write_text(
        "1\nnot-a-timestamp --> 00:00:02,000\nrecognized text\n",
        encoding="utf-8",
    )

    import pytest

    with pytest.raises(ValueError, match="invalid timing"):
        build_subtitle_session(
            subtitle,
            engine="PGS OCR (RapidOCR)",
            source_type="embedded_pgs_ocr",
            language="jpn",
        )
