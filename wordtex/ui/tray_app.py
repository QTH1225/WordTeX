"""Lightweight system tray controller for WordTeX with on-demand lazy loading.

Keeps idle memory minimal by deferring `OMMLEngine`, `WordBridge`, and `WordTeXPopup` until
Word / WPS is running (they are then warmed up so the first trigger opens quickly), and
`TrayFlyoutMenu` and `SettingsDialog` until the user opens them."""

from __future__ import annotations

import ctypes
import threading
import time
from typing import TYPE_CHECKING, Any, Callable, List, Optional, Tuple

from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QCursor
from PyQt5.QtNetwork import QLocalServer
from PyQt5.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from wordtex import __version__
from wordtex.config import WordTeXConfig, WordTeXUsageStore, format_hotkey_display
from wordtex.keyboard_hook import WordKeyboardHook, send_synthetic_backslash_key, send_synthetic_dollar_key
from wordtex.logger import get_logger
from wordtex.ui.icons import create_wordtex_icon
from wordtex.ui.win11_dwm import trim_process_working_set

# Must match wordtex.__main__.IPC_SERVER_NAME
IPC_SERVER_NAME = "WordTeX_IPC_v1"
_log = get_logger("tray_app")

# How often to look for a Word / WPS window until the popup has been warmed up
PREWARM_POLL_MS = 3000
# A closed settings window is kept this long for a fast reopen, then destroyed to free its memory
SETTINGS_RELEASE_MS = 60_000

if TYPE_CHECKING:
    from wordtex.ui.floating_window import WordTeXPopup
    from wordtex.ui.tray_flyout import TrayFlyoutMenu
    from wordtex.update_state import UpdateCheckState
    from wordtex.updater import UpdateCheckResult
    from wordtex.word_bridge import EditSessionContext, WordBridge


UPDATE_CHECK_STARTUP_DELAY_MS = 45000
# How often to look at the clock; one long timer would drift by the time the PC sleeps
UPDATE_POLL_MS = 30 * 60_000
UPDATE_RETRY_SECONDS = 3600.0


class _UpdateCheckBridge(QObject):
    finished = pyqtSignal(object)


class _TrayIcon(QSystemTrayIcon):
    """Remembers what a click on the current message does; every new message starts without an action."""

    click_action: Optional[Callable[[], None]] = None

    def showMessage(self, *args) -> None:
        self.click_action = None
        super().showMessage(*args)


def _is_word_window_present() -> bool:
    return bool(ctypes.windll.user32.FindWindowW("OpusApp", None))


class WordTeXTrayApp:
    """Main application coordinator running quietly in the Windows 11 system tray."""

    def __init__(self, app: QApplication) -> None:
        self.app = app
        self.app.setQuitOnLastWindowClosed(False)
        self.config = WordTeXConfig.load()
        self._usage_store: Optional[WordTeXUsageStore] = None

        self._bridge: Optional["WordBridge"] = None
        self._popup: Optional["WordTeXPopup"] = None
        self._flyout: Optional["TrayFlyoutMenu"] = None
        self._settings_dlg: Optional[Any] = None
        self._ipc_server: Optional[QLocalServer] = None
        self._pending_update: Optional["UpdateCheckResult"] = None
        self._update_state: Optional["UpdateCheckState"] = None
        self._update_retry_at: float = 0.0  # `time.monotonic()` value; only set after a failed check
        self._update_check_inflight: bool = False
        self._update_bridge = _UpdateCheckBridge(self.app)
        self._update_bridge.finished.connect(self._on_silent_update_check_done)
        self._quitting: bool = False

        self._notices: List[
            Tuple[str, str, QSystemTrayIcon.MessageIcon, int, Optional[Callable[[], None]]]
        ] = []
        self._notice_timer = self._make_timer(self._show_next_notice)
        self._prewarm_timer = self._make_timer(self._prewarm_step)
        self._settings_release_timer = self._make_timer(self._release_settings_dialog)
        self._update_timer = self._make_timer(self._on_update_timer)

        self.hook = WordKeyboardHook(
            trigger_mode=self.config.trigger_mode,
            is_popup_visible_cb=self._is_popup_open,
            edit_hotkey=self.config.edit_hotkey,
        )

        # The hook emits from its own thread; the slots must run on the UI thread
        self.hook.backslash_triggered.connect(self.on_word_backslash, Qt.QueuedConnection)
        self.hook.dollar_triggered.connect(self.on_word_dollar, Qt.QueuedConnection)
        self.hook.edit_hotkey_triggered.connect(self.on_word_edit_or_new, Qt.QueuedConnection)

        self._setup_tray()

    def _make_timer(self, slot) -> QTimer:
        timer = QTimer(self.app)
        timer.setSingleShot(True)
        timer.timeout.connect(slot)
        return timer

    def _is_popup_open(self) -> bool:
        """Called from the keyboard hook thread: reads plain Python attributes only."""
        popup = self._popup
        return popup is not None and popup.is_open

    @property
    def usage_store(self) -> WordTeXUsageStore:
        if self._usage_store is None:
            self._usage_store = WordTeXUsageStore.load()
        return self._usage_store

    @property
    def bridge(self) -> "WordBridge":
        if self._bridge is None:
            from wordtex.word_bridge import WordBridge
            self._bridge = WordBridge()
        return self._bridge

    @property
    def popup(self) -> "WordTeXPopup":
        if self._popup is None:
            from wordtex.ui.floating_window import WordTeXPopup
            self._popup = WordTeXPopup(
                self.config,
                usage_store=self.usage_store,
                xref_provider_cb=lambda: self.bridge.list_numbered_equations(),
            )
            self._popup.formula_submitted.connect(self.on_formula_submitted)
            self._popup.xref_selected.connect(self.on_xref_selected)
            self._popup.literal_backslash_triggered.connect(self.on_literal_backslash)
            self._popup.literal_dollar_triggered.connect(self.on_literal_dollar)
            self._popup.popup_cancelled.connect(self._on_popup_cancelled)
        return self._popup

    @property
    def flyout(self) -> "TrayFlyoutMenu":
        if self._flyout is None:
            from wordtex.ui.tray_flyout import TrayFlyoutMenu
            self._flyout = TrayFlyoutMenu(self.config)
            self._flyout.apply_config(self.config, paused=self.hook.paused)
            if self._pending_update is not None and self._pending_update.release is not None:
                self._flyout.set_update_available(self._pending_update.release.version)
            self._flyout.summon_requested.connect(self.on_word_edit_or_new)
            self._flyout.convert_latex_requested.connect(self.batch_convert_selection_latex)
            self._flyout.export_latex_requested.connect(self.export_selection_as_latex)
            self._flyout.unify_font_requested.connect(lambda: self.batch_unify_font(self.config.math_font))
            self._flyout.refresh_fields_requested.connect(self.refresh_document_fields)
            self._flyout.pause_toggled.connect(self.toggle_pause)
            self._flyout.settings_requested.connect(self.open_settings)
            self._flyout.quit_requested.connect(self.quit)
        return self._flyout

    def _on_popup_cancelled(self) -> None:
        self.bridge.focus_word_window()

    def _make_tray_icon(self, paused: bool = False):
        return create_wordtex_icon(paused=paused, bg_hex="#FFFFFF", fg_hex="#111111")

    def _setup_tray(self) -> None:
        self.tray = _TrayIcon(self._make_tray_icon(paused=False), self.app)
        hotkey_short = format_hotkey_display(self.config.edit_hotkey, spaced=False)
        self.tray.setToolTip(
            f"WordTeX v{__version__} — Word LaTeX 公式助手 ({self.config.math_font} · 编辑 {hotkey_short})"
        )
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.messageClicked.connect(self._on_tray_message_clicked)
        self.tray.show()

    def _setup_ipc_server(self) -> None:
        if self._ipc_server is not None:
            return
        try:
            QLocalServer.removeServer(IPC_SERVER_NAME)
            server = QLocalServer(self.app)
            server.setSocketOptions(QLocalServer.UserAccessOption)
            server.newConnection.connect(self._on_ipc_connection)
            if server.listen(IPC_SERVER_NAME):
                self._ipc_server = server
            else:
                _log.warning("Failed to listen on IPC server %s: %s", IPC_SERVER_NAME, server.errorString())
                server.deleteLater()
        except Exception as exc:
            _log.warning("IPC server initialization failed: %s", exc)

    def _on_ipc_connection(self) -> None:
        if self._ipc_server is None:
            return
        while self._ipc_server.hasPendingConnections():
            sock = self._ipc_server.nextPendingConnection()
            if sock is None:
                continue
            try:
                sock.waitForReadyRead(120)
                data = bytes(sock.read(256))
                if b"show_settings" in data:
                    QTimer.singleShot(0, self.open_settings)
                sock.disconnectFromServer()
            except Exception:
                pass
            finally:
                sock.deleteLater()

    def start(self) -> None:
        self._setup_ipc_server()
        ok = self.hook.start()
        hotkey_disp = format_hotkey_display(self.config.edit_hotkey)
        trig_desc = {
            "backslash": rf"直接按 \ 键（二次编辑按 {hotkey_disp}）",
            "dollar": f"按 $ 键（二次编辑按 {hotkey_disp}）",
            "hotkey": f"按 {hotkey_disp} 快捷键",
        }.get(self.config.trigger_mode, r"按 \ 键")

        if ok:
            _log.info("Keyboard hook active (mode=%s, hotkey=%s)", self.config.trigger_mode, self.config.edit_hotkey)
        else:
            _log.warning("Failed to register global keyboard hook")
            self._notify(
                "WordTeX 键盘钩子注册失败",
                "未能注册全局键盘监听，请检查安全软件设置。",
                QSystemTrayIcon.Warning,
                4000,
            )
        reported = self._report_startup_results()
        if ok and not reported:
            self._notify(
                "WordTeX 已就绪",
                f"在 Word / WPS 正文中{trig_desc}即可输入 LaTeX 公式（字体：{self.config.math_font}）。",
                QSystemTrayIcon.Information,
                2200,
            )
        QTimer.singleShot(2600, self._finish_startup)
        self._restore_pending_update()
        self._update_timer.start(UPDATE_CHECK_STARTUP_DELAY_MS)

    def _on_tray_message_clicked(self) -> None:
        action, self.tray.click_action = self.tray.click_action, None
        if action is not None:
            action()

    @property
    def update_state(self) -> "UpdateCheckState":
        if self._update_state is None:
            from wordtex.update_state import UpdateCheckState
            self._update_state = UpdateCheckState.load()
        return self._update_state

    def _restore_pending_update(self) -> None:
        """Show an update found before the restart again, without another message."""
        from wordtex.updater import UpdateCheckResult, is_newer_version

        release = self.update_state.available
        if not self.config.auto_check_updates or release is None or not is_newer_version(release.version, __version__):
            return
        self._pending_update = UpdateCheckResult(
            ok=True, has_update=True, current_version=__version__, release=release,
            message=f"发现新版本 v{release.version}",
        )

    def _on_update_timer(self) -> None:
        self._update_timer.start(UPDATE_POLL_MS)
        self._maybe_silent_update_check()

    def _maybe_silent_update_check(self) -> None:
        if self._quitting or not self.config.auto_check_updates or self._update_check_inflight:
            return
        if time.monotonic() < self._update_retry_at or not self.update_state.is_due(time.time()):
            return
        self._update_check_inflight = True

        def _worker() -> None:
            try:
                from wordtex.updater import check_latest_release

                res = check_latest_release(current_version=__version__, timeout=8.0)
            except Exception as exc:
                _log.debug("Silent update check failed: %s", exc)
                res = None
            try:
                self._update_bridge.finished.emit(res)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, name="WordTeXSilentUpdateCheck", daemon=True).start()

    def _on_silent_update_check_done(self, res: Any) -> None:
        self._update_check_inflight = False
        # Also dropped when the user switched the background check off meanwhile
        if self._quitting or not self.config.auto_check_updates:
            return
        if res is None or not res.ok:
            self._update_retry_at = time.monotonic() + UPDATE_RETRY_SECONDS
            return
        already_notified = self.update_state.last_notified_version
        self._record_update_result(res)
        if self._settings_dlg is not None:
            self._settings_dlg.apply_pending_update(res)
        if self._pending_update is None:
            return
        ver = res.release.version
        if ver != already_notified:
            self._notify(
                f"发现 WordTeX 新版本 v{ver}",
                f"点击打开「关于与更新」一键升级（当前 v{__version__}）。",
                QSystemTrayIcon.Information,
                6000,
                on_click=lambda: self.open_settings(initial_page=4),
            )
        _log.info("Silent update check found v%s (current v%s)", ver, __version__)

    def _record_update_result(self, res: "UpdateCheckResult") -> None:
        """Remember the outcome of a background or manual check. A failed one changes nothing."""
        if not res.ok:
            return
        self._pending_update = res if res.has_update and res.release is not None else None
        release = self._pending_update.release if self._pending_update is not None else None
        if self._flyout is not None:
            self._flyout.set_update_available(release.version if release is not None else "")
        state = self.update_state
        state.last_success_ts = time.time()
        state.available = release
        if release is not None:
            state.last_notified_version = release.version
        state.save()

    def _notify(
        self,
        title: str,
        message: str,
        icon=QSystemTrayIcon.Information,
        duration_ms: int = 4500,
        on_click: Optional[Callable[[], None]] = None,
    ) -> None:
        """Show a tray message once earlier ones had their time (a new message replaces the old one)."""
        self._notices.append((title, message, icon, duration_ms, on_click))
        if not self._notice_timer.isActive():
            self._show_next_notice()

    def _show_next_notice(self) -> None:
        if self._notices and not self._quitting:
            title, message, icon, duration_ms, on_click = self._notices.pop(0)
            self.tray.showMessage(title, message, icon, duration_ms)
            self.tray.click_action = on_click
            self._notice_timer.start(duration_ms)

    def _report_startup_results(self) -> bool:
        """Tell the user about configuration problems and the outcome of the last silent upgrade."""
        _ = self.usage_store  # load it first, so that `load_warning()` also covers `usage.json`
        reported = False
        warning = WordTeXConfig.load_warning()
        if warning:
            self._notify("WordTeX 配置提示", warning, QSystemTrayIcon.Warning, 8000)
            reported = True

        from wordtex.updater import consume_last_upgrade_result

        try:
            result = consume_last_upgrade_result()
        except Exception:
            _log.exception("Could not read the last upgrade result")
            result = None
        if result is not None:
            version = result["version"] or __version__
            if result["ok"]:
                self._notify("WordTeX 升级完成", f"已升级到 v{str(version).lstrip('vV')}。", duration_ms=2500)
            else:
                text = str(result["message"] or "升级未完成。")
                if result["log_path"]:
                    text += f"\n日志：{result['log_path']}"
                self._notify("WordTeX 升级失败", text, QSystemTrayIcon.Warning, 8000)
            reported = True
        return reported

    def _finish_startup(self) -> None:
        if self._quitting:
            return
        self._silent_uipi_health_check()
        # Release one-time startup pages back to Windows, then wait for Word before loading more
        trim_process_working_set()
        self._prewarm_step()

    def _prewarm_step(self) -> None:
        """Load the bridge and popup in short steps once Word / WPS is open.

        Warmed up they cost about 14-17 MB of private memory, so nothing is loaded while Word is
        closed; a trigger during that time still works, the hook just holds the keys a bit longer."""
        if self._quitting or self._popup is not None:
            return
        try:
            if not _is_word_window_present():
                self._prewarm_timer.start(PREWARM_POLL_MS)
                return
            if self._bridge is None:
                _ = self.bridge
                self._prewarm_timer.start(50)
                return
            _ = self.popup
        except Exception:
            # Not retried: the first trigger loads the same parts and reports the error
            _log.exception("Could not warm up the formula popup")
            return
        QTimer.singleShot(600, trim_process_working_set)

    def _silent_uipi_health_check(self) -> None:
        try:
            diag = self._run_diagnostics_snapshot()
            if diag.get("uipi_mismatch"):
                host_label = str(diag.get("host_name") or "Word / WPS")
                _log.warning("UIPI elevation mismatch detected for host: %s", host_label)
                self._notify(
                    "WordTeX 权限隔离提示 (UIPI)",
                    f"检测到 {host_label} 以管理员身份运行，Windows 安全隔离会拦截普通权限进程的快捷键；建议以相同权限启动 WordTeX。",
                    QSystemTrayIcon.Warning,
                    4500,
                )
        except Exception as exc:
            _log.debug("Silent UIPI health check skipped: %s", exc)

    def _blocked_by_modal_dialog(self, send_trigger_key: Optional[Callable[[], None]] = None) -> bool:
        """While a modal dialog is open the popup would get no input, so give the trigger key back to Word.

        The dialog is only raised, never activated: the keys held back meanwhile must not answer it."""
        dlg = QApplication.activeModalWidget()
        if dlg is None:
            return False
        dlg.raise_()
        QApplication.alert(dlg)
        if send_trigger_key is not None:
            # Before `notify_trigger_handled()`, so that it stays ahead of the keys typed after it
            send_trigger_key()
        return True

    def on_word_backslash(self) -> None:
        try:
            if self._blocked_by_modal_dialog(send_synthetic_backslash_key):
                return
            px, py, ph = self.bridge.get_caret_screen_rect()
            self.popup.summon(px, py, initial_text="\\", opened_via_backslash=True, edit_ctx=None, phys_line_h=ph)
        finally:
            self.hook.notify_trigger_handled()

    def on_word_dollar(self) -> None:
        try:
            if self._blocked_by_modal_dialog(send_synthetic_dollar_key):
                return
            px, py, ph = self.bridge.get_caret_screen_rect()
            self.popup.summon(
                px, py, initial_text="", opened_via_backslash=False, edit_ctx=None, phys_line_h=ph,
                opened_via_dollar=True,
            )
        finally:
            self.hook.notify_trigger_handled()

    def on_word_edit_or_new(self) -> None:
        try:
            if self._blocked_by_modal_dialog():
                return
            ctx = self.bridge.inspect_equation_for_reedit()
            px, py, ph = self.bridge.get_caret_screen_rect()
            text = ctx.original_latex if ctx is not None else ""
            self.popup.summon(px, py, initial_text=text, opened_via_backslash=False, edit_ctx=ctx, phys_line_h=ph)
        finally:
            self.hook.notify_trigger_handled()

    def on_literal_backslash(self) -> None:
        self.bridge.focus_word_window()
        QTimer.singleShot(25, send_synthetic_backslash_key)

    def on_literal_dollar(self) -> None:
        self.bridge.focus_word_window()
        QTimer.singleShot(25, send_synthetic_dollar_key)

    def on_formula_submitted(self, latex: str, mode: str, edit_ctx: Optional["EditSessionContext"]) -> None:
        ok, msg = self.bridge.insert_equation(
            latex=latex,
            mode=mode,
            math_font=self.config.math_font,
            numbering_style=self.config.numbering_style,
            macros=self.config.custom_macros,
            edit_ctx=edit_ctx,
            font_size_pt=self.config.font_size_pt,
            display_math_style=self.config.display_math_style,
        )
        if not ok:
            self.tray.showMessage("WordTeX 公式插入提示", msg, QSystemTrayIcon.Warning, 3200)
            return
        warning = self.bridge.take_format_warning()
        if warning:
            self._notify("建议另存为 .docx", warning, QSystemTrayIcon.Warning, 8000)

    def on_xref_selected(self, xref_id: object) -> None:
        ok, msg = self.bridge.insert_equation_cross_reference(xref_id)
        if not ok:
            self.tray.showMessage("WordTeX 交叉引用提示", msg, QSystemTrayIcon.Warning, 3000)

    def _confirm_whole_document_conversion(self) -> Optional[str]:
        """Ask before converting a whole document. Returns the reason not to go on, or `None`."""
        target = self.bridge.describe_batch_target()
        if target is None:
            # Also returned when Word could not be read: never convert a document nobody confirmed
            reason = "未检测到可用的 Word 文档，或 Word 正忙，请稍后重试。"
            self.tray.showMessage("LaTeX 公式转换提示", reason, QSystemTrayIcon.Warning, 3000)
            return reason
        doc_name, has_selection = target
        if has_selection:
            return None
        dlg = self._settings_dlg
        ans = QMessageBox.question(
            dlg if dlg is not None and dlg.isVisible() else None,
            "转换整篇文档？",
            f"当前没有选中文本，将扫描并转换整篇文档中的 LaTeX 公式：\n{doc_name}\n\n是否继续？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        # The bridge remembers the described window and refuses to convert if it changed meanwhile
        return None if ans == QMessageBox.Yes else "已取消转换。"

    def batch_convert_selection_latex(self) -> Tuple[bool, str, int]:
        stop_reason = self._confirm_whole_document_conversion()
        if stop_reason is not None:
            return False, stop_reason, 0
        ok, msg, count = self.bridge.convert_latex_in_selection_or_doc(
            math_font=self.config.math_font,
            macros=self.config.custom_macros,
            font_size_pt=self.config.font_size_pt,
            display_math_style=self.config.display_math_style,
        )
        icon = QSystemTrayIcon.Information if ok else QSystemTrayIcon.Warning
        title = "LaTeX 公式批量转换完成" if (ok and count > 0) else "LaTeX 公式转换提示"
        duration_ms = 3000
        warning = self.bridge.take_format_warning()
        if warning:
            # One message: a second one would replace the result
            msg, icon, duration_ms = f"{msg}\n{warning}", QSystemTrayIcon.Warning, 8000
        self.tray.showMessage(title, msg, icon, duration_ms)
        return ok, msg, count

    def export_selection_as_latex(self) -> Tuple[bool, str, int]:
        ok, msg, _text, count = self.bridge.export_selection_to_latex_markdown(copy_to_clipboard=True)
        icon = QSystemTrayIcon.Information if ok else QSystemTrayIcon.Warning
        title = "已复制为 LaTeX / Markdown" if ok else "导出 LaTeX 提示"
        self.tray.showMessage(title, msg, icon, 2800)
        return ok, msg, count

    def batch_unify_font(self, math_font: str) -> Tuple[bool, str, int]:
        ok, msg, count = self.bridge.unify_document_math_font(math_font)
        icon = QSystemTrayIcon.Information if ok else QSystemTrayIcon.Warning
        title = "公式字体统一完成" if ok else "公式字体统一提示"
        self.tray.showMessage(title, msg, icon, 2800)
        return ok, msg, count

    def refresh_document_fields(self) -> Tuple[bool, str, int]:
        ok, msg, count = self.bridge.update_all_fields()
        icon = QSystemTrayIcon.Information if ok else QSystemTrayIcon.Warning
        title = "编号与交叉引用已刷新" if ok else "刷新编号与引用提示"
        self.tray.showMessage(title, msg, icon, 2800)
        return ok, msg, count

    def toggle_pause(self, paused: bool) -> None:
        self.hook.paused = paused
        self.tray.setIcon(self._make_tray_icon(paused=paused))
        if self._flyout is not None:
            self._flyout.apply_config(self.config, paused=paused)
        state = "已暂停监听" if paused else "正在监听"
        hotkey_short = format_hotkey_display(self.config.edit_hotkey, spaced=False)
        self.tray.setToolTip(f"WordTeX v{__version__} ({state} · {self.config.math_font} · {hotkey_short})")

    def open_settings(self, initial_page: Optional[int] = None) -> None:
        self._settings_release_timer.stop()
        if self._flyout is not None:
            self._flyout.hide()
        if self._settings_dlg is not None:
            if self._settings_dlg.isVisible():
                if initial_page is not None:
                    self._settings_dlg.select_page(initial_page)
                if self._pending_update is not None:
                    self._settings_dlg.apply_pending_update(self._pending_update)
                if self._settings_dlg.isMinimized():
                    self._settings_dlg.showNormal()
                self._settings_dlg.raise_()
                self._settings_dlg.activateWindow()
                return
            self._settings_dlg.refresh_for_reopen(self.config)
            if self._pending_update is not None:
                self._settings_dlg.apply_pending_update(self._pending_update)
            if initial_page is not None:
                self._settings_dlg.select_page(initial_page)
            self._settings_dlg.present_without_flash()
            return
        from wordtex.ui.settings_dialog import SettingsDialog
        self._settings_dlg = SettingsDialog(
            config=self.config,
            on_save_cb=self._apply_updated_config,
            on_batch_font_cb=self.batch_unify_font,
            on_convert_selection_cb=self.batch_convert_selection_latex,
            on_export_selection_cb=self.export_selection_as_latex,
            on_diag_cb=self._run_diagnostics_snapshot,
            on_quit_for_upgrade_cb=self.quit,
            usage_store=self.usage_store,
            on_notify_cb=self._notify,
            on_update_checked_cb=self._record_update_result,
        )
        self._settings_dlg.finished.connect(self._on_settings_closed)
        if self._pending_update is not None:
            self._settings_dlg.apply_pending_update(self._pending_update)
        if initial_page is not None:
            self._settings_dlg.select_page(initial_page)
        self._settings_dlg.present_without_flash()

    def _run_diagnostics_snapshot(self) -> dict:
        from wordtex.host_health import check_word_uipi_and_health

        return check_word_uipi_and_health(
            math_font=self.config.math_font,
            hook_active=self.hook.is_active,
        )

    def _on_settings_closed(self, _result: int = 0) -> None:
        if not self._quitting:
            self._settings_release_timer.start(SETTINGS_RELEASE_MS)
            QTimer.singleShot(600, trim_process_working_set)

    def _release_settings_dialog(self) -> None:
        dlg = self._settings_dlg
        if dlg is None or dlg.isVisible():
            return
        if dlg.has_background_work():
            # A download still reports to this window, or a finished installer waits in it
            self._settings_release_timer.start(SETTINGS_RELEASE_MS)
            return
        self._settings_dlg = None
        dlg.deleteLater()
        QTimer.singleShot(600, trim_process_working_set)

    def _apply_updated_config(self, cfg: WordTeXConfig) -> None:
        self.config = cfg
        self.hook.trigger_mode = cfg.trigger_mode
        self.hook.edit_hotkey = cfg.edit_hotkey
        if self._popup is not None:
            self._popup.apply_config(cfg)
        if self._flyout is not None:
            self._flyout.apply_config(cfg, paused=self.hook.paused)
        self.tray.setIcon(self._make_tray_icon(paused=self.hook.paused))
        hotkey_short = format_hotkey_display(cfg.edit_hotkey, spaced=False)
        self.tray.setToolTip(
            f"WordTeX v{__version__} — Word LaTeX 公式助手 ({cfg.math_font} · 编辑 {hotkey_short})"
        )
        if self._update_timer.isActive():
            # The background check may just have been switched on
            self._maybe_silent_update_check()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.DoubleClick:
            self.open_settings()
        elif reason in (QSystemTrayIcon.Context, QSystemTrayIcon.Trigger):
            self.flyout.popup_at_cursor(QCursor.pos())

    def quit(self) -> None:
        self._quitting = True
        for timer in (self._notice_timer, self._prewarm_timer, self._settings_release_timer, self._update_timer):
            timer.stop()
        if self._ipc_server is not None:
            try:
                self._ipc_server.close()
                QLocalServer.removeServer(IPC_SERVER_NAME)
            except Exception:
                pass
            self._ipc_server = None
        if self._settings_dlg is not None:
            self._settings_dlg.cancel_background_work()
            self._settings_dlg.close()
            self._settings_dlg = None
        if self._flyout is not None:
            self._flyout.close()
        self.hook.stop()
        if self._popup is not None:
            self._popup.shutdown()
        self.tray.hide()
        self.app.quit()


