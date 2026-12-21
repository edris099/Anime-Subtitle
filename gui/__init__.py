"""Graphical user interface package with lazy public exports."""

from __future__ import annotations

from typing import Any

__all__ = ["MainWindow", "run_gui"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from gui.interface import MainWindow, run_gui

        return {"MainWindow": MainWindow, "run_gui": run_gui}[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
