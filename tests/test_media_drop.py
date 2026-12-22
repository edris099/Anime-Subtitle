from types import SimpleNamespace
from unittest.mock import Mock

from gui.interface import MainWindow


def test_drop_selects_single_existing_file(tmp_path):
    media = tmp_path / "sample video.mp4"
    media.touch()
    window = SimpleNamespace(
        _worker=None, _subtitle_worker=None,
        tk=SimpleNamespace(splitlist=lambda _: (str(media),)),
        _video_var=Mock(), _inspect_selected_media=Mock(),
    )
    MainWindow._on_media_drop(window, SimpleNamespace(data="ignored"))
    window._video_var.set.assert_called_once_with(str(media.resolve()))
    window._inspect_selected_media.assert_called_once_with(str(media.resolve()))


def test_drop_ignored_while_worker_running():
    window = SimpleNamespace(_worker=SimpleNamespace(is_running=lambda: True),
                             _subtitle_worker=None)
    MainWindow._on_media_drop(window, SimpleNamespace(data="ignored"))


def test_drop_rejected_for_multiple_files(monkeypatch):
    warning = Mock()
    monkeypatch.setattr("gui.interface.messagebox.showwarning", warning)
    window = SimpleNamespace(_worker=None, _subtitle_worker=None,
                             tk=SimpleNamespace(splitlist=lambda _: ("a", "b")))
    MainWindow._on_media_drop(window, SimpleNamespace(data="ignored"))
    warning.assert_called_once()
