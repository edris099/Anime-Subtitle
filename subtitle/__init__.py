"""Subtitle writers, timestamp alignment, and merge helpers."""

from subtitle.alignment import align_segments, offset_segments
from subtitle.merger import merge_documents, merge_segments
from subtitle.srt import format_timestamp as format_srt_timestamp
from subtitle.srt import save_srt
from subtitle.txt import save_txt
from subtitle.importers import load_srt, load_vtt, load_subtitle
from subtitle.editor import (
    apply_segment_text_edits,
    apply_segment_texts,
    apply_translation_text,
)
from subtitle.vtt import format_timestamp as format_vtt_timestamp
from subtitle.vtt import save_vtt
from subtitle.quality import analyze_subtitles, find_duplicate_candidates

__all__ = [
    "align_segments",
    "offset_segments",
    "merge_documents",
    "merge_segments",
    "format_srt_timestamp",
    "format_vtt_timestamp",
    "save_srt",
    "save_vtt",
    "save_txt",
    "load_srt",
    "load_vtt",
    "load_subtitle",
    "apply_segment_text_edits",
    "apply_segment_texts",
    "apply_translation_text",
    "analyze_subtitles",
    "find_duplicate_candidates",
]
