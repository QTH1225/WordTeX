"""Tests for Phase 2 UX polish across font download, settings themes, macros, diagnostics, updater, and installers."""

from __future__ import annotations

import io
import json
import re
import threading
import time
from pathlib import Path

import pytest
from PyQt5.QtWidgets import QApplication, QMessageBox, QTableWidgetItem

from wordtex import config, logger
from wordtex.config import WordTeXConfig, download_and_install_math_font
from wordtex.i18n import localize_config_message
from wordtex.ui.settings.theme import SETTINGS_LIGHT_PALETTE
from wordtex.ui.settings_dialog import SettingsDialog
from wordtex.ui.win11_dwm import DARK_PALETTE
from wordtex.updater import ReleaseInfo

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def make_dialog(qapp):
    created = []

    def _make(cfg=None, **kw):
        kw.setdefault("on_save_cb", lambda _c: None)
        kw.setdefault("on_batch_font_cb", lambda _f: (True, "OK", 0))
        kw.setdefault("on_diag_cb", lambda: {"rows": [("引擎", "就绪", True)]})
        dlg = SettingsDialog(cfg or WordTeXConfig(), **kw)
        created.append(dlg)
        return dlg

    yield _make
    for dlg in created:
        dlg.cancel_background_work()
        dlg.hide()
        dlg.deleteLater()


def _wait_until(cond, qapp, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not cond() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    assert cond()


# --- Tasks 1 & 2: font download cancel/lang/refresh/notify ---------------------------------------


def test_download_math_font_respects_cancel_event(tmp_path, monkeypatch):
    cancel_ev = threading.Event()
    registered = []
    monkeypatch.setattr(
        config,
        "_register_per_user_font_file",
        lambda dst, _reg, update_registry=True: registered.append(dst),
    )

    class _CancelMidStream:
        headers = {"Content-Length": "100000"}
        length = 0

        def __init__(self) -> None:
            self.calls = 0

        def geturl(self) -> str:
            return "https://mirror.example.org/font.otf"

        def read(self, _n: int = -1) -> bytes:
            self.calls += 1
            if self.calls == 2:
                cancel_ev.set()
            return b"OTTO" + b"\x00" * 32764

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            pass

    monkeypatch.setattr(config, "_open_https_url", lambda _req, timeout: _CancelMidStream())
    ok, msg = download_and_install_math_font(
        "Libertinus Math",
        dest_fonts_dir=tmp_path,
        update_registry=False,
        url_overrides=("https://mirror.example.org/font.otf",),
        lang="zh_CN",
        cancel_event=cancel_ev,
    )
    assert ok is False
    assert "取消" in msg
    assert registered == []
    assert not list(tmp_path.glob(".*.part"))
    assert not (tmp_path / config.DOWNLOADABLE_MATH_FONTS["Libertinus Math"][0]).exists()


def test_typography_font_download_passes_lang_supports_cancel_and_refresh(make_dialog, qapp, monkeypatch):
    import wordtex.ui.settings.typography_page as tp
    import wordtex.preview_renderer as pr

    seen_calls = []
    release = threading.Event()

    def _fake_download(fname, progress_cb=None, lang=None, cancel_event=None, **_kw):
        seen_calls.append((fname, lang, cancel_event is not None))
        if progress_cb:
            progress_cb(50, 100)
        release.wait(1.0)
        if cancel_event is not None and cancel_event.is_set():
            return False, "Font download cancelled"
        return False, "Untrusted non-HTTPS URL"

    monkeypatch.setattr(tp, "download_and_install_math_font", _fake_download)
    monkeypatch.setattr(tp, "bundled_font_path", lambda _name: None)
    monkeypatch.setattr(tp, "can_download_math_font", lambda _name: True)

    invalidated = []
    monkeypatch.setattr(pr, "invalidate_preview_font_cache", lambda: invalidated.append(True))

    notes = []
    dlg = make_dialog(
        WordTeXConfig(language="en_US", math_font="Libertinus Math"),
        on_notify_cb=lambda title, body: notes.append((title, body)),
    )
    dlg._installed_math_fonts.discard("Libertinus Math")
    dlg.cmb_font.setEditText("Libertinus Math")
    dlg._update_font_preview_strip("Libertinus Math")

    # Refresh button invalidates preview font cache and refreshes status
    dlg.btn_refresh_fonts.click()
    assert invalidated == [True]
    assert "refreshed" in dlg.status_hint.text().lower()

    # Start & cancel active download
    dlg._on_click_install_bundled_font()
    assert dlg.font_dl_bar.isVisible() or not dlg.font_dl_bar.isHidden()
    assert seen_calls == [] or seen_calls[0][1] == "en_US"
    dlg.btn_cancel_font_dl.click()
    release.set()
    _wait_until(lambda: not dlg._font_downloading_name, qapp)
    assert seen_calls[0][1] == "en_US" and seen_calls[0][2] is True
    assert dlg.font_dl_bar.isHidden()
    assert "cancel" in dlg.status_hint.text().lower()
    assert notes == []

    # Minimized/dismissed failure sends non-modal notify with localized message
    release.clear()
    dlg.show()
    dlg.reject()
    dlg._on_click_install_bundled_font()
    release.set()
    _wait_until(lambda: not dlg._font_downloading_name, qapp)
    assert len(notes) == 1 and not _CJK_RE.search(notes[0][1])
    assert "https" in notes[0][1].lower()


def test_typography_bundled_font_install_passes_lang(make_dialog, monkeypatch):
    import wordtex.ui.settings.typography_page as tp

    got = []
    monkeypatch.setattr(tp, "bundled_font_path", lambda _name: Path(__file__))
    monkeypatch.setattr(tp, "install_bundled_math_font", lambda fname, lang=None: (got.append((fname, lang)), (False, "Bundled resources do not include font."))[1])
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warned.append(a[2]))

    dlg = make_dialog(WordTeXConfig(language="en_US", math_font="Latin Modern Math"))
    dlg._on_click_install_bundled_font()
    assert got == [("Latin Modern Math", "en_US")]
    assert warned == ["Bundled resources do not include font."]


# --- Tasks 3 & 4: theme helper, deferred +Add, highlight, load_warning banner, enriched report ---


def test_centralized_label_color_helper_tracks_theme_changes(make_dialog):
    dlg = make_dialog(WordTeXConfig(theme="light"))
    dlg._set_label_color(dlg.batch_result_lbl, "danger")
    assert SETTINGS_LIGHT_PALETTE.danger_text in dlg.batch_result_lbl.styleSheet()
    dlg._apply_settings_theme(True)
    assert DARK_PALETTE.danger_text in dlg.batch_result_lbl.styleSheet()
    dlg._apply_settings_theme(False)
    assert SETTINGS_LIGHT_PALETTE.danger_text in dlg.batch_result_lbl.styleSheet()


def test_add_macro_row_defers_persist_and_highlights_problems_inline(make_dialog):
    saved = []
    dlg = make_dialog(WordTeXConfig(custom_macros={r"\aa": r"\alpha"}), on_save_cb=lambda c: saved.append(dict(c.custom_macros)))
    before_rows = dlg.tbl_macros.rowCount()
    dlg._add_macro_row()
    dlg._add_macro_row()
    assert dlg.tbl_macros.rowCount() == before_rows + 2
    assert dlg.tbl_macros.item(before_rows, 0).text() == ""
    assert saved == []
    assert dlg._macro_row_problems() == []

    # Duplicate command gets highlighted inline on both columns
    dlg.tbl_macros.item(before_rows, 0).setText(r"\aa")
    assert dlg._macro_row_problems()
    assert dlg.tbl_macros.item(before_rows, 0).toolTip()
    assert dlg.tbl_macros.item(before_rows, 0).background().color().isValid()
    assert dlg.tbl_macros.item(before_rows, 1).background().color().isValid()


@pytest.mark.parametrize("lang, hint", [("zh_CN", "宏名"), ("en_US", "name")])
def test_missing_macro_name_keeps_saved_table(make_dialog, lang, hint):
    original = {r"\aa": r"\alpha"}
    cfg = WordTeXConfig(language=lang, custom_macros=dict(original))
    dlg = make_dialog(cfg)
    dlg.tbl_macros.item(0, 0).setText("")
    assert cfg.custom_macros == original
    assert WordTeXConfig.load().custom_macros == original
    assert hint in dlg.tbl_macros.item(0, 0).toolTip()
    assert dlg._collect_table_macros_with_categories()[0] is None

    dlg.tbl_macros.item(0, 0).setText(r"\aa")
    dlg._add_macro_row()
    assert not dlg._macro_row_problems()
    dlg.tbl_macros.item(1, 1).setText(r"\beta")
    assert hint in dict(dlg._macro_row_problems())[1]
    dlg.tbl_macros.item(1, 0).setText(r"\bb")
    assert not dlg._macro_row_problems()
    assert cfg.custom_macros == {**original, r"\bb": r"\beta"}


def test_diagnostics_warning_banner_and_enriched_report(make_dialog, monkeypatch):
    warn_zh = "自定义配置目录不可写：C:\\Users\\info\\cfg。可以读取现有配置，但更改无法保存。"
    assert not _CJK_RE.search(localize_config_message(warn_zh, "en_US"))

    monkeypatch.setattr(WordTeXConfig, "load_warning", classmethod(lambda _cls: warn_zh))
    dlg = make_dialog(WordTeXConfig(language="en_US", trigger_mode="dollar", edit_hotkey="Ctrl+;"))
    assert not dlg.lbl_cfg_warning.isHidden()
    assert "read-only" in dlg.lbl_cfg_warning.text().lower()
    assert not _CJK_RE.search(dlg.lbl_cfg_warning.text())

    monkeypatch.setenv("USERPROFILE", r"C:\Users\info")
    monkeypatch.setenv("USERNAME", "info")
    report = logger.format_diagnostic_report(
        {
            "host_name": "Microsoft Word",
            "xsl_ok": True,
            "uipi_ok": False,
            "self_elevated": False,
            "word_elevated": True,
            "rows": [("UIPI", "Mismatch", False)],
        },
        math_font="Latin Modern Math",
        config_dir=Path(r"C:\Users\info\cfg"),
        config=dlg.config,
    )
    for field in (
        "Edition:",
        "App Root:",
        "Config Dir: %USERPROFILE%\\cfg",
        "Config Warning:",
        "Language: en_US",
        "Trigger Mode: dollar",
        "Edit Hotkey: Ctrl+;",
        "Self Elevated: False",
        "Word Elevated: True",
    ):
        assert field in report, f"Missing {field!r} in:\n{report}"
    assert "C:\\Users\\info" not in report


# --- Task 5: waiting verified-installer badge ----------------------------------------------------


def test_declining_verified_installer_shows_waiting_badge(make_dialog, monkeypatch, tmp_path):
    inst = tmp_path / "WordTeX-0.9.0-Setup.exe"
    inst.write_bytes(b"MZ" + b"\x00" * 1024)
    monkeypatch.setattr(QMessageBox, "question", lambda *_a: QMessageBox.No)
    monkeypatch.setattr("wordtex.ui.settings.update_controller.is_installer_intact", lambda _p: True)

    dlg = make_dialog(WordTeXConfig(language="zh_CN"))
    dlg._latest_release = ReleaseInfo(
        version="0.9.0",
        tag_name="v0.9.0",
        name="v0.9.0",
        body="",
        html_url="https://github.com/QTH1225/WordTeX/releases/tag/v0.9.0",
        published_at="2026-12-23",
    )
    dlg._update_state = "ready"
    dlg._confirm_and_launch_upgrade(inst)
    assert dlg._waiting_installer_declined is True
    assert dlg.btn_update_action.text() == "继续安装升级 •"
    assert dlg._has_update_badge is True
    assert "等待确认" in dlg.lbl_update_status.text()

    dlg._lang = "en_US"
    dlg._retranslate_update_ui()
    assert dlg.btn_update_action.text() == "Install Ready •"
    assert not _CJK_RE.search(dlg.lbl_update_status.text())


# --- Tasks 6 & 7: installer & smoke_installer.ps1 static invariants ------------------------------


def test_phase2_installer_and_smoke_script_invariants():
    launcher_cs = (REPO / "installer" / "Launcher.cs").read_text(encoding="utf-8")
    m_log = re.search(r"bool cfgUsable = false;\s*try\s*\{[^}]*Path\.GetFullPath\(cfgDir\)", launcher_cs)
    assert m_log is not None

    setup_cs = (REPO / "installer" / "Setup.cs").read_text(encoding="utf-8")
    assert "ClassifyTarget(chosen) == InstallTargetKind.ExistingWordTeX" in setup_cs
    assert 'pipPsi.EnvironmentVariables["PYTHONUTF8"] = "1";' in setup_cs
    assert "StandardErrorEncoding = new UTF8Encoding(false)" in setup_cs
    m_uninst = re.search(r"private async void BeginUninstall\(\)(.*?)private void LaunchInstalledWordTeX", setup_cs, re.S)
    assert m_uninst and '_btnProgCopy.Text = "复制日志";' in m_uninst.group(1)

    smoke_ps1 = (REPO / "scripts" / "smoke_installer.ps1").read_text(encoding="utf-8")
    assert "data_location.json" in smoke_ps1
    assert "keep-external" in smoke_ps1
    assert "WordTeX Secondary Copy" in smoke_ps1
    assert "update_state.json" in smoke_ps1
