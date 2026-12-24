"""Tests for the tray coordinator with a fake keyboard hook, Word bridge, and system tray."""

import json
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from PyQt5 import sip
from PyQt5.QtCore import QCoreApplication, QEvent, QObject, pyqtSignal
from PyQt5.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from wordtex import host_health, updater
from wordtex.config import WordTeXConfig, WordTeXUsageStore, reset_config_runtime_state
from wordtex.ui import settings_dialog, tray_app

_app = QApplication.instance() or QApplication(sys.argv)


class FakeHook(QObject):
    backslash_triggered = pyqtSignal()
    dollar_triggered = pyqtSignal()
    edit_hotkey_triggered = pyqtSignal()

    def __init__(self, trigger_mode, is_popup_visible_cb, edit_hotkey):
        super().__init__()
        self.trigger_mode, self.edit_hotkey = trigger_mode, edit_hotkey
        self.is_popup_visible_cb = is_popup_visible_cb
        self.paused, self.is_active = False, True
        self.handled = []  # popup visibility at each notification

    def start(self):
        return True

    def stop(self):
        self.is_active = False

    def notify_trigger_handled(self):
        self.handled.append(self.is_popup_visible_cb())


class FakeBridge:
    def __init__(self):
        self.target = ("论文.docx", True)
        self.converted = 0
        self.inserted = []
        self.xrefs = []
        self.format_warning = None

    def take_format_warning(self):
        warning, self.format_warning = self.format_warning, None
        return warning

    def get_caret_screen_rect(self):
        return 200, 180, 28

    def inspect_equation_for_reedit(self):
        return None

    def list_numbered_equations(self):
        return []

    def focus_word_window(self):
        pass

    def describe_batch_target(self):
        return self.target

    def convert_latex_in_selection_or_doc(self, **_kw):
        self.converted += 1
        return True, "OK", 1

    def insert_equation(self, **kw):
        self.inserted.append(kw)
        return True, "OK"

    def insert_equation_cross_reference(self, xref_id):
        self.xrefs.append(xref_id)
        return True, "OK"


@pytest.fixture
def make_tray(monkeypatch):
    monkeypatch.setattr(tray_app, "WordKeyboardHook", FakeHook)
    monkeypatch.setattr(tray_app, "trim_process_working_set", lambda: True)
    monkeypatch.setattr(tray_app, "_is_word_window_present", lambda: False)
    monkeypatch.setattr(tray_app.WordTeXTrayApp, "_setup_ipc_server", lambda self: None)
    monkeypatch.setattr(updater, "consume_last_upgrade_result", lambda: None)
    monkeypatch.setattr(host_health, "check_word_uipi_and_health", lambda **_kw: {"rows": []})
    monkeypatch.setattr(settings_dialog, "is_autostart_enabled", lambda: False)
    monkeypatch.setattr(settings_dialog, "set_autostart_enabled", lambda _on: True)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: pytest.fail(f"unexpected question {a[1:]}"))
    created = []

    def _make(with_bridge=True):
        tray = tray_app.WordTeXTrayApp(_app)
        tray.messages = []
        monkeypatch.setattr(tray.tray, "showMessage", lambda *a: tray.messages.append(a))
        if with_bridge:
            tray._bridge = FakeBridge()
        created.append(tray)
        return tray

    monkeypatch.setattr(_app, "quit", lambda: None, raising=False)
    yield _make
    for tray in created:
        tray.quit()


def _drain(tray):
    """Show every queued notice now and return their titles."""
    while tray._notices:
        tray._show_next_notice()
    return [m[0] for m in tray.messages]


def _wait_until(cond, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not cond() and time.monotonic() < deadline:
        _app.processEvents()
        time.sleep(0.005)
    assert cond()


# --- Keyboard hook contract -------------------------------------------------------------------


def test_trigger_from_hook_thread_runs_on_ui_thread_after_popup_opened(make_tray):
    tray = make_tray()
    ran_on = []
    real = tray.bridge.get_caret_screen_rect
    tray.bridge.get_caret_screen_rect = lambda: (ran_on.append(threading.get_ident()), real())[1]

    worker = threading.Thread(target=tray.hook.backslash_triggered.emit)
    worker.start()
    worker.join()
    assert ran_on == [] and tray.hook.handled == []
    _wait_until(lambda: tray.hook.handled)
    assert ran_on == [threading.get_ident()]
    assert tray.hook.handled == [True]
    assert tray.popup.editor.text() == "\\"


@pytest.mark.parametrize("slot", ["on_word_backslash", "on_word_dollar", "on_word_edit_or_new"])
def test_hook_is_released_even_when_opening_fails(make_tray, slot):
    tray = make_tray()

    def _fail():
        raise RuntimeError("Word is busy")

    tray.bridge.get_caret_screen_rect = _fail
    with pytest.raises(RuntimeError):
        getattr(tray, slot)()
    assert tray.hook.handled == [False]


def test_reedit_passes_the_equation_context(make_tray):
    tray = make_tray()
    ctx = SimpleNamespace(original_latex="x^2", was_numbered=True, was_display=True)
    tray.bridge.inspect_equation_for_reedit = lambda: ctx
    tray.on_word_edit_or_new()
    assert tray.popup.editor.text() == "x^2" and tray.popup._edit_ctx is ctx


def test_submit_and_xref_reach_the_bridge_unchanged(make_tray):
    tray = make_tray()
    tray.config.font_size_pt = 14.0
    tray.on_formula_submitted("x", "display", None)
    assert tray.bridge.inserted[0]["font_size_pt"] == 14.0
    assert tray.bridge.inserted[0]["display_math_style"] == tray.config.display_math_style
    opaque = "opaque-id"
    tray.on_xref_selected(opaque)
    assert tray.bridge.xrefs[0] is opaque


def test_old_doc_format_warning_is_shown_after_inserting_and_converting(make_tray):
    tray = make_tray()
    tray.bridge.format_warning = "请另存为 .docx"
    tray.on_formula_submitted("x", "inline", None)
    tray.on_formula_submitted("y", "inline", None)
    assert _drain(tray) == ["建议另存为 .docx"]

    tray.messages.clear()
    tray.bridge.format_warning = "请另存为 .docx"
    tray.batch_convert_selection_latex()
    _drain(tray)  # queued behind the active notice started above
    assert len(tray.messages) == 1 and tray.messages[0][1] == "OK\n请另存为 .docx"


# --- Batch conversion -------------------------------------------------------------------------


@pytest.mark.parametrize("answer, converted", [(QMessageBox.No, 0), (QMessageBox.Yes, 1)])
def test_whole_document_conversion_needs_confirmation(make_tray, monkeypatch, answer, converted):
    tray = make_tray()
    tray.bridge.target = ("论文.docx", False)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a: (asked.append(a), answer)[1])
    ok, _msg, _count = tray.batch_convert_selection_latex()
    assert ok is bool(converted) and tray.bridge.converted == converted
    assert "论文.docx" in asked[0][2] and asked[0][4] == QMessageBox.No


def test_target_is_described_once_so_the_bridge_keeps_its_lock(make_tray, monkeypatch):
    tray = make_tray()
    calls = []
    tray.bridge.describe_batch_target = lambda: (calls.append(1), ("A.docx", False))[1]
    monkeypatch.setattr(QMessageBox, "question", lambda *_a: QMessageBox.Yes)
    tray.batch_convert_selection_latex()
    assert calls == [1] and tray.bridge.converted == 1


@pytest.mark.parametrize("target, converted", [(("论文.docx", True), 1), (None, 0)])
def test_selection_converts_directly_and_unreadable_target_never_does(make_tray, target, converted):
    tray = make_tray()
    tray.bridge.target = target
    ok, msg, _count = tray.batch_convert_selection_latex()
    assert ok is bool(converted) and msg
    assert tray.bridge.converted == converted
    assert len(tray.messages) == 1, "the tray menu has no other place to show the outcome"


# --- Startup messages -------------------------------------------------------------------------


def test_plain_start_shows_ready(make_tray):
    tray = make_tray()
    tray.start()
    assert _drain(tray) == ["WordTeX 已就绪"]


def test_startup_reports_damaged_usage_file(make_tray):
    WordTeXConfig.load()
    WordTeXUsageStore.usage_path().write_text("{broken", encoding="utf-8")
    tray = make_tray()
    tray.start()
    assert _drain(tray) == ["WordTeX 配置提示"]
    assert "usage.json" in tray.messages[0][1]


@pytest.mark.parametrize("ok, title", [(True, "WordTeX 升级完成"), (False, "WordTeX 升级失败")])
def test_startup_reports_last_upgrade(make_tray, monkeypatch, ok, title):
    result = {"ok": ok, "version": "0.4.0", "message": "文件被占用", "log_path": r"C:\logs\up.log"}
    monkeypatch.setattr(updater, "consume_last_upgrade_result", lambda: result)
    tray = make_tray()
    tray.start()
    assert _drain(tray) == [title]
    _title, text, icon, _ms = tray.messages[0]
    if ok:
        assert "0.4.0" in text and icon == QSystemTrayIcon.Information
    else:
        assert "文件被占用" in text and r"C:\logs\up.log" in text and icon == QSystemTrayIcon.Warning


def test_notices_do_not_replace_each_other(make_tray):
    tray = make_tray()
    tray._notify("A", "a")
    tray._notify("B", "b")
    assert [m[0] for m in tray.messages] == ["A"]
    assert _drain(tray) == ["A", "B"]


# --- Background update check ------------------------------------------------------------------

_RELEASE = updater.ReleaseInfo(
    version="99.0.0",
    tag_name="v99.0.0",
    name="WordTeX v99.0.0",
    body="",
    html_url=updater.GITHUB_RELEASES_URL,
    published_at="",
    installer_name="WordTeX-99.0.0-Setup.exe",
    installer_url=updater.GITHUB_RELEASES_URL + "/download/v99.0.0/WordTeX-99.0.0-Setup.exe",
)
FOUND = updater.UpdateCheckResult(ok=True, has_update=True, current_version="0", release=_RELEASE, message="新版本")
CURRENT = updater.UpdateCheckResult(ok=True, has_update=False, current_version="0")
FAILED = updater.UpdateCheckResult(ok=False, has_update=False, current_version="0", error="offline")


@pytest.fixture
def checks(monkeypatch):
    """Answers every update check with `result` and records the calls."""
    fake = SimpleNamespace(calls=0, result=CURRENT)

    def _check(**_kw):
        fake.calls += 1
        return fake.result

    monkeypatch.setattr(updater, "check_latest_release", _check)
    return fake


def _tick(tray):
    tray._on_update_timer()
    _wait_until(lambda: not tray._update_check_inflight)


@pytest.mark.parametrize("result", [FAILED, FOUND])
def test_background_check_never_creates_a_config_in_a_folder_still_syncing(make_tray, checks, tmp_path, result):
    WordTeXConfig._pointer_file().write_text(json.dumps({"data_dir": str(tmp_path)}), encoding="utf-8")
    reset_config_runtime_state()
    checks.result = result
    tray = make_tray()
    _tick(tray)
    assert checks.calls == 1 and not (tmp_path / "config.json").exists()


def test_background_check_repeats_daily_and_retries_failures_sooner(make_tray, checks, monkeypatch):
    clock = SimpleNamespace(now=1_000_000.0)
    monkeypatch.setattr(
        tray_app, "time", SimpleNamespace(time=lambda: clock.now, monotonic=lambda: clock.now)
    )
    tray = make_tray()

    def _checks_after(seconds):
        clock.now += seconds
        before = checks.calls
        _tick(tray)
        assert tray._update_timer.isActive()
        return checks.calls - before

    checks.result = FAILED
    assert _checks_after(0) == 1
    assert _checks_after(tray_app.UPDATE_RETRY_SECONDS - 1) == 0
    checks.result = CURRENT
    assert _checks_after(1) == 1
    assert _checks_after(86_399) == 0
    assert _checks_after(1) == 1

    tray.quit()
    assert not tray._update_timer.isActive()


def test_start_schedules_the_first_check(make_tray, checks):
    tray = make_tray()
    tray.start()
    assert tray._update_timer.isActive() and checks.calls == 0


def test_switching_the_background_check_on_works_without_a_restart(make_tray, checks):
    tray = make_tray()
    tray.config.auto_check_updates = False
    tray.start()
    _tick(tray)
    assert checks.calls == 0
    tray.open_settings()
    tray._settings_dlg.sw_auto_update.setChecked(True)
    _wait_until(lambda: checks.calls == 1 and not tray._update_check_inflight)


def test_result_arriving_after_switching_off_is_dropped(make_tray):
    tray = make_tray()
    tray.config.auto_check_updates = False
    tray._on_silent_update_check_done(FOUND)
    assert tray._pending_update is None and _drain(tray) == []


def test_found_update_is_shown_again_after_a_restart_without_a_second_message(make_tray, checks):
    checks.result = FOUND
    first = make_tray()
    _tick(first)
    assert len(_drain(first)) == 1
    first.quit()

    second = make_tray()
    second.start()
    assert second.flyout.row_settings._badge_dot is True
    second.open_settings()
    assert second._settings_dlg._update_state == "available"
    _tick(second)
    assert checks.calls == 1 and _drain(second) == ["WordTeX 已就绪"]


def test_installed_update_is_not_offered_again_after_the_restart(make_tray, monkeypatch):
    make_tray()._on_silent_update_check_done(FOUND)
    monkeypatch.setattr(tray_app, "__version__", _RELEASE.version)
    tray = make_tray()
    tray.start()
    assert tray._pending_update is None and tray.flyout.row_settings._badge_dot is False


def test_manual_result_replaces_the_background_one(make_tray, checks):
    tray = make_tray()
    tray._on_silent_update_check_done(FOUND)
    assert tray.flyout.row_settings._badge_dot is True
    tray.open_settings()
    dlg = tray._settings_dlg
    dlg._start_update_check()
    _wait_until(lambda: dlg._update_state == "up_to_date")
    assert tray._pending_update is None and tray.flyout.row_settings._badge_dot is False
    tray.open_settings()
    assert dlg._update_state == "up_to_date"


def test_only_a_click_on_the_update_message_opens_the_update_page(make_tray, monkeypatch):
    tray = make_tray()
    tray.tray.hide()  # nothing is displayed for a hidden icon
    # The real method has to forget the previous action
    monkeypatch.setattr(tray.tray, "showMessage", lambda *a: tray_app._TrayIcon.showMessage(tray.tray, *a))
    opened = []
    tray.open_settings = lambda initial_page=None: opened.append(initial_page)
    tray._notify("A", "a")
    tray._on_silent_update_check_done(FOUND)
    tray._on_tray_message_clicked()
    assert opened == [], "the update message is still waiting behind another one"

    tray._show_next_notice()
    tray.tray.showMessage("LaTeX 公式批量转换完成", "OK", QSystemTrayIcon.Information, 10)
    tray._on_tray_message_clicked()
    assert opened == []

    tray._notify("B", "b", on_click=lambda: opened.append("B"))
    tray._show_next_notice()
    tray._on_tray_message_clicked()
    tray._on_tray_message_clicked()
    assert opened == ["B"]


# --- Warm-up ----------------------------------------------------------------------------------


def test_nothing_is_loaded_while_word_is_closed(make_tray):
    tray = make_tray(with_bridge=False)
    tray._finish_startup()
    assert tray._bridge is None and tray._popup is None
    assert tray._prewarm_timer.isActive()


def test_warm_up_once_word_is_open(make_tray, monkeypatch):
    tray = make_tray()
    monkeypatch.setattr(tray_app, "_is_word_window_present", lambda: True)
    tray._prewarm_step()
    assert tray._popup is not None and not tray._popup.isVisible()
    assert tray.hook.is_popup_visible_cb() is False
    assert not tray._prewarm_timer.isActive()


# --- Settings window lifetime -----------------------------------------------------------------


def test_settings_share_the_usage_store_even_before_the_popup_exists(make_tray):
    tray = make_tray()
    tray.open_settings()
    assert tray._settings_dlg._usage_store is tray.usage_store
    assert tray.popup.usage_store is tray.usage_store


def _destroyed(dlg):
    QCoreApplication.sendPostedEvents(dlg, QEvent.DeferredDelete)
    return sip.isdeleted(dlg)


def test_closed_settings_are_destroyed_and_can_be_reopened(make_tray):
    tray = make_tray()
    tray.open_settings()
    dlg = tray._settings_dlg
    tray._release_settings_dialog()
    assert tray._settings_dlg is dlg, "a visible window must stay"
    dlg.reject()
    assert tray._settings_release_timer.isActive()

    tray.open_settings()
    assert tray._settings_dlg is dlg and not tray._settings_release_timer.isActive()

    dlg.reject()
    tray._release_settings_dialog()
    assert tray._settings_dlg is None and _destroyed(dlg)
    tray.open_settings()
    assert tray._settings_dlg is not None and tray._settings_dlg.isVisible()


@pytest.mark.parametrize("state", ["checking", "downloading", "ready"])
def test_settings_survive_while_an_update_is_pending(make_tray, state):
    tray = make_tray()
    tray.open_settings()
    dlg = tray._settings_dlg
    dlg.reject()
    dlg._update_state = state
    tray._settings_release_timer.stop()
    tray._release_settings_dialog()
    assert tray._settings_dlg is dlg and not sip.isdeleted(dlg)
    assert tray._settings_release_timer.isActive()
    dlg._update_state = "idle"
