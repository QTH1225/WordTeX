"""Regression tests for Phase 1 P2 UI & keyboard-hook fixes (#7, #12).

Does NOT set `QT_QPA_PLATFORM` at module level."""

from __future__ import annotations

import ctypes
import sys
import time
from types import SimpleNamespace

import pytest
from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtGui import QImage, QKeyEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QSystemTrayIcon

from wordtex import keyboard_hook as kh
from wordtex.config import WordTeXConfig
from wordtex.ui import tray_app, tray_flyout
from wordtex.ui.floating_window import WordTeXPopup
from wordtex.ui.icons import FluentToggleSwitch
from wordtex.ui.snippet_editor import (
    SnippetLineEdit,
    format_tabular_clipboard_as_bmatrix,
    parse_snippet_template,
)
from wordtex.ui.tray_flyout import MinimalMenuRow, TrayFlyoutMenu
from wordtex.ui.win11_dwm import SKIN_PRESETS, get_skin_palette

_app = QApplication.instance() or QApplication(sys.argv)


def _send_key(widget, key: int, text: str = "", mods=Qt.NoModifier) -> None:
    QApplication.sendEvent(widget, QKeyEvent(QKeyEvent.KeyPress, key, mods, text))


def _type_chars(widget, s: str) -> None:
    special = {
        "\\": Qt.Key_Backslash,
        "{": Qt.Key_BraceLeft,
        "}": Qt.Key_BraceRight,
        " ": Qt.Key_Space,
    }
    for ch in s:
        vk = special.get(ch, ord(ch.upper()) if ch.isalpha() else ord(ch))
        mods = Qt.ShiftModifier if ch in ("{", "}") or ch.isupper() else Qt.NoModifier
        _send_key(widget, vk, ch, mods)


def _wait_until(cond, timeout=2.0) -> None:
    deadline = time.monotonic() + timeout
    while not cond() and time.monotonic() < deadline:
        _app.processEvents()
        time.sleep(0.005)
    assert cond()


# --- 1. keyboard_hook: finish(replay=False) must never inject held modifiers ------------------


def test_p2_pending_gate_finish_no_replay_does_not_inject_modifiers(monkeypatch):
    sent = []
    fg = {"hwnd": 10}
    monkeypatch.setattr(
        kh,
        "user32",
        SimpleNamespace(
            CallNextHookEx=lambda *_a: 0,
            AllowSetForegroundWindow=lambda _pid: 1,
            SetTimer=lambda *_a: 1,
            KillTimer=lambda *_a: 1,
        ),
    )
    monkeypatch.setattr(kh, "_is_vk_down", lambda _vk: False)  # OS says modifiers are UP
    monkeypatch.setattr(kh, "_foreground_window", lambda: fg["hwnd"])
    monkeypatch.setattr(kh, "_is_own_window", lambda h: h == 20)
    monkeypatch.setattr(kh, "is_word_canvas_focused", lambda: fg["hwnd"] == 10)
    monkeypatch.setattr(kh, "_send_key_events", lambda evs: (sent.extend(evs), len(evs))[1])

    hook = kh.WordKeyboardHook(is_popup_visible_cb=lambda: False)

    def _press(vk):
        kb = kh.KBDLLHOOKSTRUCT(vkCode=vk, scanCode=1, flags=0)
        return hook._low_level_proc(0, kh.WM_KEYDOWN, ctypes.addressof(kb))

    assert _press(kh.VK_OEM_5)  # starts gate
    assert _press(kh.VK_LCONTROL)  # withheld in gate._held_mods
    assert _press(kh.VK_LSHIFT)    # withheld in gate._held_mods
    assert _press(ord("A"))
    assert hook._gate.active

    # Switch to foreign app -> triggers finish(replay=False)
    fg["hwnd"] = 30
    assert not _press(ord("B"))
    assert sent == [], f"Spurious events injected into foreign app: {sent}"
    assert not hook._gate.active


# --- 2. floating_window: bare valid operators submit directly on plain Enter ------------------


@pytest.mark.parametrize("op", [r"\sum", r"\int", r"\lim", r"\max"])
def test_p2_bare_valid_operator_submits_directly_on_enter(op):
    popup = WordTeXPopup(WordTeXConfig(macro_expand_mode="auto"))
    submitted = []
    popup.formula_submitted.connect(lambda tex, mode, _ctx: submitted.append((tex, mode)))
    try:
        popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
        _type_chars(popup.editor, op.lstrip("\\"))
        assert popup.completion_list.isVisible()
        _send_key(popup.editor, Qt.Key_Return, "\r", Qt.NoModifier)
        _wait_until(lambda: submitted)
        assert submitted == [(op, "inline")]
    finally:
        popup.hide()
        popup.shutdown()
        popup.deleteLater()


def test_p2_bare_operator_tab_still_expands_snippet():
    popup = WordTeXPopup(WordTeXConfig(macro_expand_mode="auto"))
    try:
        popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
        _type_chars(popup.editor, "sum")
        assert popup.completion_list.isVisible()
        _send_key(popup.editor, Qt.Key_Tab, "\t", Qt.NoModifier)
        assert popup.editor.text() == r"\sum_{}^{} "
    finally:
        popup.hide()
        popup.shutdown()
        popup.deleteLater()


# --- 3. snippet_editor: backslash parity in get_active_backslash_token ------------------------


@pytest.mark.parametrize(
    "text, expected_tok",
    [
        (r"a\alpha", r"\alpha"),
        (r"a\\alpha", ""),
        (r"a\\\alpha", r"\alpha"),
        (r"a\\\\alpha", ""),
        (r"a\\\\\alpha", r"\alpha"),
        (r"\begin{bmatrix} 1 & 2 \\\frac", r"\frac"),
        (r"a\\", ""),
        ("a\\\\\\", "\\"),
    ],
)
def test_p2_get_active_backslash_token_parity(text, expected_tok):
    ed = SnippetLineEdit()
    ed.reset_for_session(text, opened_via_backslash=False)
    tok, start, end = ed.get_active_backslash_token()
    assert tok == expected_tok
    if expected_tok:
        assert text[start:end] == expected_tok


# --- 4. snippet_editor: format_tabular_clipboard_as_bmatrix rejects prose ---------------------


@pytest.mark.parametrize(
    "prose",
    [
        "hello world\nfoo bar",
        "see eq\nfor details",
        "row one\nrow two",
        "eq 1\neq 2",
        "a cat\nb dog",
    ],
)
def test_p2_tabular_clipboard_rejects_short_prose(prose):
    assert format_tabular_clipboard_as_bmatrix(prose) is None


@pytest.mark.parametrize(
    "grid, expected",
    [
        ("1 2\n3 4", r"\begin{bmatrix} 1 & 2 \\ 3 & 4 \end{bmatrix}"),
        ("-1.5 2e-3\n0 +4", r"\begin{bmatrix} -1.5 & 2e-3 \\ 0 & +4 \end{bmatrix}"),
        ("a_1 b_1\na_2 b_2", r"\begin{bmatrix} a_1 & b_1 \\ a_2 & b_2 \end{bmatrix}"),
        ("a b\nc d", r"\begin{bmatrix} a & b \\ c & d \end{bmatrix}"),
        ("1, 2\n3, 4", r"\begin{bmatrix} 1 & 2 \\ 3 & 4 \end{bmatrix}"),
        ("foo\tbar\nbaz\tqux", r"\begin{bmatrix} foo & bar \\ baz & qux \end{bmatrix}"),
        ("1\t\t3\n4\t5\t", r"\begin{bmatrix} 1 &  & 3 \\ 4 & 5 &  \end{bmatrix}"),
    ],
)
def test_p2_tabular_clipboard_keeps_real_matrices(grid, expected):
    assert format_tabular_clipboard_as_bmatrix(grid) == expected


# --- 5. snippet_editor: escaped \$ in parse_snippet_template & Ctrl+Backspace -----------------


def test_p2_parse_snippet_template_handles_escaped_dollar():
    clean, stops = parse_snippet_template(r"\$1")
    assert clean == r"\$1" and stops == []

    clean2, stops2 = parse_snippet_template(r"\text{\$100} = $1")
    assert clean2 == r"\text{\$100} = "
    assert [s.index for s in stops2] == [1, 0]
    assert stops2[0].pos == len(clean2)

    # Even number of backslashes (`\\`) is a row break, so `$1` right after IS a tabstop
    clean3, stops3 = parse_snippet_template(r"a \\$1 & $2")
    assert clean3 == r"a \\ & "
    assert [s.index for s in stops3] == [1, 2, 0]
    assert stops3[0].pos == 4


def test_p2_ctrl_backspace_inside_empty_braces_skips_pair_deletion():
    ed = SnippetLineEdit(auto_pair_braces=True)
    ed.reset_for_session("abc{}", opened_via_backslash=False)
    ed.setCursorPosition(4)  # between `{` and `}`
    QTest.keyClick(ed, Qt.Key_Backspace, Qt.ControlModifier)
    # Pair-deletion did NOT eat `{}` together; closing `}` remains!
    assert ed.text().endswith("}")


# --- 6. floating_window: preview_lbl wordWrap prevents clipping long errors -------------------


def test_p2_preview_label_wraps_long_error_text():
    popup = WordTeXPopup(WordTeXConfig(language="en_US"))
    try:
        assert popup.preview_lbl.wordWrap() is True
        long_err = (
            r"未知命令 \very_long_unknown_command_name_that_exceeds_card_width，"
            r"是否指 \very_long_suggested_command_name_for_wrapping_test？"
        )
        popup.editor.setText(r"\alpha")
        popup._on_preview_ready(None, long_err)
        assert "very_long_unknown_command_name" in popup.preview_lbl.text()
        assert popup.preview_lbl.minimumHeight() > 20
        assert popup.preview_zone.minimumHeight() > 34
    finally:
        popup.hide()
        popup.shutdown()
        popup.deleteLater()


# --- 7. tray_app: action notices route through _notify() & tooltip preserves paused -----------


class _FakeHook(QObject):
    backslash_triggered = pyqtSignal()
    dollar_triggered = pyqtSignal()
    edit_hotkey_triggered = pyqtSignal()

    def __init__(self, **_kw):
        super().__init__()
        self.paused, self.is_active = False, True

    def stop(self):
        self.is_active = False

    def notify_trigger_handled(self):
        pass


def test_p2_tray_action_notices_do_not_wipe_active_click_action(monkeypatch):
    monkeypatch.setattr(tray_app, "WordKeyboardHook", _FakeHook)
    monkeypatch.setattr(tray_app, "trim_process_working_set", lambda: True)
    monkeypatch.setattr(tray_app, "_is_word_window_present", lambda: False)
    monkeypatch.setattr(tray_app.WordTeXTrayApp, "_setup_ipc_server", lambda self: None)
    monkeypatch.setattr(_app, "quit", lambda: None, raising=False)

    tray = tray_app.WordTeXTrayApp(_app)
    try:
        tray.tray.hide()
        shown = []
        real_show = tray_app._TrayIcon.showMessage

        def _spy_show(title, msg, icon, ms):
            shown.append((title, msg))
            real_show(tray.tray, title, msg, icon, ms)

        monkeypatch.setattr(tray.tray, "showMessage", _spy_show)
        clicked = []
        tray._notify("Update", "New version", on_click=lambda: clicked.append(1))
        assert tray.tray.click_action is not None

        tray._bridge = SimpleNamespace(
            insert_equation=lambda **_kw: (False, "err1"),
            insert_equation_cross_reference=lambda _x: (False, "err2"),
            describe_batch_target=lambda: None,
            convert_latex_in_selection_or_doc=lambda **_kw: (True, "conv", 1),
            take_format_warning=lambda: None,
            export_selection_to_latex_markdown=lambda **_kw: (True, "exp", "", 1),
            unify_document_math_font=lambda _f: (True, "font", 1),
            update_all_fields=lambda: (True, "fields", 1),
        )
        tray.on_formula_submitted("x", "inline", None)
        tray.on_xref_selected("id")
        tray.batch_convert_selection_latex()
        tray._bridge.describe_batch_target = lambda: ("doc.docx", True)
        tray.batch_convert_selection_latex()
        tray.export_selection_as_latex()
        tray.batch_unify_font("Cambria Math")
        tray.refresh_document_fields()

        # Active update notice & click_action were NOT clobbered; all 7 queued cleanly!
        assert len(shown) == 1 and shown[0][0] == "Update"
        assert tray.tray.click_action is not None
        assert len(tray._notices) == 7
        tray._on_tray_message_clicked()
        assert clicked == [1]

        # Tooltip preserves paused state across config reloads
        tray.toggle_pause(True)
        assert "已暂停监听" in tray.tray.toolTip()
        tray._apply_updated_config(tray.config)
        assert "已暂停监听" in tray.tray.toolTip()
        tray.toggle_pause(False)
        tray._apply_updated_config(tray.config)
        assert "正在监听" in tray.tray.toolTip()
    finally:
        tray.quit()


# --- 8. win11_dwm: WCAG AA >= 4.5:1 contrast for text_muted across all 8 skins ----------------


def _contrast_ratio(fg: str, bg: str) -> float:
    def _lum(hex_col: str) -> float:
        h = hex_col.lstrip("#")
        rgb = [int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    l1, l2 = sorted((_lum(fg), _lum(bg)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


@pytest.mark.parametrize("pal", SKIN_PRESETS, ids=[p.skin_id for p in SKIN_PRESETS])
def test_p2_skin_text_muted_meets_wcag_aa(pal):
    assert _contrast_ratio(pal.text_muted, pal.bg_card) >= 4.5, (
        f"{pal.skin_id}: {pal.text_muted} on bg_card {pal.bg_card}"
    )
    assert _contrast_ratio(pal.text_muted, pal.bg_subtle) >= 4.5, (
        f"{pal.skin_id}: {pal.text_muted} on bg_subtle {pal.bg_subtle}"
    )


# --- 9. tray_flyout & icons: accessible name, soft light frame border, toggle focus ring ------


def test_p2_tray_flyout_accessible_names_and_soft_light_border(monkeypatch):
    row = MinimalMenuRow("暂停监听 Word")
    assert row.accessibleName() == "暂停监听 Word"
    row.set_title("开始监听 Word")
    assert row.accessibleName() == "开始监听 Word"

    border_calls = []
    monkeypatch.setattr(
        tray_flyout,
        "apply_win11_window_frame",
        lambda *_a, **kw: border_calls.append(kw.get("border_hex")),
    )
    monkeypatch.setattr(tray_flyout, "_is_taskbar_dark", lambda: False)
    flyout = TrayFlyoutMenu(WordTeXConfig(theme="light"))
    try:
        assert flyout.row_pause.accessibleName() == flyout.row_pause.row_title
        flyout.apply_config(WordTeXConfig(theme="light"))
        assert border_calls[-1] == "#D4D8E0"
        dark_pal = get_skin_palette("mono_dark")
        flyout.apply_config(WordTeXConfig(theme="dark"))
        assert border_calls[-1] == dark_pal.border
    finally:
        flyout.close()
        flyout.deleteLater()


def test_p2_fluent_toggle_switch_draws_focus_ring(monkeypatch):
    sw = FluentToggleSwitch(checked=False)
    sw.set_theme("#111111", dark=False)
    sw.resize(sw.sizeHint())
    try:
        unfocused = QImage(sw.size(), QImage.Format_ARGB32)
        unfocused.fill(Qt.transparent)
        sw.render(unfocused)

        monkeypatch.setattr(sw, "hasFocus", lambda: True)
        focused = QImage(sw.size(), QImage.Format_ARGB32)
        focused.fill(Qt.transparent)
        sw.render(focused)
        assert focused != unfocused
    finally:
        sw.close()
        sw.deleteLater()
