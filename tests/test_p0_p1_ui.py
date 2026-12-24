"""Focused regression tests for confirmed UI/settings P1 bugs (#7, #10, #11).

Does NOT set `QT_QPA_PLATFORM` at module level."""

from __future__ import annotations

import errno
import json
import sys
from pathlib import Path

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QKeyEvent
from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox

from wordtex import config as config_module
from wordtex import preview_renderer
from wordtex.config import WordTeXConfig, WordTeXUsageStore
from wordtex.ui import settings_dialog as sd
from wordtex.ui.settings import typography_page as tp
from wordtex.ui.floating_window import WordTeXPopup
from wordtex.ui.settings_dialog import SettingsDialog

_app = QApplication.instance() or QApplication(sys.argv)


@pytest.fixture(autouse=True)
def _no_unexpected_dialogs_or_autostart(monkeypatch):
    def _unexpected(*args, **_kw):
        raise AssertionError(f"unexpected dialog: {args[1:]}")

    for name in ("question", "warning", "information"):
        monkeypatch.setattr(QMessageBox, name, _unexpected)
    monkeypatch.setattr(sd, "set_autostart_enabled", lambda _on: True)
    monkeypatch.setattr(sd, "is_autostart_enabled", lambda: False)


def _send_key(widget, key: int, text: str = "", mods=Qt.NoModifier) -> None:
    QApplication.sendEvent(widget, QKeyEvent(QKeyEvent.KeyPress, key, mods, text))


def _type_chars(widget, s: str) -> None:
    special = {
        "\\": Qt.Key_Backslash,
        "{": Qt.Key_BraceLeft,
        "}": Qt.Key_BraceRight,
        "(": Qt.Key_ParenLeft,
        ")": Qt.Key_ParenRight,
        "+": Qt.Key_Plus,
        "=": Qt.Key_Equal,
        "-": Qt.Key_Minus,
        " ": Qt.Key_Space,
    }
    for ch in s:
        vk = special.get(ch, ord(ch.upper()) if ch.isalpha() else ord(ch))
        mods = Qt.ShiftModifier if ch in ("{", "}", "(", ")", "+") or ch.isupper() else Qt.NoModifier
        _send_key(widget, vk, ch, mods)


@pytest.fixture
def make_popup():
    created = []

    def _make(cfg=None, **kw):
        popup = WordTeXPopup(cfg or WordTeXConfig(macro_expand_mode="auto"), **kw)
        created.append(popup)
        return popup

    yield _make
    for popup in created:
        popup.hide()
        popup.shutdown()
        popup.deleteLater()


@pytest.fixture
def make_dialog():
    created = []

    def _make(cfg=None, **kw):
        saved = []
        kw.setdefault("on_save_cb", lambda c: saved.append(c))
        kw.setdefault("on_diag_cb", lambda: {"rows": []})
        dlg = SettingsDialog(cfg or WordTeXConfig(), on_batch_font_cb=lambda _f: (True, "OK", 0), **kw)
        dlg.saved = saved
        created.append(dlg)
        return dlg

    yield _make
    for dlg in created:
        dlg._font_downloading_name = ""
        dlg.cancel_background_work()
        dlg.hide()
        dlg.deleteLater()


# --- P1 #7: boundary auto-expansion for snippet custom macros --------------------------------


def test_p1_7_snippet_macro_space_expands_without_leaking_space(make_popup):
    macros = {
        r"\li": r"\lim_{$1 \to $2}",   # collides with built-in `\lim`
        r"\arr": r"\begin{array}{${1:cc}} $2 & $3 \end{array}$0",  # collides with built-in `\array`/etc.
        r"\arrx": r"X",
        r"\myv": r"\vec{$0}",           # interior `$0`
        r"\myvv": r"\mathbf{v}",
    }
    popup = make_popup(WordTeXConfig(macro_expand_mode="auto", custom_macros=macros))
    ed = popup.editor

    # 1. `\li` + Space -> `\lim_{| \to }` (Space consumed, NOT leaked into `$1`)
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(ed, "li ")
    assert ed.text() == r"\lim_{ \to }"
    assert ed.cursorPosition() == len(r"\lim_{")
    assert not popup.completion_list.isVisible()
    _type_chars(ed, "x")
    _send_key(ed, Qt.Key_Tab, "\t")
    _type_chars(ed, "0")
    assert ed.text() == r"\lim_{x \to 0}"

    # 2. `${1:cc}` default placeholder stays selected after Space
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(ed, "arr ")
    assert ed.selectedText() == "cc"
    assert ed.text() == r"\begin{array}{cc}  &  \end{array}"

    # 3. Interior `$0` consumes Space instead of inserting space inside `{}`
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(ed, "myv ")
    assert ed.text() == r"\vec{}"
    assert ed.cursorPosition() == len(r"\vec{")


@pytest.mark.parametrize("boundary", ["{", "(", "+", "=", "\\"])
def test_p1_7_snippet_macro_non_space_boundary_skips_auto_expand(make_popup, boundary):
    macros = {
        r"\mbb": r"\mathbb{$1}",
        r"\mbbb": r"\mathbf{B}",  # force prefix collision so instant-expand does not fire
    }
    popup = make_popup(WordTeXConfig(macro_expand_mode="auto", custom_macros=macros))
    ed = popup.editor

    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(ed, "mbb" + boundary)
    assert r"\mathbb{" not in ed.text()
    assert ed.text().startswith(r"\mbb" + boundary)


def test_p1_7_trailing_zero_and_plain_macros_still_insert_boundary(make_popup):
    macros = {
        r"\aa": r"\alpha",
        r"\bb": r"\beta",
        r"\myf": r"\frac{1}{2}$0",
        r"\myfx": r"X",
    }
    popup = make_popup(WordTeXConfig(macro_expand_mode="auto", custom_macros=macros))
    ed = popup.editor

    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(ed, r"aa+\bb ")
    assert ed.text() == r"\alpha+\beta "

    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(ed, "myf+")
    assert ed.text() == r"\frac{1}{2}+"


def test_p1_7_non_auto_mode_does_not_boundary_expand_snippet(make_popup):
    macros = {r"\li": r"\lim_{$1 \to $2}"}
    popup = make_popup(WordTeXConfig(macro_expand_mode="on_tab", custom_macros=macros))
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(popup.editor, "li ")
    assert popup.editor.text() == r"\li "


# --- P1 #10: escaping a read-only / non-writable custom config directory ---------------------


def _point_to_readonly_custom_dir(tmp_path: Path, monkeypatch, *, raise_exc: OSError):
    ro_dir = (tmp_path / "readonly_cfg").resolve()
    ro_dir.mkdir(parents=True, exist_ok=True)
    WordTeXConfig(numbering_style="paren").save(ro_dir / "config.json")
    WordTeXUsageStore(pinned_formulas=["OLD"]).save(ro_dir / "usage.json")

    WordTeXConfig._pointer_file().write_text(json.dumps({"data_dir": str(ro_dir)}), encoding="utf-8")

    real_writable = WordTeXConfig._is_dir_writable

    def _fake_writable(cls, path: Path) -> bool:
        if Path(path).resolve() == ro_dir:
            return False
        return real_writable(path)

    monkeypatch.setattr(WordTeXConfig, "_is_dir_writable", classmethod(_fake_writable))
    config_module.reset_config_runtime_state()
    assert WordTeXConfig.data_dir().resolve() == ro_dir
    assert "不可写" in (WordTeXConfig.load_warning() or "")

    real_save = WordTeXConfig.save

    def _guarded_save(self, path=None):
        target = Path(path).resolve() if path is not None else WordTeXConfig.config_path().resolve()
        if target.parent == ro_dir:
            raise raise_exc
        return real_save(self, path)

    monkeypatch.setattr(WordTeXConfig, "save", _guarded_save)
    return ro_dir


@pytest.mark.parametrize("exc", [PermissionError("read-only"), OSError(errno.EROFS, "read-only fs")])
def test_p1_10_escape_readonly_custom_dir_via_restore_button(make_dialog, tmp_path, monkeypatch, exc):
    ro_dir = _point_to_readonly_custom_dir(tmp_path, monkeypatch, raise_exc=exc)
    store = WordTeXUsageStore(pinned_formulas=["INMEM"])
    monkeypatch.setattr(store, "save", lambda path=None: WordTeXConfig.data_dir().resolve() != ro_dir)
    dlg = make_dialog(WordTeXConfig(numbering_style="bracket"), usage_store=store)
    assert not dlg.btn_restore_local_dir.isHidden()

    dlg.btn_restore_local_dir.click()

    install_dir = WordTeXConfig.default_install_config_dir().resolve()
    assert WordTeXConfig.data_dir().resolve() == install_dir
    assert WordTeXConfig.load_warning() is None
    assert WordTeXConfig.load().numbering_style == "bracket"
    assert dlg.btn_restore_local_dir.isHidden()


def test_p1_10_escape_readonly_custom_dir_via_migrate_button(make_dialog, tmp_path, monkeypatch):
    ro_dir = _point_to_readonly_custom_dir(tmp_path, monkeypatch, raise_exc=PermissionError("denied"))
    dest = (tmp_path / "writable_dest").resolve()
    dest.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_a: str(dest))

    store = WordTeXUsageStore(pinned_formulas=["SAVED_INMEM"])
    real_usage_save = WordTeXUsageStore.save

    def _guarded_usage_save(self, path=None):
        target = Path(path).resolve() if path is not None else WordTeXUsageStore.usage_path().resolve()
        if target.parent == ro_dir:
            return False
        return real_usage_save(self, path)

    monkeypatch.setattr(WordTeXUsageStore, "save", _guarded_usage_save)
    dlg = make_dialog(WordTeXConfig(numbering_style="chapter_dot"), usage_store=store)

    dlg._on_migrate_config_dir()

    assert WordTeXConfig.data_dir().resolve() == dest
    assert WordTeXConfig.load_warning() is None
    assert WordTeXConfig.load(dest / "config.json").numbering_style == "chapter_dot"
    assert WordTeXUsageStore.load(dest / "usage.json").pinned_formulas == ["SAVED_INMEM"]


def test_p1_10_permission_error_on_writable_dir_still_allows_escape(make_dialog, tmp_path, monkeypatch):
    dest = (tmp_path / "new_writable").resolve()
    dest.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_a: str(dest))
    before = WordTeXConfig.data_dir().resolve()
    real_save = WordTeXConfig.save

    def _perm_on_old(self, path=None):
        target = Path(path).resolve() if path is not None else WordTeXConfig.config_path().resolve()
        if target.parent == before:
            raise PermissionError("config.json is read-only")
        return real_save(self, path)

    monkeypatch.setattr(WordTeXConfig, "save", _perm_on_old)
    dlg = make_dialog(WordTeXConfig(numbering_style="bracket"))
    dlg._on_migrate_config_dir()

    assert WordTeXConfig.data_dir().resolve() == dest
    assert WordTeXConfig.load(dest / "config.json").numbering_style == "bracket"


# --- P1 #11: keep SettingsDialog alive during in-flight font downloads -----------------------


def test_p1_11_has_background_work_tracks_font_download_and_success_after_close(make_dialog, monkeypatch):
    notes = []
    invalidated = []
    monkeypatch.setattr(preview_renderer, "invalidate_preview_font_cache", lambda: invalidated.append(1))
    monkeypatch.setattr(tp, "detect_installed_math_fonts", lambda force_refresh=False: ["Cambria Math", "STIX Two Math"])
    dlg = make_dialog(on_notify_cb=lambda title, body: notes.append((title, body)))

    assert dlg.has_background_work() is False
    dlg._font_downloading_name = "STIX Two Math"
    assert dlg.has_background_work() is True

    dlg.show()
    dlg.reject()
    assert dlg._dismissed is True
    assert dlg.has_background_work() is True

    dlg._font_sample_cache[("STIX Two Math", "dark", 100)] = object()  # type: ignore[assignment]
    dlg._on_font_download_done("STIX Two Math", True, "ok")

    assert dlg.has_background_work() is False
    assert invalidated == [1]
    assert ("STIX Two Math", "dark", 100) not in dlg._font_sample_cache
    assert len(notes) == 1 and "STIX Two Math" in notes[0][1]


def test_p1_11_font_download_failure_after_close_notifies_without_modal(make_dialog):
    notes = []
    dlg = make_dialog(on_notify_cb=lambda title, body: notes.append((title, body)))
    dlg._font_downloading_name = "STIX Two Math"
    dlg.show()
    dlg.reject()

    # Autouse fixture raises AssertionError if QMessageBox.warning is called
    dlg._on_font_download_done("STIX Two Math", False, "network timeout")

    assert dlg.has_background_work() is False
    assert "network timeout" in dlg.status_hint.text()
    assert len(notes) == 1 and "network timeout" in notes[0][1]


def test_p1_11_font_download_failure_while_open_warns(make_dialog, monkeypatch):
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warned.append(a[2]))
    dlg = make_dialog()
    dlg._font_downloading_name = "STIX Two Math"
    dlg.show()

    dlg._on_font_download_done("STIX Two Math", False, "bad header")

    assert dlg.has_background_work() is False
    assert len(warned) == 1 and "bad header" in warned[0]
