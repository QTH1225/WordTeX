"""Regression tests for the popup, the snippet editor, and the settings window.

Everything runs offscreen with temporary folders (see `conftest.py`); Word is never contacted."""

import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
os.environ.setdefault("QT_SCALE_FACTOR_ROUNDING_POLICY", "PassThrough")

from PyQt5.QtCore import QObject, Qt, pyqtSignal
from PyQt5.QtGui import QInputMethodEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox

from wordtex import config as config_module
from wordtex.config import ConfigWriteBlockedError, WordTeXConfig, WordTeXUsageStore
from wordtex.ui import settings_dialog as sd
from wordtex.ui import win11_dwm
from wordtex.ui.floating_window import WordTeXPopup
from wordtex.ui.settings_dialog import SettingsDialog
from wordtex.ui.snippet_editor import SnippetLineEdit
from wordtex.updater import ReleaseInfo, UpdateCheckResult

_app = QApplication.instance() or QApplication(sys.argv)


@pytest.fixture(autouse=True)
def no_real_dialogs_or_registry(monkeypatch):
    """A forgotten stub must fail the test instead of blocking it or touching the registry."""

    def _unexpected(*args, **_kw):
        raise AssertionError(f"unexpected dialog: {args[1:]}")

    for name in ("question", "warning", "information"):
        monkeypatch.setattr(QMessageBox, name, _unexpected)
    monkeypatch.setattr(sd, "set_autostart_enabled", lambda _on: True)
    monkeypatch.setattr(sd, "is_autostart_enabled", lambda: False)


def _wait_until(cond, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not cond() and time.monotonic() < deadline:
        _app.processEvents()
        time.sleep(0.005)
    assert cond()


# --- Multi-monitor coordinates ----------------------------------------------------------------

# (left, top, width, height, dpr) as Qt reports them: 150 % primary with a 125 % screen on each side
THREE_SCREENS = [
    (0, 0, 1707, 1067, 1.5),
    (2560, 0, 2048, 1152, 1.25),
    (-2560, 0, 2048, 1152, 1.25),
]


@pytest.mark.parametrize(
    "phys_x, logical_x, screen_idx",
    [
        (1000, 666, 0),
        (2700, 2672, 1),
        (3000, 2912, 1),
        (4000, 3712, 1),
        (5000, 4512, 1),
        (-300, -752, 2),
        (-1000, -1312, 2),
        (-2000, -2112, 2),
        # Edges belong to exactly one screen
        (2559, 1706, 0),
        (2560, 2560, 1),
        (-1, -513, 2),
        (0, 0, 0),
    ],
)
def test_physical_to_logical_on_mixed_dpi_screens(phys_x, logical_x, screen_idx):
    x, y = WordTeXPopup._map_physical_to_logical(phys_x, 500, THREE_SCREENS)
    left, top, width, height, dpr = THREE_SCREENS[screen_idx]
    assert x == logical_x
    assert left <= x < left + width and top <= y < top + height
    assert y == int(500 / dpr)


def test_physical_point_outside_every_screen_snaps_to_nearest():
    assert WordTeXPopup._map_physical_to_logical(6000, 5000, THREE_SCREENS) == (2560 + 2047, 1151)
    assert WordTeXPopup._map_physical_to_logical(100, -40, THREE_SCREENS) == (66, 0)
    assert WordTeXPopup._map_physical_to_logical(10, 20, []) == (10, 20)


# --- Undo / redo ------------------------------------------------------------------------------


def _undo(ed):
    QTest.keyClick(ed, Qt.Key_Z, Qt.ControlModifier)


def _redo(ed):
    QTest.keyClick(ed, Qt.Key_Y, Qt.ControlModifier)


def _editor(text="", select_all=False):
    ed = SnippetLineEdit(auto_pair_braces=True)
    ed.reset_for_session(text, select_all=select_all)
    return ed


def test_undo_completion_step_by_step_and_redo():
    ed = _editor("\\")
    QTest.keyClicks(ed, "fr")
    ed.apply_completion_snippet(0, 3, r"\frac{$1}{$2}$0")
    QTest.keyClicks(ed, "a")
    QTest.keyClick(ed, Qt.Key_Tab)
    QTest.keyClicks(ed, "b")
    seen = [ed.text()]
    for _ in range(4):
        _undo(ed)
        seen.append(ed.text())
    assert seen == [r"\frac{a}{b}", r"\frac{a}{}", r"\frac{}{}", r"\fr", "\\"]
    assert not ed.isUndoAvailable()
    for expected in reversed(seen[:-1]):
        _redo(ed)
        assert ed.text() == expected


def test_typing_after_undoing_a_completion_extends_the_prefix():
    ed = _editor("\\")
    QTest.keyClicks(ed, "fr")
    ed.apply_completion_snippet(0, 3, r"\frac{$1}{$2}$0")
    _undo(ed)
    assert ed.text() == r"\fr" and not ed.hasSelectedText()
    QTest.keyClicks(ed, "a")
    assert ed.text() == r"\fra"


def test_tab_after_undo_uses_structure_not_stale_tabstops():
    ed = _editor()
    ed.apply_completion_snippet(0, 0, r"\frac{$1}{$2}$0")
    QTest.keyClicks(ed, "abc")
    _undo(ed)
    assert ed.text() == r"\frac{}{}" and not ed.has_active_tabstops()
    QTest.keyClick(ed, Qt.Key_Tab)
    QTest.keyClicks(ed, "z")
    assert ed.text() == r"\frac{}{z}"


def test_undo_auto_pair_keeps_earlier_text():
    ed = _editor()
    QTest.keyClicks(ed, "abc{x")
    assert ed.text() == "abc{x}"
    _undo(ed)
    assert ed.text() == "abc{}"
    _undo(ed)
    assert ed.text() == "abc"


def test_undo_pair_deletion():
    ed = _editor()
    QTest.keyClicks(ed, "a{")
    QTest.keyClick(ed, Qt.Key_Backspace)
    assert ed.text() == "a" and ed.cursorPosition() == 1
    _undo(ed)
    assert ed.text() == "a{}"


@pytest.mark.parametrize("key, wrapped", [("(", "(x+y)"), ("[", "[x+y]"), ("{", "{x+y}"), ("/", r"\frac{x+y}{}")])
def test_undo_selection_wrap(key, wrapped):
    ed = _editor("x+y", select_all=True)
    QTest.keyClicks(ed, key)
    assert ed.text() == wrapped
    _undo(ed)
    assert ed.text() == "x+y"


def test_fraction_wrap_keeps_dollar_digits():
    ed = _editor("a $1 b", select_all=True)
    QTest.keyClicks(ed, "/")
    assert ed.text() == r"\frac{a $1 b}{}"
    QTest.keyClicks(ed, "c")
    assert ed.text() == r"\frac{a $1 b}{c}"


def test_undo_never_reaches_a_previous_session():
    ed = _editor()
    QTest.keyClicks(ed, "secret")
    ed.reset_for_session("\\", opened_via_backslash=True)
    _undo(ed)
    assert ed.text() == "\\"


def test_ime_commit_inside_placeholder_keeps_tabstops():
    ed = _editor()
    ed.apply_completion_snippet(0, 0, r"\text{$1}_{$2}$0")
    preedit = QInputMethodEvent("zhong", [])
    QApplication.sendEvent(ed, preedit)
    assert ed.text() == r"\text{}_{}"
    commit = QInputMethodEvent()
    commit.setCommitString("中文")
    QApplication.sendEvent(ed, commit)
    assert ed.text() == r"\text{中文}_{}"
    QTest.keyClick(ed, Qt.Key_Tab)
    QTest.keyClicks(ed, "i")
    assert ed.text() == r"\text{中文}_{i}"


# --- Popup ------------------------------------------------------------------------------------


@pytest.fixture
def make_popup():
    created = []

    def _make(**kw):
        popup = WordTeXPopup(kw.pop("config", None) or WordTeXConfig(), **kw)
        created.append(popup)
        return popup

    yield _make
    for popup in created:
        popup.hide()
        popup.shutdown()
        popup.deleteLater()


def test_xref_scan_only_for_complete_command_and_once_per_session(make_popup):
    calls = []
    opaque = "id-1"

    def _provider():
        calls.append(1)
        return [("(1)", opaque, "E=mc^2")]

    popup = make_popup(xref_provider_cb=_provider)
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    QTest.keyClicks(popup.editor, "equiv")
    assert calls == []

    popup.editor.setText("\\")
    QTest.keyClicks(popup.editor, "re")
    assert calls == []
    QTest.keyClicks(popup.editor, "f")
    assert calls == [1]
    item = popup.completion_list.current_item()
    assert item.action_kind == "xref" and item.action_payload is opaque
    QTest.keyClick(popup.editor, Qt.Key_Backspace)
    QTest.keyClicks(popup.editor, "f")
    assert calls == [1]

    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    QTest.keyClicks(popup.editor, "eqref")
    assert calls == [1, 1]

    picked = []
    popup.xref_selected.connect(picked.append)
    QTest.keyClick(popup.editor, Qt.Key_Tab)
    _wait_until(lambda: picked)
    assert picked == [opaque]


def test_failing_xref_scan_is_not_repeated_in_the_same_session(make_popup):
    calls = []

    def _provider():
        calls.append(1)
        raise RuntimeError("Word is busy")

    popup = make_popup(xref_provider_cb=_provider)
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    QTest.keyClicks(popup.editor, "ref")
    QTest.keyClick(popup.editor, Qt.Key_Backspace)
    QTest.keyClicks(popup.editor, "f")
    assert calls == [1]


def _type_command(popup, keys):
    """Open a fresh popup, type `keys` after `\\`, and return the listed triggers."""
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    QTest.keyClicks(popup.editor, keys)
    return [it.trigger for it in popup.completion_list._items]


def _numbered(labels):
    return lambda: [(label, f"id {label}", "x") for label in labels]


@pytest.mark.parametrize("command", ["ref", "eqref"])
def test_every_numbered_equation_is_listed_and_can_be_found_by_number(make_popup, command):
    popup = make_popup(xref_provider_cb=_numbered([f"({i})" for i in range(1, 21)]))
    assert _type_command(popup, command) == [rf"\ref ({i})" for i in range(1, 21)]
    assert _type_command(popup, command + "1")[:3] == [r"\ref (1)", r"\ref (10)", r"\ref (11)"]
    assert _type_command(popup, command + "(1)") == [r"\ref (1)"]
    assert _type_command(popup, command + "99") == []

    picked = []
    popup.xref_selected.connect(picked.append)
    _type_command(popup, command + "15")
    QTest.keyClick(popup.editor, Qt.Key_Tab)
    _wait_until(lambda: picked)
    assert picked == ["id (15)"]


def test_chapter_numbers_can_be_typed_after_ref(make_popup):
    popup = make_popup(xref_provider_cb=_numbered(["(1-1)", "(1-2)", "[2.1]", "(1-12)"]))
    assert _type_command(popup, "ref1-1") == [r"\ref (1-1)", r"\ref (1-12)"]
    assert _type_command(popup, "ref(1-2") == [r"\ref (1-2)"]
    assert _type_command(popup, "eqref[2.1]") == [r"\ref [2.1]"]
    # Inside a formula the whole typed number is replaced
    popup.summon(200, 180, initial_text="x+", opened_via_backslash=False)
    QTest.keyClicks(popup.editor, r"\ref(1-2)")
    QTest.keyClick(popup.editor, Qt.Key_Tab)
    assert popup.editor.text() == r"x+\text{(1-2)}"


def test_favourite_number_means_exactly_that_favourite(make_popup):
    pins = [f"a_{{{i}}}+b" for i in range(1, 21)]
    popup = make_popup(usage_store=WordTeXUsageStore(pinned_formulas=pins))
    assert [t for t in _type_command(popup, "fav") if t.startswith(r"\fav")] == [rf"\fav{i}" for i in range(1, 21)]
    for number in (1, 2, 10, 15):
        assert _type_command(popup, f"fav{number}")[0] == rf"\fav{number}"
        QTest.keyClick(popup.editor, Qt.Key_Tab)
        assert popup.editor.text() == pins[number - 1]
    assert not [t for t in _type_command(popup, "fav21") if t.startswith(r"\fav")]


def test_ordinary_completions_stay_capped(make_popup):
    popup = make_popup(usage_store=WordTeXUsageStore(pinned_formulas=["a+b"]))
    assert len(_type_command(popup, "")) == 12
    assert len(_type_command(popup, "a")) == 12
    assert len(_type_command(popup, "fa")) <= 12


@pytest.mark.parametrize("word", ["fav", "draft"])
@pytest.mark.parametrize("key", [Qt.Key_Tab, Qt.Key_Return])
def test_user_formula_keeps_dollar_digits(make_popup, word, key):
    formula = r"\begin{cases}1 & \text{if $0<x$ or $1<y$}\end{cases}"
    popup = make_popup(usage_store=WordTeXUsageStore(pinned_formulas=[formula], last_unsaved_draft=formula))
    _type_command(popup, word)
    QTest.keyClick(popup.editor, key)
    assert popup.editor.text() == formula


def test_double_dollar_asks_for_a_literal_dollar(make_popup):
    popup = make_popup()
    literal = []
    popup.literal_dollar_triggered.connect(lambda: literal.append(popup.is_open))
    popup.summon(200, 180, opened_via_dollar=True)
    QTest.keyClicks(popup.editor, "$")
    assert literal == [False] and popup.editor.text() == ""


def test_dollar_is_typed_normally_everywhere_else(make_popup):
    popup = make_popup()
    literal = []
    popup.literal_dollar_triggered.connect(lambda: literal.append(1))
    popup.summon(200, 180, opened_via_dollar=True)
    QTest.keyClicks(popup.editor, "a$b$")
    assert popup.editor.text() == "a$b$"
    popup.summon(200, 180, opened_via_dollar=True)
    QTest.keyClicks(popup.editor, "a")
    QTest.keyClick(popup.editor, Qt.Key_Backspace)
    QTest.keyClicks(popup.editor, "$")  # empty again, but no longer untouched
    assert popup.editor.text() == "$"
    popup.summon(200, 180)  # opened by the shortcut
    QTest.keyClicks(popup.editor, "$")
    assert popup.editor.text() == "$" and literal == []


# --- Trigger slots of the tray app ------------------------------------------------------------


class _FakeHook(QObject):
    backslash_triggered = pyqtSignal()
    dollar_triggered = pyqtSignal()
    edit_hotkey_triggered = pyqtSignal()

    def __init__(self, **_kw):
        super().__init__()
        self.paused, self.is_active, self.log = False, True, []

    def stop(self):
        pass

    def notify_trigger_handled(self):
        self.log.append("handled")


@pytest.fixture
def tray(monkeypatch):
    if sys.platform != "win32":
        pytest.skip("Windows tray and hook")
    from wordtex.ui import tray_app

    monkeypatch.setattr(tray_app, "WordKeyboardHook", _FakeHook)
    monkeypatch.setattr(_app, "quit", lambda: None, raising=False)
    created = tray_app.WordTeXTrayApp(_app)
    log = created.hook.log
    monkeypatch.setattr(tray_app, "send_synthetic_backslash_key", lambda: log.append("\\"))
    monkeypatch.setattr(tray_app, "send_synthetic_dollar_key", lambda: log.append("$"))
    created._bridge = SimpleNamespace(
        get_caret_screen_rect=lambda: (200, 180, 28),
        inspect_equation_for_reedit=lambda: None,
        focus_word_window=lambda: log.append("focus"),
    )
    yield created
    if created._popup is not None:
        created._popup.hide()
    created.quit()


@pytest.mark.parametrize("slot, returned", [
    ("on_word_backslash", ["\\"]), ("on_word_dollar", ["$"]), ("on_word_edit_or_new", []),
])
def test_trigger_goes_back_to_word_while_a_dialog_blocks_the_popup(tray, slot, returned):
    dlg = QDialog()
    dlg.setWindowModality(Qt.ApplicationModal)
    dlg.show()
    try:
        getattr(tray, slot)()
        assert tray.hook.log == [*returned, "handled"], "the key must precede the keys typed after it"
        assert not tray._is_popup_open()
    finally:
        dlg.close()
        dlg.deleteLater()
    getattr(tray, slot)()
    assert tray._is_popup_open()


def test_double_dollar_returns_the_character_to_word(tray):
    tray.on_word_dollar()
    QTest.keyClicks(tray.popup.editor, "$")
    _wait_until(lambda: "$" in tray.hook.log)
    assert tray.hook.log == ["handled", "focus", "$"] and not tray._is_popup_open()


def test_copied_report_asks_the_user_to_check_it(make_dialog, monkeypatch):
    copied = []
    monkeypatch.setattr(QApplication, "clipboard", lambda: SimpleNamespace(setText=copied.append))
    dlg = make_dialog()
    dlg._on_copy_diag_clicked()
    assert len(copied) == 1 and "请先检查内容" in dlg._diag_feedback_lbl.text()


def test_one_completion_query_per_keystroke(make_popup, monkeypatch):
    from wordtex.ui import floating_window

    popup = make_popup()
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    queries = []
    real = floating_window.search_completions
    monkeypatch.setattr(
        floating_window, "search_completions", lambda tok, *a, **kw: (queries.append(tok), real(tok, *a, **kw))[1]
    )
    QTest.keyClicks(popup.editor, "equiv")
    assert queries == [r"\e", r"\eq", r"\equ", r"\equi", r"\equiv"]


def test_ctrl_z_restores_draft_only_when_there_is_nothing_to_undo(make_popup):
    store = WordTeXUsageStore(last_unsaved_draft="a+b+c")
    popup = make_popup(usage_store=store)
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    QTest.keyClicks(popup.editor, "x")
    _undo(popup.editor)
    assert popup.editor.text() == "\\"
    _undo(popup.editor)  # still inside this session's history: must not jump to the old draft
    assert popup.editor.text() == "\\"

    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _undo(popup.editor)
    assert popup.editor.text() == "a+b+c"


def test_popup_open_flag_follows_visibility(make_popup):
    popup = make_popup()
    assert popup.is_open is False
    popup.summon(200, 180)
    assert popup.is_open is True
    popup.cancel_and_close()
    assert popup.is_open is False


def test_failed_favourite_save_is_reported(make_popup, monkeypatch):
    store = WordTeXUsageStore()
    monkeypatch.setattr(store, "save", lambda path=None: False)
    popup = make_popup(usage_store=store)
    popup.summon(200, 180, initial_text="x+y")
    popup.toggle_pin_current_formula()
    assert "未能保存" in popup.hint_lbl.text()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows working set")
def test_trim_process_working_set_is_accepted_by_windows():
    assert win11_dwm.trim_process_working_set() is True


# --- Settings window --------------------------------------------------------------------------


@pytest.fixture
def make_dialog():
    created = []

    def _make(cfg=None, **kw):
        saved = []
        kw.setdefault("on_save_cb", lambda c: saved.append(c.math_font))
        kw.setdefault("on_diag_cb", lambda: {"rows": []})
        dlg = SettingsDialog(cfg or WordTeXConfig(), on_batch_font_cb=lambda _f: (True, "OK", 0), **kw)
        dlg.saved = saved
        created.append(dlg)
        return dlg

    yield _make
    for dlg in created:
        dlg.cancel_background_work()
        dlg.hide()
        dlg.deleteLater()


def _break_macro_table(dlg):
    dlg._add_macro_row()
    row = dlg.tbl_macros.rowCount() - 1
    dlg.tbl_macros.item(row, 0).setText("foo")
    return row


def test_invalid_macro_blocks_only_the_macro_table(make_dialog):
    dlg = make_dialog(WordTeXConfig(trigger_mode="backslash", theme="light"))
    row = _break_macro_table(dlg)
    dlg.cmb_trigger.setCurrentIndex(dlg.cmb_trigger.findData("hotkey"))
    dlg.cmb_theme.setCurrentIndex(dlg.cmb_theme.findData("dark"))

    on_disk = WordTeXConfig.load()
    assert (on_disk.trigger_mode, on_disk.theme) == ("hotkey", "dark")
    assert "foo" not in on_disk.custom_macros and r"\aa" in on_disk.custom_macros
    assert "反斜杠" in dlg.status_hint.text() and not dlg.status_hint.text().startswith("✓")
    assert dlg.tbl_macros.item(row, 0).toolTip() and not dlg.tbl_macros.item(row, 0).icon().isNull()

    dlg.tbl_macros.item(row, 0).setText(r"\foo")
    assert r"\foo" in WordTeXConfig.load().custom_macros
    assert not dlg.tbl_macros.item(row, 0).toolTip() and dlg.tbl_macros.item(row, 0).icon().isNull()
    assert dlg.status_hint.text().startswith("✓")


def test_import_with_invalid_row_keeps_existing_macros(make_dialog, monkeypatch):
    dlg = make_dialog()
    _break_macro_table(dlg)
    rows = dlg.tbl_macros.rowCount()
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warned.append(a[2]))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a: pytest.fail("must not get this far"))
    dlg._import_macros_json()
    assert warned and dlg.tbl_macros.rowCount() == rows


def test_failed_save_and_autostart_are_reported(make_dialog, monkeypatch):
    dlg = make_dialog()

    def _fail(self, path=None):
        raise OSError("disk full")

    monkeypatch.setattr(WordTeXConfig, "save", _fail)
    dlg.sw_autopair.toggle()
    assert "disk full" in dlg.status_hint.text() and "✓" not in dlg.status_hint.text()
    assert dlg.saved, "the change must still apply to the running session"

    monkeypatch.setattr(sd, "set_autostart_enabled", lambda _on: False)
    dlg.sw_autostart.setChecked(True)
    assert "失败" in dlg.status_hint.text() and dlg.sw_autostart.isChecked() is False


def test_auto_persist_is_explicit(make_dialog):
    path = WordTeXConfig.config_path()
    dlg = make_dialog(auto_persist=False)
    dlg.sw_autopair.toggle()
    assert not path.exists()
    dlg2 = make_dialog()
    dlg2.sw_autopair.toggle()
    assert path.exists()


def test_typed_font_is_applied_once_when_editing_finishes(make_dialog):
    cfg = WordTeXConfig(math_font="Cambria Math")
    shown = []
    dlg = make_dialog(cfg, on_diag_cb=lambda: (shown.append(cfg.math_font), {"rows": []})[1])
    shown.clear()
    edit = dlg.cmb_font.lineEdit()
    edit.selectAll()
    QTest.keyClicks(edit, "Asana")
    assert dlg.saved == [] and cfg.math_font == "Cambria Math"
    edit.editingFinished.emit()
    assert dlg.saved == ["Asana"] and shown == ["Asana"]
    edit.editingFinished.emit()
    assert dlg.saved == ["Asana"]


def test_picked_font_applies_before_diagnostics_refresh(make_dialog):
    cfg = WordTeXConfig(math_font="Cambria Math")
    shown = []
    dlg = make_dialog(cfg, on_diag_cb=lambda: (shown.append(cfg.math_font), {"rows": []})[1])
    shown.clear()
    dlg.cmb_font.setCurrentIndex(dlg.cmb_font.findData("STIX Two Math"))
    assert dlg.saved == ["STIX Two Math"] and shown == ["STIX Two Math"]


def test_typed_font_is_not_lost_when_the_window_closes(make_dialog):
    cfg = WordTeXConfig(math_font="Cambria Math")
    dlg = make_dialog(cfg)
    dlg.show()
    dlg.cmb_font.setEditText("Asana Math")
    dlg.reject()
    assert WordTeXConfig.load().math_font == "Asana Math"


# --- In-app update ----------------------------------------------------------------------------


def _release(installer_url="https://github.com/x/y/releases/download/v9/WordTeX-9.0.0-Setup.exe"):
    return ReleaseInfo(
        version="9.0.0",
        tag_name="v9.0.0",
        name="WordTeX v9.0.0",
        body="",
        html_url="https://github.com/x/y/releases/tag/v9.0.0",
        published_at="",
        installer_name="WordTeX-9.0.0-Setup.exe" if installer_url else "",
        installer_url=installer_url,
        installer_size=1,
        sha256_url="",
    )


def _found(release):
    return UpdateCheckResult(ok=True, has_update=True, current_version="0", release=release, message="新版本")


def test_download_finishing_after_close_only_notifies(make_dialog, tmp_path):
    installer = tmp_path / "setup.exe"
    installer.write_bytes(b"MZ")
    notes = []
    dlg = make_dialog(
        on_notify_cb=lambda title, msg: notes.append(title),
        on_download_update_cb=lambda *_a: (True, "已下载", installer),
    )
    dlg._on_update_check_done(_found(_release()))
    dlg.show()
    dlg.reject()
    dlg._start_update_download()
    assert dlg.has_background_work()
    _wait_until(lambda: dlg._update_state == "ready")  # a dialog would fail via the autouse stub
    assert notes == ["WordTeX 更新已下载"] and dlg.has_background_work()


def test_install_prompt_defaults_to_no(make_dialog, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a: (asked.append(a), QMessageBox.No)[1])
    dlg = make_dialog(on_launch_upgrade_cb=lambda *_a: pytest.fail("must not launch"))
    dlg._confirm_and_launch_upgrade(tmp_path / "setup.exe")
    assert asked[0][4] == QMessageBox.No
    assert "未附带" not in asked[0][2]


def test_release_without_installer_offers_recheck(make_dialog):
    checks = []
    dlg = make_dialog(on_check_update_cb=lambda: (checks.append(1), _found(_release("")))[1])
    dlg._on_update_check_done(_found(_release("")))
    assert dlg.btn_update_action.text() == "重新检查"
    dlg.btn_update_action.click()
    _wait_until(lambda: checks and dlg._update_state == "manual")


def test_crashing_workers_still_report_back(make_dialog):
    def _boom(*_a):
        raise ValueError("boom")

    dlg = make_dialog(on_check_update_cb=_boom, on_download_update_cb=_boom)
    dlg._start_update_check()
    _wait_until(lambda: dlg._update_state == "idle")
    assert "boom" in dlg.lbl_update_status.text()
    dlg._on_update_check_done(_found(_release()))
    dlg._start_update_download()
    _wait_until(lambda: dlg._update_state == "available")
    assert "boom" in dlg.lbl_update_status.text()


# --- Moving the configuration folder ----------------------------------------------------------


def _pick_folder(monkeypatch, folder):
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_a: str(folder))


def _answer(monkeypatch, button):
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a: (asked.append(a[1]), button)[1])
    return asked


def _write_data(folder, pins, **cfg_fields):
    folder.mkdir(parents=True, exist_ok=True)
    WordTeXConfig(**cfg_fields).save(folder / "config.json")
    assert WordTeXUsageStore(pinned_formulas=pins).save(folder / "usage.json")


def test_adopting_a_folder_replaces_the_in_memory_state(make_dialog, monkeypatch, tmp_path):
    other = tmp_path / "other"
    _write_data(other, ["FAV"], numbering_style="bracket")
    store = WordTeXUsageStore(pinned_formulas=["OLD"])
    dlg = make_dialog(WordTeXConfig(numbering_style="paren"), usage_store=store)
    _pick_folder(monkeypatch, other)
    asked = _answer(monkeypatch, QMessageBox.Yes)
    dlg._on_migrate_config_dir()

    assert asked == ["发现已有配置"]
    assert WordTeXConfig.data_dir() == other.resolve()
    assert dlg.config.numbering_style == "bracket" and store.pinned_formulas == ["FAV"]
    store.record_formula("x+y")
    assert WordTeXUsageStore.load().pinned_formulas == ["FAV"]


@pytest.mark.parametrize("present", ["config.json", "usage.json"])
def test_restore_to_install_dir_asks_before_replacing_data(make_dialog, monkeypatch, tmp_path, present):
    other = tmp_path / "other"
    other.mkdir()
    dlg = make_dialog(WordTeXConfig(), usage_store=WordTeXUsageStore(pinned_formulas=["MINE"]))
    _pick_folder(monkeypatch, other)
    dlg._on_migrate_config_dir()
    assert WordTeXConfig.data_dir() == other.resolve()

    install = WordTeXConfig.default_install_config_dir()
    install.mkdir(parents=True, exist_ok=True)
    (install / present).write_text(json.dumps({"keep": present}), encoding="utf-8")

    asked = _answer(monkeypatch, QMessageBox.Cancel)
    dlg._on_restore_config_to_install_dir()
    assert asked == ["发现已有配置"]
    assert WordTeXConfig.data_dir() == other.resolve()
    assert json.loads((install / present).read_text(encoding="utf-8")) == {"keep": present}

    _answer(monkeypatch, QMessageBox.No)
    dlg._on_restore_config_to_install_dir()
    assert WordTeXConfig.data_dir() == install.resolve()
    assert WordTeXUsageStore.load().pinned_formulas == ["MINE"]
    assert list(install.glob(f"{present}*.bak*"))


def test_migration_stops_when_current_settings_cannot_be_saved(make_dialog, monkeypatch, tmp_path):
    dlg = make_dialog()
    before = WordTeXConfig.data_dir()
    _pick_folder(monkeypatch, tmp_path / "new")
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warned.append(a[2]))

    def _fail(self, path=None):
        raise OSError("disk full")

    monkeypatch.setattr(WordTeXConfig, "save", _fail)
    dlg._on_migrate_config_dir()
    assert "disk full" in warned[0] and WordTeXConfig.data_dir() == before


def test_migration_stops_when_usage_cannot_be_saved(make_dialog, monkeypatch, tmp_path):
    store = WordTeXUsageStore()
    monkeypatch.setattr(store, "save", lambda path=None: False)
    dlg = make_dialog(usage_store=store)
    before = WordTeXConfig.data_dir()
    _pick_folder(monkeypatch, tmp_path / "new")
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warned.append(a[2]))
    dlg._on_migrate_config_dir()
    assert warned and WordTeXConfig.data_dir() == before


@pytest.fixture
def offline_folder(tmp_path):
    """The install points to a custom folder that is currently missing (e.g. an unplugged drive)."""
    missing = tmp_path / "unplugged"
    pointer = WordTeXConfig._pointer_file()
    pointer.write_text(json.dumps({"data_dir": str(missing)}), encoding="utf-8")
    config_module.reset_config_runtime_state()
    assert WordTeXConfig.load_warning()
    return missing


@pytest.mark.parametrize("via_restore_button", [True, False])
def test_offline_folder_can_be_replaced_by_the_install_dir(
    make_dialog, monkeypatch, offline_folder, via_restore_button
):
    store = WordTeXUsageStore(pinned_formulas=["NEW"])
    dlg = make_dialog(WordTeXConfig(numbering_style="bracket"), usage_store=store)
    with pytest.raises(ConfigWriteBlockedError):
        dlg.config.save()
    assert not dlg.btn_restore_local_dir.isHidden()

    install = WordTeXConfig.default_install_config_dir()
    if via_restore_button:
        dlg.btn_restore_local_dir.click()
    else:
        _pick_folder(monkeypatch, install)
        dlg._on_migrate_config_dir()

    assert WordTeXConfig.load_warning() is None
    assert WordTeXConfig.load().numbering_style == "bracket"
    assert WordTeXUsageStore.load().pinned_formulas == ["NEW"]
    assert dlg.btn_restore_local_dir.isHidden()


def test_offline_adopting_does_not_overwrite_the_chosen_folder(make_dialog, monkeypatch, offline_folder, tmp_path):
    other = tmp_path / "other"
    _write_data(other, ["THEIRS"], numbering_style="chapter_dot")
    store = WordTeXUsageStore(pinned_formulas=["TEMP"])
    dlg = make_dialog(WordTeXConfig(numbering_style="bracket"), usage_store=store)
    _pick_folder(monkeypatch, other)
    _answer(monkeypatch, QMessageBox.Yes)
    dlg._on_migrate_config_dir()
    assert WordTeXConfig.load(other / "config.json").numbering_style == "chapter_dot"
    assert WordTeXUsageStore.load(other / "usage.json").pinned_formulas == ["THEIRS"]
    assert dlg.config.numbering_style == "chapter_dot" and store.pinned_formulas == ["THEIRS"]


def test_no_production_code_depends_on_pytest():
    root = Path(sd.__file__).resolve().parents[1]
    assert not [p.name for p in root.rglob("*.py") if "PYTEST_CURRENT_TEST" in p.read_text(encoding="utf-8")]
