"""Regression tests for output format selection and naming."""
import tempfile
import unittest
from pathlib import Path

from main import _next_output_path, process_video
from subtitle.srt import save_srt
from subtitle.vtt import save_vtt


class ExportSelectionTests(unittest.TestCase):
    def test_format_rejected_before_processing(self):
        with self.assertRaisesRegex(ValueError, "output_format"):
            process_video("missing.mp4", output_format="unknown")

    def test_output_names_preserve_existing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            video = Path("episode.mp4")
            first = _next_output_path(video, "offline", directory, "vtt")
            first.write_text("existing", encoding="utf-8")
            second = _next_output_path(video, "offline", directory, "vtt")
            self.assertNotEqual(first, second)
            self.assertEqual(second.suffix, ".vtt")
            self.assertEqual(first.read_text(encoding="utf-8"), "existing")

    def test_both_writers(self):
        segments = [{"start": 0.0, "end": 1.5, "text": "Hello"}]
        with tempfile.TemporaryDirectory() as tmp:
            srt = Path(tmp) / "sample.srt"
            vtt = Path(tmp) / "sample.vtt"
            save_srt(segments, srt)
            save_vtt(segments, vtt)
            self.assertIn("00:00:00,000", srt.read_text(encoding="utf-8"))
            self.assertTrue(vtt.read_text(encoding="utf-8").startswith("WEBVTT"))
            self.assertIn("00:00:00.000", vtt.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
