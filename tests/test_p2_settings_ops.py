"""Regression tests for Phase 1 P2 fixes across config, logger, updater, i18n, settings UI, and installer."""

from __future__ import annotations

import json
import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import SimpleNamespace

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QFileDialog, QLabel, QMessageBox, QTableWidgetItem

from wordtex import config, logger, updater
from wordtex.config import (
    DEFAULT_MACROS,
    WordTeXConfig,
    WordTeXUsageStore,
    download_and_install_math_font,
    install_bundled_math_font,
    migrate_config_data,
)
from wordtex.i18n import (
    localize_font_message,
    localize_updater_message,
    localize_word_action_message,
)
from wordtex.ui.settings.theme import SETTINGS_LIGHT_PALETTE
from wordtex.ui.settings_dialog import SettingsDialog
from wordtex.ui.win11_dwm import DARK_PALETTE
from wordtex.updater import ReleaseInfo, UpdateCheckResult

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


# --- Item 1: config.py migrations <5 and <7 ------------------------------------------------------


@pytest.mark.parametrize("old_ver", [5, 6])
def test_v5_v6_migration_does_not_resurrect_deleted_default_macros(tmp_path, old_ver):
    cfg_path = tmp_path / "config.json"
    # User intentionally deleted \aa, \bb, \C, \sr, and kept \myop
    cfg_path.write_text(
        json.dumps(
            {
                "config_version": old_ver,
                "custom_macros": {r"\myop": r"\operatorname{op}", r"\R": r"\mathbb{R}"},
            }
        ),
        encoding="utf-8",
    )
    loaded = WordTeXConfig.load(cfg_path)
    assert loaded.config_version == config.CURRENT_CONFIG_VERSION
    assert loaded.custom_macros[r"\myop"] == r"\operatorname{op}"
    assert loaded.custom_macros[r"\R"] == r"\mathbb{R}"
    for deleted in (r"\aa", r"\bb", r"\C", r"\sr"):
        assert deleted not in loaded.custom_macros
    # Newly introduced v7 blog macros and v8 \lscr are added incrementally
    assert r"\@e" in loaded.custom_macros
    assert r"\:x" in loaded.custom_macros
    assert r"\lscr" in loaded.custom_macros


# --- Item 2: logger.py dynamic path after migration & username redaction -------------------------


def test_logger_follows_config_migration_unless_explicitly_pinned(isolated_user_dirs, tmp_path):
    orig_state = dict(logger._STATE)
    root_log = logging.getLogger("wordtex")
    try:
        logger._STATE.update({"configured": False, "path": None, "explicit_path": False})
        initial_path = logger.configure_logging()
        assert initial_path == WordTeXConfig.data_dir() / logger.LOG_FILENAME

        dest = tmp_path / "migrated_cfg"
        ok, _msg, final_dir = migrate_config_data(dest)
        assert ok is True
        expected = final_dir / logger.LOG_FILENAME
        assert logger.get_log_path() == expected
        handlers = [h for h in root_log.handlers if isinstance(h, RotatingFileHandler)]
        assert handlers and Path(handlers[-1].baseFilename) == expected

        # Explicit path stays pinned even after migration
        pinned = tmp_path / "pinned.log"
        logger.configure_logging(pinned)
        dest2 = tmp_path / "migrated_cfg_2"
        assert migrate_config_data(dest2)[0] is True
        assert logger.get_log_path() == pinned
    finally:
        for h in list(root_log.handlers):
            if isinstance(h, RotatingFileHandler):
                root_log.removeHandler(h)
                try:
                    h.close()
                except OSError:
                    pass
        logger._STATE.clear()
        logger._STATE.update(orig_state)


@pytest.mark.parametrize("username", ["info", "word", "main", "admin", "dev", "user"])
def test_redact_user_preserves_log_tags_and_report_tokens(monkeypatch, username):
    monkeypatch.setenv("USERPROFILE", rf"C:\Users\{username}")
    monkeypatch.setenv("USERNAME", username)
    sample = (
        f"2026-12-24 10:00:00,000 [INFO] wordtex.config: owner={username}\n"
        f"2026-12-24 10:00:01,000 [WARNING] __main__: Active Host: Microsoft Word\n"
        f"File 'C:\\Users\\{username}\\notes.txt' failed\n"
        f"Config Dir: C:\\Users\\{username}\\cfg"
    )
    redacted = logger._redact_user(sample)
    assert "[INFO]" in redacted
    assert "[WARNING]" in redacted
    assert "__main__" in redacted
    assert "Active Host: Microsoft Word" in redacted
    assert "Config Dir: %USERPROFILE%\\cfg" in redacted
    assert "owner=<用户名>" in redacted
    assert f"C:\\Users\\{username}" not in redacted


# --- Item 3: updater.py direct redirect/rejection errors & i18n recursion ------------------------


@pytest.mark.parametrize(
    "exc_factory, expected",
    [
        (lambda: updater._UnsafeRedirectError("下载重定向到了不受信任的地址"), "下载重定向到了不受信任的地址"),
        (lambda: updater._DownloadRejected("服务器返回的内容过大，已停止接收"), "服务器返回的内容过大，已停止接收"),
    ],
)
def test_check_latest_release_surfaces_security_errors_directly(monkeypatch, exc_factory, expected):
    def _boom(*_a, **_kw):
        raise exc_factory()

    monkeypatch.setattr(updater, "_http_get_bytes", _boom)
    res = updater.check_latest_release(current_version="0.3.2")
    assert res.ok is False
    assert res.error == expected
    assert "解析版本信息失败" not in res.error


def test_updater_retry_incomplete_and_nested_messages_localize_cleanly():
    cases = [
        "网络波动，正在重试下载 WordTeX-0.4.0-Setup.exe（第 2/3 次）...",
        "下载的安装包文件不完整（已接收 1024 / 2048 字节）",
        "下载的安装包文件不完整（已接收 1024 / 未知 字节）",
        "下载安装包失败：下载的安装包文件不完整（已接收 512 / 1024 字节）",
        "下载安装包失败：下载重定向到了不受信任的地址",
        "下载更新失败：下载重定向到了不受信任的地址",
    ]
    for msg in cases:
        en = localize_updater_message(msg, "en_US")
        assert en and not _CJK_RE.search(en), f"CJK leaked for {msg!r} -> {en!r}"
    assert "attempt 2/3" in localize_updater_message(cases[0], "en_US")
    assert "unknown bytes" in localize_updater_message(cases[2], "en_US")


# --- Item 4: i18n.py word action & font message localization -------------------------------------


def test_word_action_and_font_message_localization(tmp_path):
    assert localize_word_action_message("已取消转换。", "en_US") == "Conversion cancelled."
    busy_en = localize_word_action_message("未检测到可用的 Word 文档，或 Word 正忙，请稍后重试。", "en_US")
    assert busy_en and not _CJK_RE.search(busy_en)
    assert localize_word_action_message("批量切换字体失败：COM busy", "en_US") == "Failed to switch font: COM busy"
    assert localize_word_action_message("批量切换字体失败: COM busy", "en_US") == "Failed to switch font: COM busy"

    for zh_msg in (
        "内置资源中未包含 Foo Math 字体文件",
        "无法解析当前用户的 LOCALAPPDATA 字体目录",
        "已为当前用户安装 Latin Modern Math（无需重启 Word，立即生效）",
        "已下载并安装 STIX Two Math（无需重启 Word，立即生效）",
        "安装 Foo 失败：disk full",
        "暂无 Unknown Math 的在线下载地址",
        "无法创建字体目录：access denied",
    ):
        en = localize_font_message(zh_msg, "en_US")
        assert en and not _CJK_RE.search(en), f"CJK leaked for {zh_msg!r} -> {en!r}"

    for en_err in (
        "No download URL configured",
        "Untrusted non-HTTPS URL",
        "Redirected to non-HTTPS URL",
        "Invalid OpenType/TrueType font header",
        "Incomplete font download (connection closed early)",
        "Incomplete font download (35000/40000 B)",
        "File too small (100 B)",
        "Font file too large (99999999 B)",
        "Font file exceeds maximum size (33554432 B)",
    ):
        zh = localize_font_message(en_err, "zh_CN")
        assert zh != en_err and _CJK_RE.search(zh), f"Missing zh translation for {en_err!r} -> {zh!r}"

    ok_en, msg_en = install_bundled_math_font("NoSuchFont", dest_fonts_dir=tmp_path, update_registry=False, lang="en_US")
    assert ok_en is False and not _CJK_RE.search(msg_en)
    ok_zh, msg_zh = download_and_install_math_font(
        "Libertinus Math",
        dest_fonts_dir=tmp_path,
        update_registry=False,
        url_overrides=("http://insecure.example/font.otf",),
        lang="zh_CN",
    )
    assert ok_zh is False and "非 HTTPS" in msg_zh


# --- Items 5, 6, 7: Settings UI tests ------------------------------------------------------------


@pytest.fixture
def make_dialog(qapp):
    created = []

    def _make(cfg=None, **kw):
        kw.setdefault("on_save_cb", lambda _c: None)
        kw.setdefault("on_batch_font_cb", lambda _f: (True, "OK", 0))
        kw.setdefault("on_diag_cb", lambda: {"rows": [("引擎", "失败原因", False)]})
        dlg = SettingsDialog(cfg or WordTeXConfig(), **kw)
        created.append(dlg)
        return dlg

    yield _make
    for dlg in created:
        dlg.cancel_background_work()
        dlg.hide()
        dlg.deleteLater()


def test_adopt_existing_config_updates_ui_language(make_dialog, monkeypatch, tmp_path):
    other = tmp_path / "en_cfg"
    other.mkdir()
    WordTeXConfig(language="en_US", theme="dark").save(other / "config.json")
    WordTeXUsageStore(pinned_formulas=["FAV"]).save(other / "usage.json")

    dlg = make_dialog(WordTeXConfig(language="zh_CN", theme="light"), usage_store=WordTeXUsageStore())
    assert dlg.windowTitle() == "WordTeX 设置中心"
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_a: str(other))
    monkeypatch.setattr(QMessageBox, "question", lambda *_a: QMessageBox.Yes)

    dlg._on_migrate_config_dir()
    assert dlg._lang == "en_US"
    assert dlg.windowTitle() == "WordTeX Settings"
    assert dlg.nav_group.button(0).text() == "General && Input"
    assert dlg._dark is True


def test_copy_diag_handles_missing_clipboard_and_resets_error_color(make_dialog, monkeypatch):
    dlg = make_dialog()
    dlg._set_status("! prior error", error=True)
    monkeypatch.setattr(QApplication, "clipboard", lambda: None)
    dlg._on_copy_diag_clicked()
    assert "剪贴板" in dlg._diag_feedback_lbl.text()
    assert dlg._status_is_error is True
    assert dlg._pal.danger_text in dlg.status_hint.styleSheet()

    copied = []
    monkeypatch.setattr(QApplication, "clipboard", lambda: SimpleNamespace(setText=copied.append))
    dlg._on_copy_diag_clicked()
    assert len(copied) == 1
    assert dlg._status_is_error is False
    assert dlg._pal.text_muted in dlg.status_hint.styleSheet()


def test_macros_flag_empty_expansion_and_duplicate_keys(make_dialog):
    dlg = make_dialog(WordTeXConfig(custom_macros={r"\aa": r"\alpha"}))
    # Empty expansion row
    dlg._loading_ui = True
    r1 = dlg.tbl_macros.rowCount()
    dlg.tbl_macros.insertRow(r1)
    dlg.tbl_macros.setItem(r1, 0, QTableWidgetItem(r"\empty"))
    dlg.tbl_macros.setItem(r1, 1, QTableWidgetItem(""))
    # Duplicate key row
    r2 = dlg.tbl_macros.rowCount()
    dlg.tbl_macros.insertRow(r2)
    dlg.tbl_macros.setItem(r2, 0, QTableWidgetItem(r"\aa"))
    dlg.tbl_macros.setItem(r2, 1, QTableWidgetItem(r"\beta"))
    # Completely empty unused row must stay ignored
    r3 = dlg.tbl_macros.rowCount()
    dlg.tbl_macros.insertRow(r3)
    dlg.tbl_macros.setItem(r3, 0, QTableWidgetItem(""))
    dlg.tbl_macros.setItem(r3, 1, QTableWidgetItem(""))
    dlg._loading_ui = False

    probs = dict(dlg._macro_row_problems())
    assert r1 in probs and "空" in probs[r1]
    assert r2 in probs and "重复" in probs[r2]
    assert r3 not in probs

    macros, _cats, err = dlg._collect_table_macros_with_categories()
    assert macros is None and err is not None


def test_update_controller_cancel_guard_retranslate_and_theme_refresh(make_dialog):
    dlg = make_dialog(WordTeXConfig(language="zh_CN", theme="light"))
    rel = ReleaseInfo(
        version="0.9.0",
        tag_name="v0.9.0",
        name="v0.9.0",
        body="notes",
        html_url="https://github.com/QTH1225/WordTeX/releases/tag/v0.9.0",
        published_at="2026-12-23",
        installer_name="WordTeX-0.9.0-Setup.exe",
        installer_url="https://github.com/QTH1225/WordTeX/releases/download/v0.9.0/WordTeX-0.9.0-Setup.exe",
        installer_size=2048,
        sha256_url="https://github.com/QTH1225/WordTeX/releases/download/v0.9.0/SHA256SUMS.txt",
    )
    dlg._set_status("! prior error", error=True)
    dlg._on_update_check_done(
        UpdateCheckResult(ok=True, has_update=True, current_version="0.3.2", release=rel, message="发现新版本 v0.9.0 · 2.0 KB")
    )
    assert dlg._status_is_error is False

    # Active download retranslation + cancel guard
    dlg._update_state = "downloading"
    dlg._cancel_download_flag = False
    dlg._on_update_download_progress(1024, 2048)
    assert "50%" in dlg.lbl_update_status.text()
    dlg._lang = "en_US"
    dlg._retranslate_update_ui()
    assert "50%" in dlg.lbl_update_status.text() and not _CJK_RE.search(dlg.lbl_update_status.text())

    dlg._cancel_download_flag = True
    dlg.lbl_update_status.setText("Cancelling download...")
    dlg._on_update_download_progress(1500, 0)
    dlg._on_update_status_text("正在校验安装包 SHA-256 完整性...")
    assert dlg.lbl_update_status.text() == "Cancelling download..."
    assert dlg.update_progress.maximum() == 100

    # Download failure persists across language toggle
    dlg._cancel_download_flag = False
    dlg._on_update_download_done(False, "下载安装包失败：下载重定向到了不受信任的地址", None)
    assert dlg._update_state == "available"
    assert dlg._update_status_role == "danger"
    dlg._lang = "zh_CN"
    dlg._retranslate_update_ui()
    assert "不受信任的地址" in dlg.lbl_update_status.text()
    dlg._lang = "en_US"
    dlg._retranslate_update_ui()
    assert "untrusted host" in dlg.lbl_update_status.text().lower()

    # Theme toggle refreshes all 5 inline-colored labels + failing diag rows
    dlg._set_status("! still error", error=True)
    dlg._apply_settings_theme(True)
    assert DARK_PALETTE.text_primary in dlg.batch_result_lbl.styleSheet()
    assert DARK_PALETTE.text_primary in dlg.convert_result_lbl.styleSheet()
    assert DARK_PALETTE.text_primary in dlg.export_result_lbl.styleSheet()
    assert DARK_PALETTE.danger_text in dlg.lbl_update_status.styleSheet()
    assert DARK_PALETTE.danger_text in dlg.status_hint.styleSheet()
    diag_labels = [
        w for i in range(dlg._diag_rows_box.count())
        for w in dlg._diag_rows_box.itemAt(i).widget().findChildren(QLabel)
    ]
    assert any(DARK_PALETTE.danger_text in lbl.styleSheet() for lbl in diag_labels)

    dlg._apply_settings_theme(False)
    assert SETTINGS_LIGHT_PALETTE.danger_text in dlg.lbl_update_status.styleSheet()


# --- Items 8, 9, 10: Installer & Launcher invariants ---------------------------------------------


def test_installer_and_launcher_p2_invariants():
    setup_cs = (REPO / "installer" / "Setup.cs").read_text(encoding="utf-8")
    m_reg = re.search(r"if\s*\(registered\)\s*\{([^}]+(?:\{[^}]*\}[^}]*)*)\}", setup_cs)
    assert m_reg and "DeleteStateFiles(StateDir())" in m_reg.group(1)
    assert setup_cs.count("DeleteStateFiles(StateDir())") == 1
    assert 'OpenSilentLog(Path.Combine(SetupCore.StateDir(), "setup.log"), true)' in setup_cs

    launcher_cs = (REPO / "installer" / "Launcher.cs").read_text(encoding="utf-8")
    assert "ResolveConfigDir" in launcher_cs
    assert '"data_location.json"' in launcher_cs
    assert "ParsePython3Minor" in launcher_cs
    assert "minor < 10" in launcher_cs
    assert "b.Item1.CompareTo(a.Item1)" in launcher_cs
    assert "if (tags == null) continue;" in launcher_cs
    assert 'config\\wordtex.log' not in launcher_cs

    install_ps1 = (REPO / "scripts" / "install.ps1").read_text(encoding="utf-8")
    assert "AddFontResourceW" in install_ps1
    assert "SendMessageTimeout" in install_ps1
    assert "0x001D" in install_ps1
    assert "if (-not (Test-Path -LiteralPath $regFonts)) { New-Item -Path $regFonts -Force" in install_ps1
    assert re.search(r"if \(\$registered\)\s*\{(?:[^{}]|\{[^{}]*\})*DeleteStateFiles", install_ps1)
    assert install_ps1.count("DeleteStateFiles") == 1
