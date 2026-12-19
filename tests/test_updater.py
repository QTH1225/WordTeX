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
