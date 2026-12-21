"""CLI argument and GUI dispatch tests."""

from __future__ import annotations

import sys
import types

import main


def test_parser_accepts_gui_flag():
    args = main._build_parser().parse_args(["--gui"])
    assert args.gui is True
    assert args.video is None


def test_parser_keeps_cli_mode_as_default():
    args = main._build_parser().parse_args(["episode.mkv", "--engine", "offline"])
    assert args.gui is False
    assert args.video == "episode.mkv"
    assert args.engine == "offline"


def test_main_dispatches_to_gui(monkeypatch):
    calls = []

    fake_gui_package = types.ModuleType("gui")
    fake_gui_package.__path__ = []
    fake_gui_interface = types.ModuleType("gui.interface")
    fake_gui_interface.run_gui = lambda: calls.append("started")

    monkeypatch.setitem(sys.modules, "gui", fake_gui_package)
    monkeypatch.setitem(sys.modules, "gui.interface", fake_gui_interface)
    monkeypatch.setattr(main, "setup_logging", lambda: None)
    monkeypatch.setattr(main, "_check_config_or_warn", lambda: None)

    assert main.main(["--gui"]) == 0
    assert calls == ["started"]
