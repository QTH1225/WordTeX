"""Regression tests for Phase 2 UX polish (#45) across floating_window, completion_popup, and tray_flyout.

Does NOT set `QT_QPA_PLATFORM` at module level."""

from __future__ import annotations

import re
import sys

import pytest
from PyQt5.QtCore import QRect, Qt
from PyQt5.QtGui import QFontMetrics, QKeyEvent
from PyQt5.QtWidgets import QApplication

from wordtex.config import WordTeXConfig
from wordtex.latex_catalog import CompletionItem
from wordtex.ui import tray_flyout
from wordtex.ui.completion_popup import CompletionItemDelegate
from wordtex.ui.floating_window import WordTeXPopup
from wordtex.ui.tray_flyout import TrayFlyoutMenu
from wordtex.ui.win11_dwm import get_skin_palette
from wordtex.word_bridge import EditSessionContext

_app = QApplication.instance() or QApplication(sys.argv)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _send_key(widget, key: int, text: str = "", mods=Qt.NoModifier) -> None:
    QApplication.sendEvent(widget, QKeyEvent(QKeyEvent.KeyPress, key, mods, text))


def _type_chars(widget, s: str) -> None:
    special = {"\\": Qt.Key_Backslash, "{": Qt.Key_BraceLeft, "}": Qt.Key_BraceRight, " ": Qt.Key_Space}
    for ch in s:
        vk = special.get(ch, ord(ch.upper()) if ch.isalpha() else ord(ch))
        mods = Qt.ShiftModifier if ch in ("{", "}") or ch.isupper() else Qt.NoModifier
        _send_key(widget, vk, ch, mods)


def _edit_ctx(*, was_display: bool = False, was_numbered: bool = False) -> EditSessionContext:
    return EditSessionContext(
        doc_name="paper.docx",
        bookmark_name="wtx_1",
        original_latex=r"\alpha + \beta",
        range_start=0,
        range_end=1,
        was_display=was_display,
        was_numbered=was_numbered,
    )


@pytest.fixture
def make_popup():
    created = []

    def _make(cfg=None, **kw):
        popup = WordTeXPopup(cfg or WordTeXConfig(), **kw)
        created.append(popup)
        return popup

    yield _make
    for popup in created:
        popup.hide()
        popup.shutdown()
        popup.deleteLater()


def test_unit_commands_survive_auto_macro_expansion(make_popup):
    popup = make_popup()
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(popup.editor, r"unit{\square\N\per\m}+\N+")
    assert popup.editor.text() == r"\unit{\square\N\per\m}+\mathbb{N}+"


def test_unit_macro_boundaries_in_editor(make_popup):
    popup = make_popup(WordTeXConfig(custom_macros={r"\m2": r"\metre\squared", r"\m": "m"}))
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(popup.editor, r"unit{\m2\per\m}+\unit{\mathrm{\m}}")
    assert popup.editor.text() == r"\unit{\metre\squared\per\m}+\unit{\mathrm{m}}"


def test_unit_separator_inserted_inside_existing_command(make_popup):
    popup = make_popup(WordTeXConfig(custom_macros={r"\m": r"\minute"}))
    popup.summon(200, 180, initial_text=r"\unit{\mV}", opened_via_backslash=False)
    popup.editor.setCursorPosition(len(r"\unit{\m"))
    _type_chars(popup.editor, "\\")
    assert popup.editor.text() == r"\unit{\m\V}"


@pytest.mark.parametrize("initial,expected", [
    (r"\int\nolimits", r"\int\nolimits_{}^{} "),
    (r"\sum\limits", r"\sum\limits_{}^{} "),
    (r"\limits", r"\sum\limits_{}^{} "),
    (r"\bigl(x\bigr", r"\bigl(x\bigr)"),
    (r"\Bigl[x\Bigr", r"\Bigl[x\Bigr]"),
    (r"\bigl[\bigl(x\bigr)\bigr", r"\bigl[\bigl(x\bigr)\bigr]"),
    (r"\left(x\middle", r"\left(x\middle|"),
])
def test_modifier_completion_preserves_context(make_popup, initial, expected):
    popup = make_popup()
    popup.summon(200, 180, initial_text=initial[:-1], opened_via_backslash=False)
    _type_chars(popup.editor, initial[-1])
    _send_key(popup.editor, Qt.Key_Tab, "\t")
    assert popup.editor.text() == expected


@pytest.mark.parametrize("macro,command,env", [
    (r"\bid", "biden3", "bmatrix"),
    (r"\smat", "smat22", "smallmatrix"),
    (r"\bmat3", "bmat34", "bmatrix"),
    (r"\piden", "piden2", "pmatrix"),
    (r"\Bide", "Biden2", "Bmatrix"),
])
def test_dynamic_completion_takes_precedence_over_short_macro(make_popup, macro, command, env):
    popup = make_popup(WordTeXConfig(custom_macros={macro: r"\alpha"}))
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(popup.editor, command)
    assert popup.editor.text() == "\\" + command
    _send_key(popup.editor, Qt.Key_Tab, "\t")
    assert popup.editor.text().startswith(r"\begin{" + env + "}")

    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(popup.editor, macro[1:] + "+")
    assert popup.editor.text() == r"\alpha+"


# --- 1. Re-edit btn_inline label & tooltip ---------------------------------------------------


def test_ux_reedit_inline_button_matches_mode_and_retranslates(make_popup):
    cfg = WordTeXConfig(language="zh_CN")
    popup = make_popup(cfg)

    # Display re-edit
    popup.summon(200, 180, edit_ctx=_edit_ctx(was_display=True))
    assert popup.btn_inline.text() == "Enter 行间"
    assert "行间" in popup.btn_inline.toolTip()
    cfg.language = "en_US"
    popup.apply_config(cfg)
    assert popup.btn_inline.text() == "Enter Display"
    assert not _CJK_RE.search(popup.btn_inline.text() + popup.btn_inline.toolTip())

    # Numbered re-edit
    popup.summon(200, 180, edit_ctx=_edit_ctx(was_display=True, was_numbered=True))
    assert popup.btn_inline.text() == "Enter #"
    assert not _CJK_RE.search(popup.btn_inline.text() + popup.btn_inline.toolTip())
    cfg.language = "zh_CN"
    popup.apply_config(cfg)
    assert popup.btn_inline.text() == "Enter 编号"
    assert "编号" in popup.btn_inline.toolTip()

    # Inline re-edit and fresh summon restore default inline label
    popup.summon(200, 180, edit_ctx=_edit_ctx(was_display=False, was_numbered=False))
    assert popup.btn_inline.text() == "Enter 行内"
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    assert popup.btn_inline.text() == "Enter 行内"


# --- 2. Wire preferred_font & display_style into LivePreviewController.schedule() ------------


def test_ux_preview_schedule_receives_font_and_display_style(make_popup, monkeypatch):
    calls = []
    cfg = WordTeXConfig(math_font="STIX Two Math", display_math_style=False)
    popup = make_popup(cfg)
    monkeypatch.setattr(
        popup._preview_ctrl,
        "schedule",
        lambda latex, fg, macros, dpr=1.5, **kw: calls.append((latex, dpr, kw)),
    )

    popup._trigger_preview(r"\sum_{i=1}^n x_i")
    assert calls[-1][2]["preferred_font"] == "STIX Two Math"
    assert calls[-1][2]["display_style"] is False

    popup._trigger_preview(r"\begin{bmatrix} 1 & 2 \\ 3 & 4 \end{bmatrix}")
    assert calls[-1][2]["display_style"] is True

    cfg.display_math_style = True
    popup._trigger_preview(r"\sum_{i=1}^n x_i")
    assert calls[-1][2]["display_style"] is True

    cfg.display_math_style = False
    popup._edit_ctx = _edit_ctx(was_display=True)
    popup._trigger_preview(r"\sum_{i=1}^n x_i")
    assert calls[-1][2]["display_style"] is True


# --- 3. \ref empty-state feedback & live-vs-static descriptions ------------------------------


def test_ux_ref_empty_state_feedback_both_languages(make_popup):
    cfg = WordTeXConfig(language="zh_CN")
    popup = make_popup(cfg, xref_provider_cb=lambda: [])

    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(popup.editor, "ref")
    assert popup.hint_lbl.text() == "当前文档无编号公式"

    cfg.language = "en_US"
    popup.apply_config(cfg)
    assert popup.hint_lbl.text() == "No numbered equations"

    # Fresh summon clears empty-state hint
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    assert popup.hint_lbl.text() != "No numbered equations"


def test_ux_ref_items_distinguish_live_field_vs_static_text(make_popup):
    cfg = WordTeXConfig(language="zh_CN")
    popup = make_popup(cfg, xref_provider_cb=lambda: [("(1)", "bm1", "E=mc^2")])

    # Standalone `\ref` -> Live REF field
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(popup.editor, "ref")
    live_item = popup._build_special_candidates(r"\ref")[0]
    assert "动态域" in live_item.detail

    cfg.language = "en_US"
    popup.apply_config(cfg)
    live_en = popup._build_special_candidates(r"\ref")[0]
    assert "Live REF" in live_en.detail and not _CJK_RE.search(live_en.detail)

    # Mid-formula `\ref` -> static `\text{(1)}`
    popup.summon(200, 180, initial_text="x+", opened_via_backslash=False)
    _type_chars(popup.editor, r"\ref")
    static_en = popup._build_special_candidates(r"\ref")[0]
    assert "Static text" in static_en.detail and not _CJK_RE.search(static_en.detail)

    cfg.language = "zh_CN"
    popup.apply_config(cfg)
    static_zh = popup._build_special_candidates(r"\ref")[0]
    assert "静态文本" in static_zh.detail


# --- 4. CompletionItemDelegate elides long trigger before desc_rect.left() -------------------


@pytest.mark.parametrize("selected", [False, True])
def test_ux_completion_delegate_elides_long_trigger_without_overlap(selected):
    delegate = CompletionItemDelegate()
    fm_bold = QFontMetrics(delegate.code_font_bold)
    fm_ui = QFontMetrics(delegate.ui_font)
    rect = QRect(0, 0, 444, 28)

    long_item = CompletionItem(
        trigger=r"\my_super_long_custom_macro_name_for_overlap_check_xyz",
        snippet=r"\mathbf{x}",
        symbol="ƒ",
        detail="自定义 → \\mathbf{x}",
        category="自定义",
    )
    _sym, elided_trig, trig_rect, _desc, desc_rect, kbd_rect, _x = delegate._compute_row_layout(
        long_item, rect, selected, "zh_CN", fm_bold, fm_ui
    )
    assert elided_trig.endswith("…")
    assert trig_rect.right() < desc_rect.left()
    if kbd_rect is not None:
        assert desc_rect.right() < kbd_rect.left()

    short_item = CompletionItem(
        trigger=r"\frac",
        snippet=r"\frac{$1}{$2}",
        symbol="÷",
        detail="分式 Fraction",
        category="数学",
    )
    _sym2, short_trig, short_rect, _desc2, desc_rect2, _kbd2, _x2 = delegate._compute_row_layout(
        short_item, rect, selected, "zh_CN", fm_bold, fm_ui
    )
    assert short_trig == r"\frac"
    assert short_rect.right() < desc_rect2.left()


# --- 5. TrayFlyoutMenu separator above pause/quit rows ---------------------------------------


def test_ux_tray_flyout_separator_above_pause_and_theme_aware(monkeypatch):
    monkeypatch.setattr(tray_flyout, "_is_taskbar_dark", lambda: False)
    flyout = TrayFlyoutMenu(WordTeXConfig(theme="light"))
    try:
        layout = flyout.layout()
        idx_refresh = layout.indexOf(flyout.row_refresh_fields)
        idx_sep = layout.indexOf(flyout._pause_separator)
        idx_pause = layout.indexOf(flyout.row_pause)
        assert idx_refresh < idx_sep < idx_pause
        assert flyout._pause_separator.height() == 1

        light_pal = get_skin_palette("mono_light")
        assert light_pal.divider in flyout._pause_separator.styleSheet()

        flyout.apply_config(WordTeXConfig(theme="dark"))
        dark_pal = get_skin_palette("mono_dark")
        assert dark_pal.divider in flyout._pause_separator.styleSheet()

        # Keyboard navigation still walks cleanly across the 8 rows
        assert len(flyout._rows) == 8
        _send_key(flyout, Qt.Key_End)
        assert flyout._kb_index == 7
        _send_key(flyout, Qt.Key_Up)
        assert flyout._kb_index == 6
        assert flyout._rows[flyout._kb_index] is flyout.row_pause
    finally:
        flyout.close()
        flyout.deleteLater()
