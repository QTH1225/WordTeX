"""Tests for WordTeX internationalization (default zh_CN + live en_US switching)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QLabel, QPushButton

from wordtex import __version__
from wordtex.config import MACRO_CATEGORIES, WordTeXConfig, WordTeXUsageStore
from wordtex.i18n import (
    DEFAULT_LANGUAGE,
    STRINGS,
    SUPPORTED_LANGUAGES,
    concise_completion_detail,
    localize_config_message,
    localize_diag_rows,
    localize_preview_error,
    localize_updater_message,
    localize_word_action_message,
    macro_category_label,
    normalize_language,
    tr,
)
from wordtex.latex_catalog import BUILTIN_ITEMS, build_catalog, synthesize_dynamic_completions
from wordtex.omml_engine import _L2M_ERROR_MESSAGES, _MSG_INCOMPLETE, _MSG_STRAY_AMP, _MSG_TOO_DEEP
from wordtex.ui.floating_window import WordTeXPopup
from wordtex.ui.settings_dialog import SettingsDialog
from wordtex.updater import ReleaseInfo, UpdateCheckResult
from wordtex.word_bridge import EditSessionContext

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_FMT_FIELD_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_default_language_and_normalize():
    assert DEFAULT_LANGUAGE == "zh_CN"
    assert WordTeXConfig().language == "zh_CN"
    assert dict(SUPPORTED_LANGUAGES) == {"zh_CN": "简体中文", "en_US": "English"}
    assert normalize_language(None) == "zh_CN"
    assert normalize_language("") == "zh_CN"
    assert normalize_language("zh") == "zh_CN"
    assert normalize_language("zh-CN") == "zh_CN"
    assert normalize_language("zh_Hans") == "zh_CN"
    assert normalize_language("en") == "en_US"
    assert normalize_language("en-US") == "en_US"
    assert normalize_language("en_GB") == "en_US"
    assert normalize_language("English") == "en_US"
    assert normalize_language("fr_FR") == "zh_CN"


def test_translation_key_and_placeholder_parity():
    zh_keys = set(STRINGS["zh_CN"].keys())
    en_keys = set(STRINGS["en_US"].keys())
    assert zh_keys == en_keys, f"Mismatch: zh_only={zh_keys - en_keys}, en_only={en_keys - zh_keys}"
    literal_brace_keys = {"diag.shortcut.5"}  # contains literal `\frac{sel}{□}`
    for key in sorted(zh_keys):
        if key in literal_brace_keys:
            continue
        zh_fields = set(_FMT_FIELD_RE.findall(STRINGS["zh_CN"][key]))
        en_fields = set(_FMT_FIELD_RE.findall(STRINGS["en_US"][key]))
        assert zh_fields == en_fields, f"Placeholder mismatch for {key}: {zh_fields} vs {en_fields}"
    assert tr("missing.key.xyz", "en_US") == "missing.key.xyz"


def test_config_language_persistence_and_backward_compat(tmp_path: Path):
    cfg_path = tmp_path / "config.json"
    # Legacy config without language defaults to zh_CN
    legacy = {"config_version": 8, "trigger_mode": "backslash", "theme": "light"}
    cfg_path.write_text(json.dumps(legacy), encoding="utf-8")
    loaded = WordTeXConfig.load(cfg_path)
    assert loaded.language == "zh_CN"

    # Persist en_US and reload
    loaded.language = "en_US"
    loaded.save(cfg_path)
    reloaded = WordTeXConfig.load(cfg_path)
    assert reloaded.language == "en_US"

    # Invalid non-string language falls back safely to zh_CN
    bad = json.loads(cfg_path.read_text(encoding="utf-8"))
    bad["language"] = 42
    cfg_path.write_text(json.dumps(bad), encoding="utf-8")
    recovered = WordTeXConfig.load(cfg_path)
    assert recovered.language == "zh_CN"


def test_completion_detail_english_has_no_cjk():
    for item in BUILTIN_ITEMS:
        en_desc = concise_completion_detail(item.detail, lang="en_US", action_kind=item.action_kind)
        assert not _CJK_RE.search(en_desc), f"CJK leaked in {item.trigger}: {item.detail!r} -> {en_desc!r}"

    for needle in ("bmat23", "pmat32", "cases3", "align2", "iden4"):
        for item in synthesize_dynamic_completions(needle):
            en_desc = concise_completion_detail(item.detail, lang="en_US")
            assert not _CJK_RE.search(en_desc), f"CJK leaked in {item.trigger}: {en_desc!r}"

    custom = build_catalog({r"\foo": r"\mathbf{F}"}, {r"\foo": "希腊字母"})
    foo_item = next(it for it in custom if it.trigger == r"\foo")
    en_foo = concise_completion_detail(foo_item.detail, lang="en_US")
    assert en_foo == r"Greek → \mathbf{F}"


def test_preview_diag_and_updater_localization():
    errors = [
        _MSG_INCOMPLETE,
        _MSG_TOO_DEEP,
        _MSG_STRAY_AMP,
        *_L2M_ERROR_MESSAGES.values(),
        r"未知命令 \frax，是否指 \frac？",
        r"未知环境 foo，是否指 bmatrix？",
        r"\SI 缺少花括号参数",
        r"百分号请写成 \%，单独的 % 会注释掉后面的内容",
        "LaTeX 公式内容为空",
        "数组列格式无效，p 后面缺少花括号参数",
        "数组列格式 p{...} 中的内容无法插入 Word，请直接写在单元格里",
        "数组列格式无效，不支持 x，请使用 l、c、r 和 |",
        "数组列数过多，最多 64 列",
        "数组列格式缺少右花括号",
        "公式过长（展开宏后超过 50000 个字符），请拆分后再插入",
        r"公式内不能定义宏（\newcommand），请在设置的宏页面中添加",
    ]
    for err in errors:
        en = localize_preview_error(err, "en_US")
        assert en and not _CJK_RE.search(en), f"CJK leaked in preview error: {err!r} -> {en!r}"
    assert "50000" in localize_preview_error("公式过长（展开宏后超过 50000 个字符），请拆分后再插入", "en_US")
    assert r"\newcommand" in localize_preview_error(
        r"公式内不能定义宏（\newcommand），请在设置的宏页面中添加", "en_US"
    )
    assert "64" in localize_preview_error("数组列数过多，最多 64 列", "en_US")

    rows = [
        ("全局键盘监听钩子 (WH_KEYBOARD_LL)", "运行正常（自动保活已开启）", True),
        ("公式转换引擎 (Word / WPS 通用)", "内置纯 Python 引擎已就绪（无需安装 Office）", True),
        ("Windows 权限隔离匹配 (UIPI)", "权限一致（WPS 文字 通信正常）", True),
        ("当前数学字体 (Latin Modern Math)", "已安装，可直接排版", True),
    ]
    en_rows = localize_diag_rows(rows, "en_US")
    for k, v, ok in en_rows:
        assert ok is True
        assert not _CJK_RE.search(k), f"CJK leaked in diag key: {k!r}"
        assert not _CJK_RE.search(v), f"CJK leaked in diag val: {v!r}"

    for msg in (
        "发现新版本 v0.4.0 · 69.5 MB",
        "当前已是最新版本 (v0.3.2)",
        "已下载并通过 SHA-256 校验：WordTeX-0.4.0-Setup.exe",
        "无法连接到 GitHub 服务器，请检查网络连接或系统代理。",
        "正在校验安装包 SHA-256 完整性...",
        "已取消下载更新。",
        "检查更新失败，请稍后再试。",
        "服务器返回的内容过大，已停止接收",
        "连接提前中断，内容不完整",
        "安装包大小与发布信息不符，已停止下载",
        "安装包在下载后发生了变化或无法读取，未通过 SHA-256 复核，已取消升级。请重新下载。",
        "无法获取 SHA-256 校验文件，已中止升级以保障安全：服务器返回的内容过大，已停止接收",
    ):
        en_msg = localize_updater_message(msg, "en_US")
        assert en_msg and not _CJK_RE.search(en_msg), f"CJK leaked in updater msg: {msg!r} -> {en_msg!r}"

    assert "$" in tr("general.trigger_subtitle", "zh_CN") and "$" in tr("general.trigger_subtitle", "en_US")
    assert "隐藏" in tr("diag.report_copied", "zh_CN") and "redacted" in tr("diag.report_copied", "en_US")


def test_settings_dialog_live_language_switch(qapp):
    saved_langs: list[str] = []
    cfg = WordTeXConfig(language="zh_CN")
    diag_rows = [
        ("全局键盘监听钩子 (WH_KEYBOARD_LL)", "运行正常（自动保活已开启）", True),
        ("公式转换引擎 (Word / WPS 通用)", "内置纯 Python 引擎已就绪（无需安装 Office）", True),
        ("Windows 权限隔离匹配 (UIPI)", "正常（待打开 Word / WPS 文档）", True),
        ("当前数学字体 (Latin Modern Math)", "已安装，可直接排版", True),
    ]
    dlg = SettingsDialog(
        config=cfg,
        on_save_cb=lambda c: saved_langs.append(c.language),
        on_batch_font_cb=lambda _f: (True, "ok", 0),
        on_diag_cb=lambda: {"rows": diag_rows},
        auto_persist=False,
    )
    try:
        # Default Chinese
        assert dlg.windowTitle() == "WordTeX 设置中心"
        assert dlg.nav_group.button(0).text() == "常规与输入"
        assert dlg.nav_group.button(4).text() == "关于与更新"
        assert dlg.cmb_language.currentData() == "zh_CN"

        # Seed an available update to verify badge & update controller retranslation
        rel = ReleaseInfo(
            version="0.9.0",
            tag_name="v0.9.0",
            name="v0.9.0",
            body="notes",
            html_url="https://github.com/QTH1225/WordTeX/releases/tag/v0.9.0",
            published_at="2026-12-23",
            installer_name="WordTeX-0.9.0-Setup.exe",
            installer_url="https://github.com/QTH1225/WordTeX/releases/download/v0.9.0/WordTeX-0.9.0-Setup.exe",
            installer_size=1024,
        )
        dlg.apply_pending_update(
            UpdateCheckResult(
                ok=True,
                has_update=True,
                current_version=__version__,
                release=rel,
                message="发现新版本 v0.9.0 · 1.0 KB",
            )
        )
        assert dlg.nav_group.button(4).text() == "关于与更新  •"

        # Switch live to English
        en_idx = dlg.cmb_language.findData("en_US")
        assert en_idx >= 0
        dlg.cmb_language.setCurrentIndex(en_idx)

        assert dlg.config.language == "en_US"
        assert "en_US" in saved_langs
        assert dlg.windowTitle() == "WordTeX Settings"
        assert dlg.nav_group.button(0).text() == "General && Input"
        assert dlg.nav_group.button(1).text() == "Fonts && Layout"
        assert dlg.nav_group.button(2).text() == "Custom Macros"
        assert dlg.nav_group.button(3).text() == "Shortcuts && Health"
        assert dlg.nav_group.button(4).text() == "About && Updates  •"
        assert dlg.btn_update_action.text() == "Download Update"
        # Every single `&` inside a QPushButton must be escaped as `&&` so Qt never hides it
        for btn in dlg.findChildren(QPushButton):
            assert re.search(r"(?<!&)&(?!&)", btn.text()) is None, f"Unescaped '&' in button: {btn.text()!r}"
        assert not _CJK_RE.search(dlg.lbl_update_status.text())
        assert dlg.btn_cancel.text() == "Reset Defaults"
        assert dlg.btn_save.text() == "Done"

        # Font name stripping works cleanly in English mode
        font_name = dlg._selected_font_name()
        assert "(Installed)" not in font_name and "(已安装)" not in font_name

        # Canonical Chinese macro categories remain intact even while displayed in English
        macros, cats, err = dlg._collect_table_macros_with_categories()
        assert err is None
        assert len(macros) > 0
        assert all(c in MACRO_CATEGORIES for c in cats.values())
        assert dlg.tbl_macros.item(0, 3).text() == macro_category_label(
            dlg.tbl_macros.item(0, 3).data(Qt.UserRole), "en_US"
        )
        assert not _CJK_RE.search(dlg.tbl_macros.item(0, 3).text())

        # Check all non-user UI buttons & nav buttons contain zero leftover CJK in English
        for btn in dlg.findChildren(QPushButton):
            txt = btn.text()
            assert not _CJK_RE.search(txt), f"CJK leaked in button: {txt!r}"

        # Check static labels in every page (excluding user's OS path which may contain `桌面`)
        cfg_dir_str = str(WordTeXConfig.data_dir().resolve())
        app_root_str = str(WordTeXConfig.app_root().resolve())
        for lbl in dlg.findChildren(QLabel):
            txt = lbl.text()
            if cfg_dir_str in txt or app_root_str in txt:
                continue
            assert not _CJK_RE.search(txt), f"CJK leaked in label: {txt!r}"

        # Switch back to Chinese
        zh_idx = dlg.cmb_language.findData("zh_CN")
        dlg.cmb_language.setCurrentIndex(zh_idx)
        assert dlg.config.language == "zh_CN"
        assert dlg.windowTitle() == "WordTeX 设置中心"
        assert dlg.nav_group.button(4).text() == "关于与更新  •"
        assert dlg.btn_update_action.text() == "立即下载升级"
        assert dlg.btn_save.text() == "完成"
    finally:
        dlg.close()
        dlg.deleteLater()


def test_popup_live_language_switch(qapp):
    usage = WordTeXUsageStore(
        pinned_formulas=[r"E = mc^{2}"],
        last_unsaved_draft=r"\int_{0}^{1} x \, \mathrm{d}x",
    )
    cfg = WordTeXConfig(language="zh_CN")
    popup = WordTeXPopup(
        cfg,
        usage_store=usage,
        xref_provider_cb=lambda: [("(1)", "bm1", r"a^{2}+b^{2}=c^{2}")],
    )
    try:
        # Default Chinese
        assert "输入 LaTeX" in popup.editor.placeholderText()
        assert popup.btn_inline.text() == "Enter 行内"
        assert popup.btn_display.text() == "Ctrl+Enter 行间"
        assert popup.btn_numbered.text() == "Ctrl+Shift+Enter 编号"

        # Switch live to English
        cfg.language = "en_US"
        popup.apply_config(cfg)
        assert "Enter LaTeX" in popup.editor.placeholderText()
        assert popup.btn_inline.text() == "Enter Inline"
        assert popup.btn_display.text() == "Ctrl+Enter Display"
        assert popup.btn_numbered.text() == "Ctrl+Shift+Enter #"
        assert not _CJK_RE.search(popup.hint_lbl.text())
        assert not _CJK_RE.search(popup.btn_pin.toolTip())

        # Dollar trigger hint localizes cleanly in both languages
        popup._default_hint_key = "popup.hint_dollar"
        popup._retranslate_ui()
        assert popup.hint_lbl.text() == "Tab · $$ Literal · Esc"
        cfg.language = "zh_CN"
        popup.apply_config(cfg)
        assert popup.hint_lbl.text() == "Tab 补全 · $$ 原字 · Esc"
        cfg.language = "en_US"
        popup.apply_config(cfg)

        # Re-edit badge localizes cleanly
        edit_ctx = EditSessionContext(
            doc_name="test.docx",
            bookmark_name="wtx_test",
            original_latex=r"\alpha + \beta",
            range_start=0,
            range_end=1,
            was_display=True,
            was_numbered=True,
        )
        popup._edit_ctx = edit_ctx
        popup._retranslate_ui()
        assert popup.mode_badge.text() == "Edit·#"
        assert popup.btn_inline.text() == "Enter #"

        # Special completion items (\fav, \draft, \ref) contain zero CJK in English
        for tok in (r"\fav", r"\draft", r"\ref"):
            items = popup._build_special_candidates(tok)
            assert items
            for it in items:
                assert not _CJK_RE.search(it.symbol), f"CJK in symbol for {tok}: {it.symbol!r}"
                assert not _CJK_RE.search(it.detail), f"CJK in detail for {tok}: {it.detail!r}"
                assert not _CJK_RE.search(it.category), f"CJK in category for {tok}: {it.category!r}"

        # Switch back to Chinese
        cfg.language = "zh_CN"
        popup.apply_config(cfg)
        assert popup.mode_badge.text() == "编辑·编号"
        assert popup.btn_inline.text() == "Enter 编号"
        assert "输入 LaTeX" in popup.editor.placeholderText()
    finally:
        popup.shutdown()
        popup.close()
        popup.deleteLater()


def test_downloadable_math_fonts_and_ui_button(qapp, tmp_path: Path):
    from wordtex.config import (
        DOWNLOADABLE_MATH_FONTS,
        KNOWN_MATH_FONTS,
        bundled_font_path,
        can_download_math_font,
        download_and_install_math_font,
        font_preview_specimen_path,
    )

    # Every non-Windows-system font in KNOWN_MATH_FONTS has HTTPS mirrors configured
    for fname in KNOWN_MATH_FONTS:
        if fname == "Cambria Math":
            continue
        assert can_download_math_font(fname), f"Missing download mirrors for {fname}"
        _fn, _reg, urls = DOWNLOADABLE_MATH_FONTS[fname]
        assert len(urls) >= 2 and all(u.startswith("https://") for u in urls)
        if bundled_font_path(fname) is None:
            spec = font_preview_specimen_path(fname)
            assert spec is not None and spec.is_file() and spec.suffix == ".svg", (
                f"Missing SVG specimen preview for {fname}"
            )

    # Non-HTTPS URLs are rejected safely without writing any file
    ok_bad, _msg_bad = download_and_install_math_font(
        "STIX Two Math",
        dest_fonts_dir=tmp_path / "fonts",
        update_registry=False,
        url_overrides=("http://example.com/fake.otf",),
    )
    assert not ok_bad
    assert not list((tmp_path / "fonts").glob("*"))

    # UI shows Download & Install button + real Specimen Preview for an uninstalled known font
    cfg = WordTeXConfig(language="en_US")
    dlg = SettingsDialog(
        config=cfg,
        on_save_cb=lambda _c: None,
        on_batch_font_cb=lambda _f: (True, "ok", 0),
        on_diag_cb=lambda: {"rows": []},
        auto_persist=False,
    )
    try:
        dlg._installed_math_fonts = {"Cambria Math"}
        dlg.cmb_font.setEditText("STIX Two Math")
        dlg._update_font_preview_strip("STIX Two Math")
        assert dlg.btn_install_font.isHidden() is False
        assert dlg.btn_install_font.text() == "Download && Install"
        assert dlg._fp_tag.text() == "Specimen Preview"
        assert dlg.font_glyph_sample.pixmap() is not None and not dlg.font_glyph_sample.pixmap().isNull()

        # Unknown custom uninstalled font still falls back cleanly to Fallback Preview
        dlg.cmb_font.setEditText("FakeUnknownMathXYZ")
        dlg._update_font_preview_strip("FakeUnknownMathXYZ")
        assert dlg._fp_tag.text() == "Fallback Preview"

        # Installed font switches back to Live Glyph Preview + Installed badge
        dlg._installed_math_fonts = {"Cambria Math", "STIX Two Math"}
        dlg.cmb_font.setEditText("STIX Two Math")
        dlg._update_font_preview_strip("STIX Two Math")
        assert dlg.btn_install_font.isHidden() is True
        assert dlg.font_install_badge.text() == "✓ Installed"
        assert dlg._fp_tag.text() == "Live Glyph Preview"
    finally:
        dlg.close()
        dlg.deleteLater()


def test_word_action_messages_and_newcm_alias():
    from wordtex.config import _match_canonical_math_font
    from wordtex.preview_renderer import _resolve_installed_family

    assert _match_canonical_math_font("NewCMMath-Regular") == "New Computer Modern Math"
    assert _match_canonical_math_font("NewComputerModernMath") == "New Computer Modern Math"
    assert _resolve_installed_family("New Computer Modern Math", {"NewComputerModernMath"}) == "NewComputerModernMath"
    assert _resolve_installed_family("New Computer Modern Math", {"New Computer Modern Math"}) == (
        "New Computer Modern Math"
    )

    samples = [
        "未检测到已打开的 Word / WPS 文档，或无法确认当前窗口对应的文档",
        "当前选中文本内未检测到待转换的 $...$ 或 $$...$$ 公式文本",
        "已在全文内将 5 处 LaTeX 文本转换为原生公式，另有 1 处未能转换；此前已转换的 2 处保留",
        "已将当前光标处的公式复制为 LaTeX 源码",
        "当前选区内没有可导出的文本或公式内容",
        "已将文档内容（含 3 个公式）复制为 LaTeX / Markdown 文本",
        "已将文档中全部 12 个公式统一设置为 STIX Two Math",
        "已将 4 个公式设置为 Fira Math，另有 1 处未能处理",
        "已刷新全文 7 个域（编号与交叉引用）",
        "当前文档中没有需要刷新的域或编号",
        "无法写入剪贴板（可能被其他程序占用），请重试",
    ]
    for msg in samples:
        en = localize_word_action_message(msg, "en_US")
        assert en and not _CJK_RE.search(en), f"CJK leaked in word action msg: {msg!r} -> {en!r}"
        assert localize_word_action_message(msg, "zh_CN") == msg


def test_late_sync_and_incomplete_export_warnings():
    msg = "usage.json 在启动后才同步到原目录，请重启 WordTeX 加载后再迁移。"
    assert "Restart WordTeX" in localize_config_message(msg, "en_US")
    msg = (
        "已将选区内容（含 3 个公式）复制为 LaTeX / Markdown 文本"
        "（另有 2 个公式未能导出，已用占位符标记）"
        "（警告：1 个公式含有在 Word 中新增的无法读取内容，请核对）"
    )
    en = localize_word_action_message(msg, "en_US")
    assert "placeholders for 2" in en and "Check 1" in en
    assert localize_word_action_message(msg, "zh_CN") == msg
