"""Unit tests for WordTeX's zero-dependency updater and the dedicated About & Update Settings page."""

from __future__ import annotations

from importlib import import_module
import json
import os
import sys
import time
import urllib.error
from pathlib import Path

from PyQt5.QtWidgets import QApplication, QMessageBox

os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
os.environ.setdefault("QT_SCALE_FACTOR_ROUNDING_POLICY", "PassThrough")
_app = QApplication.instance() or QApplication(sys.argv)

from wordtex.config import WordTeXConfig
from wordtex.ui.settings_dialog import LicenseViewerDialog, SettingsDialog
from wordtex.updater import (
    ReleaseInfo,
    UpdateCheckResult,
    check_latest_release,
    is_newer_version,
    parse_semver,
    parse_sha256_sums,
    read_license_document,
    select_release_assets,
)


def test_semver_and_asset_selection():
    assert parse_semver("v0.3.0") == (0, 3, 0)
    assert parse_semver("1.12.3-rc1") == (1, 12, 3)
    assert is_newer_version("v0.3.1", "0.3.0") is True
    assert is_newer_version("0.10.0", "0.9.9") is True
    assert is_newer_version("0.3.0", "0.3.0") is False
    assert is_newer_version("0.2.9", "0.3.0") is False
    assert is_newer_version("0.4.0", "0.4.0-rc1") is True
    assert is_newer_version("0.4.0-rc1", "0.4.0") is False

    assets = [
        {
            "name": "WordTeX-0.4.0-windows.zip",
            "browser_download_url": "https://example.com/WordTeX-0.4.0-windows.zip",
            "size": 12345,
        },
        {
            "name": "WordTeX-0.4.0-Setup.exe",
            "browser_download_url": "https://example.com/WordTeX-0.4.0-Setup.exe",
            "size": 23456,
        },
        {
            "name": "WordTeX-0.4.0-Standalone-Setup.exe",
            "browser_download_url": "https://example.com/WordTeX-0.4.0-Standalone-Setup.exe",
            "size": 999999,
        },
        {
            "name": "SHA256SUMS.txt",
            "browser_download_url": "https://example.com/SHA256SUMS.txt",
            "size": 200,
        },
    ]
    std, sha_url = select_release_assets(assets, prefer_standalone=False)
    assert std is not None and std["name"] == "WordTeX-0.4.0-Setup.exe"
    assert sha_url.endswith("/SHA256SUMS.txt")

    standalone, _ = select_release_assets(assets, prefer_standalone=True)
    assert standalone is not None and standalone["name"] == "WordTeX-0.4.0-Standalone-Setup.exe"

    fake_hash = "a" * 64
    sums = f"{fake_hash}  WordTeX-0.4.0-Setup.exe\n{'b' * 64} *WordTeX-0.4.0-windows.zip\n"
    assert parse_sha256_sums(sums, "WordTeX-0.4.0-Setup.exe") == fake_hash
    assert parse_sha256_sums(sums, "missing.exe") is None


def test_check_latest_release_handles_update_uptodate_and_404(monkeypatch):
    upd = import_module("wordtex.updater")

    payload = {
        "tag_name": "v0.4.0",
        "name": "WordTeX v0.4.0",
        "body": "- 新增设置中心在线升级\n- 优化公式排版",
        "html_url": "https://github.com/QTH1225/WordTeX/releases/tag/v0.4.0",
        "published_at": "2026-12-20T08:00:00Z",
        "assets": [
            {
                "name": "WordTeX-0.4.0-Setup.exe",
                "browser_download_url": "https://github.com/QTH1225/WordTeX/releases/download/v0.4.0/WordTeX-0.4.0-Setup.exe",
                "size": 2_400_000,
            },
            {
                "name": "SHA256SUMS.txt",
                "browser_download_url": "https://github.com/QTH1225/WordTeX/releases/download/v0.4.0/SHA256SUMS.txt",
                "size": 180,
            },
        ],
    }

    monkeypatch.setattr(upd, "_http_get_bytes", lambda *a, **kw: json.dumps(payload).encode("utf-8"))
    res_new = check_latest_release(current_version="0.3.0", prefer_standalone=False)
    assert res_new.ok and res_new.has_update
    assert res_new.release is not None and res_new.release.version == "0.4.0"
    assert res_new.release.published_at == "2026-12-20"
    assert res_new.release.installer_name == "WordTeX-0.4.0-Setup.exe"

    res_same = check_latest_release(current_version="0.4.0", prefer_standalone=False)
    assert res_same.ok and not res_same.has_update

    def _raise_404(*_a, **_kw):
        raise urllib.error.HTTPError("https://api.github.com", 404, "Not Found", None, None)

    monkeypatch.setattr(upd, "_http_get_bytes", _raise_404)
    res_404 = check_latest_release(current_version="0.3.0")
    assert not res_404.ok and "尚未发布" in res_404.error


def test_settings_about_page_and_in_app_upgrade_flow(tmp_path, monkeypatch):
    fake_rel = ReleaseInfo(
        version="0.4.0",
        tag_name="v0.4.0",
        name="WordTeX v0.4.0",
        body="• 新增关于与更新独立栏目\n• 支持一键原地升级",
        html_url="https://github.com/QTH1225/WordTeX/releases/tag/v0.4.0",
        published_at="2026-12-20",
        installer_name="WordTeX-0.4.0-Setup.exe",
        installer_url="https://example.com/WordTeX-0.4.0-Setup.exe",
        installer_size=1024 * 1024,
    )
    fake_exe = tmp_path / "WordTeX-0.4.0-Setup.exe"
    fake_exe.write_bytes(b"MZ" + b"\x00" * 2048)

    launched = []
    quit_called = []

    def _mock_check() -> UpdateCheckResult:
        return UpdateCheckResult(
            ok=True,
            has_update=True,
            current_version="0.3.0",
            release=fake_rel,
            message="发现新版本 v0.4.0 · 1.0 MB",
        )

    def _mock_dl(_rel, prog_cb, status_cb, _cancel):
        if status_cb:
            status_cb("正在校验安装包 SHA-256 完整性...")
        if prog_cb:
            prog_cb(512 * 1024, 1024 * 1024)
            prog_cb(1024 * 1024, 1024 * 1024)
        return True, "已下载并验证 WordTeX-0.4.0-Setup.exe", fake_exe

    def _mock_launch(exe_path: Path, target_dir: Path, keep_auto: bool):
        launched.append((exe_path, target_dir, keep_auto))
        return True, "正在升级..."

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.Yes)

    cfg = WordTeXConfig(theme="light", popup_skin="mono_light")
    dlg = SettingsDialog(
        config=cfg,
        on_save_cb=lambda _c: None,
        on_batch_font_cb=lambda _f: (True, "OK", 0),
        on_check_update_cb=_mock_check,
        on_download_update_cb=_mock_dl,
        on_launch_upgrade_cb=_mock_launch,
        on_quit_for_upgrade_cb=lambda: quit_called.append(True),
        auto_persist=False,
    )
    assert dlg.pages.count() == 5
    assert dlg.nav_group.button(3).text() == "快捷键与诊断"
    assert dlg.nav_group.button(4).text() == "关于与更新"

    dlg.nav_group.button(4).click()
    assert dlg.pages.currentIndex() == 4
    assert dlg.btn_update_action.text() == "检查更新"

    # Trigger async check
    dlg.btn_update_action.click()
    deadline = time.monotonic() + 2.0
    while dlg._update_state == "checking" and time.monotonic() < deadline:
        _app.processEvents()
        time.sleep(0.01)
    assert dlg._update_state == "available"
    assert dlg.btn_update_action.text() == "立即下载升级"
    assert not dlg.update_notes_box.isHidden()
    assert "一键原地升级" in dlg.update_notes_box.toPlainText()

    # Trigger async download -> auto-confirm -> launch upgrade + quit handoff
    dlg.btn_update_action.click()
    deadline = time.monotonic() + 2.0
    while not launched and time.monotonic() < deadline:
        _app.processEvents()
        time.sleep(0.01)
    assert len(launched) == 1 and launched[0][0] == fake_exe

    # Verify verbatim GPL-3.0 & bundled font license readable in viewer dialog
    gpl_txt = read_license_document("LICENSE")
    assert "GNU GENERAL PUBLIC LICENSE" in gpl_txt and "Version 3" in gpl_txt
    font_txt = read_license_document("FONT-LICENSE.txt")
    assert "Latin Modern Math" in font_txt
    viewer = LicenseViewerDialog("GPL-3.0", gpl_txt, pal=dlg._pal, dark=False, parent=dlg)
    assert viewer.windowTitle() == "GPL-3.0"
    viewer.close()
    dlg.close()


def test_download_update_installer_sha256_fail_closed_and_host_check(tmp_path, monkeypatch):
    import hashlib
    import io
    from wordtex.updater import download_update_installer

    upd = import_module("wordtex.updater")
    payload_bytes = b"MZ" + b"X" * 2048
    good_sha = hashlib.sha256(payload_bytes).hexdigest()

    class _FakeResp(io.BytesIO):
        def __init__(self, data: bytes, final_url: str) -> None:
            super().__init__(data)
            self._url = final_url
            self.headers = {"Content-Length": str(len(data))}

        def geturl(self) -> str:
            return self._url

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            self.close()

    def _make_rel(url: str, sha_url: str = "") -> ReleaseInfo:
        return ReleaseInfo(
            version="0.4.0",
            tag_name="v0.4.0",
            name="WordTeX v0.4.0",
            body="",
            html_url="https://github.com/QTH1225/WordTeX/releases/tag/v0.4.0",
            published_at="2026-12-20",
            installer_name="WordTeX-0.4.0-Setup.exe",
            installer_url=url,
            installer_size=len(payload_bytes),
            sha256_url=sha_url,
        )

    gh_exe = "https://github.com/QTH1225/WordTeX/releases/download/v0.4.0/WordTeX-0.4.0-Setup.exe"
    gh_sha = "https://github.com/QTH1225/WordTeX/releases/download/v0.4.0/SHA256SUMS.txt"

    # 1. Untrusted host rejected
    ok_host, msg_host, p_host = download_update_installer(
        _make_rel("https://evil.example.com/setup.exe"), dest_dir=tmp_path / "h"
    )
    assert not ok_host and p_host is None and "受信任" in msg_host

    monkeypatch.setattr(
        upd.urllib.request,
        "urlopen",
        lambda *_a, **_kw: _FakeResp(payload_bytes, gh_exe),
    )

    # 2. Missing SHA256SUMS.txt URL succeeds but MUST NOT falsely claim verified
    ok_nosha, msg_nosha, p_nosha = download_update_installer(
        _make_rel(gh_exe, ""), dest_dir=tmp_path / "nosha"
    )
    assert ok_nosha and p_nosha is not None and p_nosha.exists()
    assert "未附带 SHA-256 校验文件" in msg_nosha

    # 3. SHA256SUMS.txt fetch failure fails closed
    def _fail_sums(*_a, **_kw):
        raise OSError("network timeout")

    monkeypatch.setattr(upd, "_http_get_bytes", _fail_sums)
    ok_fail, msg_fail, p_fail = download_update_installer(
        _make_rel(gh_exe, gh_sha), dest_dir=tmp_path / "fail"
    )
    assert not ok_fail and p_fail is None and "无法获取 SHA-256" in msg_fail

    # 4. SHA256SUMS.txt missing target filename fails closed
    monkeypatch.setattr(upd, "_http_get_bytes", lambda *_a, **_kw: (good_sha + "  other.exe\n").encode("utf-8"))
    ok_miss, msg_miss, p_miss = download_update_installer(
        _make_rel(gh_exe, gh_sha), dest_dir=tmp_path / "miss"
    )
    assert not ok_miss and p_miss is None and "未找到该安装包记录" in msg_miss

    # 5. Hash mismatch fails closed
    monkeypatch.setattr(upd, "_http_get_bytes", lambda *_a, **_kw: ("0" * 64 + "  WordTeX-0.4.0-Setup.exe\n").encode("utf-8"))
    ok_bad, msg_bad, p_bad = download_update_installer(
        _make_rel(gh_exe, gh_sha), dest_dir=tmp_path / "bad"
    )
    assert not ok_bad and p_bad is None and "校验未通过" in msg_bad

    # 6. Matching SHA-256 succeeds and explicitly confirms verification
    monkeypatch.setattr(upd, "_http_get_bytes", lambda *_a, **_kw: (good_sha + "  WordTeX-0.4.0-Setup.exe\n").encode("utf-8"))
    ok_ok, msg_ok, p_ok = download_update_installer(
        _make_rel(gh_exe, gh_sha), dest_dir=tmp_path / "ok"
    )
    assert ok_ok and p_ok is not None and p_ok.exists()
    assert "通过 SHA-256 校验" in msg_ok

    # 7. Draft release rejected and untrusted html_url sanitized
    monkeypatch.setattr(
        upd,
        "_http_get_bytes",
        lambda *_a, **_kw: json.dumps({"tag_name": "v0.9.0", "draft": True}).encode("utf-8"),
    )
    res_draft = check_latest_release(current_version="0.3.0")
    assert not res_draft.ok

    monkeypatch.setattr(
        upd,
        "_http_get_bytes",
        lambda *_a, **_kw: json.dumps({
            "tag_name": "v0.5.0",
            "html_url": "javascript:alert(1)",
            "assets": [],
        }).encode("utf-8"),
    )
    res_san = check_latest_release(current_version="0.3.0")
    assert res_san.ok and res_san.release is not None
    assert res_san.release.html_url.startswith("https://github.com/")


def test_passive_update_notification_dedup_and_ui_badges(monkeypatch):
    from PyQt5.QtWidgets import QApplication
    from wordtex.config import WordTeXConfig
    from wordtex.ui.settings_dialog import SettingsDialog
    from wordtex.ui.tray_app import WordTeXTrayApp
    from wordtex.ui.tray_flyout import TrayFlyoutMenu

    app = QApplication.instance() or QApplication([])
    cfg = WordTeXConfig(theme="dark", auto_check_updates=True)

    # 1. TrayFlyoutMenu subtle dot + version hint
    flyout = TrayFlyoutMenu(cfg)
    flyout.set_update_available("0.3.2")
    assert flyout.row_settings.shortcut_hint == "v0.3.2"
    assert flyout.row_settings._badge_dot is True
    flyout.set_update_available("")
    assert flyout.row_settings.shortcut_hint == ""
    assert flyout.row_settings._badge_dot is False
    flyout.close()

    # 2. SettingsDialog pre-loads pending update & exposes auto-update toggle
    dlg = SettingsDialog(
        config=cfg,
        on_save_cb=lambda _c: None,
        on_batch_font_cb=lambda _f: (True, "OK", 0),
        auto_persist=False,
    )
    rel = ReleaseInfo(
        version="0.3.2",
        tag_name="v0.3.2",
        name="WordTeX v0.3.2",
        body="- 后台静默更新检查",
        html_url="https://github.com/QTH1225/WordTeX/releases/tag/v0.3.2",
        published_at="2026-12-21",
        installer_name="WordTeX-0.3.2-Setup.exe",
        installer_url="https://github.com/QTH1225/WordTeX/releases/download/v0.3.2/WordTeX-0.3.2-Setup.exe",
        installer_size=70000000,
        sha256_url="https://github.com/QTH1225/WordTeX/releases/download/v0.3.2/SHA256SUMS.txt",
    )
    upd_res = UpdateCheckResult(ok=True, has_update=True, current_version="0.3.1", release=rel, message="发现新版本 v0.3.2")
    assert dlg.sw_auto_update.isChecked() is True
    dlg.select_page(4)
    dlg.apply_pending_update(upd_res)
    assert dlg.pages.currentIndex() == 4
    assert dlg.nav_group.button(4).text() == "关于与更新  •"
    assert dlg.btn_update_action.text() == "立即下载升级"
    dlg.sw_auto_update.setChecked(False)
    assert dlg.config.auto_check_updates is False
    dlg.close()

    # 3. Single toast notification per version (no nagging repeat)
    toasts = []
    ctrl = WordTeXTrayApp(app)
    ctrl.config = WordTeXConfig(theme="dark", auto_check_updates=True)
    monkeypatch.setattr(ctrl.config, "save", lambda *a, **kw: None)
    monkeypatch.setattr(ctrl.tray, "showMessage", lambda title, msg, *_a: toasts.append((title, msg)))
    ctrl._on_silent_update_check_done(upd_res)
    ctrl._on_silent_update_check_done(upd_res)
    assert len(toasts) == 1
    assert "v0.3.2" in toasts[0][0]
    assert ctrl._toast_opens_about is True
    ctrl.tray.hide()
