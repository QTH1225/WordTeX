"""Lightweight system tray controller for WordTeX with on-demand lazy loading.

Keeps idle memory minimal (~15-25 MB working set) by deferring `OMMLEngine`,
`WordBridge`, `WordTeXPopup`, `TrayFlyoutMenu`, and `SettingsDialog` allocation
until the user actually invokes them."""

from __future__ import annotations

import inspect
import threading
import time
from typing import TYPE_CHECKING, Any, Optional, Tuple

from PyQt5.QtCore import QObject, QTimer, pyqtSignal
from PyQt5.QtGui import QCursor
from PyQt5.QtNetwork import QLocalServer
from PyQt5.QtWidgets import QApplication, QSystemTrayIcon

from wordtex import __version__
from wordtex.config import WordTeXConfig, WordTeXUsageStore, format_hotkey_display
from wordtex.keyboard_hook import WordKeyboardHook, send_synthetic_backslash_key
from wordtex.logger import get_logger
from wordtex.ui.icons import create_wordtex_icon
from wordtex.ui.win11_dwm import trim_process_working_set

# Must match wordtex.__main__.IPC_SERVER_NAME
IPC_SERVER_NAME = "WordTeX_IPC_v1"
_log = get_logger("tray_app")

if TYPE_CHECKING:
    from wordtex.ui.floating_window import WordTeXPopup
    from wordtex.ui.tray_flyout import TrayFlyoutMenu
    from wordtex.updater import UpdateCheckResult
    from wordtex.word_bridge import EditSessionContext, WordBridge


UPDATE_CHECK_INTERVAL_SECONDS = 86400.0
UPDATE_CHECK_STARTUP_DELAY_MS = 45000


class _UpdateCheckBridge(QObject):
    finished = pyqtSignal(object)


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
        self._toast_opens_about: bool = False
        self._update_check_inflight: bool = False
        self._update_bridge = _UpdateCheckBridge(self.app)
        self._update_bridge.finished.connect(self._on_silent_update_check_done)

        self.hook = WordKeyboardHook(
            trigger_mode=self.config.trigger_mode,
            is_popup_visible_cb=lambda: (self._popup is not None and self._popup.isVisible()),
            edit_hotkey=self.config.edit_hotkey,
        )

        # Wire keyboard hook signals
        self.hook.backslash_triggered.connect(self.on_word_backslash)
        self.hook.dollar_triggered.connect(self.on_word_dollar)
        self.hook.edit_hotkey_triggered.connect(self.on_word_edit_or_new)

        self._setup_tray()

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
        self.tray = QSystemTrayIcon(self._make_tray_icon(paused=False), self.app)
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
            self.tray.showMessage(
                "WordTeX 已就绪",
                f"在 Word / WPS 正文中{trig_desc}即可输入 LaTeX 公式（字体：{self.config.math_font}）。",
                QSystemTrayIcon.Information,
                2200,
            )
        else:
            _log.warning("Failed to register global keyboard hook")
            self.tray.showMessage(
                "WordTeX 键盘钩子注册失败",
                "未能注册全局键盘监听，请检查安全软件设置。",
                QSystemTrayIcon.Warning,
                4000,
            )
        # Release one-time startup pages back to Windows once idle in tray & run silent checks
        QTimer.singleShot(1400, trim_process_working_set)
        QTimer.singleShot(2600, self._silent_uipi_health_check)
        QTimer.singleShot(UPDATE_CHECK_STARTUP_DELAY_MS, self._maybe_silent_update_check)

    def _on_tray_message_clicked(self) -> None:
        if self._toast_opens_about:
            self._toast_opens_about = False
            self.open_settings(initial_page=4)

    def _maybe_silent_update_check(self, force: bool = False) -> None:
        if not self.config.auto_check_updates or self._update_check_inflight:
            return
        now = time.time()
        if not force and (now - float(self.config.last_update_check_ts or 0.0)) < UPDATE_CHECK_INTERVAL_SECONDS:
            return
        self._update_check_inflight = True

        def _worker() -> None:
            try:
                from wordtex.updater import check_latest_release

                res = check_latest_release(current_version=__version__, timeout=8.0)
            except Exception as exc:
                _log.debug("Silent update check failed: %s", exc)
                res = None
            self._update_bridge.finished.emit(res)

        threading.Thread(target=_worker, name="WordTeXSilentUpdateCheck", daemon=True).start()

    def _on_silent_update_check_done(self, res: Any) -> None:
        self._update_check_inflight = False
        self.config.last_update_check_ts = time.time()
        should_save = True
        if res is not None and res.ok and res.has_update and res.release is not None:
            ver = str(res.release.version).strip().lstrip("vV")
            self._pending_update = res
            if self._flyout is not None:
                self._flyout.set_update_available(ver)
            if self._settings_dlg is not None:
                self._settings_dlg.apply_pending_update(res)
            if ver and ver != str(self.config.last_notified_version or "").strip().lstrip("vV"):
                self.config.last_notified_version = ver
                self._toast_opens_about = True
                self.tray.showMessage(
                    f"发现 WordTeX 新版本 v{ver}",
                    f"点击打开「关于与更新」一键升级（当前 v{__version__}）。",
                    QSystemTrayIcon.Information,
                    6000,
                )
            _log.info("Silent update check found v%s (current v%s)", ver, __version__)
        elif res is not None and res.ok and not res.has_update:
            self._pending_update = None
            if self._flyout is not None:
                self._flyout.set_update_available("")
        if should_save:
            try:
                self.config.save()
            except OSError as exc:
                _log.debug("Failed saving update check timestamp: %s", exc)

    def _silent_uipi_health_check(self) -> None:
        try:
            from wordtex.word_bridge import check_word_uipi_and_health

            diag = check_word_uipi_and_health(
                math_font=self.config.math_font,
                hook_active=self.hook.is_active,
            )
            if diag.get("uipi_mismatch"):
                host_label = str(diag.get("host_name") or "Word / WPS")
                _log.warning("UIPI elevation mismatch detected for host: %s", host_label)
                self.tray.showMessage(
                    "WordTeX 权限隔离提示 (UIPI)",
                    f"检测到 {host_label} 以管理员身份运行，Windows 安全隔离会拦截普通权限进程的快捷键；建议以相同权限启动 WordTeX。",
                    QSystemTrayIcon.Warning,
                    4500,
                )
        except Exception as exc:
            _log.debug("Silent UIPI health check skipped: %s", exc)

    def on_word_backslash(self) -> None:
        px, py, ph = self.bridge.get_caret_screen_rect()
        self.popup.summon(px, py, initial_text="\\", opened_via_backslash=True, edit_ctx=None, phys_line_h=ph)

    def on_word_dollar(self) -> None:
        px, py, ph = self.bridge.get_caret_screen_rect()
        self.popup.summon(px, py, initial_text="", opened_via_backslash=False, edit_ctx=None, phys_line_h=ph)

    def on_word_edit_or_new(self) -> None:
        ctx = self.bridge.inspect_equation_for_reedit()
        px, py, ph = self.bridge.get_caret_screen_rect()
        if ctx is not None:
            self.popup.summon(px, py, initial_text=ctx.original_latex, opened_via_backslash=False, edit_ctx=ctx, phys_line_h=ph)
        else:
            self.popup.summon(px, py, initial_text="", opened_via_backslash=False, edit_ctx=None, phys_line_h=ph)

    def on_literal_backslash(self) -> None:
        self.bridge.focus_word_window()
        QTimer.singleShot(25, send_synthetic_backslash_key)

    def on_formula_submitted(self, latex: str, mode: str, edit_ctx: Optional["EditSessionContext"]) -> None:
        insert_kwargs: dict = {
            "latex": latex,
            "mode": mode,
            "math_font": self.config.math_font,
            "numbering_style": self.config.numbering_style,
            "macros": self.config.custom_macros,
            "edit_ctx": edit_ctx,
        }
        try:
            params = inspect.signature(self.bridge.insert_equation).parameters
            has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            if has_var_kw or "font_size_pt" in params:
                insert_kwargs["font_size_pt"] = self.config.font_size_pt
            if "display_math_style" in params or has_var_kw:
                insert_kwargs["display_math_style"] = self.config.display_math_style
            elif "axmath_display_style" in params:
                insert_kwargs["axmath_display_style"] = self.config.display_math_style
        except (TypeError, ValueError):
            pass

        ok, msg = self.bridge.insert_equation(**insert_kwargs)
        if not ok:
            self.tray.showMessage("WordTeX 公式插入提示", msg, QSystemTrayIcon.Warning, 3200)

    def on_xref_selected(self, xref_bookmark: str) -> None:
        ok, msg = self.bridge.insert_equation_cross_reference(xref_bookmark)
        if not ok:
            self.tray.showMessage("WordTeX 交叉引用提示", msg, QSystemTrayIcon.Warning, 3000)

    def batch_convert_selection_latex(self) -> Tuple[bool, str, int]:
        ok, msg, count = self.bridge.convert_latex_in_selection_or_doc(
            math_font=self.config.math_font,
            macros=self.config.custom_macros,
            font_size_pt=self.config.font_size_pt,
            display_math_style=self.config.display_math_style,
        )
        icon = QSystemTrayIcon.Information if ok else QSystemTrayIcon.Warning
        title = "LaTeX 公式批量转换完成" if (ok and count > 0) else "LaTeX 公式转换提示"
        self.tray.showMessage(title, msg, icon, 3000)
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
            usage_store=self._usage_store,
        )
        self._settings_dlg.finished.connect(self._on_settings_closed)
        if self._pending_update is not None:
            self._settings_dlg.apply_pending_update(self._pending_update)
        if initial_page is not None:
            self._settings_dlg.select_page(initial_page)
        self._settings_dlg.present_without_flash()

    def _run_diagnostics_snapshot(self) -> dict:
        from wordtex.word_bridge import check_word_uipi_and_health

        return check_word_uipi_and_health(
            math_font=self.config.math_font,
            hook_active=self.hook.is_active,
        )

    def _on_settings_closed(self, _result: int = 0) -> None:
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

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.DoubleClick:
            self.open_settings()
        elif reason in (QSystemTrayIcon.Context, QSystemTrayIcon.Trigger):
            self.flyout.popup_at_cursor(QCursor.pos())

    def quit(self) -> None:
        if self._ipc_server is not None:
            try:
                self._ipc_server.close()
                QLocalServer.removeServer(IPC_SERVER_NAME)
            except Exception:
                pass
            self._ipc_server = None
        if self._settings_dlg is not None:
            self._settings_dlg.close()
            self._settings_dlg = None
        if self._flyout is not None:
            self._flyout.close()
        self.hook.stop()
        if self._popup is not None:
            self._popup.shutdown()
        self.tray.hide()
        self.app.quit()


