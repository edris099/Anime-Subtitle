"""Main application window.

Layout (top to bottom):

* Header with the application title and theme toggle.
* Settings panel: video picker, engine/model/language selectors, chunk and
  overlap inputs, Cloudflare credentials button, output directory picker.
* Action bar: Start / Cancel buttons and a status label.
* Progress bar with a stage label.
* Results panel: tabbed view showing generated segments and quality flags,
  plus the path of the exported SRT file.
* Log panel: live tail of the in-memory logger.

The interface never blocks on I/O: all transcription work happens on
``TranscriptionWorker`` and the Tk main loop drains its event queue through
``after``.
"""

from __future__ import annotations

import base64
import math
import queue
import subprocess
import threading
import tkinter as tk
from datetime import datetime, timezone
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog
from typing import Any, Callable

import customtkinter as ctk
from tkinterdnd2 import DND_FILES, TkinterDnD

from engines.cloudflare import CloudflareEngine

from core.projects import (
    backup_subtitle_file,
    build_resume_fingerprint,
    load_resume_checkpoint,
    resume_checkpoint_matches,
    save_resume_checkpoint,
    create_project,
    default_projects_root,
    export_project_zip,
    list_projects,
    open_project,
    update_project,
)
from config import (
    DEFAULT_CHUNK_LENGTH_SECONDS,
    DEFAULT_MODEL,
    DEFAULT_OVERLAP_SECONDS,
    CLOUDFLARE_CONNECT_TIMEOUT_SECONDS,
    CLOUDFLARE_READ_TIMEOUT_SECONDS,
    CLOUDFLARE_RETRY_COUNT,
    GUI_MIN_HEIGHT,
    GUI_MIN_WIDTH,
    GUI_WINDOW_TITLE,
    OUTPUT_DIR,
    SUPPORTED_LANGUAGES,
    validate_config,
)
from gui.subtitle_session import build_subtitle_session
from gui.temp_files import TemporaryFilesDialog
from gui.styles import (
    FONT_BODY,
    FONT_BUTTON,
    FONT_MONO,
    FONT_SMALL,
    FONT_SUBTITLE,
    FONT_TITLE,
    PAD_LG,
    PAD_MD,
    PAD_SM,
    PAD_XS,
    RADIUS_MD,
    apply_theme,
    color,
)
from gui.worker import (
    SubtitleExtractionConfig,
    SubtitleExtractionWorker,
    TranscriptionWorker,
    WorkerConfig,
)
from utils.hardware import (
    assess_model_compatibility,
    get_device_capabilities,
    get_disk_space_warning,
    get_model_profile,
    get_model_resource_warning,
    recommend_installed_model,
    validate_device_selection,
)
from utils.logger import get_logger, get_recent_logs, setup_logging
from utils.model_manager import (
    download_model_with_consent,
    find_cached_model,
    list_cached_models,
    remove_cached_model,
)
from utils.media import extract_subtitle_track, probe_media
from subtitle.alignment import offset_segments
from subtitle.editor import apply_segment_text_edits, apply_translation_text
from subtitle.srt import save_srt
from subtitle.vtt import save_vtt
from utils.security import (
    delete_credentials,
    get_credential_source,
    has_credentials,
    save_credentials,
)

_logger = get_logger("gui.interface")

_POLL_INTERVAL_MS = 100


class CredentialsDialog(ctk.CTkToplevel):
    """Modal dialog for managing Cloudflare credentials."""

    def __init__(self, parent: ctk.CTk) -> None:
        super().__init__(parent)
        self.title("Cloudflare Credentials")
        self.geometry("480x260")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self._account_var = ctk.StringVar()
        self._token_var = ctk.StringVar()

        ctk.CTkLabel(
            self,
            text="Cloudflare Workers AI credentials",
            font=FONT_SUBTITLE,
            text_color=color("text"),
        ).pack(pady=(PAD_LG, PAD_SM))

        form = ctk.CTkFrame(self, fg_color="transparent")
        form.pack(fill="x", padx=PAD_LG)

        ctk.CTkLabel(form, text="Account ID", font=FONT_SMALL,
                     text_color=color("muted")).grid(row=0, column=0, sticky="w", pady=PAD_XS)
        ctk.CTkEntry(form, textvariable=self._account_var, width=360).grid(
            row=0, column=1, sticky="ew", padx=(PAD_SM, 0), pady=PAD_XS
        )

        ctk.CTkLabel(form, text="API Token", font=FONT_SMALL,
                     text_color=color("muted")).grid(row=1, column=0, sticky="w", pady=PAD_XS)
        ctk.CTkEntry(form, textvariable=self._token_var, show="•", width=360).grid(
            row=1, column=1, sticky="ew", padx=(PAD_SM, 0), pady=PAD_XS
        )

        form.grid_columnconfigure(1, weight=1)

        self._status_label = ctk.CTkLabel(
            self, text="", font=FONT_SMALL, text_color=color("muted")
        )
        self._status_label.pack(pady=(PAD_SM, 0))

        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.pack(pady=PAD_MD)

        ctk.CTkButton(buttons, text="Save", width=100, command=self._on_save).pack(
            side="left", padx=PAD_XS
        )
        ctk.CTkButton(
            buttons, text="Delete", width=100, fg_color=color("error"),
            hover_color="#b91c1c", command=self._on_delete
        ).pack(side="left", padx=PAD_XS)
        ctk.CTkButton(
            buttons, text="Close", width=100, fg_color="transparent",
            border_width=1, text_color=color("text"), command=self.destroy
        ).pack(side="left", padx=PAD_XS)

        self._refresh_status()

    def _refresh_status(self) -> None:
        source = get_credential_source()
        if source == "none":
            self._status_label.configure(
                text="No credentials stored.", text_color=color("warning")
            )
        else:
            self._status_label.configure(
                text=f"Credentials source: {source}", text_color=color("success")
            )

    def _on_save(self) -> None:
        try:
            save_credentials(self._account_var.get(), self._token_var.get())
        except Exception as exc:
            messagebox.showerror("Error", str(exc), parent=self)
            return
        self._account_var.set("")
        self._token_var.set("")
        self._refresh_status()

    def _on_delete(self) -> None:
        try:
            delete_credentials()
        except Exception as exc:
            messagebox.showerror("Error", str(exc), parent=self)
            return
        self._refresh_status()


class SubtitleEditorDialog(ctk.CTkToplevel):
    """Cue-by-cue text editor that never changes subtitle timing."""

    def __init__(
        self,
        parent: ctk.CTk,
        segments: list[dict[str, Any]],
        on_save: Callable[[list[dict[str, Any]], bool], None],
    ) -> None:
        super().__init__(parent)
        self.title("Edit / translate subtitle cues")
        self.geometry("980x680")
        self.minsize(760, 520)
        self.transient(parent)
        self.grab_set()

        self._segments = apply_segment_text_edits(segments, {})
        self._on_save = on_save
        self._index = 0
        self._translation_var = ctk.BooleanVar(value=False)

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(
            self,
            text="Edit or translate each cue. Original text and timestamps are preserved.",
            font=FONT_BODY,
            text_color=color("muted"),
            wraplength=900,
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=PAD_LG, pady=PAD_MD)

        list_frame = ctk.CTkFrame(self, fg_color=color("panel"), corner_radius=RADIUS_MD)
        list_frame.grid(row=1, column=0, sticky="nsew", padx=(PAD_LG, PAD_SM), pady=(0, PAD_MD))
        list_frame.grid_rowconfigure(0, weight=1)
        list_frame.grid_columnconfigure(0, weight=1)

        self._cue_list = tk.Listbox(
            list_frame,
            width=34,
            activestyle="dotbox",
            exportselection=False,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            background=color("panel"),
            foreground=color("text"),
            selectbackground=color("accent"),
            selectforeground="#ffffff",
            font=FONT_MONO,
        )
        self._cue_list.grid(row=0, column=0, sticky="nsew", padx=PAD_XS, pady=PAD_XS)
        list_scroll = tk.Scrollbar(list_frame, orient="vertical", command=self._cue_list.yview)
        list_scroll.grid(row=0, column=1, sticky="ns", pady=PAD_XS)
        self._cue_list.configure(yscrollcommand=list_scroll.set)

        for index, segment in enumerate(self._segments, start=1):
            self._cue_list.insert(
                "end",
                f"{index:04d}  {self._format_time(segment['start'])}",
            )
        self._cue_list.bind("<<ListboxSelect>>", self._on_list_select)

        editor = ctk.CTkFrame(self, fg_color="transparent")
        editor.grid(row=1, column=1, sticky="nsew", padx=(PAD_SM, PAD_LG), pady=(0, PAD_MD))
        editor.grid_columnconfigure(0, weight=1)
        editor.grid_rowconfigure(2, weight=1)
        editor.grid_rowconfigure(4, weight=2)

        self._cue_heading = ctk.CTkLabel(
            editor, text="", font=FONT_SUBTITLE, text_color=color("text")
        )
        self._cue_heading.grid(row=0, column=0, sticky="w", pady=(0, PAD_SM))

        ctk.CTkLabel(
            editor, text="Original transcript", font=FONT_SMALL,
            text_color=color("muted"),
        ).grid(row=1, column=0, sticky="w")

        self._original_box = ctk.CTkTextbox(
            editor, height=140, font=FONT_BODY, wrap="word",
        )
        self._original_box.grid(row=2, column=0, sticky="nsew", pady=(PAD_XS, PAD_MD))
        self._original_box.configure(state="disabled")

        ctk.CTkLabel(
            editor, text="Edited / translated text", font=FONT_SMALL,
            text_color=color("muted"),
        ).grid(row=3, column=0, sticky="w")

        self._edited_box = ctk.CTkTextbox(
            editor, font=FONT_BODY, wrap="word",
        )
        self._edited_box.grid(row=4, column=0, sticky="nsew", pady=(PAD_XS, PAD_SM))

        self._translation_check = ctk.CTkCheckBox(
            editor,
            text="Save this cue set as a translation (separate from the original)",
            variable=self._translation_var,
            font=FONT_SMALL,
        )
        self._translation_check.grid(row=5, column=0, sticky="w", pady=(PAD_XS, 0))

        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=2, column=0, columnspan=2, sticky="ew", padx=PAD_LG, pady=(0, PAD_LG))
        footer.grid_columnconfigure(0, weight=1)

        self._counter_label = ctk.CTkLabel(
            footer, text="", font=FONT_SMALL, text_color=color("muted")
        )
        self._counter_label.grid(row=0, column=0, sticky="w")

        navigation = ctk.CTkFrame(footer, fg_color="transparent")
        navigation.grid(row=0, column=1, sticky="e")
        ctk.CTkButton(
            navigation, text="Previous", width=90,
            fg_color="transparent", border_width=1, text_color=color("text"),
            command=self._previous,
        ).pack(side="left", padx=(0, PAD_XS))
        ctk.CTkButton(
            navigation, text="Next", width=90,
            fg_color="transparent", border_width=1, text_color=color("text"),
            command=self._next,
        ).pack(side="left", padx=PAD_XS)
        ctk.CTkButton(
            navigation, text="Cancel", width=90,
            fg_color="transparent", border_width=1, text_color=color("text"),
            command=self.destroy,
        ).pack(side="left", padx=PAD_XS)
        ctk.CTkButton(
            navigation, text="Save changes", width=130,
            command=self._save,
        ).pack(side="left", padx=(PAD_XS, 0))

        if self._segments:
            self._load_index(0)

    @staticmethod
    def _format_time(value: float) -> str:
        milliseconds = round(float(value) * 1000)
        hours, remainder = divmod(milliseconds, 3_600_000)
        minutes, remainder = divmod(remainder, 60_000)
        seconds, millis = divmod(remainder, 1000)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"

    def _store_current(self) -> bool:
        if not self._segments:
            return False
        edited = self._edited_box.get("1.0", "end-1c")
        try:
            self._segments = apply_segment_text_edits(
                self._segments, {self._index: edited}
            )
        except (TypeError, ValueError, IndexError) as exc:
            messagebox.showerror("Invalid cue text", str(exc), parent=self)
            return False
        return True

    def _load_index(self, index: int) -> None:
        if not self._segments:
            return
        self._index = max(0, min(index, len(self._segments) - 1))
        segment = self._segments[self._index]
        self._cue_heading.configure(
            text=(
                f"Cue {self._index + 1} of {len(self._segments)}  ·  "
                f"{self._format_time(segment['start'])} → "
                f"{self._format_time(segment['end'])}"
            )
        )
        self._original_box.configure(state="normal")
        self._original_box.delete("1.0", "end")
        source = getattr(self, "_source_segments", None)
        original_text = (
            source[self._index].get("text", "")
            if source and self._index < len(source)
            else segment.get("text", "")
        )
        self._original_box.insert("1.0", original_text)
        self._original_box.configure(state="disabled")
        self._edited_box.delete("1.0", "end")
        self._edited_box.insert("1.0", segment.get("text", ""))
        self._cue_list.selection_clear(0, "end")
        self._cue_list.selection_set(self._index)
        self._cue_list.activate(self._index)
        self._cue_list.see(self._index)
        self._counter_label.configure(
            text=f"{self._index + 1} / {len(self._segments)} cues"
        )

    def set_source_segments(self, segments: list[dict[str, Any]]) -> None:
        self._source_segments = [dict(item) for item in segments]
        self._load_index(self._index)

    def _on_list_select(self, _event=None) -> None:
        selection = self._cue_list.curselection()
        if not selection:
            return
        target = int(selection[0])
        if target == self._index:
            return
        if not self._store_current():
            self._cue_list.selection_clear(0, "end")
            self._cue_list.selection_set(self._index)
            return
        self._load_index(target)

    def _previous(self) -> None:
        if self._store_current():
            self._load_index(self._index - 1)

    def _next(self) -> None:
        if self._store_current():
            self._load_index(self._index + 1)

    def _save(self) -> None:
        if not self._store_current():
            return
        try:
            self._on_save(
                [dict(segment) for segment in self._segments],
                self._translation_var.get(),
            )
        except Exception as exc:
            messagebox.showerror("Could not save edited subtitles", str(exc), parent=self)
            return
        self.destroy()


class QualityReviewDialog(ctk.CTkToplevel):
    """Show the complete transcript and quality findings before writing exports."""

    def __init__(
        self,
        parent: ctk.CTk,
        result: dict[str, Any],
        on_decision: Callable[[bool], None],
    ) -> None:
        super().__init__(parent)
        self._on_decision = on_decision
        self._decided = False
        self.title("Review subtitles before export")
        self.geometry("980x720")
        self.minsize(720, 520)
        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self._decline)

        heading = ctk.CTkLabel(
            self,
            text="Review the transcript and quality warnings",
            font=FONT_SUBTITLE,
        )
        heading.pack(anchor="w", padx=PAD_LG, pady=(PAD_LG, PAD_SM))

        report = result.get("quality_report") or {}
        score = report.get("score")
        counts = report.get("issue_counts") or {}
        score_text = (
            f"Heuristic score: {score}/100 | "
            f"{counts.get('high', 0)} high, {counts.get('medium', 0)} medium, "
            f"{counts.get('low', 0)} low warning(s). "
            "This score does not verify meaning or translation accuracy."
            if isinstance(score, int) and not isinstance(score, bool)
            else "Quality score unavailable; inspect the transcript manually."
        )
        ctk.CTkLabel(
            self,
            text=score_text,
            font=FONT_SMALL,
            wraplength=900,
            justify="left",
        ).pack(anchor="w", padx=PAD_LG, pady=(0, PAD_SM))

        text_box = ctk.CTkTextbox(self, font=FONT_MONO, wrap="word")
        text_box.pack(fill="both", expand=True, padx=PAD_LG, pady=PAD_SM)
        lines = [
            "PROPOSED OUTPUTS (not written yet)",
            *[
                f"{name.upper()}: {path}"
                for name, path in (result.get("output_paths") or {}).items()
            ],
            "",
            "QUALITY FINDINGS",
        ]
        for issue in report.get("issues", []):
            if not isinstance(issue, dict):
                continue
            index = issue.get("segment_index", "?")
            lines.append(
                f"{str(issue.get('severity', 'info')).upper()} — cue {index}: "
                f"{issue.get('message', issue.get('code', 'Review'))}"
            )
        duplicates = report.get("duplicate_candidates", [])
        for candidate in duplicates:
            if isinstance(candidate, dict):
                lines.append(
                    f"POSSIBLE DUPLICATE — cues {candidate.get('first_index')} and "
                    f"{candidate.get('second_index')} "
                    f"({candidate.get('similarity', 0):.0%} text similarity)."
                )
        if not report.get("issues") and not duplicates:
            lines.append("No automatic quality warnings were found.")
        for note in report.get("notes", []):
            lines.append(f"NOTE — {note}")

        lines.extend(["", "COMPLETE TRANSCRIPT"])
        for index, segment in enumerate(result.get("segments", []), start=1):
            start = segment.get("start", 0.0)
            end = segment.get("end", 0.0)
            text = str(segment.get("text", ""))
            lines.append(f"{index:04d} [{start:7.2f} -> {end:7.2f}]")
            lines.append(text)
            lines.append("")
        text_box.insert("1.0", "\n".join(lines))
        text_box.configure(state="disabled")

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.pack(fill="x", padx=PAD_LG, pady=(PAD_SM, PAD_LG))
        ctk.CTkButton(
            actions,
            text="Approve and export",
            command=self._approve,
        ).pack(side="right", padx=(PAD_SM, 0))
        ctk.CTkButton(
            actions,
            text="Do not export",
            fg_color="transparent",
            border_width=1,
            command=self._decline,
        ).pack(side="right")

        self.grab_set()
        self.focus_force()

    def _finish(self, approved: bool) -> None:
        if self._decided:
            return
        self._decided = True
        self._on_decision(approved)
        self.destroy()

    def _approve(self) -> None:
        self._finish(True)

    def _decline(self) -> None:
        self._finish(False)


class MainWindow(ctk.CTk, TkinterDnD.DnDWrapper):
    """Top-level application window."""

    def __init__(self) -> None:
        super().__init__()
        apply_theme()

        self.title(GUI_WINDOW_TITLE)
        self.geometry(f"{GUI_MIN_WIDTH + 80}x{GUI_MIN_HEIGHT + 100}")
        self.minsize(GUI_MIN_WIDTH, GUI_MIN_HEIGHT + 80)

        self._worker: TranscriptionWorker | None = None
        self._subtitle_worker: SubtitleExtractionWorker | None = None
        self._poll_job: str | None = None
        self._last_result: dict[str, Any] | None = None
        self._review_dialog: QualityReviewDialog | None = None
        self._current_project: dict[str, Any] | None = None
        self._closing = False
        self._model_download_queue: queue.Queue[tuple[str, str, str]] = queue.Queue()
        self._model_download_thread: threading.Thread | None = None
        self._cloud_check_queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self._cloud_check_thread: threading.Thread | None = None

        # StringVars
        self._video_var = ctk.StringVar()
        self._output_dir_var = ctk.StringVar(value=str(OUTPUT_DIR))
        self._export_srt_var = ctk.BooleanVar(value=True)
        self._export_vtt_var = ctk.BooleanVar(value=False)
        self._export_txt_var = ctk.BooleanVar(value=False)
        self._audio_track_var = ctk.StringVar(value="Automatic (first audio track)")
        self._audio_track_choices: dict[str, int | None] = {
            "Automatic (first audio track)": None
        }
        self._subtitle_track_var = ctk.StringVar(value="No internal subtitle track")
        self._subtitle_track_choices: dict[str, int | None] = {
            "No internal subtitle track": None
        }
        self._subtitle_track_details: dict[str, dict[str, Any]] = {}
        self._ocr_language_var = ctk.StringVar(value="")
        self._sync_offset_var = ctk.StringVar(value="0")
        self._engine_var = ctk.StringVar(value="offline")
        self._model_var = ctk.StringVar(value=DEFAULT_MODEL)
        self._model_selection_user_changed = False
        self._auto_model_selection_job = None
        self._auto_model_selection_ready = False
        self._device_var = ctk.StringVar(value="cpu")
        self._compute_type_var = ctk.StringVar(value="int8")
        self._language_var = ctk.StringVar(value="auto")
        self._chunk_var = ctk.StringVar(value=f"{DEFAULT_CHUNK_LENGTH_SECONDS:g}")
        self._overlap_var = ctk.StringVar(value=f"{DEFAULT_OVERLAP_SECONDS:g}")
        self._cloud_retry_var = ctk.StringVar(value=str(CLOUDFLARE_RETRY_COUNT))
        self._cloud_connect_timeout_var = ctk.StringVar(value=f"{CLOUDFLARE_CONNECT_TIMEOUT_SECONDS:g}")
        self._cloud_read_timeout_var = ctk.StringVar(value=f"{CLOUDFLARE_READ_TIMEOUT_SECONDS:g}")
        self._status_var = ctk.StringVar(value="Ready.")
        self._progress_stage_var = ctk.StringVar(value="")

        self._build_layout()
        TkinterDnD._require(self)
        self.drop_target_register(DND_FILES)
        self.dnd_bind('<<Drop>>', self._on_media_drop)
        self._refresh_engine_dependent_state()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_queue()

    # ------------------------------------------------------------------ #
    # Layout
    # ------------------------------------------------------------------ #

    def _build_layout(self) -> None:
        """Build the application shell with navigation and a focused editing workspace."""
        self.grid_columnconfigure(0, weight=0, minsize=196)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Global header
        header = ctk.CTkFrame(self, fg_color=color("panel"), corner_radius=0, height=76)
        header.grid(row=0, column=0, columnspan=2, sticky="ew")
        header.grid_propagate(False)
        header.grid_columnconfigure(0, weight=1)
        brand = ctk.CTkFrame(header, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="w", padx=PAD_LG, pady=PAD_SM)
        ctk.CTkLabel(
            brand, text="AnimeSubtitle", font=("Segoe UI", 21, "bold"),
            text_color=color("text"),
        ).pack(anchor="w")
        ctk.CTkLabel(
            brand, text="LOCAL-FIRST SUBTITLE STUDIO", font=("Segoe UI", 9, "bold"),
            text_color=color("muted"),
        ).pack(anchor="w", pady=(1, 0))

        toolbar = ctk.CTkFrame(header, fg_color="transparent")
        toolbar.grid(row=0, column=1, sticky="e", padx=PAD_LG, pady=PAD_SM)
        for label, action in (
            ("New project", self._create_new_project),
            ("Open project", self._open_project_dialog),
            ("Recent", self._show_project_history),
            ("Export ZIP", self._export_current_project),
            ("Temp files", self._manage_temporary_files),
            ("Credentials", self._open_credentials),
            ("Activity log", self._toggle_log),
        ):
            ctk.CTkButton(
                toolbar, text=label, width=92, height=34, corner_radius=8,
                fg_color="transparent", border_width=1,
                border_color=color("border"), text_color=color("text"),
                hover_color=color("hover"), command=action,
            ).pack(side="left", padx=3)

        # Persistent left navigation
        sidebar = ctk.CTkFrame(self, fg_color=color("sidebar"), corner_radius=0, width=196)
        sidebar.grid(row=1, column=0, sticky="nsew")
        sidebar.grid_propagate(False)
        ctk.CTkLabel(
            sidebar, text="WORKSPACE", font=("Segoe UI", 10, "bold"),
            text_color=color("muted"),
        ).pack(anchor="w", padx=18, pady=(22, 10))

        # Main work area
        workspace = ctk.CTkFrame(self, fg_color=color("bg"), corner_radius=0)
        self._workspace = workspace
        workspace.grid(row=1, column=1, sticky="nsew", padx=(0, PAD_LG), pady=PAD_MD)
        workspace.grid_columnconfigure(0, weight=1)
        workspace.grid_rowconfigure(3, weight=1)

        settings = ctk.CTkTabview(
            workspace, height=230, corner_radius=RADIUS_LG,
            segmented_button_selected_color=color("accent"),
            segmented_button_selected_hover_color=color("accent_hover"),
            segmented_button_unselected_color=color("panel"),
            segmented_button_unselected_hover_color=color("hover"),
        )
        settings.grid(row=0, column=0, sticky="ew", pady=(0, PAD_SM))
        self._settings_tabs = settings
        self._settings_pages = {}
        page_titles = ("Media", "Processing", "Export", "Subtitle tools")
        for title in page_titles:
            page = settings.add(title)
            page.grid_columnconfigure(0, weight=1)
            content = ctk.CTkScrollableFrame(page, height=176, fg_color="transparent")
            content.grid(row=0, column=0, sticky="nsew")
            content.grid_columnconfigure(1, weight=1)
            content.grid_columnconfigure(3, weight=1)
            self._settings_pages[title] = content
            ctk.CTkButton(
                sidebar, text=title, height=40, anchor="w", corner_radius=8,
                fg_color="transparent", hover_color=color("hover"),
                text_color=color("text"),
                command=lambda name=title: settings.set(name),
            ).pack(fill="x", padx=10, pady=3)
        self._build_settings_row(self._settings_pages["Media"])

        ctk.CTkFrame(sidebar, height=1, fg_color=color("border")).pack(
            fill="x", padx=16, pady=16
        )
        ctk.CTkLabel(
            sidebar, text="PROJECT", font=("Segoe UI", 10, "bold"),
            text_color=color("muted"),
        ).pack(anchor="w", padx=18, pady=(0, 8))
        for label, action in (
            ("Model library", self._show_model_inventory),
            ("Credentials", self._open_credentials),
            ("Activity log", self._toggle_log),
        ):
            ctk.CTkButton(
                sidebar, text=label, height=34, anchor="w", corner_radius=8,
                fg_color="transparent", hover_color=color("hover"),
                text_color=color("muted"), command=action,
            ).pack(fill="x", padx=10, pady=2)

        # Processing controls and live status
        control_row = ctk.CTkFrame(workspace, fg_color="transparent")
        control_row.grid(row=1, column=0, sticky="ew", pady=(0, PAD_SM))
        control_row.grid_columnconfigure(0, weight=1)
        self._status_chip = ctk.CTkLabel(
            control_row, textvariable=self._status_var, anchor="w",
            font=FONT_SMALL, text_color=color("muted"),
        )
        self._status_chip.grid(row=0, column=0, sticky="w", padx=PAD_XS)
        self._start_button = ctk.CTkButton(
            control_row, text="▶  Start transcription", width=190, height=40,
            font=FONT_BUTTON, corner_radius=9, command=self._on_start,
        )
        self._start_button.grid(row=0, column=1, sticky="e", padx=(PAD_SM, PAD_XS))
        self._cancel_button = ctk.CTkButton(
            control_row, text="Cancel", width=100, height=40,
            font=FONT_BUTTON, corner_radius=9, fg_color=color("error"),
            hover_color="#b91c1c", command=self._on_cancel, state="disabled",
        )
        self._cancel_button.grid(row=0, column=2, sticky="e", padx=PAD_XS)

        progress_card = ctk.CTkFrame(
            workspace, fg_color=color("panel"), corner_radius=RADIUS_MD
        )
        progress_card.grid(row=2, column=0, sticky="ew", pady=(0, PAD_SM))
        progress_card.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            progress_card, text="PROCESSING", font=("Segoe UI", 9, "bold"),
            text_color=color("muted"),
        ).grid(row=0, column=0, sticky="w", padx=PAD_MD, pady=(PAD_SM, 0))
        self._progress_bar = ctk.CTkProgressBar(progress_card, height=8)
        self._progress_bar.grid(row=1, column=0, sticky="ew", padx=PAD_MD, pady=PAD_SM)
        self._progress_bar.set(0)

        # Results workspace: preview/metadata alongside transcript and cue timeline.
        self._results_frame = ctk.CTkFrame(
            workspace, fg_color=color("panel"), corner_radius=RADIUS_LG
        )
        self._results_frame.grid(row=3, column=0, sticky="nsew", pady=(0, PAD_SM))
        self._results_frame.grid_columnconfigure(1, weight=1)
        self._results_frame.grid_rowconfigure(1, weight=1)

        results_header = ctk.CTkFrame(self._results_frame, fg_color="transparent")
        results_header.grid(row=0, column=0, columnspan=2, sticky="ew",
                            padx=PAD_MD, pady=(PAD_MD, PAD_SM))
        results_header.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            results_header, text="Subtitle workspace", font=FONT_SUBTITLE,
            text_color=color("text"),
        ).grid(row=0, column=0, sticky="w")
        ctk.CTkButton(
            results_header, text="Edit cues", width=110, height=32,
            fg_color="transparent", border_width=1, text_color=color("text"),
            command=self._open_cue_editor,
        ).grid(row=0, column=1, padx=PAD_XS)
        ctk.CTkButton(
            results_header, text="Import translation", width=145, height=32,
            fg_color="transparent", border_width=1, text_color=color("text"),
            command=self._import_translation_txt,
        ).grid(row=0, column=2, padx=PAD_XS)

        preview = ctk.CTkFrame(
            self._results_frame, fg_color=color("preview"), corner_radius=RADIUS_MD
        )
        preview.grid(row=1, column=0, sticky="nsew", padx=(PAD_MD, PAD_SM), pady=(0, PAD_SM))
        preview.grid_columnconfigure(0, weight=1)
        preview.grid_rowconfigure(0, weight=1)
        self._preview_canvas = tk.Canvas(
            preview, background=color("preview"), highlightthickness=0,
            borderwidth=0, height=210,
        )
        self._preview_canvas.grid(row=0, column=0, sticky="nsew", padx=PAD_XS, pady=PAD_XS)
        self._preview_canvas.create_text(
            170, 92, text="VIDEO PREVIEW", fill=color("muted"),
            font=("Segoe UI", 11, "bold"),
        )
        self._preview_canvas.create_text(
            170, 120, text="Choose a media file to inspect its streams",
            fill=color("muted"), font=("Segoe UI", 9),
        )
        ctk.CTkLabel(
            preview, text="MEDIA MONITOR", font=("Segoe UI", 9, "bold"),
            text_color=color("muted"),
        ).grid(row=1, column=0, sticky="w", padx=PAD_SM, pady=(0, PAD_XS))

        transcript_panel = ctk.CTkFrame(self._results_frame, fg_color="transparent")
        transcript_panel.grid(row=1, column=1, sticky="nsew", padx=(PAD_SM, PAD_MD), pady=(0, PAD_SM))
        transcript_panel.grid_columnconfigure(0, weight=1)
        transcript_panel.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(
            transcript_panel, text="TRANSCRIPT  /  CUES",
            font=("Segoe UI", 9, "bold"), text_color=color("muted"),
        ).grid(row=0, column=0, sticky="w", pady=(0, PAD_XS))
        self._results_text = ctk.CTkTextbox(
            transcript_panel, font=FONT_MONO, wrap="word", corner_radius=RADIUS_MD,
        )
        self._results_text.grid(row=1, column=0, sticky="nsew")
        self._results_text.configure(state="disabled")

        timeline = ctk.CTkFrame(
            self._results_frame, fg_color=color("timeline"), corner_radius=RADIUS_MD
        )
        timeline.grid(row=2, column=0, columnspan=2, sticky="ew",
                      padx=PAD_MD, pady=(0, PAD_MD))
        timeline.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            timeline, text="CUE TIMELINE", font=("Segoe UI", 9, "bold"),
            text_color=color("muted"),
        ).grid(row=0, column=0, sticky="w", padx=PAD_SM, pady=(PAD_XS, 0))
        self._timeline_canvas = tk.Canvas(
            timeline, height=38, background=color("timeline"),
            highlightthickness=0, borderwidth=0,
        )
        self._timeline_canvas.grid(row=1, column=0, sticky="ew", padx=PAD_SM, pady=PAD_XS)
        self._timeline_segments: list[dict[str, Any]] = []
        self._preview_photo: tk.PhotoImage | None = None
        self._timeline_canvas.bind("<Configure>", self._draw_timeline)
        self._timeline_canvas.bind("<Button-1>", self._select_timeline_cue)
        self._cue_text_ranges: dict[int, tuple[str, str]] = {}
        self._selected_cue_index: int | None = None

        # Log remains available on demand; it is not allowed to crowd the editor.
        self._log_frame = ctk.CTkFrame(workspace, fg_color=color("panel"), corner_radius=RADIUS_MD)
        self._log_text = ctk.CTkTextbox(self._log_frame, font=FONT_MONO, wrap="word")
        self._log_text.pack(fill="both", expand=True, padx=PAD_MD, pady=PAD_MD)
        self._log_text.configure(state="disabled")
        self._log_visible = False

    def _build_settings_row(self, parent: ctk.CTkFrame) -> None:
        # Video row
        ctk.CTkLabel(parent, text="Media file", font=FONT_SMALL,
                     text_color=color("muted")).grid(
            row=0, column=0, sticky="w", padx=(PAD_MD, PAD_SM), pady=(PAD_MD, PAD_XS)
        )
        ctk.CTkEntry(parent, textvariable=self._video_var, font=FONT_BODY).grid(
            row=0, column=1, columnspan=3, sticky="ew", pady=(PAD_MD, PAD_XS)
        )
        ctk.CTkButton(parent, text="Browse", width=80, command=self._browse_video).grid(
            row=0, column=4, padx=(PAD_SM, PAD_MD), pady=(PAD_MD, PAD_XS)
        )

        parent = self._settings_pages["Processing"]
        # Engine row
        ctk.CTkLabel(parent, text="Engine", font=FONT_SMALL,
                     text_color=color("muted")).grid(
            row=1, column=0, sticky="w", padx=(PAD_MD, PAD_SM), pady=PAD_XS
        )
        engine_menu = ctk.CTkOptionMenu(
            parent, variable=self._engine_var, values=["offline", "cloudflare"],
            command=lambda _v: self._refresh_engine_dependent_state(),
        )
        engine_menu.grid(row=1, column=1, sticky="ew", pady=PAD_XS)

        ctk.CTkLabel(parent, text="Language", font=FONT_SMALL,
                     text_color=color("muted")).grid(
            row=1, column=2, sticky="w", padx=(PAD_MD, PAD_SM), pady=PAD_XS
        )
        self._language_menu = ctk.CTkOptionMenu(
            parent, variable=self._language_var,
            values=["auto"] + list(SUPPORTED_LANGUAGES),
        )
        self._language_menu.grid(row=1, column=3, sticky="ew", padx=(0, PAD_MD), pady=PAD_XS)

        # Model / chunk / overlap
        ctk.CTkLabel(parent, text="Model", font=FONT_SMALL,
                     text_color=color("muted")).grid(
            row=2, column=0, sticky="w", padx=(PAD_MD, PAD_SM), pady=PAD_XS
        )
        self._model_menu = ctk.CTkOptionMenu(
            parent,
            variable=self._model_var,
            values=["tiny", "base", "small", "medium", "large-v3"],
            command=self._on_model_selected,
        )
        self._model_menu.grid(row=2, column=1, sticky="ew", pady=PAD_XS)

        ctk.CTkLabel(parent, text="Chunk / Overlap", font=FONT_SMALL,
                     text_color=color("muted")).grid(
            row=2, column=2, sticky="w", padx=(PAD_MD, PAD_SM), pady=PAD_XS
        )
        chunk_row = ctk.CTkFrame(parent, fg_color="transparent")
        chunk_row.grid(row=2, column=3, sticky="ew", padx=(0, PAD_MD), pady=PAD_XS)
        ctk.CTkEntry(chunk_row, textvariable=self._chunk_var, width=70).pack(
            side="left", padx=(0, PAD_SM)
        )
        ctk.CTkEntry(chunk_row, textvariable=self._overlap_var, width=70).pack(side="left")
        ctk.CTkButton(
            chunk_row, text="?", width=28, height=26,
            command=lambda: messagebox.showinfo(
                "Chunk / Overlap",
                "Chunk: duration of each audio segment in seconds. Larger values "
                "may use more memory; smaller values create more segments.\n"
                "Overlap: shared audio between adjacent segments in seconds. "
                "More overlap may reduce cut-off words but increases processing.\n"
                "Suggested starting point: 30 s / 3 s. Overlap must be smaller than Chunk.\n\n"
                "قطعه: مدت هر بخش صوتی به ثانیه. مقدار بزرگ‌تر ممکن است حافظهٔ بیشتری مصرف کند؛ "
                "مقدار کوچک‌تر تعداد بخش‌ها را افزایش می‌دهد.\n"
                "هم‌پوشانی: مدت صوت مشترک دو بخش مجاور به ثانیه. مقدار بیشتر ممکن است "
                "قطع کلمات را کاهش دهد، اما پردازش را بیشتر می‌کند.\n"
                "پیشنهاد اولیه: ۳۰ / ۳ ثانیه. هم‌پوشانی باید کمتر از مدت قطعه باشد.",
                parent=parent,
            ),
        ).pack(side="left", padx=(PAD_XS, 0))

        # Offline hardware row. These settings are user-selected and are
        # never silently changed by the application.
        ctk.CTkLabel(
            parent, text="Processing device", font=FONT_SMALL,
            text_color=color("muted"),
        ).grid(row=3, column=0, sticky="w", padx=(PAD_MD, PAD_SM), pady=PAD_XS)
        self._device_menu = ctk.CTkOptionMenu(
            parent,
            variable=self._device_var,
            values=["cpu", "cuda"],
            command=lambda _value: self._refresh_hardware_status(),
        )
        self._device_menu.grid(row=3, column=1, sticky="ew", pady=PAD_XS)

        ctk.CTkLabel(
            parent, text="Compute type", font=FONT_SMALL,
            text_color=color("muted"),
        ).grid(row=3, column=2, sticky="w", padx=(PAD_MD, PAD_SM), pady=PAD_XS)
        self._compute_menu = ctk.CTkOptionMenu(
            parent,
            variable=self._compute_type_var,
            values=["int8", "int8_float32", "float32", "float16", "int8_float16"],
            command=lambda _value: self._refresh_hardware_status(),
        )
        self._compute_menu.grid(
            row=3, column=3, sticky="ew", padx=(0, PAD_MD), pady=PAD_XS
        )

        self._hardware_status_label = ctk.CTkLabel(
            parent, text="", font=FONT_SMALL, text_color=color("warning"),
            anchor="w", justify="left", wraplength=760,
        )
        cloud_settings = ctk.CTkFrame(parent, fg_color="transparent")
        cloud_settings.grid(
            row=4, column=0, columnspan=4, sticky="ew",
            padx=PAD_MD, pady=(0, PAD_XS),
        )
        ctk.CTkLabel(cloud_settings, text="Cloud retries", font=FONT_SMALL).pack(side="left", padx=(0, PAD_XS))
        ctk.CTkEntry(cloud_settings, textvariable=self._cloud_retry_var, width=48).pack(side="left", padx=(0, PAD_MD))
        ctk.CTkLabel(cloud_settings, text="Connect timeout (s)", font=FONT_SMALL).pack(side="left", padx=(0, PAD_XS))
        ctk.CTkEntry(cloud_settings, textvariable=self._cloud_connect_timeout_var, width=58).pack(side="left", padx=(0, PAD_MD))
        ctk.CTkLabel(cloud_settings, text="Read timeout (s)", font=FONT_SMALL).pack(side="left", padx=(0, PAD_XS))
        ctk.CTkEntry(cloud_settings, textvariable=self._cloud_read_timeout_var, width=58).pack(side="left")

        self._hardware_status_label.grid(row=5, column=0, columnspan=4, sticky="ew", padx=PAD_MD, pady=PAD_XS)
        model_actions = ctk.CTkFrame(parent, fg_color="transparent")
        model_actions.grid(
            row=4, column=4, sticky="e", padx=(PAD_XS, PAD_MD), pady=(0, PAD_XS)
        )
        self._cloud_check_button = ctk.CTkButton(
            model_actions,
            text="Test Cloudflare",
            width=112,
            height=28,
            fg_color="transparent",
            border_width=1,
            text_color=color("text"),
            command=self._test_cloudflare_connection,
        )
        self._cloud_check_button.pack(side="left", padx=(0, PAD_XS))
        self._download_model_button = ctk.CTkButton(
            model_actions,
            text="Download model",
            width=116,
            height=28,
            fg_color="transparent",
            border_width=1,
            text_color=color("text"),
            command=self._download_selected_model,
        )
        self._download_model_button.pack(side="left", padx=(0, PAD_XS))
        self._model_inventory_button = ctk.CTkButton(
            model_actions,
            text="Models…",
            width=76,
            height=28,
            fg_color="transparent",
            border_width=1,
            text_color=color("text"),
            command=self._show_model_inventory,
        )
        self._model_inventory_button.pack(side="left")

        parent = self._settings_pages["Export"]
        # Output row
        ctk.CTkLabel(
            parent, text="Output", font=FONT_SMALL, text_color=color("muted")
        ).grid(
            row=0, column=0, sticky="w", padx=(PAD_MD, PAD_SM), pady=(PAD_XS, PAD_MD)
        )
        ctk.CTkEntry(parent, textvariable=self._output_dir_var, font=FONT_BODY).grid(
            row=0, column=1, columnspan=3, sticky="ew", pady=(PAD_XS, PAD_MD)
        )
        ctk.CTkButton(parent, text="Browse", width=80, command=self._browse_output).grid(
            row=0, column=4, padx=(PAD_SM, PAD_MD), pady=(PAD_XS, PAD_MD)
        )

        ctk.CTkLabel(
            parent, text="Export formats", font=FONT_SMALL,
            text_color=color("muted"),
        ).grid(row=1, column=0, sticky="w", padx=(PAD_MD, PAD_SM), pady=(0, PAD_MD))
        export_row = ctk.CTkFrame(parent, fg_color="transparent")
        export_row.grid(
            row=1, column=1, columnspan=4, sticky="w",
            padx=(0, PAD_MD), pady=(0, PAD_MD),
        )
        for label, variable in (
            ("SRT", self._export_srt_var),
            ("WebVTT", self._export_vtt_var),
            ("TXT", self._export_txt_var),
        ):
            ctk.CTkCheckBox(
                export_row, text=label, variable=variable,
                font=FONT_SMALL, width=100,
            ).pack(side="left", padx=(0, PAD_LG))

        parent = self._settings_pages["Subtitle tools"]
        ctk.CTkLabel(
            parent, text="Audio track", font=FONT_SMALL,
            text_color=color("muted"),
        ).grid(row=0, column=0, sticky="w", padx=(PAD_MD, PAD_SM), pady=(0, PAD_XS))
        self._audio_track_menu = ctk.CTkOptionMenu(
            parent,
            variable=self._audio_track_var,
            values=["Automatic (first audio track)"],
            width=260,
        )
        self._audio_track_menu.grid(
            row=0, column=1, columnspan=2, sticky="w",
            padx=(0, PAD_MD), pady=(0, PAD_XS),
        )
        self._media_info_label = ctk.CTkLabel(
            parent,
            text="Select a media file to inspect its streams.",
            font=FONT_SMALL,
            text_color=color("muted"),
            anchor="w",
            justify="left",
            wraplength=760,
        )
        self._media_info_label.grid(
            row=1, column=0, columnspan=5, sticky="ew",
            padx=PAD_MD, pady=(0, PAD_XS),
        )

        ctk.CTkLabel(
            parent, text="Embedded subtitle", font=FONT_SMALL,
            text_color=color("muted"),
        ).grid(row=2, column=0, sticky="w", padx=(PAD_MD, PAD_SM), pady=(0, PAD_MD))
        self._subtitle_track_menu = ctk.CTkOptionMenu(
            parent,
            variable=self._subtitle_track_var,
            values=["No internal subtitle track"],
            width=280,
            command=self._on_subtitle_track_selected,
        )
        self._subtitle_track_menu.grid(
            row=2, column=1, columnspan=2, sticky="w",
            padx=(0, PAD_SM), pady=(0, PAD_MD),
        )
        self._extract_subtitle_button = ctk.CTkButton(
            parent, text="Extract subtitle", width=140,
            command=self._extract_selected_subtitle,
        )
        self._extract_subtitle_button.grid(
            row=2, column=3, sticky="w", padx=(0, PAD_MD), pady=(0, PAD_MD)
        )

        ctk.CTkLabel(
            parent,
            text="PGS OCR language (e.g. eng, jpn, fas)",
            font=FONT_SMALL,
            text_color=color("muted"),
        ).grid(row=3, column=0, sticky="w", padx=(PAD_MD, PAD_SM), pady=(0, PAD_MD))
        self._ocr_language_entry = ctk.CTkEntry(
            parent,
            textvariable=self._ocr_language_var,
            placeholder_text="Use track language",
            width=190,
        )
        self._ocr_language_entry.grid(
            row=3, column=1, columnspan=2, sticky="w",
            padx=(0, PAD_SM), pady=(0, PAD_MD),
        )

        subtitle_tools = ctk.CTkFrame(parent, fg_color="transparent")
        subtitle_tools.grid(
            row=4, column=0, columnspan=5, sticky="ew",
            padx=PAD_MD, pady=(0, PAD_MD),
        )
        ctk.CTkButton(
            subtitle_tools, text="Import SRT / VTT", width=140,
            command=self._import_external_subtitle,
        ).pack(side="left", padx=(0, PAD_SM))
        ctk.CTkLabel(
            subtitle_tools, text="Shift (seconds)", font=FONT_SMALL,
            text_color=color("muted"),
        ).pack(side="left", padx=(PAD_SM, PAD_XS))
        ctk.CTkEntry(
            subtitle_tools, textvariable=self._sync_offset_var, width=90,
        ).pack(side="left", padx=(0, PAD_SM))
        ctk.CTkButton(
            subtitle_tools, text="Apply offset", width=110,
            command=self._apply_subtitle_offset,
        ).pack(side="left", padx=(0, PAD_SM))
        ctk.CTkButton(
            subtitle_tools, text="Save synchronized subtitle", width=190,
            fg_color="transparent", border_width=1, text_color=color("text"),
            command=self._save_current_subtitle,
        ).pack(side="left")

    # ------------------------------------------------------------------ #
    # Settings helpers
    # ------------------------------------------------------------------ #

    def _refresh_engine_dependent_state(self) -> None:
        engine = self._engine_var.get()
        offline = engine == "offline"
        if not offline and self._auto_model_selection_job is not None:
            try:
                self.after_cancel(self._auto_model_selection_job)
            except Exception:
                pass
            self._auto_model_selection_job = None
            self._start_button.configure(state="normal")
            self._status_var.set("Online engine selected; automatic model selection cancelled.")

        state = "normal" if offline else "disabled"
        self._model_menu.configure(state=state)
        self._language_menu.configure(state=state)
        self._device_menu.configure(state=state)
        self._compute_menu.configure(state=state)
        if hasattr(self, "_download_model_button"):
            self._download_model_button.configure(state=state)
        if hasattr(self, "_model_inventory_button"):
            self._model_inventory_button.configure(state=state)
        if hasattr(self, "_cloud_check_button"):
            check_running = bool(
                self._cloud_check_thread and self._cloud_check_thread.is_alive()
            )
            self._cloud_check_button.configure(
                state="normal" if not offline and not check_running else "disabled"
            )

        if not offline and self._language_var.get() != "auto":
            self._language_var.set("auto")
        self._refresh_hardware_status()

    def _refresh_hardware_status(self) -> None:
        """Show compatibility/resource warnings without changing selections."""
        if not hasattr(self, "_hardware_status_label"):
            return
        if self._engine_var.get() != "offline":
            self._hardware_status_label.configure(text="")
            return

        device = self._device_var.get().strip().lower()
        compute_type = self._compute_type_var.get().strip()
        capabilities = get_device_capabilities(device)

        if not capabilities.available:
            message = capabilities.message
            text_color = color("warning")
        elif compute_type not in capabilities.compute_types:
            supported = ", ".join(capabilities.compute_types)
            message = (
                f"{compute_type} is not supported on {device.upper()}. "
                f"Available choices on this computer: {supported}. "
                "Choose a compatible compute type; no automatic change will be made."
            )
            text_color = color("warning")
        else:
            message = get_model_resource_warning(self._model_var.get(), device)
            if not message:
                message = (
                    f"{device.upper()} / {compute_type} is available on this computer. "
                    "The application will use exactly this selection."
                )
            text_color = color("warning") if "may" in message or "demanding" in message else color("success")

        self._hardware_status_label.configure(text=message, text_color=text_color)

    # ------------------------------------------------------------------ #
    # Project lifecycle
    # ------------------------------------------------------------------ #

    def _project_settings_snapshot(self) -> dict[str, Any]:
        return {
            "engine": self._engine_var.get(),
            "model_size": self._model_var.get(),
            "device": self._device_var.get(),
            "compute_type": self._compute_type_var.get(),
            "language": self._language_var.get(),
            "chunk_length": self._chunk_var.get(),
            "overlap": self._overlap_var.get(),
            "export_formats": [
                fmt for fmt, enabled in (
                    ("srt", self._export_srt_var.get()),
                    ("vtt", self._export_vtt_var.get()),
                    ("txt", self._export_txt_var.get()),
                ) if enabled
            ],
            "output_directory": self._output_dir_var.get(),
        }

    def _save_project_state(
        self,
        *,
        status: str | None = None,
        result: dict[str, Any] | None = None,
        history_event: str | None = None,
        checkpoint: dict[str, Any] | None = None,
    ) -> None:
        if not self._current_project:
            return

        changes: dict[str, Any] = {
            "settings": self._project_settings_snapshot(),
            "source_media_path": (
                str(Path(self._video_var.get()).expanduser().resolve())
                if self._video_var.get().strip() and Path(self._video_var.get()).is_file()
                else self._current_project.get("source_media_path")
            ),
        }
        if status is not None:
            changes["status"] = status
        if checkpoint is not None:
            changes["checkpoint"] = checkpoint
        elif status == "completed":
            changes["checkpoint"] = None

        if result is not None:
            output_paths = result.get("output_paths") or {}
            changes["outputs"] = {
                **self._current_project.get("outputs", {}),
                **{str(key): str(value) for key, value in output_paths.items()},
            }

        if history_event:
            history = list(self._current_project.get("history") or [])
            history.append({
                "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "event": history_event,
                "status": status or self._current_project.get("status", "unknown"),
            })
            changes["history"] = history[-100:]

        try:
            self._current_project = update_project(
                self._current_project["project_path"], changes
            )
        except Exception as exc:
            _logger.exception("Could not save project state")
            messagebox.showwarning(
                "Project save warning",
                f"The project state could not be saved:\n{exc}",
                parent=self,
            )

    def _activate_project(self, project: dict[str, Any]) -> None:
        self._current_project = project
        exports_dir = Path(project["project_path"]) / "exports"
        exports_dir.mkdir(parents=True, exist_ok=True)
        self._output_dir_var.set(str(exports_dir))

        settings = project.get("settings") or {}
        if isinstance(settings, dict):
            self._engine_var.set(settings.get("engine", self._engine_var.get()))
            if settings.get("model_size"):
                self._model_selection_user_changed = True
            self._model_var.set(settings.get("model_size", self._model_var.get()))
            self._device_var.set(settings.get("device", self._device_var.get()))
            self._compute_type_var.set(
                settings.get("compute_type", self._compute_type_var.get())
            )
            self._language_var.set(settings.get("language", self._language_var.get()))
            self._chunk_var.set(str(settings.get("chunk_length", self._chunk_var.get())))
            self._overlap_var.set(str(settings.get("overlap", self._overlap_var.get())))
            export_formats = set(settings.get("export_formats", ["srt"]))
            self._export_srt_var.set("srt" in export_formats)
            self._export_vtt_var.set("vtt" in export_formats)
            self._export_txt_var.set("txt" in export_formats)
            self._refresh_engine_dependent_state()

        source = project.get("source_media_path")
        if isinstance(source, str) and Path(source).is_file():
            self._video_var.set(source)
            self._inspect_selected_media(source)
        else:
            self._video_var.set("")
            if source:
                self._media_info_label.configure(
                    text=f"Previous source file is unavailable: {source}",
                    text_color=color("warning"),
                )

        self.title(f"{GUI_WINDOW_TITLE} — {project['name']}")
        self._status_var.set(f"Project opened: {project['name']}")

    def _create_new_project(self) -> None:
        if self._worker and self._worker.is_running():
            messagebox.showwarning(
                "Processing active",
                "Wait for the current job to stop first.",
                parent=self,
            )
            return

        media = self._video_var.get().strip()
        suggested_name = (
            Path(media).stem if media and Path(media).is_file() else "New Project"
        )
        name = simpledialog.askstring(
            "New project",
            "Project name:",
            initialvalue=suggested_name,
            parent=self,
        )
        if name is None:
            return

        try:
            project = create_project(
                name,
                source_media_path=media if media and Path(media).is_file() else None,
            )
        except Exception as exc:
            messagebox.showerror("Could not create project", str(exc), parent=self)
            return

        if self._current_project:
            self._save_project_state(status="closed")
        self._activate_project(project)
        self._save_project_state(status="created", history_event="created")
        messagebox.showinfo(
            "Project created",
            f"Project saved locally at:\n{project['project_path']}",
            parent=self,
        )

    def _load_project(self, project_path: str | Path) -> None:
        if self._worker and self._worker.is_running():
            messagebox.showwarning(
                "Processing active",
                "Wait for the current job to stop first.",
                parent=self,
            )
            return
        try:
            project = open_project(project_path)
        except Exception as exc:
            messagebox.showerror("Could not open project", str(exc), parent=self)
            return
        if self._current_project:
            self._save_project_state(status="closed")
        self._activate_project(project)

    def _open_project_dialog(self) -> None:
        selected = filedialog.askopenfilename(
            title="Open AnimeSubtitle project",
            initialdir=str(default_projects_root()),
            filetypes=[
                ("AnimeSubtitle project", "project.json"),
                ("JSON files", "*.json"),
                ("All files", "*.*"),
            ],
        )
        if selected:
            self._load_project(selected)

    def _show_project_history(self) -> None:
        projects = list_projects()
        if not projects:
            messagebox.showinfo(
                "Recent projects", "No local projects were found.", parent=self
            )
            return

        window = ctk.CTkToplevel(self)
        window.title("Recent projects")
        window.geometry("560x440")
        window.transient(self)
        window.grab_set()

        ctk.CTkLabel(
            window,
            text="Recent local projects",
            font=FONT_SUBTITLE,
            text_color=color("text"),
        ).pack(anchor="w", padx=PAD_LG, pady=(PAD_LG, PAD_SM))

        items = ctk.CTkScrollableFrame(window, label_text="")
        items.pack(fill="both", expand=True, padx=PAD_LG, pady=(0, PAD_LG))
        for project in projects[:50]:
            modified = project.get("updated_at", "")
            title = f"{project.get('name', 'Unnamed')} · {project.get('status', 'unknown')}"
            description = f"{modified} · {project.get('project_path', '')}"
            card = ctk.CTkFrame(items, fg_color="transparent")
            card.pack(fill="x", pady=PAD_XS)
            ctk.CTkButton(
                card,
                text=title,
                anchor="w",
                command=lambda path=project["project_path"]: (
                    window.destroy(), self._load_project(path)
                ),
            ).pack(fill="x")
            ctk.CTkLabel(
                card,
                text=description,
                font=FONT_SMALL,
                text_color=color("muted"),
                anchor="w",
                justify="left",
                wraplength=480,
            ).pack(fill="x", padx=PAD_SM, pady=(0, PAD_XS))

    def _manage_temporary_files(self) -> None:
        """Open explicit cleanup for retained intermediates in the active project."""
        if not self._current_project:
            messagebox.showwarning(
                "No project",
                "Create or open a project before managing temporary files.",
                parent=self,
            )
            return
        if (
            (self._worker and self._worker.is_running())
            or (self._subtitle_worker and self._subtitle_worker.is_running())
        ):
            messagebox.showwarning(
                "Processing active",
                "Temporary files cannot be deleted while a processing task is running.",
                parent=self,
            )
            return
        TemporaryFilesDialog(self, self._current_project["project_path"])

    def _export_current_project(self) -> None:
        if not self._current_project:
            messagebox.showwarning(
                "No project", "Create or open a project first.", parent=self
            )
            return

        suggested = f"{self._current_project['name']}.zip"
        selected = filedialog.asksaveasfilename(
            title="Export project ZIP",
            initialdir=str(Path(self._current_project["project_path"]).parent),
            initialfile=suggested,
            defaultextension=".zip",
            filetypes=[("ZIP archive", "*.zip")],
        )
        if not selected:
            return

        include_media = False
        source = self._current_project.get("source_media_path")
        if source and Path(source).is_file():
            include_media = messagebox.askyesno(
                "Include source media?",
                "Include the original video/audio file in this ZIP? The archive may be large.",
                parent=self,
            )
        try:
            output = export_project_zip(
                self._current_project["project_path"],
                selected,
                include_media=include_media,
            )
        except Exception as exc:
            messagebox.showerror("Project export failed", str(exc), parent=self)
            return
        messagebox.showinfo(
            "Project exported", f"ZIP created at:\n{output}", parent=self
        )

    def _on_media_drop(self, event: Any) -> None:
        """Accept one existing media file using Tk's platform-aware list parser."""
        if any(worker is not None and worker.is_running()
               for worker in (self._worker, self._subtitle_worker)):
            return
        paths = self.tk.splitlist(event.data)
        if len(paths) != 1 or not Path(paths[0]).is_file():
            messagebox.showwarning("Media selection", "Drop one existing media file.", parent=self)
            return
        path = str(Path(paths[0]).resolve())
        self._video_var.set(path)
        self._inspect_selected_media(path)

    def _browse_video(self) -> None:
        path = filedialog.askopenfilename(
            title="Select video or audio",
            filetypes=[
                ("Media files", "*.mp4 *.mkv *.avi *.mov *.webm *.m4v *.ts *.mp3 *.wav *.flac"),
                ("Video files", "*.mp4 *.mkv *.avi *.mov *.webm *.m4v *.ts"),
                ("Audio files", "*.mp3 *.wav *.flac"),
                ("All files", "*.*"),
            ],
        )
        if path:
            self._video_var.set(path)
            self._inspect_selected_media(path)

    def _load_video_preview(self, media_path: str) -> None:
        """Decode one lightweight preview frame without adding a playback dependency."""
        canvas = getattr(self, "_preview_canvas", None)
        if canvas is None:
            return
        canvas.delete("all")
        self._preview_photo = None
        try:
            from utils.audio import _require_binary

            ffmpeg = _require_binary("ffmpeg")
            command = [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", "00:00:01",
                "-i", str(Path(media_path).expanduser().resolve()),
                "-frames:v", "1", "-vf",
                "scale=640:360:force_original_aspect_ratio=decrease",
                "-f", "image2pipe", "-vcodec", "png", "pipe:1",
            ]
            completed = subprocess.run(
                command, capture_output=True, timeout=20, check=False,
            )
            if completed.returncode != 0 or not completed.stdout:
                raise RuntimeError("FFmpeg could not decode a preview frame.")
            self._preview_photo = tk.PhotoImage(
                master=self, data=base64.b64encode(completed.stdout).decode("ascii")
            )
            width = max(canvas.winfo_width(), 340)
            height = max(canvas.winfo_height(), 210)
            canvas.create_image(width // 2, height // 2, image=self._preview_photo)
            canvas.create_rectangle(
                8, 8, 118, 29, fill="#111827", outline="",
            )
            canvas.create_text(
                63, 18, text="STILL PREVIEW", fill="#ffffff",
                font=("Segoe UI", 8, "bold"),
            )
        except Exception as exc:
            canvas.create_text(
                170, 88, text="PREVIEW UNAVAILABLE",
                fill=color("warning"), font=("Segoe UI", 10, "bold"),
            )
            canvas.create_text(
                170, 116, text=str(exc)[:72], fill=color("muted"),
                font=("Segoe UI", 8),
            )

    def _inspect_selected_media(self, media_path: str) -> None:
        """Show FFprobe metadata, stream choices, and a still-frame preview."""
        try:
            info = probe_media(media_path)
            if info.get("video_streams"):
                self._load_video_preview(media_path)
            else:
                self._preview_canvas.delete("all")
                self._preview_canvas.create_text(
                    170, 88, text="AUDIO SOURCE", fill=color("info"),
                    font=("Segoe UI", 11, "bold"),
                )
                self._preview_canvas.create_text(
                    170, 116, text=Path(media_path).name[:54],
                    fill=color("muted"), font=("Segoe UI", 8),
                )
        except Exception as exc:
            self._audio_track_choices = {"Automatic (first audio track)": None}
            self._audio_track_var.set("Automatic (first audio track)")
            self._audio_track_menu.configure(values=["Automatic (first audio track)"])
            self._subtitle_track_choices = {"No internal subtitle track": None}
            self._subtitle_track_details = {}
            self._subtitle_track_var.set("No internal subtitle track")
            self._subtitle_track_menu.configure(values=["No internal subtitle track"])
            self._ocr_language_var.set("")
            self._media_info_label.configure(
                text=f"Media inspection unavailable: {exc}",
                text_color=color("warning"),
            )
            return

        streams = info.get("audio_streams", [])
        choices: dict[str, int | None] = {}
        labels: list[str] = []
        for position, stream in enumerate(streams, start=1):
            stream_index = stream.get("index")
            if not isinstance(stream_index, int):
                continue
            parts = [f"Track {position}", f"stream {stream_index}"]
            if stream.get("language"):
                parts.append(str(stream["language"]))
            if stream.get("title"):
                parts.append(str(stream["title"]))
            if stream.get("codec"):
                parts.append(str(stream["codec"]))
            label = " · ".join(parts)
            labels.append(label)
            choices[label] = stream_index

        if labels:
            default_label = labels[0]
            choices = {
                "Automatic (first audio track)": choices[default_label],
                **choices,
            }
            labels.insert(0, "Automatic (first audio track)")
        else:
            choices = {"No audio track detected": None}
            labels = ["No audio track detected"]

        self._audio_track_choices = choices
        self._audio_track_menu.configure(values=labels)
        self._audio_track_var.set(labels[0])

        subtitle_choices: dict[str, int | None] = {}
        subtitle_details: dict[str, dict[str, Any]] = {}
        subtitle_labels: list[str] = []
        subtitle_streams = info.get("subtitle_streams", [])
        for position, stream in enumerate(subtitle_streams, start=1):
            stream_index = stream.get("index")
            if not isinstance(stream_index, int):
                continue
            parts = [f"Subtitle {position}", f"stream {stream_index}"]
            if stream.get("language"):
                parts.append(str(stream["language"]))
            if stream.get("title"):
                parts.append(str(stream["title"]))
            parts.append(str(stream.get("codec") or "unknown"))
            if stream.get("ocr_supported"):
                parts.append("PGS image · OCR supported")
            elif not stream.get("extractable"):
                parts.append("image-based / OCR unavailable")
            label = " · ".join(parts)
            subtitle_labels.append(label)
            subtitle_choices[label] = stream_index
            subtitle_details[label] = dict(stream)

        if not subtitle_labels:
            subtitle_labels = ["No internal subtitle track"]
            subtitle_choices = {"No internal subtitle track": None}
            subtitle_details = {}
        self._subtitle_track_choices = subtitle_choices
        self._subtitle_track_details = subtitle_details
        self._subtitle_track_menu.configure(values=subtitle_labels)
        self._subtitle_track_var.set(subtitle_labels[0])
        self._on_subtitle_track_selected(subtitle_labels[0])

        duration = info.get("duration")
        duration_text = f"{duration:.1f} s" if isinstance(duration, (int, float)) else "unknown"
        video_streams = info.get("video_streams", [])
        video_text = "audio-only"
        if video_streams:
            first_video = video_streams[0]
            width = first_video.get("width")
            height = first_video.get("height")
            video_text = f"{width}×{height}" if width and height else "video stream detected"
        self._media_info_label.configure(
            text=(
                f"Duration: {duration_text} · Format: {info.get('format_name', 'unknown')} "
                f"· Video: {video_text} · Audio tracks: {len(streams)} "
                f"· Subtitle tracks: {len(subtitle_streams)}"
            ),
            text_color=color("muted"),
        )

    def _on_subtitle_track_selected(self, selection: str | None = None) -> None:
        """Pre-fill the OCR language from the selected subtitle track metadata."""
        label = selection or self._subtitle_track_var.get()
        details = self._subtitle_track_details.get(label, {})
        language = str(details.get("language") or "").strip()
        self._ocr_language_var.set(
            "" if language.lower() in {"", "und", "unknown"} else language
        )

    def _extract_selected_subtitle(self) -> None:
        """Extract a text subtitle or OCR a bitmap PGS track into editable SRT."""
        media_path = self._video_var.get().strip()
        if not media_path or not Path(media_path).is_file():
            messagebox.showwarning(
                "No media selected",
                "Select a media file before extracting an embedded subtitle.",
            )
            return

        subtitle_stream_index = self._subtitle_track_choices.get(
            self._subtitle_track_var.get()
        )
        if subtitle_stream_index is None:
            messagebox.showwarning(
                "No subtitle track selected",
                "The selected media has no internal subtitle track.",
            )
            return

        selected_label = self._subtitle_track_var.get()
        details = self._subtitle_track_details.get(selected_label, {})
        output_dir = self._output_dir_var.get().strip() or None
        if details.get("ocr_supported"):
            if self._worker is not None and self._worker.is_running():
                messagebox.showwarning(
                    "Transcription in progress",
                    "Wait for the current transcription to finish before starting PGS OCR.",
                )
                return
            if self._subtitle_worker is not None and self._subtitle_worker.is_running():
                messagebox.showwarning(
                    "OCR already running",
                    "A PGS subtitle OCR task is already running.",
                )
                return
            language = self._ocr_language_var.get().strip()
            if not language:
                messagebox.showwarning(
                    "OCR language required",
                    "The track has no language tag. Enter its language code, for example eng or jpn.",
                )
                return
            self._extract_subtitle_button.configure(state="disabled")
            self._start_button.configure(state="disabled")
            self._cancel_button.configure(state="normal")
            self._status_var.set("Extracting PGS subtitle and running OCR…")
            self._subtitle_worker = SubtitleExtractionWorker(
                SubtitleExtractionConfig(
                    media_path=media_path,
                    subtitle_stream_index=subtitle_stream_index,
                    ocr_language=language,
                    output_dir=output_dir,
                    project_path=(
                        self._current_project["project_path"]
                        if self._current_project else None
                    ),
                )
            )
            self._subtitle_worker.start()
            return

        try:
            output_path = extract_subtitle_track(
                media_path,
                subtitle_stream_index,
                output_dir=output_dir,
            )
        except Exception as exc:
            messagebox.showerror("Subtitle extraction failed", str(exc))
            return

        messagebox.showinfo(
            "Subtitle extracted",
            f"Subtitle track saved to:\n{output_path}",
        )

    def _load_subtitle_into_results(
        self,
        subtitle_path: str | Path,
        *,
        engine: str,
        source_type: str,
        language: str | None,
    ) -> int:
        """Load a timed subtitle into the shared results/editor session."""
        result = build_subtitle_session(
            subtitle_path,
            engine=engine,
            source_type=source_type,
            language=language,
        )
        self._last_result = result
        count = len(result["segments"])
        self._status_var.set(f"Loaded {count} subtitle cues from {Path(subtitle_path).name}.")
        self._render_results(result)
        return count

    def _import_external_subtitle(self) -> None:
        """Load an external SRT or WebVTT file into the subtitle results view."""
        selected = filedialog.askopenfilename(
            title="Import external subtitle",
            filetypes=[
                ("Subtitle files", "*.srt *.vtt *.webvtt"),
                ("SubRip", "*.srt"),
                ("WebVTT", "*.vtt *.webvtt"),
                ("All files", "*.*"),
            ],
        )
        if not selected:
            return

        try:
            self._load_subtitle_into_results(
                selected,
                engine="external subtitle",
                source_type="external",
                language=None,
            )
        except Exception as exc:
            messagebox.showerror("Subtitle import failed", str(exc))

    def _open_cue_editor(self) -> None:
        if not self._last_result or not self._last_result.get("segments"):
            messagebox.showwarning(
                "No subtitles loaded",
                "Transcribe media or import an SRT/WebVTT file first.",
                parent=self,
            )
            return

        segments = self._last_result["segments"]
        self._last_result.setdefault(
            "source_segments", [dict(item) for item in segments]
        )
        dialog = SubtitleEditorDialog(
            self,
            segments,
            self._commit_edited_segments,
        )
        dialog.set_source_segments(self._last_result["source_segments"])

    def _commit_edited_segments(
        self,
        segments: list[dict[str, Any]],
        is_translation: bool,
    ) -> None:
        if not self._last_result:
            raise RuntimeError("No subtitle result is active.")

        source = (
            self._last_result.get("source_path")
            or self._last_result.get("video_path")
            or self._video_var.get().strip()
        )
        stem = Path(str(source)).stem if source else "subtitles"
        suffix = "translation" if is_translation else "edited"
        key = "translation_srt" if is_translation else "edited_srt"

        if self._current_project:
            project_dir = Path(self._current_project["project_path"])
            destination_dir = (
                project_dir / "translations"
                if is_translation
                else project_dir / "transcripts" / "edited"
            )
            destination_dir.mkdir(parents=True, exist_ok=True)
            destination = destination_dir / f"{stem}_{suffix}.srt"
        else:
            selected = filedialog.asksaveasfilename(
                title="Save translated subtitle" if is_translation else "Save edited subtitle",
                initialfile=f"{stem}_{suffix}.srt",
                defaultextension=".srt",
                filetypes=[("SubRip", "*.srt")],
                parent=self,
            )
            if not selected:
                raise RuntimeError("Save cancelled; no changes were committed.")
            destination = Path(selected)

        if destination.exists() and self._current_project:
            backup_subtitle_file(self._current_project["project_path"], destination)

        saved_path = save_srt(segments, destination)

        self._last_result["segments"] = [dict(item) for item in segments]
        if is_translation:
            self._last_result["translation_segments"] = [dict(item) for item in segments]
        else:
            self._last_result["edited_segments"] = [dict(item) for item in segments]
        self._last_result["output_path"] = str(saved_path)
        output_paths = dict(self._last_result.get("output_paths") or {})
        output_paths[key] = str(saved_path)
        self._last_result["output_paths"] = output_paths

        if self._current_project:
            self._save_project_state(
                status="translated" if is_translation else "edited",
                result={"output_paths": {key: str(saved_path)}},
                history_event=(
                    "translation saved" if is_translation else "edited subtitles saved"
                ),
            )

        self._status_var.set(
            f"{'Translation' if is_translation else 'Edited subtitles'} saved: "
            f"{saved_path.name}"
        )
        self._render_results(self._last_result)

    def _import_translation_txt(self) -> None:
        """Import one translated text line per cue while retaining original timing."""
        if not self._last_result or not self._last_result.get("segments"):
            messagebox.showwarning(
                "No subtitles loaded",
                "Transcribe media or import an SRT/WebVTT file first.",
                parent=self,
            )
            return

        selected = filedialog.askopenfilename(
            title="Import translated text",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
        )
        if not selected:
            return

        try:
            payload = Path(selected).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            messagebox.showerror("Translation import failed", str(exc), parent=self)
            return

        # Each physical line maps to one cue; do not silently discard blank
        # lines because that would shift every later translation by one cue.
        try:
            translated = apply_translation_text(self._last_result["segments"], payload)
        except (TypeError, ValueError) as exc:
            messagebox.showerror("Translation import failed", str(exc), parent=self)
            return

        self._last_result.setdefault(
            "source_segments",
            [dict(item) for item in self._last_result["segments"]],
        )
        self._commit_edited_segments(translated, is_translation=True)

    def _apply_subtitle_offset(self) -> None:
        """Shift all loaded cue timestamps by a signed number of seconds."""
        if not self._last_result or not self._last_result.get("segments"):
            messagebox.showwarning(
                "No subtitle loaded",
                "Import a subtitle or finish transcription before applying a time shift.",
            )
            return

        try:
            offset = float(self._sync_offset_var.get().strip())
        except (ValueError, OverflowError):
            messagebox.showerror(
                "Invalid time shift",
                "Enter a numeric offset in seconds. Use a negative value to move subtitles earlier.",
            )
            return
        if not math.isfinite(offset):
            messagebox.showerror("Invalid time shift", "The offset must be a finite number.")
            return

        current = self._last_result["segments"]
        try:
            shifted = offset_segments(current, offset)
        except (TypeError, ValueError) as exc:
            messagebox.showerror("Could not synchronize subtitles", str(exc))
            return
        if not shifted:
            messagebox.showerror(
                "No cues remain",
                "This offset moves every subtitle cue before time zero.",
            )
            return

        self._last_result["segments"] = [
            {"start": item.start, "end": item.end, "text": item.text}
            for item in shifted
        ]
        self._last_result["last_sync_offset_seconds"] = offset
        removed = len(current) - len(shifted)
        self._status_var.set(
            f"Applied {offset:+g}s offset. {removed} cue(s) before zero were removed."
        )
        self._render_results(self._last_result)

    def _save_current_subtitle(self) -> None:
        """Save the currently loaded timed cues as SRT or WebVTT."""
        if not self._last_result or not self._last_result.get("segments"):
            messagebox.showwarning("No subtitle loaded", "Load or create subtitles first.")
            return

        source = self._last_result.get("source_path") or self._last_result.get("video_path")
        initial_stem = Path(str(source)).stem if source else "subtitles"
        default_dir = (
            str(Path(self._current_project["project_path"]) / "exports")
            if self._current_project else ""
        )
        selected = filedialog.asksaveasfilename(
            title="Save synchronized subtitle",
            initialdir=default_dir or None,
            initialfile=f"{initial_stem}_synced.srt",
            defaultextension=".srt",
            filetypes=[
                ("SubRip", "*.srt"),
                ("WebVTT", "*.vtt"),
            ],
        )
        if not selected:
            return

        output = Path(selected)
        suffix = output.suffix.lower()
        writer = save_srt if suffix == ".srt" else save_vtt if suffix == ".vtt" else None
        if writer is None:
            messagebox.showerror("Unsupported format", "Choose an .srt or .vtt extension.")
            return

        try:
            if output.exists() and self._current_project:
                backup_subtitle_file(
                    self._current_project["project_path"], output
                )
            saved_path = writer(self._last_result["segments"], output)
        except Exception as exc:
            messagebox.showerror("Subtitle export failed", str(exc))
            return

        self._last_result["output_path"] = str(saved_path)
        self._last_result["output_paths"] = {suffix.lstrip("."): str(saved_path)}
        if self._current_project:
            self._save_project_state(
                status="edited",
                result={
                    "output_paths": {
                        f"synchronized_{suffix.lstrip('.')}": str(saved_path)
                    }
                },
                history_event="synchronized subtitle saved",
            )
        self._status_var.set(f"Saved synchronized subtitle: {saved_path.name}")
        self._render_results(self._last_result)

    def _browse_output(self) -> None:
        directory = filedialog.askdirectory(title="Select output directory")
        if directory:
            self._output_dir_var.set(directory)

    def _open_credentials(self) -> None:
        CredentialsDialog(self)

    def _toggle_log(self) -> None:
        self._log_visible = not self._log_visible
        if self._log_visible:
            self._log_frame.grid(row=4, column=0, sticky="ew", pady=(PAD_XS, 0))
            self._workspace.grid_rowconfigure(4, weight=1)
            self._refresh_log_text()
        else:
            self._log_frame.grid_remove()
            self._workspace.grid_rowconfigure(4, weight=0)

    def _refresh_log_text(self) -> None:
        self._log_text.configure(state="normal")
        self._log_text.delete("1.0", "end")
        for line in get_recent_logs(300):
            self._log_text.insert("end", line + "\n")
        self._log_text.see("end")
        self._log_text.configure(state="disabled")

    # ------------------------------------------------------------------ #
    # Start / cancel
    # ------------------------------------------------------------------ #

    def _show_model_inventory(self) -> None:
        """Show model inventory, resource estimates, compatibility, and recommendation."""
        if self._engine_var.get() != "offline":
            return
        try:
            inventory = list_cached_models()
            recommendation, _assessments = recommend_installed_model(
                inventory, self._device_var.get(), self._compute_type_var.get()
            )
        except Exception as exc:
            messagebox.showerror("Model inventory error", str(exc), parent=self)
            return

        dialog = ctk.CTkToplevel(self)
        dialog.title("Offline model inventory and comparison")
        dialog.geometry("900x560")
        dialog.minsize(720, 420)
        dialog.transient(self)
        dialog.grab_set()
        ctk.CTkLabel(
            dialog,
            text="Faster-Whisper model comparison",
            font=FONT_SUBTITLE,
            text_color=color("text"),
        ).pack(anchor="w", padx=PAD_LG, pady=(PAD_LG, PAD_XS))

        recommendation_text = (
            f"Recommended for {self._device_var.get().upper()} / "
            f"{self._compute_type_var.get()}: {recommendation}. "
            "Recommendation considers installed, healthy models and detected resources."
            if recommendation
            else (
                "No installed model could be confirmed compatible with the selected "
                "device and compute type. Check hardware/runtime status or verify "
                "resources manually."
            )
        )
        ctk.CTkLabel(
            dialog,
            text=recommendation_text,
            font=FONT_SMALL,
            text_color=color("success") if recommendation else color("warning"),
            wraplength=840,
            justify="left",
        ).pack(anchor="w", padx=PAD_LG, pady=(0, PAD_SM))

        headers = ctk.CTkFrame(dialog, fg_color="transparent")
        headers.pack(fill="x", padx=PAD_MD, pady=(0, PAD_XS))
        for label, width in (
            ("Model / status", 170),
            ("Quality*", 90),
            ("Speed*", 90),
            ("Download*", 90),
            ("RAM*", 75),
            ("Compatibility", 240),
        ):
            ctk.CTkLabel(
                headers, text=label, width=width, font=FONT_SMALL,
                text_color=color("muted"), anchor="w",
            ).pack(side="left", padx=PAD_XS)

        scroll = ctk.CTkScrollableFrame(dialog, fg_color="transparent")
        scroll.pack(fill="both", expand=True, padx=PAD_MD, pady=(0, PAD_SM))

        for item in inventory:
            model_size = str(item["model_size"])
            profile = get_model_profile(model_size)
            installed = bool(item["installed"])
            healthy = bool(item["healthy"])
            if not installed:
                status = "Not installed"
                compatibility = "Not evaluated: model is not installed."
                status_color = color("muted")
            elif not healthy:
                status = "Needs repair"
                compatibility = str(item.get("error") or "Model validation failed.")
                status_color = color("warning")
            else:
                status = "Installed · healthy"
                assessment = _assessments.get(model_size) or assess_model_compatibility(
                    model_size, self._device_var.get()
                )
                compatibility = f"{assessment['status'].title()}: {assessment['reason']}"
                status_color = (
                    color("success") if assessment["status"] == "compatible"
                    else color("warning")
                )
                if model_size == recommendation:
                    status += " · Recommended"

            row = ctk.CTkFrame(scroll, fg_color=color("panel"))
            row.pack(fill="x", padx=PAD_XS, pady=PAD_XS)
            values = (
                (f"{model_size}\n{status}", 170),
                (str(profile["quality"]), 90),
                (str(profile["speed"]), 90),
                (f"~{profile['download_mb']} MB", 90),
                (f"~{profile['ram_gb']} GB", 75),
                (compatibility, 240),
            )
            for index, (value, width) in enumerate(values):
                ctk.CTkLabel(
                    row,
                    text=value,
                    width=width,
                    font=FONT_SMALL,
                    text_color=(status_color if index in {0, 5} else color("text")),
                    anchor="w",
                    justify="left",
                    wraplength=width - 8,
                ).pack(side="left", padx=PAD_XS, pady=PAD_SM)
            if installed:
                active = (
                    self._engine_var.get() == "offline"
                    and model_size == self._model_var.get()
                )
                ctk.CTkButton(
                    row,
                    text="Active" if active else "Remove",
                    width=76,
                    state="disabled" if active else "normal",
                    fg_color="transparent" if active else color("error"),
                    command=lambda name=model_size, window=dialog: (
                        self._remove_cached_model_from_inventory(name, window)
                    ),
                ).pack(side="left", padx=PAD_XS, pady=PAD_SM)

        ctk.CTkLabel(
            dialog,
            text=(
                "* Quality, speed, download size, RAM and GPU memory figures are "
                "approximate planning estimates, not measured guarantees. "
                "CUDA compatibility also requires detectable/adequate VRAM. "
                "Removing a model requires confirmation; the selected offline model "
                "is protected. Inventory listing itself never changes model files."
            ),
            font=FONT_SMALL,
            text_color=color("muted"),
            wraplength=840,
            justify="left",
        ).pack(anchor="w", padx=PAD_LG, pady=(0, PAD_LG))

    def _remove_cached_model_from_inventory(
        self, model_size: str, dialog: ctk.CTkToplevel
    ) -> None:
        """Remove a non-active model only after an explicit confirmation."""
        if (
            (self._worker and self._worker.is_running())
            or (self._subtitle_worker and self._subtitle_worker.is_running())
            or (self._model_download_thread and self._model_download_thread.is_alive())
        ):
            messagebox.showwarning(
                "Model is busy",
                "Wait until background processing or model download has finished.",
                parent=dialog,
            )
            return
        if not messagebox.askyesno(
            "Remove offline model?",
            f"Remove the cached {model_size} model from this computer? "
            "This cannot be undone. The active offline model is protected.",
            parent=dialog,
        ):
            return
        active_model = (
            self._model_var.get() if self._engine_var.get() == "offline" else None
        )
        try:
            removed = remove_cached_model(
                model_size, active_model_size=active_model, confirmed=True
            )
        except Exception as exc:
            messagebox.showerror("Model removal failed", str(exc), parent=dialog)
            return
        if not removed:
            messagebox.showinfo(
                "Model not found",
                f"The {model_size} model is no longer in the local cache.",
                parent=dialog,
            )
        else:
            _logger.info("Removed cached offline model: %s", model_size)
            messagebox.showinfo(
                "Model removed",
                f"The cached {model_size} model was removed.",
                parent=dialog,
            )
        dialog.destroy()
        self._show_model_inventory()

    def _test_cloudflare_connection(self) -> None:
        """Test Cloudflare credentials and endpoint without uploading user media."""
        if self._engine_var.get() != "cloudflare":
            return
        if self._cloud_check_thread and self._cloud_check_thread.is_alive():
            return
        if (self._worker and self._worker.is_running()) or (
            self._subtitle_worker and self._subtitle_worker.is_running()
        ):
            return
        if not has_credentials():
            messagebox.showwarning(
                "Cloudflare credentials missing",
                "Save the Cloudflare Account ID and API Token before testing the connection.",
                parent=self,
            )
            return
        try:
            connect_timeout = float(self._cloud_connect_timeout_var.get())
            read_timeout = float(self._cloud_read_timeout_var.get())
            if (
                not math.isfinite(connect_timeout)
                or not math.isfinite(read_timeout)
                or connect_timeout <= 0
                or read_timeout <= 0
            ):
                raise ValueError("Timeouts must be positive finite numbers.")
        except (ValueError, OverflowError) as exc:
            messagebox.showerror("Invalid Cloudflare timeout", str(exc), parent=self)
            return

        self._cloud_check_button.configure(state="disabled")
        self._start_button.configure(state="disabled")
        self._status_var.set("Testing Cloudflare connection…")

        def check() -> None:
            try:
                with CloudflareEngine(
                    timeout=(connect_timeout, read_timeout),
                    retry_count=0,
                ) as engine:
                    result = engine.check_connection()
            except Exception as exc:
                self._cloud_check_queue.put(("error", str(exc)))
            else:
                kind = "ready" if result.get("ready") else "warning"
                self._cloud_check_queue.put((kind, str(result.get("message", ""))))

        self._cloud_check_thread = threading.Thread(
            target=check,
            name="AnimeSubtitleCloudflareCheck",
            daemon=False,
        )
        self._cloud_check_thread.start()

    def _handle_cloud_check_event(self, event: tuple[str, str]) -> None:
        if self._closing:
            return
        kind, detail = event
        self._refresh_engine_dependent_state()
        self._cloud_check_button.configure(
            state="normal" if self._engine_var.get() == "cloudflare" else "disabled"
        )
        if (
            not (self._worker and self._worker.is_running())
            and not (self._subtitle_worker and self._subtitle_worker.is_running())
            and not (self._model_download_thread and self._model_download_thread.is_alive())
        ):
            self._start_button.configure(state="normal")
        if kind == "ready":
            self._status_var.set("Cloudflare connection verified.")
            messagebox.showinfo("Cloudflare connection", detail, parent=self)
        elif kind == "warning":
            self._status_var.set("Cloudflare reachable, but not ready.")
            messagebox.showwarning("Cloudflare connection", detail, parent=self)
        else:
            self._status_var.set("Cloudflare connection test failed.")
            messagebox.showerror("Cloudflare connection failed", detail, parent=self)

    def _download_selected_model(self) -> None:
        """Download the selected offline model only after explicit confirmation."""
        if self._engine_var.get() != "offline":
            return
        if (
            (self._worker and self._worker.is_running())
            or (self._subtitle_worker and self._subtitle_worker.is_running())
        ):
            return
        if self._model_download_thread and self._model_download_thread.is_alive():
            return

        model_size = self._model_var.get().strip()
        try:
            cached = find_cached_model(model_size)
        except Exception as exc:
            messagebox.showerror("Model cache error", str(exc), parent=self)
            return
        if cached is not None:
            messagebox.showinfo(
                "Model already installed",
                f"The {model_size} model is already available locally.\n\n{cached}",
                parent=self,
            )
            return

        if not messagebox.askyesno(
            "Download offline model?",
            f"The selected {model_size} model is not installed.\n\n"
            "Download it now? This requires an internet connection and may use "
            "significant bandwidth and disk space. No download will start unless "
            "you confirm.",
            parent=self,
        ):
            self._status_var.set("No model downloaded. Choose an installed model or the online engine.")
            return

        self._download_model_button.configure(state="disabled")
        self._model_inventory_button.configure(state="disabled")
        self._start_button.configure(state="disabled")
        self._status_var.set(f"Downloading offline model: {model_size}…")

        def download() -> None:
            try:
                path = download_model_with_consent(model_size)
            except Exception as exc:
                self._model_download_queue.put(("error", model_size, str(exc)))
            else:
                self._model_download_queue.put(("done", model_size, str(path)))

        self._model_download_thread = threading.Thread(
            target=download,
            name="AnimeSubtitleModelDownload",
            daemon=False,
        )
        self._model_download_thread.start()

    def _handle_model_download_event(self, event: tuple[str, str, str]) -> None:
        if self._closing:
            return
        kind, model_size, detail = event
        model_actions_enabled = self._engine_var.get() == "offline"
        self._download_model_button.configure(
            state="normal" if model_actions_enabled else "disabled"
        )
        self._model_inventory_button.configure(
            state="normal" if model_actions_enabled else "disabled"
        )
        if not (self._worker and self._worker.is_running()):
            self._start_button.configure(state="normal")
        if kind == "done":
            self._status_var.set(f"Model {model_size} downloaded and validated.")
            messagebox.showinfo(
                "Model ready",
                f"The {model_size} offline model is installed and ready to use.\n\n{detail}",
                parent=self,
            )
        else:
            self._status_var.set(f"Model download failed: {model_size}")
            messagebox.showerror(
                "Model download failed",
                f"The {model_size} model could not be downloaded or validated.\n\n{detail}",
                parent=self,
            )

    def _validate_inputs(self) -> WorkerConfig | None:
        video = self._video_var.get().strip()
        if not self._current_project:
            messagebox.showwarning(
                "No project selected",
                "Create a new project or open an existing project before processing.",
            )
            return None
        if not video:
            messagebox.showwarning("Missing media", "Please select a video or audio file.")
            return None
        media_path = Path(video)
        if not media_path.is_file():
            messagebox.showerror("Media file not found", f"File does not exist:\n{video}")
            return None

        disk_warning = get_disk_space_warning(
            self._current_project["project_path"], media_path.stat().st_size
        )
        if disk_warning and not messagebox.askyesno(
            "Disk space warning",
            f"{disk_warning}\n\nContinue with processing?",
            parent=self,
        ):
            return None

        engine = self._engine_var.get()
        if engine == "cloudflare" and not has_credentials():
            messagebox.showwarning(
                "Cloudflare credentials missing",
                "Please save Cloudflare credentials before using the cloud engine.",
            )
            return None

        try:
            chunk_length = float(self._chunk_var.get())
            overlap = float(self._overlap_var.get())
        except (ValueError, OverflowError):
            messagebox.showerror(
                "Invalid chunk settings",
                "Chunk length and overlap must be numeric values.",
            )
            return None

        if (
            not math.isfinite(chunk_length)
            or not math.isfinite(overlap)
            or chunk_length <= 0
            or overlap < 0
            or overlap >= chunk_length
        ):
            messagebox.showerror(
                "Invalid chunk settings",
                "Chunk length must be positive, overlap non-negative, "
                "and smaller than chunk length.",
            )
            return None

        language_value = self._language_var.get()
        language = None if language_value == "auto" else language_value
        device = self._device_var.get().strip().lower()
        compute_type = self._compute_type_var.get().strip()
        if engine == "cloudflare":
            language = None
        else:
            try:
                validate_device_selection(device, compute_type)
            except RuntimeError as exc:
                messagebox.showwarning(
                    "Selected processing mode is unavailable",
                    f"{exc}\n\nThe application will not switch to another device automatically.",
                )
                return None

            resource_warning = get_model_resource_warning(self._model_var.get(), device)
            if resource_warning and not messagebox.askyesno(
                "High resource usage warning",
                f"{resource_warning}\n\nContinue with the selected model?",
            ):
                return None

        export_formats = tuple(
            fmt for fmt, enabled in (
                ("srt", self._export_srt_var.get()),
                ("vtt", self._export_vtt_var.get()),
                ("txt", self._export_txt_var.get()),
            ) if enabled
        )
        if not export_formats:
            messagebox.showwarning(
                "No export format selected",
                "Select at least one format: SRT, WebVTT, or TXT.",
            )
            return None

        audio_stream_index = self._audio_track_choices.get(
            self._audio_track_var.get()
        )
        cloud_retry_count = CLOUDFLARE_RETRY_COUNT
        cloud_connect_timeout = CLOUDFLARE_CONNECT_TIMEOUT_SECONDS
        cloud_read_timeout = CLOUDFLARE_READ_TIMEOUT_SECONDS
        if engine == "cloudflare":
            try:
                cloud_retry_count = int(self._cloud_retry_var.get())
                cloud_connect_timeout = float(self._cloud_connect_timeout_var.get())
                cloud_read_timeout = float(self._cloud_read_timeout_var.get())
                if not 0 <= cloud_retry_count <= 10:
                    raise ValueError("Cloud retries must be between 0 and 10.")
                if (
                    not math.isfinite(cloud_connect_timeout)
                    or not math.isfinite(cloud_read_timeout)
                    or cloud_connect_timeout <= 0
                    or cloud_read_timeout <= 0
                ):
                    raise ValueError("Cloud timeouts must be positive finite numbers.")
            except (ValueError, OverflowError) as exc:
                messagebox.showerror("Invalid Cloudflare settings", str(exc), parent=self)
                return None

        return WorkerConfig(
            video_path=video,
            engine_name=engine,
            model_size=self._model_var.get(),
            device=device,
            compute_type=compute_type,
            language=language,
            chunk_length=chunk_length,
            overlap=overlap,
            output_dir=self._output_dir_var.get().strip() or None,
            export_formats=export_formats,
            audio_stream_index=audio_stream_index,
            project_path=self._current_project["project_path"],
            cloudflare_retry_count=cloud_retry_count,
            cloudflare_connect_timeout=cloud_connect_timeout,
            cloudflare_read_timeout=cloud_read_timeout,
        )

    def _on_model_selected(self, _value: str) -> None:
        """Respect an explicit model choice and cancel any pending auto-selection."""
        self._model_selection_user_changed = True
        if self._auto_model_selection_job is not None:
            try:
                self.after_cancel(self._auto_model_selection_job)
            except Exception:
                pass
            self._auto_model_selection_job = None
            self._start_button.configure(state="normal")
            self._status_var.set("Manual model selection retained.")
        self._refresh_hardware_status()

    def _wait_for_auto_model_selection(self) -> bool:
        """Wait up to 60 seconds for a manual choice when multiple models fit."""
        if (
            self._engine_var.get() != "offline"
            or self._model_selection_user_changed
            or self._auto_model_selection_ready
        ):
            return False
        try:
            inventory = list_cached_models()
            recommendation, assessments = recommend_installed_model(
                inventory, self._device_var.get(), self._compute_type_var.get()
            )
        except Exception as exc:
            _logger.warning("Could not evaluate automatic model selection: %s", exc)
            return False

        compatible = [
            name for name, result in assessments.items()
            if result.get("status") == "compatible"
        ]
        if len(compatible) < 2 or recommendation is None:
            return False

        self._start_button.configure(state="disabled")
        self._status_var.set(
            "Choose an installed compatible model within 60 seconds; "
            f"otherwise {recommendation} will be selected automatically."
        )
        self._auto_model_selection_job = self.after(
            60_000, self._apply_auto_model_selection, recommendation
        )
        return True

    def _apply_auto_model_selection(self, recommendation: str) -> None:
        """Apply the best installed compatible model after the 60-second grace period."""
        self._auto_model_selection_job = None
        if self._closing or self._model_selection_user_changed:
            return
        self._model_var.set(recommendation)
        self._auto_model_selection_ready = True
        self._status_var.set(
            f"No manual model choice was made; selected installed model {recommendation}."
        )
        self._refresh_hardware_status()
        self._start_button.configure(state="normal")
        self._on_start()

    def _on_start(self) -> None:
        if self._worker and self._worker.is_running():
            return

        config = self._validate_inputs()
        if config is None:
            return

        if config.engine_name == "offline":
            if self._wait_for_auto_model_selection():
                return
            try:
                cached_model = find_cached_model(config.model_size)
            except Exception as exc:
                messagebox.showerror("Model cache error", str(exc), parent=self)
                return
            if cached_model is None:
                self._download_selected_model()
                return

        project_path = config.project_path
        try:
            saved_checkpoint = load_resume_checkpoint(project_path)
        except Exception as exc:
            discard = messagebox.askyesno(
                "Invalid resume checkpoint",
                f"The saved checkpoint could not be read:\\n{exc}\\n\\n"
                "Discard it and start from the beginning?",
                parent=self,
            )
            if not discard:
                return
            save_resume_checkpoint(project_path, None)
            saved_checkpoint = None

        if saved_checkpoint is not None:
            fingerprint_settings = {
                "engine": config.engine_name,
                "model_size": config.model_size if config.engine_name == "offline" else None,
                "device": config.device if config.engine_name == "offline" else None,
                "compute_type": config.compute_type if config.engine_name == "offline" else None,
                "language": config.language if config.engine_name == "offline" else None,
                "initial_prompt": config.initial_prompt if config.engine_name == "offline" else None,
                "chunk_length": config.chunk_length,
                "overlap": config.overlap,
                "audio_stream_index": config.audio_stream_index,
            }
            try:
                fingerprint = build_resume_fingerprint(
                    config.video_path, fingerprint_settings
                )
                matches = resume_checkpoint_matches(saved_checkpoint, fingerprint)
                completed = saved_checkpoint.get("completed_chunks")
                if not isinstance(completed, list):
                    raise ValueError("The checkpoint's chunk list is invalid.")
            except Exception as exc:
                discard = messagebox.askyesno(
                    "Resume checkpoint unavailable",
                    f"The saved checkpoint is not usable:\\n{exc}\\n\\n"
                    "Discard it and start from the beginning?",
                    parent=self,
                )
                if not discard:
                    return
                save_resume_checkpoint(project_path, None)
                saved_checkpoint = None
            else:
                if not matches:
                    discard = messagebox.askyesno(
                        "Settings changed",
                        "The media file or transcription settings differ from the "
                        "saved checkpoint. It cannot be resumed safely. "
                        "Discard it and start from the beginning?",
                        parent=self,
                    )
                    if not discard:
                        return
                    save_resume_checkpoint(project_path, None)
                    saved_checkpoint = None
                elif completed:
                    resume = messagebox.askyesno(
                        "Resume transcription?",
                        f"Found {len(completed)} completed chunk(s). "
                        "Resume from the remaining chunks?",
                        parent=self,
                    )
                    if resume:
                        config.resume_checkpoint = saved_checkpoint
                    else:
                        save_resume_checkpoint(project_path, None)
                        saved_checkpoint = None
                else:
                    save_resume_checkpoint(project_path, None)
                    saved_checkpoint = None

        self._save_project_state(status="processing")
        self._set_running(True)
        self._progress_bar.set(0)
        self._progress_stage_var.set("")
        if config.resume_checkpoint is not None:
            completed_count = len(config.resume_checkpoint.get("completed_chunks", []))
            self._status_var.set(
                f"Resuming from {completed_count} completed chunk(s)…"
            )
        else:
            self._status_var.set("Starting…")

        self._worker = TranscriptionWorker(config)
        self._worker.start()

    def _on_cancel(self) -> None:
        if self._worker and self._worker.is_running():
            self._worker.cancel()
            self._status_var.set("Cancelling transcription…")
        elif self._subtitle_worker and self._subtitle_worker.is_running():
            self._subtitle_worker.cancel()
            self._status_var.set("Cancelling PGS OCR…")

    def _set_running(self, running: bool) -> None:
        self._start_button.configure(state="disabled" if running else "normal")
        self._cancel_button.configure(state="normal" if running else "disabled")
        if hasattr(self, "_download_model_button"):
            enabled = not running and self._engine_var.get() == "offline"
            self._download_model_button.configure(
                state="normal" if enabled else "disabled"
            )
        if hasattr(self, "_model_inventory_button"):
            enabled = not running and self._engine_var.get() == "offline"
            self._model_inventory_button.configure(
                state="normal" if enabled else "disabled"
            )
        if hasattr(self, "_cloud_check_button"):
            check_running = bool(
                self._cloud_check_thread and self._cloud_check_thread.is_alive()
            )
            enabled = not running and not check_running and self._engine_var.get() == "cloudflare"
            self._cloud_check_button.configure(
                state="normal" if enabled else "disabled"
            )

    # ------------------------------------------------------------------ #
    # Event loop
    # ------------------------------------------------------------------ #

    def _poll_queue(self) -> None:
        while True:
            try:
                model_event = self._model_download_queue.get_nowait()
            except queue.Empty:
                break
            self._handle_model_download_event(model_event)

        while True:
            try:
                cloud_event = self._cloud_check_queue.get_nowait()
            except queue.Empty:
                break
            self._handle_cloud_check_event(cloud_event)

        worker = self._worker
        if worker is not None:
            for event in worker.drain():
                self._handle_event(event)
        subtitle_worker = self._subtitle_worker
        if subtitle_worker is not None:
            for event in subtitle_worker.drain():
                self._handle_subtitle_extraction_event(event)
        self._poll_job = self.after(_POLL_INTERVAL_MS, self._poll_queue)

    def _handle_subtitle_extraction_event(self, event) -> None:
        """Render completion, cancellation, or error from the background OCR worker."""
        self._extract_subtitle_button.configure(state="normal")
        self._set_running(False)
        if self._closing:
            return
        if event.kind == "done":
            output_path = event.result.get("output_path") if event.result else ""
            language = (
                self._subtitle_worker.config.ocr_language
                if self._subtitle_worker is not None else None
            )
            try:
                cue_count = self._load_subtitle_into_results(
                    output_path,
                    engine="PGS OCR (RapidOCR)",
                    source_type="embedded_pgs_ocr",
                    language=language,
                )
            except Exception as exc:
                self._status_var.set("PGS OCR finished, but the SRT could not be loaded.")
                messagebox.showerror(
                    "PGS subtitle import failed",
                    f"The OCR file was created but could not be loaded into the editor.\n{exc}",
                )
                return
            messagebox.showinfo(
                "PGS subtitle converted",
                f"{cue_count} cue(s) loaded into the Results panel.\n"
                "Use Edit / translate cues to review and correct the OCR text.\n\n"
                f"Saved file: {output_path}",
            )
        elif event.kind == "error":
            self._status_var.set("PGS OCR failed.")
            messagebox.showerror("PGS subtitle OCR failed", event.message)
        elif event.kind == "cancelled":
            self._status_var.set("PGS OCR cancelled.")
            messagebox.showinfo(
                "PGS OCR cancelled",
                event.message or "The OCR task was cancelled.",
            )

    def _handle_event(self, event) -> None:
        if event.kind == "progress":
            self._handle_progress(event)
        elif event.kind == "review_required":
            self._handle_review_required(event)
        elif event.kind == "review_declined":
            self._handle_review_declined(event)
        elif event.kind == "done":
            self._handle_done(event)
        elif event.kind == "error":
            self._handle_error(event)
        elif event.kind == "cancelled":
            self._handle_cancelled(event)

    def _handle_progress(self, event) -> None:
        stage_map = {
            "audio_extraction": "Extracting audio…",
            "audio_chunking": "Splitting audio…",
            "offline_model_loading": "Loading model…",
            "transcription": "Transcribing…",
            "engine_fallback": "Cloudflare unavailable — switching to Offline…",
            "validating": "Validating segments…",
            "exporting": "Writing selected subtitle formats…",
        }
        label = stage_map.get(event.stage, event.stage)
        self._status_var.set(label)

        if event.total > 0:
            self._progress_bar.set(min(1.0, event.current / event.total))

    def _handle_review_required(self, event) -> None:
        self._last_result = event.result
        self._render_results(event.result)
        self._status_var.set(
            "Review the transcript and warnings. No subtitle export has been written yet."
        )
        self._review_dialog = QualityReviewDialog(
            self,
            event.result,
            self._respond_to_review,
        )

    def _respond_to_review(self, approved: bool) -> None:
        if self._worker is not None:
            self._worker.respond_to_review(approved)
        self._status_var.set(
            "Review approved; writing subtitle files…"
            if approved
            else "Export declined; no subtitle files were written."
        )
        self._review_dialog = None

    def _handle_review_declined(self, event) -> None:
        self._set_running(False)
        self._last_result = event.result
        self._render_results(event.result)
        self._status_var.set(
            "Export declined. You can edit the cues or start another review."
        )
        self._save_project_state(
            status="review_declined",
            result=event.result,
            history_event="subtitle export declined after review",
        )

    def _handle_done(self, event) -> None:
        self._set_running(False)
        self._progress_bar.set(1.0)
        self._last_result = event.result
        partial = event.result.get("resume_checkpoint") is not None
        if partial:
            completed = event.result.get("completed_chunk_count", 0)
            total = event.result.get("total_chunks", 0)
            self._status_var.set(
                f"Partial result: {completed}/{total} chunks saved. "
                "Press Start to resume the remaining chunks."
            )
            self._save_project_state(
                status="partial",
                result=event.result,
                history_event="transcription partially completed",
            )
        else:
            self._status_var.set("Finished.")
            self._save_project_state(
                status="completed",
                result=event.result,
                history_event="transcription completed",
            )
        self._render_results(event.result)

    def _handle_error(self, event) -> None:
        self._set_running(False)
        self._save_project_state(
            status="error", history_event="transcription failed"
        )
        self._status_var.set("Error.")
        messagebox.showerror(
            "Transcription failed",
            f"{event.error_type}: {event.message}",
        )

    def _handle_cancelled(self, event) -> None:
        self._set_running(False)
        self._save_project_state(
            status="cancelled",
            history_event="transcription cancelled",
        )
        self._status_var.set("Cancelled.")
        messagebox.showinfo("Cancelled", event.message or "Operation cancelled.")

    # ------------------------------------------------------------------ #
    # Results rendering
    # ------------------------------------------------------------------ #

    def _draw_timeline(self, _event=None) -> None:
        """Render subtitle cue ranges proportionally across the timeline."""
        canvas = getattr(self, "_timeline_canvas", None)
        if canvas is None:
            return
        canvas.delete("all")
        width = max(canvas.winfo_width(), 240)
        height = max(canvas.winfo_height(), 38)
        segments = getattr(self, "_timeline_segments", [])
        if not segments:
            canvas.create_text(
                10, height // 2, anchor="w", text="No subtitle cues yet",
                fill=color("muted"), font=("Segoe UI", 9),
            )
            return
        duration = max(float(item.get("end", 0) or 0) for item in segments)
        if duration <= 0:
            return
        track_y1, track_y2 = 9, height - 8
        canvas.create_line(
            0, (track_y1 + track_y2) // 2, width, (track_y1 + track_y2) // 2,
            fill=color("border"), width=1,
        )
        usable = max(1, width - 8)
        for index, cue in enumerate(segments):
            start = max(0.0, float(cue.get("start", 0) or 0))
            end = max(start, float(cue.get("end", start) or start))
            x1 = 4 + int((start / duration) * usable)
            x2 = 4 + int((end / duration) * usable)
            if x2 <= x1:
                x2 = x1 + 2
            canvas.create_rectangle(
                x1, track_y1, min(width - 2, x2), track_y2,
                fill=(color("selection") if self._selected_cue_index == index else
                      color("accent") if index % 4 else color("info")),
                outline="", tags=("cue", f"cue-{index}"),
            )

    def _select_timeline_cue(self, event) -> None:
        """Select a cue on the timeline and focus its transcript entry."""
        canvas = self._timeline_canvas
        items = canvas.find_overlapping(event.x, event.y, event.x, event.y)
        cue_index = None
        for item in reversed(items):
            for tag in canvas.gettags(item):
                if tag.startswith("cue-"):
                    try:
                        cue_index = int(tag[4:])
                    except ValueError:
                        cue_index = None
                    break
            if cue_index is not None:
                break
        if cue_index is None:
            return
        self._selected_cue_index = cue_index
        self._results_text.configure(state="normal")
        self._results_text.tag_remove("selected_cue", "1.0", "end")
        text_range = self._cue_text_ranges.get(cue_index)
        if text_range:
            self._results_text.tag_add("selected_cue", *text_range)
            self._results_text.see(text_range[0])
        self._results_text.configure(state="disabled")
        self._draw_timeline()

    def _render_results(self, result: dict[str, Any] | None) -> None:
        self._results_text.configure(state="normal")
        self._results_text.delete("1.0", "end")
        self._timeline_segments = list((result or {}).get("segments", []))
        self._cue_text_ranges = {}
        self._selected_cue_index = None
        self._results_text.tag_configure("selected_cue", background=color("selection"), foreground=color("text"))
        self._draw_timeline()

        if not result:
            self._results_text.insert("end", "No result.\n")
            self._results_text.configure(state="disabled")
            return

        output_path = result.get("output_path", "")
        output_paths = result.get("output_paths", {})
        engine = result.get("engine", "")
        language = result.get("language") or "—"
        probability = result.get("language_probability")
        segment_count = len(result.get("segments", []))

        header = [
            f"Engine: {engine}",
            (
                f"Device: {result.get('device')} / {result.get('compute_type')}"
                if engine == "offline" else ""
            ),
            f"Language: {language}"
            + (f" ({probability:.0%})" if isinstance(probability, (int, float)) else ""),
            f"Segments: {segment_count}",
            (
                f"Planned primary output: {output_path}"
                if result.get("export_pending") else f"Primary output: {output_path}"
            ),
            *[
                f"Planned {format_name.upper()}: {path}"
                if result.get("export_pending") else f"{format_name.upper()}: {path}"
                for format_name, path in output_paths.items()
            ],
            "",
        ]
        self._results_text.insert("end", "\n".join(header) + "\n")

        quality_report = result.get("quality_report")
        if isinstance(quality_report, dict):
            score = quality_report.get("score")
            rating = quality_report.get("rating", "not_available")
            issue_counts = quality_report.get("issue_counts", {})
            duplicate_count = quality_report.get("duplicate_candidate_count", 0)
            if isinstance(score, int) and not isinstance(score, bool):
                quality_lines = [
                    "",
                    f"Subtitle quality (heuristic): {score}/100 ({rating})",
                    (
                        "Review signals: "
                        f"{issue_counts.get('high', 0)} high, "
                        f"{issue_counts.get('medium', 0)} medium, "
                        f"{issue_counts.get('low', 0)} low; "
                        f"{quality_report.get('segments_with_issues', 0)} cue(s) flagged"
                    ),
                    (
                        f"Possible duplicate pairs: {duplicate_count}. "
                        "No subtitle cues were changed automatically."
                    ),
                    (
                        "Per-cue ASR confidence: "
                        + (
                            f"available for {quality_report.get('confidence_checked_segments', 0)} cue(s)"
                            if quality_report.get("confidence_metrics_available")
                            else "not available from this engine"
                        )
                    ),
                ]
            else:
                quality_lines = ["", "Subtitle quality: not available."]

            for note in quality_report.get("notes", []):
                quality_lines.append(f"Note: {note}")

            findings = quality_report.get("issues", [])
            if isinstance(findings, list) and findings:
                quality_lines.append("Quality findings (first 12):")
                for issue in findings[:12]:
                    if not isinstance(issue, dict):
                        continue
                    cue_index = issue.get("segment_index")
                    start = issue.get("start")
                    end = issue.get("end")
                    timing = (
                        f"[{start:.2f}–{end:.2f}] "
                        if isinstance(start, (int, float))
                        and isinstance(end, (int, float))
                        else ""
                    )
                    quality_lines.append(
                        f"  {issue.get('severity', 'info').upper()} "
                        f"{timing}cue {cue_index}: {issue.get('message', issue.get('code', 'Review'))}"
                    )

            duplicates = quality_report.get("duplicate_candidates", [])
            if isinstance(duplicates, list) and duplicates:
                quality_lines.append("Possible duplicate cues:")
                for candidate in duplicates[:8]:
                    if not isinstance(candidate, dict):
                        continue
                    quality_lines.append(
                        f"  Cues {candidate.get('first_index')} and "
                        f"{candidate.get('second_index')} "
                        f"({candidate.get('similarity', 0):.0%} text similarity); "
                        f"compare and decide whether to keep cue "
                        f"{candidate.get('recommended_keep_index')}."
                    )
            self._results_text.insert("end", "\n".join(quality_lines) + "\n\n")

        for index, segment in enumerate(result.get("segments", []), start=1):
            start = segment.get("start", 0.0)
            end = segment.get("end", 0.0)
            text = segment.get("text", "")
            level = segment.get("review_level", "none")
            marker = ""
            if level == "high":
                marker = "  ⚠ high risk"
            elif level == "medium":
                marker = "  ⚠ review"
            cue_start = self._results_text.index("end-1c")
            self._results_text.insert(
                "end",
                f"{index:04d}  [{start:7.2f} → {end:7.2f}]{marker}\n{text}\n\n",
            )
            cue_end = self._results_text.index("end-1c")
            self._cue_text_ranges[index - 1] = (cue_start, cue_end)

        self._results_text.configure(state="disabled")

    # ------------------------------------------------------------------ #
    # Shutdown
    # ------------------------------------------------------------------ #

    def _on_close(self) -> None:
        if self._closing:
            return

        transcription_running = bool(self._worker and self._worker.is_running())
        subtitle_ocr_running = bool(
            self._subtitle_worker and self._subtitle_worker.is_running()
        )
        model_download_running = bool(
            self._model_download_thread and self._model_download_thread.is_alive()
        )
        cloud_check_running = bool(
            self._cloud_check_thread and self._cloud_check_thread.is_alive()
        )
        if transcription_running or subtitle_ocr_running or model_download_running or cloud_check_running:
            prompt = (
                "A model download is running and cannot be cancelled safely. "
                "Wait for it to finish and then close?"
                if model_download_running and not (transcription_running or subtitle_ocr_running or cloud_check_running)
                else (
                    "A Cloudflare connection test is running. Wait for it to finish and then close?"
                    if cloud_check_running and not (transcription_running or subtitle_ocr_running)
                    else "A background task is running. Cancel processing and wait for all tasks to stop?"
                )
            )
            if not messagebox.askyesno("Quit", prompt):
                return
            self._closing = True
            self._status_var.set("Cancelling… waiting for background tasks to stop.")
            if self._worker and transcription_running:
                self._worker.cancel()
            if self._subtitle_worker and subtitle_ocr_running:
                self._subtitle_worker.cancel()
            self.after(_POLL_INTERVAL_MS, self._wait_for_worker_shutdown)
            return

        self._finalize_close()

    def _wait_for_worker_shutdown(self) -> None:
        """Keep Tk alive until the worker has observed cancellation and exited."""
        transcription_running = bool(self._worker and self._worker.is_running())
        subtitle_ocr_running = bool(
            self._subtitle_worker and self._subtitle_worker.is_running()
        )
        model_download_running = bool(
            self._model_download_thread and self._model_download_thread.is_alive()
        )
        cloud_check_running = bool(
            self._cloud_check_thread and self._cloud_check_thread.is_alive()
        )
        if transcription_running or subtitle_ocr_running or model_download_running or cloud_check_running:
            self.after(_POLL_INTERVAL_MS, self._wait_for_worker_shutdown)
            return

        if self._worker and self._worker._thread is not None:
            self._worker._thread.join(timeout=0)
        if self._subtitle_worker and self._subtitle_worker._thread is not None:
            self._subtitle_worker._thread.join(timeout=0)
        if self._model_download_thread is not None:
            self._model_download_thread.join(timeout=0)
        if self._cloud_check_thread is not None:
            self._cloud_check_thread.join(timeout=0)
        self._finalize_close()

    def _finalize_close(self) -> None:
        if self._auto_model_selection_job is not None:
            try:
                self.after_cancel(self._auto_model_selection_job)
            except Exception:
                pass
            self._auto_model_selection_job = None
        if self._current_project:
            self._save_project_state(status="closed")
        if self._poll_job is not None:
            try:
                self.after_cancel(self._poll_job)
            except Exception:
                pass
            self._poll_job = None
        self.destroy()


def run_gui() -> None:
    """Entry point used by the Windows application launcher."""
    setup_logging()

    problems = validate_config()
    if problems:
        _logger.warning("Configuration issues detected: %s", "; ".join(problems))

    app = MainWindow()
    app.mainloop()