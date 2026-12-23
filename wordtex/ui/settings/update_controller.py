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
        """Whether destroying this window would lose a running check / download or a finished installer."""
        return self._update_state in ("checking", "downloading", "ready")

    def cancel_background_work(self) -> None:
        self._cancel_download_flag = True

    def _on_open_releases_page(self) -> None:
        url = self._latest_release.html_url if (self._latest_release and self._latest_release.html_url) else GITHUB_RELEASES_URL
        QDesktopServices.openUrl(QUrl(url))

    def _set_update_button_mode(self, text: str, primary: bool = True, enabled: bool = True) -> None:
        self.btn_update_action.setText(text)
        self.btn_update_action.setProperty("primaryBtn", "true" if primary else "false")
        self.btn_update_action.setProperty("secondaryBtn", "false" if primary else "true")
        self.btn_update_action.setEnabled(enabled)
        self.btn_update_action.style().unpolish(self.btn_update_action)
        self.btn_update_action.style().polish(self.btn_update_action)

    def _on_update_action_clicked(self) -> None:
        if self._update_state in ("idle", "up_to_date", "manual"):
            self._start_update_check()
        elif self._update_state == "available":
            self._start_update_download()
        elif self._update_state == "downloading":
            self._cancel_download_flag = True
            self.btn_update_action.setEnabled(False)
            self.lbl_update_status.setText("正在取消下载...")
        elif self._update_state == "ready" and self._downloaded_installer is not None:
            self._confirm_and_launch_upgrade(self._downloaded_installer)

    def _start_update_check(self) -> None:
        self._update_state = "checking"
        self._set_update_button_mode("检测中...", primary=False, enabled=False)
        self.update_progress.hide()
        self.lbl_update_status.setStyleSheet(f"color: {self._pal.text_muted};")
        self.lbl_update_status.setText("正在连接 GitHub Releases 检查最新版本...")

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
        if not res.ok:
            self._update_state = "idle"
            self._set_update_button_mode("重新检查", primary=True, enabled=True)
            self.lbl_update_status.setStyleSheet(f"color: {self._pal.danger_text};")
            self.lbl_update_status.setText("! " + (res.error or "检查更新失败，请稍后再试。"))
            return

        self._latest_release = res.release
        self.lbl_update_status.setStyleSheet(f"color: {self._pal.text_primary};")
        if res.has_update and res.release is not None:
            self._set_about_nav_badge(True)
            rel = res.release
            pub_info = f" · 发布于 {rel.published_at}" if rel.published_at else ""
            if rel.installer_url:
                self._update_state = "available"
                self._set_update_button_mode("立即下载升级", primary=True, enabled=True)
                self.lbl_update_status.setText(f"● {res.message}{pub_info}")
            else:
                self._update_state = "manual"
                self._set_update_button_mode("重新检查", primary=False, enabled=True)
                self.lbl_update_status.setText(f"● {res.message}{pub_info}（请前往 Releases 手动下载）")
            if rel.body:
                self.update_notes_box.setPlainText(rel.body)
                self.update_notes_box.show()
            else:
                self.update_notes_box.hide()
            self.status_hint.setText(f"发现新版本 WordTeX v{rel.version}，可在“关于与更新”中一键升级。")
        else:
            self._update_state = "up_to_date"
            self._set_about_nav_badge(False)
            self._set_update_button_mode("检查更新", primary=False, enabled=True)
            self.update_notes_box.hide()
            self.lbl_update_status.setText("✓ " + (res.message or f"当前已是最新版本 (v{__version__})"))

    def _start_update_download(self) -> None:
        rel = self._latest_release
        if rel is None or not rel.installer_url:
            self._on_open_releases_page()
            return
        self._cancel_download_flag = False
        self._update_state = "downloading"
        self._set_update_button_mode("取消下载", primary=False, enabled=True)
        self.update_progress.setRange(0, 100)
        self.update_progress.setValue(0)
        self.update_progress.show()
        self.lbl_update_status.setStyleSheet(f"color: {self._pal.text_muted};")
        self.lbl_update_status.setText(f"正在准备下载 {rel.installer_name or f'v{rel.version}'} ...")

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
        if total > 0:
            pct = max(0, min(100, int(downloaded * 100 / total)))
            self.update_progress.setRange(0, 100)
            self.update_progress.setValue(pct)
            self.lbl_update_status.setText(
                f"正在下载更新 {pct}%（{format_bytes_human(downloaded)} / {format_bytes_human(total)}）..."
            )
        else:
            self.update_progress.setRange(0, 0)
            self.lbl_update_status.setText(f"正在下载更新（已接收 {format_bytes_human(downloaded)}）...")

    def _on_update_status_text(self, status_txt: str) -> None:
        self.lbl_update_status.setText(status_txt)

    def _on_update_download_done(self, ok: bool, msg: str, path_obj: object) -> None:
        self.update_progress.setRange(0, 100)
        if not ok or path_obj is None:
            self._update_state = "available" if self._latest_release is not None else "idle"
            self._set_update_button_mode(
                "立即下载升级" if self._update_state == "available" else "检查更新",
                primary=True,
                enabled=True,
            )
            self.update_progress.hide()
            self.lbl_update_status.setStyleSheet(
                f"color: {self._pal.text_muted if self._cancel_download_flag else self._pal.danger_text};"
            )
            self.lbl_update_status.setText(msg if self._cancel_download_flag else ("! " + msg))
            if self._dismissed and not self._cancel_download_flag and self._on_notify_cb is not None:
                self._on_notify_cb("WordTeX 更新下载失败", msg)
            return

        installer_path = Path(str(path_obj))
        self._downloaded_installer = installer_path
        self._update_state = "ready"
        self.update_progress.setValue(100)
        self._set_update_button_mode("立即安装升级", primary=True, enabled=True)
        self.lbl_update_status.setStyleSheet(f"color: {self._pal.text_primary};")
        self.lbl_update_status.setText(f"✓ {msg}，点击“立即安装升级”即可自动完成更新并重启。")
        if self._dismissed or self.isMinimized():
            # The user went back to Word: never pop a modal dialog over their typing
            if self._on_notify_cb is not None:
                self._on_notify_cb("WordTeX 更新已下载", "打开设置中心的“关于与更新”页，点击“立即安装升级”即可完成更新。")
            return
        self._confirm_and_launch_upgrade(installer_path)

    def _confirm_and_launch_upgrade(self, installer_path: Path) -> None:
        target_dir, is_src = resolve_upgrade_target_dir()
        rel_ver = f"v{self._latest_release.version}" if self._latest_release else "最新版本"
        verify_note = "已下载并通过 SHA-256 完整性校验。"
        if is_src:
            prompt_msg = (
                f"安装包（{rel_ver}）{verify_note}\n\n"
                f"检测到当前运行于源码仓库目录，为避免覆盖开发代码，升级将安装至：\n{target_dir}\n\n"
                "是否立即安装并重启 WordTeX？"
            )
        else:
            prompt_msg = (
                f"WordTeX {rel_ver} {verify_note}\n\n"
                f"目标目录：{target_dir}\n"
                "升级过程将保留全部个人配置、皮肤、自定义宏与迁移目录。\n\n"
                "是否立即退出当前版本并完成原地升级？"
            )
        ans = QMessageBox.question(
            self,
            "确认升级 WordTeX",
            prompt_msg,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return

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
        if not ok:
            QMessageBox.warning(self, "启动升级失败", msg)
            if not is_installer_intact(installer_path):
                # Deleted or changed since the download: only a new download can help
                self._downloaded_installer = None
                self._on_update_download_done(False, msg, None)
            return

        self.lbl_update_status.setText(msg)
        self.status_hint.setText("正在启动原地升级程序，WordTeX 将自动重启...")
        self.accept()
        if self._on_quit_for_upgrade_cb is not None:
            QTimer.singleShot(180, self._on_quit_for_upgrade_cb)
