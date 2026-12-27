"""Equation edit state shared by the popup and the Word bridge."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

WD_MAIN_TEXT_STORY = 1


@dataclass
class EditSessionContext:
    """Tracks an existing Word equation range being re-edited so pressing Enter
    replaces it cleanly in place without disturbing adjacent text, tabs, or SEQ cross-references."""
    doc_name: str
    range_start: int
    range_end: int
    original_latex: str
    was_display: bool = False
    bookmark_name: Optional[str] = None
    was_numbered: bool = False
    story_type: int = WD_MAIN_TEXT_STORY
    source_text: Optional[str] = None  # text of the range when inspected; checked again on insert
    number_label: str = ""
    # The equation holds content added in Word that could not be read: replacing it would lose that
    has_unread_content: bool = False
    doc_id: str = ""
