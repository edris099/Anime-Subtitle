"""Project-scoped temporary-file inventory and explicit cleanup dialog."""

from __future__ import annotations

from pathlib import Path
from tkinter import messagebox
from typing import Callable

import customtkinter as ctk

from core.temp_files import (
    delete_project_temporary_files,
    list_project_temporary_files,
)
from gui.styles import FONT_BODY, FONT_SMALL, FONT_SUBTITLE, PAD_LG, PAD_MD, PAD_SM, color


class TemporaryFilesDialog(ctk.CTkToplevel):
    """Let users inspect and explicitly delete selected project intermediates."""

    def __init__(
        self,
        parent: ctk.CTk,
        project_path: str | Path,
        on_deleted: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._project_path = Path(project_path).expanduser().resolve()
        self._on_deleted = on_deleted
        self._items: list[dict[str, object]] = []

        self.title("Project temporary files")
        self.geometry("720x520")
        self.minsize(560, 380)
        self.transient(parent)
        self.grab_set()

        ctk.CTkLabel(
            self,
            text="Temporary files retained by this project",
            font=FONT_SUBTITLE,
            text_color=color("text"),
        ).pack(anchor="w", padx=PAD_LG, pady=(PAD_LG, PAD_SM))
        ctk.CTkLabel(
            self,
            text=(
                "Audio intermediates, chunks, and files in the temp folder are listed. "
                "Nothing is removed automatically. Deletion applies to the listed files only after confirmation."
            ),
            font=FONT_SMALL,
            text_color=color("muted"),
            wraplength=650,
            justify="left",
        ).pack(anchor="w", padx=PAD_LG, pady=(0, PAD_SM))

        self._list = ctk.CTkTextbox(self, font=FONT_BODY, wrap="none")
        self._list.pack(fill="both", expand=True, padx=PAD_LG, pady=PAD_SM)
        self._list.configure(state="disabled")

        self._summary = ctk.CTkLabel(
            self, text="", font=FONT_SMALL, text_color=color("muted")
        )
        self._summary.pack(anchor="w", padx=PAD_LG, pady=(0, PAD_SM))

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.pack(fill="x", padx=PAD_LG, pady=(0, PAD_LG))
        ctk.CTkButton(
            actions, text="Refresh", width=100, command=self._refresh
        ).pack(side="left")
        ctk.CTkButton(
            actions,
            text="Delete all listed files…",
            width=170,
            fg_color=color("error"),
            hover_color="#b91c1c",
            command=self._delete_all,
        ).pack(side="right", padx=(PAD_SM, 0))
        ctk.CTkButton(
            actions,
            text="Close",
            width=90,
            fg_color="transparent",
            border_width=1,
            text_color=color("text"),
            command=self.destroy,
        ).pack(side="right")

        self._refresh()

    @staticmethod
    def _format_size(value: int) -> str:
        size = float(value)
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if size < 1024 or unit == "TB":
                return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
            size /= 1024
        return f"{size:.1f} TB"

    def _refresh(self) -> None:
        try:
            self._items = list_project_temporary_files(self._project_path)
        except Exception as exc:
            messagebox.showerror("Could not list temporary files", str(exc), parent=self)
            self._items = []
        total = sum(int(item["size_bytes"]) for item in self._items)
        lines = [
            f"{index + 1:>3}. {item['relative_path']}  "
            f"({self._format_size(int(item['size_bytes']))})"
            for index, item in enumerate(self._items)
        ]
        self._list.configure(state="normal")
        self._list.delete("1.0", "end")
        self._list.insert("1.0", "\n".join(lines) if lines else "No retained temporary files found.")
        self._list.configure(state="disabled")
        self._summary.configure(
            text=f"{len(self._items)} file(s) · {self._format_size(total)} total"
        )

    def _delete_all(self) -> None:
        if not self._items:
            messagebox.showinfo("Nothing to delete", "No temporary files are listed.", parent=self)
            return
        total = sum(int(item["size_bytes"]) for item in self._items)
        approved = messagebox.askyesno(
            "Confirm temporary-file deletion",
            (
                f"Delete all {len(self._items)} listed temporary file(s) "
                f"({self._format_size(total)}) from this project?\n\n"
                "Project media, transcripts, exports, backups, and checkpoints are not included."
            ),
            icon="warning",
            parent=self,
        )
        if not approved:
            return
        try:
            deleted = delete_project_temporary_files(
                self._project_path,
                [str(item["relative_path"]) for item in self._items],
            )
        except Exception as exc:
            messagebox.showerror("Temporary-file cleanup failed", str(exc), parent=self)
            return
        self._refresh()
        if self._on_deleted:
            self._on_deleted()
        messagebox.showinfo(
            "Temporary files deleted",
            f"Deleted {len(deleted)} file(s).",
            parent=self,
        )
