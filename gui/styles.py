"""Visual theme and layout constants for the CustomTkinter interface."""

from __future__ import annotations

import customtkinter as ctk

from config import GUI_APPEARANCE, GUI_THEME


COLOR_BG_DARK = "#0c0f16"
COLOR_BG_LIGHT = "#f4f5f7"

COLOR_PANEL_DARK = "#191d27"
COLOR_PANEL_LIGHT = "#ffffff"

COLOR_ACCENT = "#8b5cf6"
COLOR_ACCENT_HOVER = "#7c3aed"
COLOR_ACCENT_DISABLED = "#4b5563"

COLOR_SUCCESS = "#22c55e"
COLOR_WARNING = "#f59e0b"
COLOR_ERROR = "#ef4444"
COLOR_INFO = "#60a5fa"

COLOR_TEXT_DARK = "#f8fafc"
COLOR_TEXT_LIGHT = "#111827"

COLOR_MUTED_DARK = "#94a3b8"
COLOR_MUTED_LIGHT = "#6b7280"

COLOR_BORDER_DARK = "#2b3040"
COLOR_BORDER_LIGHT = "#d1d5db"

COLOR_LOG_BG_DARK = "#10131c"
COLOR_LOG_BG_LIGHT = "#f9fafb"

COLOR_REVIEW_MEDIUM = "#f59e0b"
COLOR_REVIEW_HIGH = "#ef4444"


FONT_FAMILY = "Segoe UI"

FONT_TITLE = (FONT_FAMILY, 20, "bold")
FONT_SUBTITLE = (FONT_FAMILY, 14)
FONT_BODY = (FONT_FAMILY, 13)
FONT_SMALL = (FONT_FAMILY, 11)
FONT_MONO = ("Consolas", 12)
FONT_BUTTON = (FONT_FAMILY, 13, "bold")


PAD_XS = 4
PAD_SM = 8
PAD_MD = 12
PAD_LG = 16
PAD_XL = 24

RADIUS_SM = 6
RADIUS_MD = 10
RADIUS_LG = 14


def apply_theme() -> None:
    ctk.set_appearance_mode(GUI_THEME)
    ctk.set_default_color_theme(GUI_APPEARANCE)


def is_dark() -> bool:
    return ctk.get_appearance_mode().lower() == "dark"


def color(name: str) -> str:
    mapping = {
        "bg": (COLOR_BG_LIGHT, COLOR_BG_DARK),
        "panel": (COLOR_PANEL_LIGHT, COLOR_PANEL_DARK),
        "sidebar": ("#eef0f6", "#121622"),
        "preview": ("#e5e7eb", "#090c12"),
        "timeline": ("#f1f3f8", "#141925"),
        "selection": ("#ddd6fe", "#4c1d95"),
        "hover": ("#e5e7eb", "#252b3a"),
        "accent_hover": (COLOR_ACCENT_HOVER, COLOR_ACCENT_HOVER),
        "text": (COLOR_TEXT_LIGHT, COLOR_TEXT_DARK),
        "muted": (COLOR_MUTED_LIGHT, COLOR_MUTED_DARK),
        "border": (COLOR_BORDER_LIGHT, COLOR_BORDER_DARK),
        "log_bg": (COLOR_LOG_BG_LIGHT, COLOR_LOG_BG_DARK),
        "accent": (COLOR_ACCENT, COLOR_ACCENT),
        "success": (COLOR_SUCCESS, COLOR_SUCCESS),
        "warning": (COLOR_WARNING, COLOR_WARNING),
        "error": (COLOR_ERROR, COLOR_ERROR),
        "info": (COLOR_INFO, COLOR_INFO),
    }
    light, dark = mapping.get(name, ("#000000", "#ffffff"))
    return dark if is_dark() else light