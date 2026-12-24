"""In-app update state machine: check, download, and hand-off to the installer.

Worker threads only emit `_UpdateSignals`; every handler runs on the UI thread. The widgets it
drives are created by `about_page`."""

from __future__ import annotations

import threading
from pathlib import Path

from PyQt5.QtCore import QObject, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import QMessageBox

from wordtex import __version__
from wordtex.i18n import btn_text, localize_updater_message
from wordtex.logger import get_logger
from wordtex.updater import (
    GITHUB_RELEASES_URL,
    UpdateCheckResult,
    check_latest_release,
    download_update_installer,
    format_bytes_human,
    is_installer_intact,
    launch_silent_upgrade,
    resolve_upgrade_target_dir,
)

_log = get_logger("settings_dialog")


class _UpdateSignals(QObject):
    """Thread-safe signal bridge between background GitHub update tasks and SettingsDialog."""

    check_done = pyqtSignal(object)          # UpdateCheckResult
    dl_progress = pyqtSignal(int, int)       # (downloaded_bytes, total_bytes)
    dl_status = pyqtSignal(str)              # transient status string
    dl_done = pyqtSignal(bool, str, object)  # (ok, message, Path|None)


class UpdateControllerMixin:
    def has_background_work(self) -> bool:
        """Whether destroying this window would lose a running check / download, font download, or installer."""
        return self._update_state in ("checking", "downloading", "ready") or bool(
            getattr(self, "_font_downloading_name", "")
        )

    def cancel_background_work(self) -> None:
        self._cancel_download_flag = True
        font_ev = getattr(self, "_font_dl_cancel_event", None)
        if font_ev is not None:
            font_ev.set()

    def _on_open_releases_page(self) -> None:
        url = self._latest_release.html_url if (self._latest_release and self._latest_release.html_url) else GITHUB_RELEASES_URL
        QDesktopServices.openUrl(QUrl(url))

    def _set_update_button_mode(self, text: str, primary: bool = True, enabled: bool = True) -> None:
        self.btn_update_action.setText(btn_text(text))
        self.btn_update_action.setProperty("primaryBtn", "true" if primary else "false")
        self.btn_update_action.setProperty("secondaryBtn", "false" if primary else "true")
        self.btn_update_action.setEnabled(enabled)
        self.btn_update_action.style().unpolish(self.btn_update_action)
        self.btn_update_action.style().polish(self.btn_update_action)

    def _retranslate_update_ui(self) -> None:
        state = self._update_state
        if state == "idle":
            err_raw = getattr(self, "_last_update_error_raw", "")
            if err_raw:
                self._set_update_button_mode(self._tr("about.btn_recheck"), primary=True, enabled=True)
                self.lbl_update_status.setText("! " + localize_updater_message(err_raw, self._lang))
            else:
                self._set_update_button_mode(self._tr("about.btn_check"), primary=True, enabled=True)
                self.lbl_update_status.setText(self._tr("about.status_idle"))
        elif state == "checking":
            self._set_update_button_mode(self._tr("about.btn_checking"), primary=False, enabled=False)
            self.lbl_update_status.setText(self._tr("about.status_checking"))
        elif state == "up_to_date":
            self._set_update_button_mode(self._tr("about.btn_check"), primary=False, enabled=True)
            res = getattr(self, "_last_update_res", None)
            msg = localize_updater_message(res.message, self._lang) if res and res.message else self._tr("about.status_up_to_date", version=__version__).lstrip("✓ ")
            self.lbl_update_status.setText("✓ " + msg)
        elif state in ("available", "manual"):
            res = getattr(self, "_last_update_res", None)
            rel = self._latest_release
            pub_info = self._tr("about.status_pub_date", date=rel.published_at) if (rel and rel.published_at) else ""
            base_msg = localize_updater_message(res.message, self._lang) if (res and res.message) else ""
            if state == "available":
                self._set_update_button_mode(self._tr("about.btn_download"), primary=True, enabled=True)
                err_raw = getattr(self, "_last_update_error_raw", "")
                if err_raw:
                    self._set_update_status_role("danger")
                    self.lbl_update_status.setText("! " + localize_updater_message(err_raw, self._lang))
                else:
                    self._set_update_status_role("primary")
                    self.lbl_update_status.setText(f"● {base_msg}{pub_info}")
            else:
                self._set_update_button_mode(self._tr("about.btn_recheck"), primary=False, enabled=True)
                self._set_update_status_role("primary")
                self.lbl_update_status.setText(f"● {base_msg}{pub_info}{self._tr('about.status_manual_suffix')}")
        elif state == "downloading":
            self._set_update_button_mode(self._tr("about.btn_cancel_download"), primary=False, enabled=not self._cancel_download_flag)
            self._set_update_status_role("muted")
            if self._cancel_download_flag:
                self.lbl_update_status.setText(self._tr("about.status_cancelling"))
            elif getattr(self, "_last_dl_progress", None) is not None:
                dl_b, total_b = self._last_dl_progress
                if total_b > 0:
                    pct = max(0, min(100, int(dl_b * 100 / total_b)))
                    self.lbl_update_status.setText(
                        self._tr("about.status_dl_pct", pct=pct, dl=format_bytes_human(dl_b), total=format_bytes_human(total_b))
                    )
                else:
                    self.lbl_update_status.setText(self._tr("about.status_dl_unknown", dl=format_bytes_human(dl_b)))
            elif getattr(self, "_last_dl_status_raw", ""):
                self.lbl_update_status.setText(localize_updater_message(self._last_dl_status_raw, self._lang))
            else:
                rel = self._latest_release
                name = rel.installer_name or f"v{rel.version}" if rel is not None else ""
                self.lbl_update_status.setText(self._tr("about.status_preparing", name=name))
        elif state == "ready":
            waiting = getattr(self, "_waiting_installer_declined", False)
            self._set_update_button_mode(
                self._tr("about.btn_install_waiting" if waiting else "about.btn_install"),
                primary=True,
                enabled=True,
            )
            dl_raw = getattr(self, "_last_dl_msg_raw", "")
            self._set_update_status_role("primary")
            self.lbl_update_status.setText(
                self._tr("about.status_waiting_install")
                if waiting
                else self._tr("about.status_dl_ready", msg=localize_updater_message(dl_raw, self._lang))
            )

    def _on_update_action_clicked(self) -> None:
        if self._update_state in ("idle", "up_to_date", "manual"):
            self._start_update_check()
        elif self._update_state == "available":
            self._start_update_download()
        elif self._update_state == "downloading":
            self._cancel_download_flag = True
            self.btn_update_action.setEnabled(False)
            self.lbl_update_status.setText(self._tr("about.status_cancelling"))
        elif self._update_state == "ready" and self._downloaded_installer is not None:
            self._confirm_and_launch_upgrade(self._downloaded_installer)

    def _set_update_status_role(self, role: str) -> None:
        self._update_status_role = role
        self._set_label_color(self.lbl_update_status, role)

    def _start_update_check(self) -> None:
        self._update_state = "checking"
        self._waiting_installer_declined = False
        self._last_update_error_raw = ""
        self._set_update_button_mode(self._tr("about.btn_checking"), primary=False, enabled=False)
        self.update_progress.hide()
        self._set_update_status_role("muted")
        self.lbl_update_status.setText(self._tr("about.status_checking"))

        check = self._on_check_update_cb or (lambda: check_latest_release(current_version=__version__))
        signals = self._update_signals

        def _worker() -> None:
            try:
                res = check()
            except Exception as exc:
                _log.exception("Update check failed")
                res = UpdateCheckResult(
                    ok=False, has_update=False, current_version=__version__, error=f"检查更新失败：{exc}"
                )
            self._emit_from_worker(signals.check_done, res)

        threading.Thread(target=_worker, name="WordTeXUpdateCheck", daemon=True).start()

    @staticmethod
    def _emit_from_worker(signal, *args) -> None:
        try:
            signal.emit(*args)
        except RuntimeError:
            # The window was destroyed while the application was quitting
            _log.info("Dropped an update result: the settings window no longer exists")

    def _on_manual_check_done(self, res: UpdateCheckResult) -> None:
        if self._update_state != "checking":
            return
        self._on_update_check_done(res)
        if self._on_update_checked_cb is not None:
            self._on_update_checked_cb(res)

    def _on_update_check_done(self, res: UpdateCheckResult) -> None:
        self._last_update_res = res
        if not res.ok:
            self._update_state = "idle"
            self._last_update_error_raw = res.error or "检查更新失败，请稍后再试。"
            self._set_update_button_mode(self._tr("about.btn_recheck"), primary=True, enabled=True)
            self._set_update_status_role("danger")
            self.lbl_update_status.setText("! " + localize_updater_message(self._last_update_error_raw, self._lang))
            return

        self._last_update_error_raw = ""
        self._latest_release = res.release
        self._set_update_status_role("primary")
        if res.has_update and res.release is not None:
            self._set_about_nav_badge(True)
            rel = res.release
            pub_info = self._tr("about.status_pub_date", date=rel.published_at) if rel.published_at else ""
            disp_msg = localize_updater_message(res.message, self._lang)
            if rel.installer_url:
                self._update_state = "available"
                self._set_update_button_mode(self._tr("about.btn_download"), primary=True, enabled=True)
                self.lbl_update_status.setText(f"● {disp_msg}{pub_info}")
            else:
                self._update_state = "manual"
                self._set_update_button_mode(self._tr("about.btn_recheck"), primary=False, enabled=True)
                self.lbl_update_status.setText(f"● {disp_msg}{pub_info}{self._tr('about.status_manual_suffix')}")
            if rel.body:
                self.update_notes_box.setPlainText(rel.body)
                self.update_notes_box.show()
            else:
                self.update_notes_box.hide()
            self._set_status(self._tr("about.status_footer_found", version=rel.version), error=False)
        else:
            self._update_state = "up_to_date"
            self._set_about_nav_badge(False)
            self._set_update_button_mode(self._tr("about.btn_check"), primary=False, enabled=True)
            self.update_notes_box.hide()
            msg = localize_updater_message(res.message, self._lang) if res.message else self._tr("about.status_up_to_date", version=__version__).lstrip("✓ ")
            self.lbl_update_status.setText("✓ " + msg)

    def _start_update_download(self) -> None:
        rel = self._latest_release
        if rel is None or not rel.installer_url:
            self._on_open_releases_page()
            return
        self._cancel_download_flag = False
        self._waiting_installer_declined = False
        self._last_update_error_raw = ""
        self._last_dl_status_raw = ""
        self._last_dl_progress = None
        self._update_state = "downloading"
        self._set_update_button_mode(self._tr("about.btn_cancel_download"), primary=False, enabled=True)
        self.update_progress.setRange(0, 100)
        self.update_progress.setValue(0)
        self.update_progress.show()
        self._set_update_status_role("muted")
        self.lbl_update_status.setText(self._tr("about.status_preparing", name=rel.installer_name or f"v{rel.version}"))

        download = self._on_download_update_cb or (
            lambda release, progress_cb, status_cb, cancel_check: download_update_installer(
                release, progress_cb=progress_cb, status_cb=status_cb, cancel_check=cancel_check
            )
        )
        signals = self._update_signals

        def _worker() -> None:
            try:
                ok, msg, path = download(
                    rel,
                    lambda d, t: self._emit_from_worker(signals.dl_progress, d, t),
                    lambda s: self._emit_from_worker(signals.dl_status, s),
                    lambda: self._cancel_download_flag,
                )
            except Exception as exc:
                _log.exception("Update download failed")
                ok, msg, path = False, f"下载更新失败：{exc}", None
            self._emit_from_worker(signals.dl_done, ok, msg, path)

        threading.Thread(target=_worker, name="WordTeXUpdateDownload", daemon=True).start()

    def _on_update_download_progress(self, downloaded: int, total: int) -> None:
        if self._update_state != "downloading" or self._cancel_download_flag:
            return
        self._last_dl_progress = (downloaded, total)
        if total > 0:
            pct = max(0, min(100, int(downloaded * 100 / total)))
            self.update_progress.setRange(0, 100)
            self.update_progress.setValue(pct)
            self.lbl_update_status.setText(
                self._tr(
                    "about.status_dl_pct",
                    pct=pct,
                    dl=format_bytes_human(downloaded),
                    total=format_bytes_human(total),
                )
            )
        else:
            self.update_progress.setRange(0, 0)
            self.lbl_update_status.setText(
                self._tr("about.status_dl_unknown", dl=format_bytes_human(downloaded))
            )

    def _on_update_status_text(self, status_txt: str) -> None:
        if self._update_state != "downloading" or self._cancel_download_flag:
            return
        self._last_dl_progress = None
        self._last_dl_status_raw = status_txt
        self.lbl_update_status.setText(localize_updater_message(status_txt, self._lang))

    def _on_update_download_done(self, ok: bool, msg: str, path_obj: object) -> None:
        self.update_progress.setRange(0, 100)
        self._last_dl_progress = None
        self._last_dl_status_raw = ""
        disp_msg = localize_updater_message(msg, self._lang)
        if not ok or path_obj is None:
            self._update_state = "available" if self._latest_release is not None else "idle"
            self._last_update_error_raw = "" if self._cancel_download_flag else (msg or "下载安装包失败。")
            self._set_update_button_mode(
                self._tr("about.btn_download") if self._update_state == "available" else self._tr("about.btn_check"),
                primary=True,
                enabled=True,
            )
            self.update_progress.hide()
            self._set_update_status_role("muted" if self._cancel_download_flag else "danger")
            self.lbl_update_status.setText(disp_msg if self._cancel_download_flag else ("! " + disp_msg))
            if self._dismissed and not self._cancel_download_flag and self._on_notify_cb is not None:
                self._on_notify_cb(self._tr("about.notify_dl_failed"), disp_msg)
            return

        installer_path = Path(str(path_obj))
        self._downloaded_installer = installer_path
        self._last_update_error_raw = ""
        self._last_dl_msg_raw = msg
        self._update_state = "ready"
        self.update_progress.setValue(100)
        self._set_update_button_mode(self._tr("about.btn_install"), primary=True, enabled=True)
        self._set_update_status_role("primary")
        self.lbl_update_status.setText(self._tr("about.status_dl_ready", msg=disp_msg))
        if self._dismissed or self.isMinimized():
            # The user went back to Word: never pop a modal dialog over their typing
            if self._on_notify_cb is not None:
                self._on_notify_cb(
                    self._tr("about.notify_dl_ready_title"),
                    self._tr("about.notify_dl_ready_body"),
                )
            return
        self._confirm_and_launch_upgrade(installer_path)

    def _confirm_and_launch_upgrade(self, installer_path: Path) -> None:
        target_dir, is_src = resolve_upgrade_target_dir()
        rel_ver = (
            f"v{self._latest_release.version}"
            if self._latest_release
            else self._tr("about.upgrade_latest_label")
        )
        if is_src:
            prompt_msg = self._tr("about.upgrade_confirm_src", ver=rel_ver, target=target_dir)
        else:
            prompt_msg = self._tr("about.upgrade_confirm_inplace", ver=rel_ver, target=target_dir)
        ans = QMessageBox.question(
            self,
            self._tr("about.upgrade_confirm_title"),
            prompt_msg,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            if is_installer_intact(installer_path):
                self._waiting_installer_declined = True
                self._set_about_nav_badge(True)
                self._set_update_button_mode(self._tr("about.btn_install_waiting"), primary=True, enabled=True)
                self._set_update_status_role("primary")
                self.lbl_update_status.setText(self._tr("about.status_waiting_install"))
            return
        self._waiting_installer_declined = False

        keep_auto = self.sw_autostart.isChecked()
        if self._on_launch_upgrade_cb is not None:
            ok, msg = self._on_launch_upgrade_cb(installer_path, target_dir, keep_auto)
        else:
            ok, msg = launch_silent_upgrade(
                installer_path,
                install_dir=target_dir,
                keep_autostart=keep_auto,
                relaunch=True,
            )
        disp_msg = localize_updater_message(msg, self._lang)
        if not ok:
            QMessageBox.warning(self, self._tr("about.upgrade_launch_fail_title"), disp_msg)
            if not is_installer_intact(installer_path):
                # Deleted or changed since the download: only a new download can help
                self._downloaded_installer = None
                self._on_update_download_done(False, msg, None)
            return

        self.lbl_update_status.setText(disp_msg)
        self.status_hint.setText(self._tr("about.upgrade_launching_hint"))
        self.accept()
        if self._on_quit_for_upgrade_cb is not None:
            QTimer.singleShot(180, self._on_quit_for_upgrade_cb)
