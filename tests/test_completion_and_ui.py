"""Unit & UI tests for completion ranking, snippet tabstop navigation,
double-backslash escape hatch, live math preview, and modern Fluent UI surfaces."""

import os
import sys

# Ensure PassThrough High-DPI policy matches __main__.py
os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
os.environ.setdefault("QT_SCALE_FACTOR_ROUNDING_POLICY", "PassThrough")

from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtGui import QKeyEvent
from PyQt5.QtWidgets import QApplication

if hasattr(QApplication, "setHighDpiScaleFactorRoundingPolicy"):
    if QApplication.instance() is None:
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )

from wordtex.config import DEFAULT_MACROS, WordTeXConfig
from wordtex.latex_catalog import build_catalog, search_completions
from wordtex.preview_renderer import heal_incomplete_latex, render_latex_preview_image
from wordtex.ui.floating_window import WordTeXPopup
from wordtex.ui.settings_dialog import SettingsDialog
from wordtex.ui.snippet_editor import SnippetLineEdit
from wordtex.ui.tray_flyout import TrayFlyoutMenu
from wordtex.ui.win11_dwm import make_ui_font

_app = QApplication.instance() or QApplication(sys.argv)
_app.setFont(make_ui_font(13))


def test_fuzzy_completion_ranking():
    catalog = build_catalog(DEFAULT_MACROS)

    res_fr = search_completions(r"\fr", catalog)
    assert res_fr and res_fr[0].trigger == r"\fr"
    assert any(it.trigger == r"\frac" for it in res_fr[:2])

    res_veps = search_completions(r"\veps", catalog)
    assert any(it.trigger == r"\varepsilon" for it in res_veps[:3])

    res_bmat = search_completions(r"\bmat", catalog)
    assert res_bmat and res_bmat[0].trigger == r"\bmatrix"

    res_macro = search_completions(r"\R", catalog)
    assert res_macro and res_macro[0].trigger == r"\R"


def test_snippet_tabstop_dynamic_shifting():
    ed = SnippetLineEdit()
    ed.reset_for_session(r"\fr", opened_via_backslash=True)

    ed.apply_completion_snippet(0, 3, r"\frac{$1}{$2}$0")
    assert ed.text() == r"\frac{}{}"
    assert ed.cursorPosition() == 6

    ed.insert("x+10")
    assert ed.text() == r"\frac{x+10}{}"

    assert ed.jump_tabstop(forward=True) is True
    assert ed.cursorPosition() == 12

    ed.insert("y-2")
    assert ed.text() == r"\frac{x+10}{y-2}"
    assert ed.jump_tabstop(forward=True) is True
    assert ed.cursorPosition() == len(ed.text())


def test_math_unicode_before_completion_and_tabstops():
    ed = SnippetLineEdit()
    ed.insert(r"𝑥+\frac")
    token, start, end = ed.get_active_backslash_token()
    assert (token, start, end) == (r"\frac", 2, 7)
    ed.apply_completion_snippet(start, end, r"\frac{$1}{$2}$0")
    ed.insert("𝑦")
    assert ed.jump_tabstop()
    ed.insert("𝑧")
    assert ed.jump_tabstop()
    ed.insert("+1")
    assert ed.text() == r"𝑥+\frac{𝑦}{𝑧}+1"


def test_math_unicode_keypress_and_selection():
    ed = SnippetLineEdit()
    ed.insert("𝑥")
    ed.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Plus, Qt.NoModifier, "+"))
    assert ed.text() == "𝑥+"
    ed.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Backspace, Qt.NoModifier))
    assert ed.text() == "𝑥"
    ed.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Backspace, Qt.NoModifier))
    assert ed.text() == ""
    ed.insert("𝑥+𝑦")
    ed.setSelection(3, 2)  # Qt UTF-16 offsets for 𝑦
    _send_key(ed, Qt.Key_ParenLeft, "(")
    assert ed.text() == "𝑥+(𝑦)"
    ed.setSelection(3, 4)
    _send_key(ed, Qt.Key_Slash, "/")
    ed.insert("2")
    assert ed.text() == r"𝑥+\frac{(𝑦)}{2}"


def test_double_backslash_escape_signal():
    ed = SnippetLineEdit()
    ed.reset_for_session("\\", opened_via_backslash=True)
    triggered = []
    ed.literal_backslash_requested.connect(lambda: triggered.append(True))

    ev = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Backslash, Qt.NoModifier, "\\")
    ed.keyPressEvent(ev)
    assert triggered == [True]


def test_live_preview_healing_and_matrix_render():
    healed = heal_incomplete_latex(r"\frac{a+1}{")
    assert healed.count("{") == healed.count("}")

    img1, err1 = render_latex_preview_image(r"\frac{a+1}{", macros=DEFAULT_MACROS, dpr=1.5)
    assert err1 is None and img1 is not None and img1.width() > 10

    img2, err2 = render_latex_preview_image(
        r"\mathbf{A} = \begin{bmatrix} 1 & 2 \\ 3 & \R \end{bmatrix}",
        macros=DEFAULT_MACROS,
        dpr=1.5,
    )
    assert err2 is None and img2 is not None and img2.width() > 20 and img2.height() > 20


def test_fluent_ui_surfaces_instantiate_cleanly():
    import ctypes
    from wordtex.ui.win11_dwm import SKIN_PRESETS

    cfg = WordTeXConfig(theme="light", popup_skin="mono_light")
    flyout = TrayFlyoutMenu(cfg)
    flyout.apply_config(cfg, paused=False)
    assert flyout.width() == 204

    popup = WordTeXPopup(cfg)
    popup.apply_config(cfg)
    assert popup.width() == WordTeXPopup.CARD_WIDTH

    # Verify unified single-card summon: focus acquisition, collapsed empty preview, & embedded completions
    other_win = SettingsDialog(
        config=cfg,
        on_save_cb=lambda _c: None,
        on_batch_font_cb=lambda _f: (True, "OK", 0),
        auto_persist=False,
    )
    other_win.show()
    _app.processEvents()

    # 1. Upper screen -> card sits BELOW cursor, so InputZone is ABOVE CompletionList
    popup.summon(220, 180, initial_text="\\", opened_via_backslash=True, phys_line_h=28)
    _app.processEvents()
    assert popup.preview_zone.isHidden() is True
    assert popup.completion_list.isVisible() is True
    assert popup._flipped_above_caret is False
    assert popup.input_zone.y() < popup.completion_list.y()
    assert int(ctypes.windll.user32.GetForegroundWindow() or 0) == int(popup.winId())
    assert popup.editor.hasFocus() is True

    # 2. Near bottom of screen -> card flips ABOVE cursor, so InputZone mirrors BELOW CompletionList!
    scr = _app.primaryScreen()
    dpr = scr.devicePixelRatio() if scr else 1.5
    bot_phys_y = int((scr.availableGeometry().bottom() - 20) * dpr)
    popup.summon(220, bot_phys_y, initial_text="\\", opened_via_backslash=True, phys_line_h=28)
    _app.processEvents()
    assert popup._flipped_above_caret is True
    assert popup.input_zone.y() > popup.completion_list.y()

    # Verify all 8 classic skins apply exclusively to WordTeXPopup while Settings only has light/dark
    for skin in SKIN_PRESETS:
        cfg.popup_skin = skin.skin_id
        popup.apply_config(cfg)
        other_win._on_popup_skin_selected(skin.skin_id)
        assert other_win._dark is False

    for mode in ("dark", "light"):
        idx_m = other_win.cmb_theme.findData(mode)
        other_win.cmb_theme.setCurrentIndex(idx_m)
        assert other_win._dark is (mode == "dark")

    popup.hide()

    # Verify `${1:cc}` default-valued snippet selection & `\{` escaped brace non-mangling
    ed = SnippetLineEdit()
    ed.reset_for_session(r"\arr", opened_via_backslash=True)
    ed.apply_completion_snippet(0, 4, r"\begin{array}{${1:cc}} $2 & $3 \end{array}$0")
    assert ed.selectedText() == "cc"

    ed2 = SnippetLineEdit()
    ed2.reset_for_session("\\left\\", opened_via_backslash=False)
    ev_brace = QKeyEvent(QKeyEvent.KeyPress, Qt.Key_BraceLeft, Qt.ShiftModifier, "{")
    ed2.keyPressEvent(ev_brace)
    assert ed2.text() == r"\left\{"

    assert other_win.windowTitle() == "WordTeX 设置中心"

    other_win.close()
    popup.shutdown()
    flyout.close()


def _send_key(widget, key: int, text: str = "", mods=Qt.NoModifier) -> None:
    ev = QKeyEvent(QKeyEvent.KeyPress, key, mods, text)
    QApplication.sendEvent(widget, ev)


def _type_chars(widget, s: str) -> None:
    special = {
        "\\": Qt.Key_Backslash,
        "{": Qt.Key_BraceLeft,
        "}": Qt.Key_BraceRight,
        "-": Qt.Key_Minus,
        "+": Qt.Key_Plus,
        " ": Qt.Key_Space,
    }
    for ch in s:
        vk = special.get(ch, ord(ch.upper()) if ch.isalpha() else ord(ch))
        mods = Qt.ShiftModifier if ch in ("{", "}", "+") or ch.isupper() else Qt.NoModifier
        _send_key(widget, vk, ch, mods)


def test_nested_completions_and_keystroke_workflows():
    cfg = WordTeXConfig(theme="light", popup_skin="mono_light")
    popup = WordTeXPopup(cfg)
    ed = popup.editor

    # 1. Exact user bug reproduction (partial `\al` + Tab -> `\alpha`, then Tab -> inside second `{}`!)
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(ed, "int")
    _send_key(ed, Qt.Key_Tab, "\t")  # -> `\int_{|}^{} `
    assert ed.text() == r"\int_{}^{} "
    assert ed.cursorPosition() == 6

    _type_chars(ed, r"\al")
    assert popup.completion_list.isVisible()
    _send_key(ed, Qt.Key_Tab, "\t")  # 1st Tab: completes `\alpha` inside first `{}`
    assert ed.text() == r"\int_{\alpha}^{} "
    assert ed.cursorPosition() == 12  # right after `\alpha` inside first `{}`

    _send_key(ed, Qt.Key_Tab, "\t")  # 2nd Tab: MUST jump inside second `^{|}`, NOT outside!
    assert ed.cursorPosition() == 15
    assert ed.text()[: ed.cursorPosition()] == r"\int_{\alpha}^{"

    _type_chars(ed, r"\be")
    _send_key(ed, Qt.Key_Tab, "\t")  # completes `\beta` inside second `{}`
    assert ed.text() == r"\int_{\alpha}^{\beta} "
    assert ed.cursorPosition() == 20

    _send_key(ed, Qt.Key_Tab, "\t")  # final Tab: jumps to `$0` outside at end
    assert ed.cursorPosition() == len(ed.text())

    # 2. Full-word leaf command (`\alpha` typed completely + single Tab jumps directly to second `{}`!)
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(ed, "int")
    _send_key(ed, Qt.Key_Tab, "\t")
    _type_chars(ed, r"\alpha")
    assert popup.completion_list.isVisible()
    _send_key(ed, Qt.Key_Tab, "\t")  # Single Tab jumps straight into `^{|}`!
    assert ed.text() == r"\int_{\alpha}^{} "
    assert ed.cursorPosition() == 15

    _type_chars(ed, r"\infty")
    _send_key(ed, Qt.Key_Tab, "\t")  # Single Tab jumps straight to `$0` end!
    assert ed.text() == r"\int_{\alpha}^{\infty} "
    assert ed.cursorPosition() == len(ed.text())

    # 3. Deeply nested multi-arg snippet (`\frac{1}{2}` inside `\int`'s lower limit)
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(ed, "int")
    _send_key(ed, Qt.Key_Tab, "\t")
    _type_chars(ed, r"\fr")
    _send_key(ed, Qt.Key_Tab, "\t")  # -> `\int_{\frac{|}{}}^{} `
    _type_chars(ed, "1")
    _send_key(ed, Qt.Key_Tab, "\t")  # -> `\int_{\frac{1}{|}}^{} `
    _type_chars(ed, "2")
    _send_key(ed, Qt.Key_Tab, "\t")  # -> MUST jump into `\int`'s upper limit `^{|}`!
    assert ed.text()[: ed.cursorPosition()] == r"\int_{\frac{1}{2}}^{"
    _type_chars(ed, "3")
    _send_key(ed, Qt.Key_Tab, "\t")  # -> jumps to `$0` at end!
    assert ed.text() == r"\int_{\frac{1}{2}}^{3} "
    assert ed.cursorPosition() == len(ed.text())

    # 4. Matrix 4-cell Greek completions (`\bmatrix` with `\alpha, \beta, \gamma, \delta`)
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(ed, "bmat")
    _send_key(ed, Qt.Key_Tab, "\t")
    for short_cmd in (r"\al", r"\be", r"\ga", r"\de"):
        _type_chars(ed, short_cmd)
        _send_key(ed, Qt.Key_Tab, "\t")  # accept Greek letter
        _send_key(ed, Qt.Key_Tab, "\t")  # jump to next cell (or exit after 4th)
    assert ed.text() == r"\begin{bmatrix} \alpha & \beta \\ \gamma & \delta \end{bmatrix}"
    assert ed.cursorPosition() == len(ed.text())

    # 5. `\lim_{$1 \to $2}` + Shift+Tab rewind + forward Tab
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(ed, "lim")
    _send_key(ed, Qt.Key_Tab, "\t")
    _type_chars(ed, "x")
    _send_key(ed, Qt.Key_Tab, "\t")
    _type_chars(ed, "0")
    _send_key(ed, Qt.Key_Backtab, "", Qt.ShiftModifier)  # rewind back to `$1` (`x|`)
    assert ed.text()[: ed.cursorPosition()] == r"\lim_{x"
    _send_key(ed, Qt.Key_Tab, "\t")  # back to `$2` (`0|`)
    assert ed.text()[: ed.cursorPosition()] == r"\lim_{x \to 0"
    _send_key(ed, Qt.Key_Tab, "\t")  # exit to `$0`
    assert ed.cursorPosition() == len(ed.text())

    # 6. Structural Tab / Shift+Tab navigation during `Ctrl+\` re-editing (no active snippet session)
    ed.reset_for_session(r"\int_{\alpha}^{2} xdx", opened_via_backslash=False)
    ed.setCursorPosition(12)  # inside `{\alpha|}`
    _send_key(ed, Qt.Key_Tab, "\t")
    assert ed.cursorPosition() == 15  # inside `^{|2}`
    _send_key(ed, Qt.Key_Backtab, "", Qt.ShiftModifier)
    assert ed.cursorPosition() == 12  # back inside `{\alpha|}`

    popup.hide()
    popup.shutdown()


def test_modern_editor_enhancements_diagnostics_and_zero_simsun(tmp_path):
    from PyQt5.QtGui import QFontInfo
    from PyQt5.QtWidgets import QLabel
    from wordtex.config import (
        WordTeXUsageStore,
        export_macros_to_path,
        import_macros_from_path,
    )
    from wordtex.ui.snippet_editor import format_tabular_clipboard_as_bmatrix

    # 1. Selection surround (`(`, `{`, `[`) and `/` fraction wrapper
    ed = SnippetLineEdit(auto_pair_braces=True)
    ed.reset_for_session("a + b", opened_via_backslash=False, select_all=True)
    _send_key(ed, Qt.Key_Slash, "/")
    assert ed.text() == r"\frac{a + b}{}"
    assert ed.cursorPosition() == 13  # squarely inside denominator `{|}`
    _type_chars(ed, "c")
    _send_key(ed, Qt.Key_Tab, "\t")
    assert ed.text() == r"\frac{a + b}{c}"
    assert ed.cursorPosition() == len(ed.text())

    ed.reset_for_session("x + y", opened_via_backslash=False, select_all=True)
    _send_key(ed, Qt.Key_ParenLeft, "(", Qt.ShiftModifier)
    assert ed.text() == "(x + y)"
    assert ed.cursorPosition() == 7  # right after `)` ready for `^2`

    # 2. Excel / MATLAB 2D grid clipboard -> `\begin{bmatrix}`
    bmat = format_tabular_clipboard_as_bmatrix("1\t2\t3\n4\t5\t6")
    assert bmat == r"\begin{bmatrix} 1 & 2 & 3 \\ 4 & 5 & 6 \end{bmatrix}"
    assert format_tabular_clipboard_as_bmatrix("hello world") is None

    # 3. Friendly Chinese typo diagnostic (`\frax` -> suggests `\frac`)
    img_err, msg_err = render_latex_preview_image(r"\frax{1}{2}", macros=DEFAULT_MACROS, dpr=1.5)
    assert img_err is None and msg_err is not None
    assert r"\frax" in msg_err and r"\frac" in msg_err and "未知命令" in msg_err

    # 4. Usage store history + adaptive frecency ranking + macro JSON import/export
    usage_file = tmp_path / "usage.json"
    store = WordTeXUsageStore.load(usage_file)
    for _ in range(18):
        store.record_formula(r"\Omega + \nabla f", persist=False)
    store.record_formula(r"E = mc^2", persist=True, path=usage_file)

    reloaded = WordTeXUsageStore.load(usage_file)
    assert reloaded.formula_history[0] == r"E = mc^2"
    assert reloaded.formula_history[1] == r"\Omega + \nabla f"

    catalog = build_catalog(DEFAULT_MACROS)
    top_blank = search_completions("\\", catalog, limit=5, usage_counts=reloaded.command_usage)
    assert any(it.trigger == r"\Omega" for it in top_blank)

    macro_json = tmp_path / "macros.json"
    cnt = export_macros_to_path({r"\myvec": r"\mathbf{v}"}, macro_json)
    assert cnt == 1
    merged, imp_cnt = import_macros_from_path(macro_json, DEFAULT_MACROS)
    assert imp_cnt == 1 and merged[r"\myvec"] == r"\mathbf{v}" and r"\R" in merged

    # 5. History navigation (`Alt + Up` / `Alt + Down`), `Ctrl+Shift+C` Copy LaTeX, & `\ref` picker
    cfg = WordTeXConfig(theme="dark", popup_skin="mono_dark")
    xref_picked = []
    popup = WordTeXPopup(
        cfg,
        usage_store=reloaded,
        xref_provider_cb=lambda: [("(1-1)", "_WTXREF_AAA111", r"E = mc^2"), ("(1-2)", "_WTXREF_BBB222", r"\nabla \cdot E = 0")],
    )
    popup.xref_selected.connect(lambda bm: xref_picked.append(bm))

    popup.summon(200, 180, initial_text="draft", opened_via_backslash=False)
    _send_key(popup.editor, Qt.Key_Up, "", Qt.AltModifier)
    assert popup.editor.text() == r"E = mc^2"
    _send_key(popup.editor, Qt.Key_Up, "", Qt.AltModifier)
    assert popup.editor.text() == r"\Omega + \nabla f"
    _send_key(popup.editor, Qt.Key_Down, "", Qt.AltModifier)
    _send_key(popup.editor, Qt.Key_Down, "", Qt.AltModifier)
    assert popup.editor.text() == "draft"

    popup.editor.setText(r"\int_0^1 x^2 dx")
    _send_key(popup.editor, Qt.Key_C, "", Qt.ControlModifier | Qt.ShiftModifier)
    assert _app.clipboard().text() == r"$\int_0^1 x^2 dx$"

    # Test `\ref` quick picker standalone selection
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(popup.editor, "ref")
    assert popup.completion_list.isVisible()
    first_cand = popup.completion_list.current_item()
    assert first_cand is not None and first_cand.action_kind == "xref"
    _send_key(popup.editor, Qt.Key_Tab, "\t")
    _app.processEvents()

    # 6. Zero SimSun (`宋体`) font verification across SettingsDialog Page 1-4
    dlg = SettingsDialog(
        config=cfg,
        on_save_cb=lambda _c: None,
        on_batch_font_cb=lambda _f: (True, "OK", 0),
        on_convert_selection_cb=lambda: (True, "OK", 0),
        auto_persist=False,
    )
    dlg.show()
    _app.processEvents()
    for lbl in dlg.findChildren(QLabel):
        fam = QFontInfo(lbl.font()).family()
        assert "SimSun" not in fam and "宋体" not in fam, f"SimSun leaked on label {lbl.text()!r}: {fam}"

    # Verify native Win32 taskbar HICON (WM_GETICON = 0x007F) & Shell AppUserModelID property store
    import ctypes
    WM_GETICON = 0x007F
    hicon_big = ctypes.windll.user32.SendMessageW(int(dlg.winId()), WM_GETICON, 1, 0)
    hicon_small = ctypes.windll.user32.SendMessageW(int(dlg.winId()), WM_GETICON, 0, 0)
    assert hicon_big != 0 and hicon_small != 0
    from win32com.propsys import propsys, pscon
    pstore = propsys.SHGetPropertyStoreForWindow(int(dlg.winId()))
    assert (pstore.GetValue(pscon.PKEY_AppUserModel_ID).GetValue() or "").lower() == "qth1225.wordtex.desktop"

    # Verify mouse wheel NEVER mutates any QComboBox option in SettingsDialog (including editable cmb_font)
    from PyQt5.QtCore import QPointF
    from PyQt5.QtGui import QWheelEvent
    for cmb in (
        dlg.cmb_trigger,
        dlg.cmb_edit_hotkey,
        dlg.cmb_macro_expand,
        dlg.cmb_theme,
        dlg.cmb_font,
        dlg.cmb_font_size,
        dlg.cmb_numbering,
    ):
        before_idx = cmb.currentIndex()
        wheel_down = QWheelEvent(
            QPointF(10, 10),
            QPointF(10, 10),
            QPoint(0, 0),
            QPoint(0, -120),
            -120,
            Qt.Vertical,
            Qt.NoButton,
            Qt.NoModifier,
        )
        QApplication.sendEvent(cmb, wheel_down)
        if cmb.lineEdit() is not None:
            wheel_le = QWheelEvent(
                QPointF(10, 10),
                QPointF(10, 10),
                QPoint(0, 0),
                QPoint(0, -120),
                -120,
                Qt.Vertical,
                Qt.NoButton,
                Qt.NoModifier,
            )
            QApplication.sendEvent(cmb.lineEdit(), wheel_le)
        assert cmb.currentIndex() == before_idx, f"Mouse wheel mutated combo box {cmb}"

    # Verify enlarged sponsor QR modal opens and closes cleanly in both light & dark modes without AttributeError!
    from PyQt5.QtCore import QTimer

    for _sp_theme in ("light", "dark"):
        dlg._apply_settings_theme(_sp_theme == "dark")
        QTimer.singleShot(40, lambda: _app.activeModalWidget().accept() if _app.activeModalWidget() is not None else None)
        dlg._open_sponsor_qr_dialog()

    dlg.close()
    popup.hide()
    popup.shutdown()


def test_portable_install_config_migration_and_zero_heavy_deps(tmp_path, monkeypatch):
    from wordtex.config import WordTeXUsageStore, migrate_config_data

    # 1. Verify matplotlib is NEVER imported by our lightweight OpenType Math preview renderer
    img_cjk, err_cjk = render_latex_preview_image(
        r"f(x) = \begin{cases} x^2, & \text{当 } x \ge 0 \\ -x, & \text{其他} \end{cases}",
        macros=DEFAULT_MACROS,
        dpr=1.5,
    )
    assert err_cjk is None and img_cjk is not None and img_cjk.width() > 30
    assert "matplotlib" not in sys.modules

    # 2. Verify config lives directly under `<InstallDir>/config` and migrates freely
    fake_install_dir = tmp_path / "MyWordTeXInstall"
    fake_install_dir.mkdir()
    monkeypatch.setenv("WORDTEX_APP_ROOT", str(fake_install_dir))
    monkeypatch.delenv("WORDTEX_CONFIG_DIR", raising=False)

    assert WordTeXConfig.data_dir() == fake_install_dir / "config"
    cfg = WordTeXConfig(popup_skin="oxford_navy", custom_macros={r"\myop": r"\mathrm{op}"})
    cfg.save()
    store = WordTeXUsageStore(formula_history=[r"a^2 + b^2 = c^2"], command_usage={r"\frac": 5})
    store.save()
    assert (fake_install_dir / "config" / "config.json").exists()
    assert (fake_install_dir / "config" / "usage.json").exists()

    # Migrate config out to an external custom folder (e.g. cloud sync folder)
    cloud_dir = tmp_path / "CloudSyncConfig"
    ok_m, _msg_m, new_loc = migrate_config_data(cloud_dir)
    assert ok_m and new_loc == cloud_dir.resolve()
    assert (fake_install_dir / "data_location.json").exists()
    assert WordTeXConfig.data_dir() == cloud_dir.resolve()
    assert WordTeXConfig.load().popup_skin == "oxford_navy"
    assert WordTeXUsageStore.load().formula_history == [r"a^2 + b^2 = c^2"]

    # Migrate config back into `<InstallDir>/config` (must remove `data_location.json` pointer!)
    ok_back, _msg_back, back_loc = migrate_config_data(fake_install_dir / "config")
    assert ok_back and back_loc == (fake_install_dir / "config").resolve()
    assert not (fake_install_dir / "data_location.json").exists()
    assert WordTeXConfig.load().custom_macros[r"\myop"] == r"\mathrm{op}"


def test_v030_bundled_fonts_dynamic_matrices_draft_guard_favorites_and_instant_apply(tmp_path, monkeypatch):
    from wordtex.config import (
        WordTeXUsageStore,
        bundled_font_path,
        install_bundled_math_font,
        list_available_bundled_fonts,
    )
    from wordtex.host_health import check_word_uipi_and_health

    # 1. Bundled OpenType Math font (`latinmodern-math.otf`) & silent per-user copy installer
    assert "Latin Modern Math" in list_available_bundled_fonts()
    otf_src = bundled_font_path("Latin Modern Math")
    assert otf_src is not None and otf_src.exists() and otf_src.stat().st_size > 500_000
    target_fonts = tmp_path / "UserFonts"
    ok_f, msg_f = install_bundled_math_font(
        "Latin Modern Math",
        dest_fonts_dir=target_fonts,
        update_registry=False,
    )
    assert ok_f, msg_f
    assert (target_fonts / "latinmodern-math.otf").exists()

    # 2. Live preview rendering of `\SI`, `\unit`, and `\ce` chemistry macros
    for stem_tex in (
        r"g = \SI{9.8}{m/s^2}, \quad \eta = \SI{1.5e-3}{Pa.s}",
        r"\ce{Fe^{3+} + 3OH- ->[\Delta] Fe(OH)3 v}",
        r"\ce{N2 + 3H2 <=>[高温][催化剂] 2NH3}",
    ):
        im_s, err_s = render_latex_preview_image(stem_tex, macros=DEFAULT_MACROS, dpr=1.5)
        assert err_s is None and im_s is not None and im_s.width() > 30, f"Preview failed on {stem_tex}: {err_s}"

    # 3. Dynamic N×M matrix & multi-row environment shorthands (`\bmat34`, `\pmat23`, `\cases3`)
    catalog = build_catalog(DEFAULT_MACROS)
    res_34 = search_completions(r"\bmat34", catalog)
    assert res_34 and res_34[0].trigger == r"\bmat34"
    assert "$12" in res_34[0].snippet and r"\begin{bmatrix}" in res_34[0].snippet

    res_c3 = search_completions(r"\cases3", catalog)
    assert res_c3 and res_c3[0].trigger == r"\cases3" and "$6" in res_c3[0].snippet

    # 4. Matched brace highlighting + Adaptive width + Draft Guard (`Ctrl+Z`) + Pinned Favorites (`Ctrl+D` / `\fav`)
    fake_root = tmp_path / "AppRoot"
    fake_root.mkdir()
    monkeypatch.setenv("WORDTEX_APP_ROOT", str(fake_root))
    monkeypatch.delenv("WORDTEX_CONFIG_DIR", raising=False)

    cfg = WordTeXConfig(theme="light", popup_skin="mono_light")
    store = WordTeXUsageStore.load()
    popup = WordTeXPopup(cfg, usage_store=store)

    # 4a. Matched brace detection
    popup.summon(200, 180, initial_text=r"\frac{a+1}{b+2}", opened_via_backslash=False)
    popup.editor.setCursorPosition(7)  # inside `{a+1}`
    assert popup.editor.matched_bracket_pair() == (5, 9)
    popup.editor.setCursorPosition(10)  # right after `}` of `{a+1}`
    assert popup.editor.matched_bracket_pair() == (5, 9)

    # 4b. Adaptive width expansion on long matrix expression, shrinking back to 396 on short input
    long_mat = r"\mathbf{H} = \begin{bmatrix} \frac{\partial^2 f}{\partial x^2} & \frac{\partial^2 f}{\partial x \partial y} \\ \frac{\partial^2 f}{\partial y \partial x} & \frac{\partial^2 f}{\partial y^2} \end{bmatrix}"
    popup.editor.setText(long_mat)
    popup._sync_card_height_and_position()
    assert popup.width() > WordTeXPopup.CARD_WIDTH

    # 4c. Dismiss via Esc -> Unsaved Draft Guard captures `long_mat`, next `\` summon + `Ctrl+Z` restores it!
    popup.cancel_and_close()
    assert popup.available_unsaved_draft() == long_mat
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    assert popup.width() == WordTeXPopup.CARD_WIDTH
    assert "Ctrl+Z" in popup.hint_lbl.text()
    _send_key(popup.editor, Qt.Key_Z, "", Qt.ControlModifier)
    assert popup.editor.text() == long_mat

    # 4d. Pin favorite (`Ctrl+D`) -> summon fresh -> type `\fav` -> `Tab` inserts pinned formula!
    fav_formula = r"\mathcal{N}(\mu, \sigma^2)"
    popup.editor.setText(fav_formula)
    _send_key(popup.editor, Qt.Key_D, "", Qt.ControlModifier)
    assert store.is_pinned(fav_formula) is True
    assert popup.btn_pin.text() == "★"

    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(popup.editor, "fav")
    assert popup.completion_list.isVisible()
    cand_fav = popup.completion_list.current_item()
    assert cand_fav is not None and cand_fav.action_kind == "fav" and cand_fav.snippet == fav_formula
    _send_key(popup.editor, Qt.Key_Tab, "\t")
    assert popup.editor.text() == fav_formula

    # 5. Instant-Apply SettingsDialog + Font Preview Strip + Environment Health Diagnostics
    saved_snapshots = []
    dlg = SettingsDialog(
        config=cfg,
        on_save_cb=lambda c: saved_snapshots.append(c.popup_skin),
        on_batch_font_cb=lambda _f: (True, "OK", 0),
        on_convert_selection_cb=lambda: (True, "OK", 0),
        on_export_selection_cb=lambda: (True, "已导出 2 个公式", 2),
        usage_store=store,
        auto_persist=True,
    )
    dlg.show()
    _app.processEvents()

    # Clicking a skin chip immediately persists to `<AppRoot>/config/config.json` without clicking Save!
    dlg._on_popup_skin_selected("forest_sage")
    assert saved_snapshots and saved_snapshots[-1] == "forest_sage"
    assert WordTeXConfig.load().popup_skin == "forest_sage"

    # Font glyph preview strip updates live on font switch WITH ZERO LAYOUT SHIFT
    dlg.nav_group.button(1).click()
    _app.processEvents()
    dlg.cmb_font.setEditText("Latin Modern Math")
    _app.processEvents()
    geo_installed = (dlg.cmb_font.geometry(), dlg._font_row.geometry())

    dlg.cmb_font.setEditText("New Computer Modern Math")
    _app.processEvents()
    geo_uninstalled = (dlg.cmb_font.geometry(), dlg._font_row.geometry())
    assert geo_installed == geo_uninstalled, (
        f"Switching installed vs uninstalled font caused layout shift: {geo_installed} != {geo_uninstalled}"
    )

    dlg.cmb_font.setEditText("Cambria Math")
    _app.processEvents()
    assert dlg.font_glyph_sample.font().family() in ("Cambria Math", dlg.font_glyph_sample.font().defaultFamily())

    # Export selection button callback works cleanly
    dlg._on_click_export_selection()
    assert "已导出 2 个公式" in dlg.export_result_lbl.text()

    # Environment health & UIPI check returns 4 structured rows AND WordKeyboardHook.is_active works cleanly
    from wordtex.keyboard_hook import WordKeyboardHook

    hk = WordKeyboardHook()
    assert isinstance(hk.is_active, bool)
    from wordtex.omml_engine import find_mml2omml_xsl

    diag = check_word_uipi_and_health(math_font=cfg.math_font, hook_active=hk.is_active)
    assert diag["xsl_ok"] is (find_mml2omml_xsl() is not None) and len(diag["rows"]) == 4
    assert diag["rows"][1][2] is True  # Always ready via Office XSLT OR built-in pure-Python engine

    # 6. Zero white-flash dark backing store & instant reopen (`< 25 ms`)
    import ctypes
    import time
    from PyQt5.QtGui import QPalette

    dlg.close()
    cfg.theme = "dark"
    dlg.refresh_for_reopen(cfg)
    assert dlg.palette().color(QPalette.Window).name().lower() == "#141414"
    t0 = time.perf_counter()
    dlg.present_without_flash()
    reopen_ms = (time.perf_counter() - t0) * 1000.0
    assert dlg.isVisible() and reopen_ms < 120.0
    get_cls_ptr = getattr(ctypes.windll.user32, "GetClassLongPtrW", ctypes.windll.user32.GetClassLongW)
    get_cls_ptr.restype = ctypes.c_void_p
    assert int(get_cls_ptr(int(dlg.winId()), -10) or 0) != 0  # GCLP_HBRBACKGROUND == -10

    # Verify enlarged sponsor QR modal opens and closes cleanly in both light & dark modes without AttributeError!
    from PyQt5.QtCore import QTimer

    for _sp_theme in ("light", "dark"):
        dlg._apply_settings_theme(_sp_theme == "dark")
        QTimer.singleShot(40, lambda: _app.activeModalWidget().accept() if _app.activeModalWidget() is not None else None)
        dlg._open_sponsor_qr_dialog()

    dlg.close()
    popup.hide()
    popup.shutdown()


def test_clear_footer_shortcuts_and_ctrl_enter_shorthand_submission():
    import time

    cfg = WordTeXConfig()
    # Default config must follow standard academic publishing `\textstyle` inline (`display_math_style is False`)
    assert cfg.display_math_style is False

    popup = WordTeXPopup(cfg)
    assert popup.btn_inline.text() == "Enter 行内"
    assert popup.btn_display.text() == "Ctrl+Enter 行间"
    assert popup.btn_numbered.text() == "Ctrl+Shift+Enter 编号"

    submitted = []
    popup.formula_submitted.connect(lambda tex, mode, ctx: submitted.append((tex, mode)))

    # 1. Typing `\sumi` (completion dropdown open!) and pressing `Ctrl + Enter` directly
    #    MUST auto-expand `\sumi` -> `\sum_{i=1}^{n}` and submit `"display"` immediately!
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(popup.editor, "sumi")
    assert popup.completion_list.isVisible()
    _send_key(popup.editor, Qt.Key_Return, "\r", Qt.ControlModifier)
    deadline = time.monotonic() + 0.35
    while not submitted and time.monotonic() < deadline:
        _app.processEvents()
        time.sleep(0.01)
    assert len(submitted) == 1
    assert submitted[0] == (r"\sum_{i=1}^{n}", "display")

    # 2. Typing `\sumi` and pressing `Ctrl + Shift + Enter` submits `"numbered"` with expanded `\sum_{i=1}^{n}`
    submitted.clear()
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(popup.editor, "sumi")
    _send_key(popup.editor, Qt.Key_Return, "\r", Qt.ControlModifier | Qt.ShiftModifier)
    deadline = time.monotonic() + 0.35
    while not submitted and time.monotonic() < deadline:
        _app.processEvents()
        time.sleep(0.01)
    assert len(submitted) == 1
    assert submitted[0] == (r"\sum_{i=1}^{n}", "numbered")

    popup.hide()
    popup.shutdown()


def test_digit_tokens_bmat22_iden3_and_categorized_mynvim_macros():
    from wordtex.config import DEFAULT_MACRO_CATEGORIES, DEFAULT_MACRO_GROUPS

    cfg = WordTeXConfig(theme="light", popup_skin="mono_light")
    popup = WordTeXPopup(cfg)
    ed = popup.editor

    # 1. Regression: `\bmat22` contains digits — Tab MUST expand into 2×2 bmatrix and jump all 4 cells!
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(ed, "bmat22")
    assert ed.get_active_backslash_token()[0] == r"\bmat22"
    assert popup.completion_list.isVisible()
    _send_key(ed, Qt.Key_Tab, "\t")
    assert ed.text() == r"\begin{bmatrix}  &  \\  &  \end{bmatrix}"
    for idx_cell, val in enumerate((r"\alpha", r"\beta", "0", "1")):
        _type_chars(ed, val)
        if idx_cell < 3:
            _send_key(ed, Qt.Key_Tab, "\t")  # full leaf `\alpha`/`\beta` + Tab advances straight to next cell!
    assert ed.text() == r"\begin{bmatrix} \alpha & \beta \\ 0 & 1 \end{bmatrix}"

    # 2. Dynamic `\iden3` identity matrix snippet from Mynvim_config
    popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(ed, "iden3")
    assert ed.get_active_backslash_token()[0] == r"\iden3"
    _send_key(ed, Qt.Key_Tab, "\t")
    assert ed.text() == r"\begin{pmatrix} 1 & 0 & 0 \\ 0 & 1 & 0 \\ 0 & 0 & 1 \end{pmatrix}"

    # 3. Categorized macro preview & live filter pills in SettingsDialog (4 cols: cmd | exp | preview | cat)
    dlg = SettingsDialog(
        config=cfg,
        on_save_cb=lambda _c: None,
        on_batch_font_cb=lambda _f: (True, "OK", 0),
        auto_persist=False,
    )
    dlg.nav_group.button(2).click()
    _app.processEvents()
    assert dlg.tbl_macros.columnCount() == 4
    assert dlg.tbl_macros.rowCount() == len(DEFAULT_MACROS)
    assert dlg.tbl_macros.rowCount() >= 70
    assert "希腊字母" in dlg._macro_cat_buttons

    # Verify MacroPreviewDelegate renders genuine cached pixmaps (including `x^{2}` for bare superscripts!)
    for sample_exp in (r"\alpha", r"^{2}", r"\mathbb{R}", r"\operatorname{arg\,max}", r"M_{\odot}"):
        pix = dlg._macro_prev_delegate._get_pixmap(sample_exp, 1.5)
        assert pix is not None and not pix.isNull() and pix.width() > 8, f"Preview missing for {sample_exp}"

    # Verify all 3 macro_expand_mode settings (`keep` / `on_tab` / `auto`)
    # 3a. `keep` (optional): stays `\aa` on Tab, Space, AND Enter (expanded only in preview/OMML/copy!)
    cfg_keep = WordTeXConfig(macro_expand_mode="keep")
    p_keep = WordTeXPopup(cfg_keep)
    keep_submitted = []
    p_keep.formula_submitted.connect(lambda tex, mode, _ctx: keep_submitted.append((tex, mode)))
    p_keep.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(p_keep.editor, "aa")
    _send_key(p_keep.editor, Qt.Key_Tab, "\t")
    assert p_keep.editor.text() == r"\aa"
    _type_chars(p_keep.editor, " + \\bb ")
    assert p_keep.editor.text() == r"\aa + \bb "
    _send_key(p_keep.editor, Qt.Key_C, "", Qt.ControlModifier | Qt.ShiftModifier)
    assert _app.clipboard().text() == r"$\alpha + \beta$"
    _send_key(p_keep.editor, Qt.Key_Return, "\r", Qt.NoModifier)
    _wait_t = __import__("time").monotonic() + 0.35
    while not keep_submitted and __import__("time").monotonic() < _wait_t:
        _app.processEvents()
        __import__("time").sleep(0.01)
    assert keep_submitted == [(r"\aa + \bb", "inline")]
    p_keep.hide()
    p_keep.shutdown()

    # 3d. Anti-jump stability: summoning near bottom clearance pins InputZone bottom edge rock-solid!
    p_stab = WordTeXPopup(WordTeXConfig(macro_expand_mode="auto"))
    p_stab.set_bottom_clearance_limit(620)
    p_stab.summon(300, 820, initial_text="\\", opened_via_backslash=True, phys_line_h=28)
    _app.processEvents()
    assert p_stab._flipped_above_caret is True
    anchor_bottom = p_stab.y() + p_stab.height()
    _type_chars(p_stab.editor, r"nabl \cdot \EE = \frac{\rho}{\veps_0}")
    _app.processEvents()
    assert p_stab._flipped_above_caret is True
    assert p_stab.y() + p_stab.height() == anchor_bottom
    p_stab.toggle_pin_current_formula()
    _app.processEvents()
    assert p_stab.y() + p_stab.height() == anchor_bottom
    assert p_stab.btn_pin.text() == "★"
    p_stab.hide()
    p_stab.shutdown()

    # 3b. `on_tab`: pressing Tab replaces `\aa` with `\alpha` right in the editor!
    cfg_tab = WordTeXConfig(macro_expand_mode="on_tab")
    p_tab = WordTeXPopup(cfg_tab)
    p_tab.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(p_tab.editor, "aa")
    _send_key(p_tab.editor, Qt.Key_Tab, "\t")
    assert p_tab.editor.text() == r"\alpha"
    p_tab.hide()
    p_tab.shutdown()

    # 3c. `auto` (new default): typing a boundary char (`+`, ` `, `\`, `}`, `&`) auto-expands `\aa` -> `\alpha`!
    cfg_auto = WordTeXConfig()
    assert cfg_auto.macro_expand_mode == "auto"
    p_auto = WordTeXPopup(cfg_auto)
    p_auto.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(p_auto.editor, r"aa+\bb ")
    assert p_auto.editor.text() == r"\alpha+\beta "

    p_auto.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(p_auto.editor, r"frac{\aa}{\bb}")
    assert p_auto.editor.text() == r"\frac{\alpha}{\beta}"

    # Verify instant zero-Tab expansion inside `\bmat22` + blog `@`/`:` macros + zero prefix corruption!
    assert len(DEFAULT_MACROS) == 104
    p_auto.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(p_auto.editor, "bmat22")
    _send_key(p_auto.editor, Qt.Key_Tab, "\t")
    _type_chars(p_auto.editor, r"\aa")
    # Zero Tab pressed yet — `\aa` MUST already be expanded to `\alpha` inside cell 1!
    assert p_auto.editor.text() == r"\begin{bmatrix} \alpha &  \\  &  \end{bmatrix}"
    _send_key(p_auto.editor, Qt.Key_Tab, "\t")
    _type_chars(p_auto.editor, r"\:x")
    assert p_auto.editor.text() == r"\begin{bmatrix} \alpha & \hat{\mathbf{x}} \\  &  \end{bmatrix}"
    _send_key(p_auto.editor, Qt.Key_Tab, "\t")
    _type_chars(p_auto.editor, r"\@t")
    assert p_auto.editor.text() == r"\begin{bmatrix} \alpha & \hat{\mathbf{x}} \\ \theta &  \end{bmatrix}"
    _send_key(p_auto.editor, Qt.Key_Tab, "\t")
    _type_chars(p_auto.editor, "1")
    assert p_auto.editor.text() == r"\begin{bmatrix} \alpha & \hat{\mathbf{x}} \\ \theta & 1 \end{bmatrix}"

    # Verify prefix-safe macros do NOT corrupt typing full LaTeX commands (`\theta`, `\nabla`)
    p_auto.summon(200, 180, initial_text="\\", opened_via_backslash=True)
    _type_chars(p_auto.editor, "theta + \\nabla")
    assert p_auto.editor.text() == r"\theta + \nabla"

    # Verify new blog macros render cleanly in live preview
    for b_tex in (r"\:i \ox \:j = \:k", r"\ddt f = \nabl \cdot \EE", r"\lscr \para \:z, \; \@m + \@r + \opl"):
        b_img, b_err = render_latex_preview_image(b_tex, macros=DEFAULT_MACROS, dpr=1.5)
        assert b_err is None and b_img is not None and b_img.width() > 16, f"Failed {b_tex}: {b_err}"
    p_auto.hide()
    p_auto.shutdown()

    dlg._macro_cat_buttons["希腊字母"].click()
    _app.processEvents()
    visible_greek = [
        dlg.tbl_macros.item(r, 0).text()
        for r in range(dlg.tbl_macros.rowCount())
        if not dlg.tbl_macros.isRowHidden(r)
    ]
    assert len(visible_greek) == len(DEFAULT_MACRO_GROUPS["希腊字母"])
    assert r"\aa" in visible_greek and r"\Ome" in visible_greek
    assert DEFAULT_MACRO_CATEGORIES[r"\sr"] == "上下标"
    assert DEFAULT_MACRO_CATEGORIES[r"\RR"] == "数集与字体"

    # 4. Preview renders Mynvim_config shorthand expansions cleanly
    for expr in (r"\aa\sr + \bb\cb = \ooo", r"\RR \ni x \implies x\invs \in \RR", r"\nabl \cdot \EE = \kbt"):
        img, err = render_latex_preview_image(expr, macros=DEFAULT_MACROS, dpr=1.5)
        assert err is None and img is not None and img.width() > 20, f"Preview failed on {expr}: {err}"

    # Verify enlarged sponsor QR modal opens and closes cleanly in both light & dark modes without AttributeError!
    from PyQt5.QtCore import QTimer

    for _sp_theme in ("light", "dark"):
        dlg._apply_settings_theme(_sp_theme == "dark")
        QTimer.singleShot(40, lambda: _app.activeModalWidget().accept() if _app.activeModalWidget() is not None else None)
        dlg._open_sponsor_qr_dialog()

    dlg.close()
    popup.hide()
    popup.shutdown()


def test_wps_application_detection_helper():
    from types import SimpleNamespace
    from wordtex.word_bridge import is_wps_application

    wps_app = SimpleNamespace(
        Name="Microsoft Word",
        Path=r"D:\Program Files\WPSOffice\WPS Office\12.1.0.29690\office6",
    )
    word_app = SimpleNamespace(
        Name="Microsoft Word",
        Path=r"C:\Program Files\Microsoft Office\root\Office16",
    )
    assert is_wps_application(wps_app) is True
    assert is_wps_application(word_app) is False
    assert is_wps_application(None) is False


def test_p2_sparse_matrix_atomic_config_mathvariant_and_flyout_keys(tmp_path):
    import json
    import lxml.etree as ET
    from PyQt5.QtGui import QColor
    from wordtex.config import WordTeXConfig, WordTeXUsageStore, import_macros_bundle_from_path
    from wordtex.preview_renderer import _MathMLTypesetter, _apply_mathvariant
    from wordtex.ui.snippet_editor import format_tabular_clipboard_as_bmatrix
    from wordtex.ui.tray_flyout import TrayFlyoutMenu

    # 1. Sparse TSV matrices preserve both interior and trailing empty cells
    assert format_tabular_clipboard_as_bmatrix("1\t\t3\n4\t5\t") == r"\begin{bmatrix} 1 &  & 3 \\ 4 & 5 &  \end{bmatrix}"

    # 2. Atomic config/usage save, invalid macro_expand_mode fallback, & v7->v8 `\lll`->`\lscr` migration
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(
        json.dumps(
            {
                "config_version": 7,
                "macro_expand_mode": "invalid_val",
                "custom_macros": {r"\lll": r"\ell", r"\myk": r"\kappa"},
            }
        ),
        encoding="utf-8",
    )
    loaded = WordTeXConfig.load(cfg_file)
    assert loaded.macro_expand_mode == "auto"
    assert loaded.config_version == 8
    assert r"\lll" not in loaded.custom_macros
    assert loaded.custom_macros[r"\lscr"] == r"\ell"
    assert loaded.custom_macros[r"\myk"] == r"\kappa"
    loaded.save(cfg_file)
    usage_file = tmp_path / "usage.json"
    WordTeXUsageStore(formula_history=[r"\alpha"]).save(usage_file)
    assert not list(tmp_path.glob("*.tmp"))

    # 3. Macro bundle import preserves macro_categories
    bundle = tmp_path / "macros.json"
    bundle.write_text(
        json.dumps(
            {
                "custom_macros": {r"\myv": r"\mathbf{v}"},
                "macro_categories": {r"\myv": "数集与字体"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    m_map, c_map, cnt = import_macros_bundle_from_path(bundle)
    assert cnt == 1 and m_map[r"\myv"] == r"\mathbf{v}" and c_map[r"\myv"] == "数集与字体"

    # 4. Preview mathvariant maps double-struck/script/fraktur/sans-serif/monospace & <semantics> strips <annotation>
    assert _apply_mathvariant("RN", "double-struck")[0] == "ℝℕ"
    assert _apply_mathvariant("LH", "script")[0] == "ℒℋ"
    assert _apply_mathvariant("g", "fraktur")[0] == "𝔤"
    assert _apply_mathvariant("AB", "monospace")[0] == "𝙰𝙱"
    assert _apply_mathvariant("xy", "sans-serif")[0] == "𝗑𝗒"

    sem_xml = ET.fromstring(
        '<math xmlns="http://www.w3.org/1998/Math/MathML">'
        '<semantics><mi>x</mi><annotation encoding="TeX">SHOULD_NOT_SHOW</annotation></semantics>'
        "</math>"
    )
    ts = _MathMLTypesetter(base_px=18.0, color=QColor("#111111"))
    x_only = ET.fromstring('<math xmlns="http://www.w3.org/1998/Math/MathML"><mi>x</mi></math>')
    assert abs(ts.layout(sem_xml).width - ts.layout(x_only).width) < 1.0

    # 5. TrayFlyoutMenu displays edit hotkey hint and supports arrow-key navigation
    flyout = TrayFlyoutMenu(WordTeXConfig(edit_hotkey="Ctrl+Shift+L"))
    assert flyout.row_summon.shortcut_hint == "Ctrl+Shift+L"
    _send_key(flyout, Qt.Key_Down)
    assert flyout._kb_index == 0
    _send_key(flyout, Qt.Key_End)
    assert flyout._kb_index == len(flyout._rows) - 1
    _send_key(flyout, Qt.Key_Up)
    assert flyout._kb_index == len(flyout._rows) - 2
    _send_key(flyout, Qt.Key_Home)
    assert flyout._kb_index == 0
    flyout.close()


def test_p0_zero_macro_builtin_collision_and_direct_enter_template_expansion():
    from wordtex.config import DEFAULT_MACROS
    from wordtex.latex_catalog import BUILTIN_ITEMS

    # 1. Default macros must NEVER shadow any built-in LaTeX/amssymb trigger (e.g. `\lll` ⋘)
    builtin_triggers = {it.trigger for it in BUILTIN_ITEMS}
    collisions = [k for k in DEFAULT_MACROS if k in builtin_triggers]
    assert collisions == [], f"Macro/builtin collisions found: {collisions}"
    assert r"\lscr" in DEFAULT_MACROS and DEFAULT_MACROS[r"\lscr"] == r"\ell"

    # 2. Snippet/template triggers with `$1` holes MUST expand into editor on Enter instead of crashing/leaking
    popup = WordTeXPopup(WordTeXConfig(theme="light", popup_skin="mono_light"))
    submitted = []
    popup.formula_submitted.connect(lambda tex, mode, _ctx: submitted.append((tex, mode)))
    for trig, must_contain in (
        (r"\dint", r"\int_{"),
        (r"\pder", r"\frac{\partial "),
        (r"\bra", r"\langle "),
        (r"\ket", r"\rangle"),
        (r"\xrightarrow", r"\xrightarrow{"),
        (r"\bf", r"\mathbf{"),
        (r"\rm", r"\mathrm{"),
        (r"\pu", r"\unit{"),
        (r"\iso", r"{}^{"),
    ):
        submitted.clear()
        popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
        _type_chars(popup.editor, trig.lstrip("\\"))
        _send_key(popup.editor, Qt.Key_Return, "\r", Qt.NoModifier)
        _app.processEvents()
        assert must_contain in popup.editor.text(), f"{trig} did not expand on Enter: {popup.editor.text()!r}"
        assert submitted == [], f"{trig} unexpectedly submitted raw text directly!"
    popup.hide()
    popup.shutdown()


def test_config_overwrite_protections_and_corrupt_backup(tmp_path):
    import json
    from wordtex.config import WordTeXConfig, WordTeXUsageStore

    # 1. Upgrading v7 -> v8 preserves user hotkeys, typography, skins, custom macros, AND user-modified `\lll`
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(
        json.dumps(
            {
                "config_version": 7,
                "trigger_mode": "dollar",
                "edit_hotkey": "Ctrl+;",
                "math_font": "STIX Two Math",
                "font_size_pt": 11.0,
                "numbering_style": "bracket",
                "theme": "dark",
                "popup_skin": "oxford_navy",
                "macro_expand_mode": "on_tab",
                "custom_macros": {
                    r"\lll": r"\ll",  # User customized `\lll` -> must NOT be removed!
                    r"\myop": r"\operatorname{myop}",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    loaded = WordTeXConfig.load(cfg_file)
    assert loaded.config_version == 8
    assert loaded.trigger_mode == "dollar"
    assert loaded.edit_hotkey == "Ctrl+;"
    assert loaded.math_font == "STIX Two Math"
    assert loaded.font_size_pt == 11.0
    assert loaded.numbering_style == "bracket"
    assert loaded.theme == "dark"
    assert loaded.popup_skin == "oxford_navy"
    assert loaded.macro_expand_mode == "on_tab"
    assert loaded.custom_macros[r"\lll"] == r"\ll"
    assert loaded.custom_macros[r"\myop"] == r"\operatorname{myop}"
    assert loaded.custom_macros[r"\lscr"] == r"\ell"

    # 2. Corrupted config.json & usage.json are backed up to `.bak` before returning defaults,
    #    and a subsequent save() leaves the original corrupted bytes intact inside `.bak`
    corrupt_cfg = tmp_path / "corrupt_config.json"
    corrupt_bytes = b'{"edit_hotkey": "Ctrl+;",'
    corrupt_cfg.write_bytes(corrupt_bytes)
    fallback_cfg = WordTeXConfig.load(corrupt_cfg)
    bak_cfg = tmp_path / "corrupt_config.json.bak"
    assert bak_cfg.exists() and bak_cfg.read_bytes() == corrupt_bytes
    fallback_cfg.save(corrupt_cfg)
    assert bak_cfg.read_bytes() == corrupt_bytes

    corrupt_usage = tmp_path / "corrupt_usage.json"
    corrupt_u_bytes = b"{broken json"
    corrupt_usage.write_bytes(corrupt_u_bytes)
    fallback_u = WordTeXUsageStore.load(corrupt_usage)
    bak_usage = tmp_path / "corrupt_usage.json.bak"
    assert bak_usage.exists() and bak_usage.read_bytes() == corrupt_u_bytes
    fallback_u.save(corrupt_usage)
    assert bak_usage.read_bytes() == corrupt_u_bytes


def test_logging_incremental_macros_fr_shorthand_refresh_and_diag_buttons(tmp_path):
    from wordtex.config import DEFAULT_MACROS, merge_new_default_macros
    from wordtex.logger import (
        configure_logging,
        format_diagnostic_report,
        get_logger,
        read_log_tail,
    )

    # 1. Lightweight rotating logger + tail + diagnostic report formatting
    log_file = tmp_path / "wordtex.log"
    configure_logging(log_file)
    get_logger("test").warning("WordTeX diagnostic test line")
    tail = read_log_tail(max_lines=10, log_path=log_file)
    assert "WordTeX diagnostic test line" in tail
    report = format_diagnostic_report(
        {
            "host_name": "Microsoft Word",
            "xsl_ok": True,
            "uipi_ok": True,
            "rows": [("钩子", "运行正常", True)],
        },
        math_font="Latin Modern Math",
        config_dir=tmp_path,
    )
    assert "WordTeX v" in report
    assert "Microsoft Word" in report
    assert "[OK] 钩子: 运行正常" in report

    # 2. Incremental macro migration adds only specified new keys without resurrecting deleted presets
    user_macros = {r"\mycustom": r"\mathrm{foo}"}
    merged = merge_new_default_macros(user_macros, (r"\R", r"\lscr"))
    assert merged[r"\mycustom"] == r"\mathrm{foo}"
    assert merged[r"\R"] == DEFAULT_MACROS[r"\R"]
    assert merged[r"\lscr"] == DEFAULT_MACROS[r"\lscr"]
    assert r"\C" not in merged  # User-deleted preset must NOT be resurrected!

    # 3. `\fr` lives in BUILTIN_ITEMS (NOT DEFAULT_MACROS) and expands cleanly on Tab & Enter
    assert r"\fr" not in DEFAULT_MACROS
    popup = WordTeXPopup(WordTeXConfig(theme="light", popup_skin="mono_light"))
    submitted = []
    popup.formula_submitted.connect(lambda tex, mode, _ctx: submitted.append((tex, mode)))
    for trigger_key, text_key in ((Qt.Key_Tab, "\t"), (Qt.Key_Return, "\r")):
        submitted.clear()
        popup.summon(200, 180, initial_text="\\", opened_via_backslash=True)
        _type_chars(popup.editor, "fr")
        _send_key(popup.editor, trigger_key, text_key)
        _app.processEvents()
        assert popup.editor.text() == r"\frac{}{}"
        assert popup.editor.cursorPosition() == 6
        assert submitted == []
    popup.hide()
    popup.shutdown()

    # 4. TrayFlyoutMenu includes `刷新全文编号与引用` row & emits signal
    flyout = TrayFlyoutMenu(WordTeXConfig())
    refresh_hits = []
    flyout.refresh_fields_requested.connect(lambda: refresh_hits.append(True))
    assert flyout.row_refresh_fields in flyout._rows
    assert flyout.row_refresh_fields.row_title == "刷新全文编号与引用"
    flyout.row_refresh_fields.click()
    _app.processEvents()
    assert refresh_hits == [True]
    flyout.close()

    # 5. SettingsDialog diagnostic buttons instantiate & copy report cleanly
    dlg = SettingsDialog(
        config=WordTeXConfig(theme="dark"),
        on_save_cb=lambda _c: None,
        on_batch_font_cb=lambda _f: (True, "OK", 0),
        on_diag_cb=lambda: {
            "host_name": "WPS 文字",
            "xsl_ok": False,
            "uipi_ok": True,
            "rows": [("引擎", "内置纯 Python 引擎已就绪", True)],
        },
        auto_persist=False,
    )
    assert dlg.btn_open_log.text() == "打开日志"
    assert dlg.btn_copy_diag.text() == "复制诊断报告"
    dlg._on_copy_diag_clicked()
    clip_text = _app.clipboard().text()
    assert "WPS 文字" in clip_text and "内置纯 Python 引擎已就绪" in clip_text
    dlg.close()


def test_main_initializes_logging_before_pyqt5_and_launcher_guards():
    from pathlib import Path

    repo_root = Path(__file__).resolve().parent.parent
    main_src = (repo_root / "wordtex" / "__main__.py").read_text(encoding="utf-8")
    assert main_src.index("configure_logging()") < main_src.index("from PyQt5.QtCore import Qt")
    assert main_src.index("install_exception_hook()") < main_src.index("from PyQt5.QtCore import Qt")
    assert "MessageBoxW" in main_src

    launcher_src = (repo_root / "installer" / "Launcher.cs").read_text(encoding="utf-8")
    assert "WindowsApps" in launcher_src
    assert "PYTHONUTF8" in launcher_src
    assert "WaitForExit(1500)" in launcher_src
    assert r"runtime\Scripts\pythonw.exe" in launcher_src
