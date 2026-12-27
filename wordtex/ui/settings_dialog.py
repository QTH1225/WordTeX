"""Minimalist multi-page Settings Center for WordTeX with 8 classic popup skins
and modern Windows 11 ClearType typography (Segoe UI + Microsoft YaHei UI).

This module owns the window itself, loading / applying / saving, and the theme switch. The pages
live in `wordtex.ui.settings`."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional

from PyQt5.QtCore import QEventLoop, Qt
from PyQt5.QtGui import QColor, QFont, QPainter, QPalette
from PyQt5.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from wordtex import __version__
from wordtex.config import (
    DEFAULT_MACRO_CATEGORIES,
    DEFAULT_MACROS,
    WordTeXConfig,
    WordTeXUsageStore,
    detect_installed_math_fonts,
    ensure_bundled_fonts_loaded_in_qt,
    format_hotkey_display,
    is_autostart_enabled,
    set_autostart_enabled,
)
from wordtex.i18n import (
    DEFAULT_LANGUAGE,
    btn_text,
    normalize_language,
    skin_name,
    tr,
)
from wordtex.logger import get_logger
from wordtex.ui.icons import create_wordtex_icon, ensure_wordtex_ico_path
from wordtex.ui.settings.about_page import AboutPageMixin
from wordtex.ui.settings.about_page import LicenseViewerDialog as LicenseViewerDialog  # re-exported
from wordtex.ui.settings.diagnostics_page import DiagnosticsPageMixin
from wordtex.ui.settings.general_page import GeneralPageMixin
from wordtex.ui.settings.macros_page import MacrosPageMixin
from wordtex.ui.settings.theme import SETTINGS_LIGHT_PALETTE, build_qss
from wordtex.ui.settings.typography_page import TypographyPageMixin
from wordtex.ui.settings.update_controller import UpdateControllerMixin, _UpdateSignals
from wordtex.ui.settings.widgets import SkinSwatchChip
from wordtex.ui.win11_dwm import (
    DARK_PALETTE,
    ThemePalette,
    apply_native_window_icon,
    apply_win11_window_frame,
    get_skin_palette,
    make_ui_font,
    normalize_skin_id,
    set_win32_window_bg_brush,
    set_window_cloaked,
)
from wordtex.updater import ReleaseInfo, UpdateCheckResult

_log = get_logger("settings_dialog")

DEFAULT_STATUS_HINT = "✓ 所有更改自动实时生效，无需手动保存或重启 Word。"


class SettingsDialog(
    GeneralPageMixin,
    TypographyPageMixin,
    MacrosPageMixin,
    DiagnosticsPageMixin,
    AboutPageMixin,
    UpdateControllerMixin,
    QDialog,
):
    """Minimalist 5-page Settings Center with 8 classic popup skins:
    1. 常规与输入  2. 字体与排版  3. 自定义宏  4. 快捷键与诊断  5. 关于与更新"""

    def __init__(
        self,
        config: WordTeXConfig,
        on_save_cb: Callable[[WordTeXConfig], None],
        on_batch_font_cb: Optional[Callable[[str], tuple[bool, str, int]]],
        parent: QWidget | None = None,
        on_convert_selection_cb: Optional[Callable[[], tuple[bool, str, int]]] = None,
        on_export_selection_cb: Optional[Callable[[], tuple[bool, str, int]]] = None,
        on_diag_cb: Optional[Callable[[], dict]] = None,
        on_quit_for_upgrade_cb: Optional[Callable[[], None]] = None,
        on_check_update_cb: Optional[Callable[[], UpdateCheckResult]] = None,
        on_download_update_cb: Optional[
            Callable[
                [
                    ReleaseInfo,
                    Optional[Callable[[int, int], None]],
                    Optional[Callable[[str], None]],
                    Optional[Callable[[], bool]],
                ],
                tuple[bool, str, Optional[Path]],
            ]
        ] = None,
        on_launch_upgrade_cb: Optional[Callable[[Path, Path, bool], tuple[bool, str]]] = None,
        usage_store: Optional[WordTeXUsageStore] = None,
        auto_persist: bool = True,
        on_notify_cb: Optional[Callable[[str, str], None]] = None,
        on_update_checked_cb: Optional[Callable[[UpdateCheckResult], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._lang: str = normalize_language(getattr(config, "language", DEFAULT_LANGUAGE))
        self.setWindowTitle(self._tr("settings.window_title"))
        self.setWindowIcon(create_wordtex_icon(paused=False))
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.resize(848, 728)
        self.setMinimumSize(784, 560)

        ensure_bundled_fonts_loaded_in_qt()
        self.config = config
        self._usage_store = usage_store
        self._on_save_cb = on_save_cb
        self._on_batch_font_cb = on_batch_font_cb
        self._on_convert_selection_cb = on_convert_selection_cb
        self._on_export_selection_cb = on_export_selection_cb
        self._on_diag_cb = on_diag_cb
        self._on_quit_for_upgrade_cb = on_quit_for_upgrade_cb
        self._on_check_update_cb = on_check_update_cb
        self._on_download_update_cb = on_download_update_cb
        self._on_launch_upgrade_cb = on_launch_upgrade_cb
        self._on_notify_cb = on_notify_cb
        self._on_update_checked_cb = on_update_checked_cb
        self._dismissed: bool = False  # closed by the user (background downloads keep running)
        # When False, neither `config.json` nor the autostart registry entry is written
        self._auto_persist: bool = auto_persist
        self._loading_ui: bool = True
        self._installed_math_fonts = set(detect_installed_math_fonts())
        self._nav_buttons: List[QPushButton] = []
        self._has_update_badge: bool = False
        self._swatch_buttons: Dict[str, SkinSwatchChip] = {}
        self._macro_cat_buttons: Dict[str, QPushButton] = {}
        self._active_macro_category: str = "全部"
        self._diag_value_labels: List[QLabel] = []
        self._themed_labels: Dict[QLabel, str] = {}
        self._status_is_error: bool = False
        self._selected_popup_skin: str = normalize_skin_id(config.popup_skin)
        self._dark: bool = config.theme == "dark"
        self._pal: ThemePalette = DARK_PALETTE if self._dark else SETTINGS_LIGHT_PALETTE

        # In-app update state
        self._update_signals = _UpdateSignals(self)
        self._update_signals.check_done.connect(self._on_manual_check_done)
        self._update_signals.dl_progress.connect(self._on_update_download_progress)
        self._update_signals.dl_status.connect(self._on_update_status_text)
        self._update_signals.dl_done.connect(self._on_update_download_done)
        self._update_state: str = "idle"  # idle | checking | up_to_date | manual | available | downloading | ready
        self._latest_release: Optional[ReleaseInfo] = None
        self._downloaded_installer: Optional[Path] = None
        self._cancel_download_flag: bool = False

        self._sync_native_backing_palette(self._pal)

        self._build_ui()
        if sys.platform == "linux":
            self._row_autostart.hide()
            self._row_numbering.hide()
            self._row_auto_update.hide()
            self.btn_update_action.hide()
        self._load_values()
        self._loading_ui = False
        self._wire_instant_apply_signals()
        self._apply_settings_theme(self._dark)
        self._refresh_diagnostics_card()
        apply_native_window_icon(self, str(ensure_wordtex_ico_path()))

    def _tr(self, key: str, **kwargs: object) -> str:
        return tr(key, self._lang, **kwargs)

    def _sync_native_backing_palette(self, pal: ThemePalette) -> None:
        """Set Qt's native `QPalette` (`Window` / `Base`) BEFORE `winId()` or QSS paints so
        Qt's backing-store buffer initializes directly to `#141414` (dark) instead of white."""
        bg = QColor(pal.bg_window)
        card = QColor(pal.bg_card)
        fg = QColor(pal.text_primary)
        qp = self.palette()
        for role in (QPalette.Window, QPalette.Button, QPalette.AlternateBase):
            qp.setColor(role, bg)
        qp.setColor(QPalette.Base, card)
        qp.setColor(QPalette.WindowText, fg)
        qp.setColor(QPalette.Text, fg)
        self.setPalette(qp)
        self.setAutoFillBackground(True)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(self._pal.bg_window))
        p.end()

    def refresh_for_reopen(self, config: WordTeXConfig) -> None:
        """Fast `< 1 ms` refresh when re-showing a cached `SettingsDialog` instance."""
        self.config = config
        self._installed_math_fonts = set(detect_installed_math_fonts())
        want_dark = config.theme == "dark"
        want_lang = normalize_language(getattr(config, "language", DEFAULT_LANGUAGE))
        lang_changed = want_lang != self._lang
        self._lang = want_lang
        self._loading_ui = True
        self._load_values()
        self._loading_ui = False
        if lang_changed:
            self.retranslate_ui()
        if want_dark != self._dark:
            self._apply_settings_theme(want_dark)
        self._refresh_config_dir_display()
        self._refresh_diagnostics_card()
        self._set_status(self._tr("settings.status_default"))

    def present_without_flash(self) -> None:
        """Present `SettingsDialog` with zero Win32/DWM initial white-frame flash:
        sets Win32 `GCLP_HBRBACKGROUND`, cloaks HWND via `DWMWA_CLOAK` while Qt allocates
        and synchronously repaints its dark backing store, then uncloaks atomically."""
        if self.isVisible():
            if self.isMinimized():
                self.showNormal()
            self.raise_()
            self.activateWindow()
            return

        self._sync_native_backing_palette(self._pal)
        set_win32_window_bg_brush(self, self._pal.bg_window)
        apply_win11_window_frame(self, dark=self._dark, caption_hex=self._pal.bg_window)
        apply_native_window_icon(self, str(ensure_wordtex_ico_path()))

        self.ensurePolished()
        if self.layout() is not None:
            self.layout().activate()

        set_window_cloaked(self, True)
        try:
            super().show()
            self.repaint()
            QApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
        finally:
            set_window_cloaked(self, False)

        self.raise_()
        self.activateWindow()

    def showEvent(self, event) -> None:
        self._dismissed = False
        set_win32_window_bg_brush(self, self._pal.bg_window)
        super().showEvent(event)
        apply_native_window_icon(self, str(ensure_wordtex_ico_path()))

    def done(self, result: int) -> None:
        self._commit_typed_font()
        self._dismissed = True
        super().done(result)

    def _set_label_color(self, label: QLabel, role: str = "muted") -> None:
        """Track a label's semantic color role so theme toggles update it automatically."""
        if not hasattr(self, "_themed_labels"):
            self._themed_labels = {}
        self._themed_labels[label] = role
        color = (
            self._pal.danger_text
            if role == "danger"
            else (self._pal.text_primary if role == "primary" else self._pal.text_muted)
        )
        label.setStyleSheet(f"color: {color};")

    def _set_status(self, text: str, error: bool = False) -> None:
        self._status_is_error = bool(error)
        self._set_label_color(self.status_hint, "danger" if error else "muted")
        self.status_hint.setText(text)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        # --- Minimalist Left Navigation Rail ---
        self.sidebar = QFrame(self)
        self.sidebar.setObjectName("Sidebar")
        self.sidebar.setFixedWidth(188)
        side_v = QVBoxLayout(self.sidebar)
        side_v.setContentsMargins(14, 22, 14, 16)
        side_v.setSpacing(4)

        brand_box = QVBoxLayout()
        brand_box.setContentsMargins(8, 0, 4, 16)
        brand_box.setSpacing(2)
        self.brand_title = QLabel("WordTeX")
        self.brand_title.setFont(make_ui_font(18, QFont.DemiBold))
        self.brand_ver = QLabel(f"v{__version__}")
        self.brand_ver.setFont(make_ui_font(11, QFont.Normal))
        brand_box.addWidget(self.brand_title)
        brand_box.addWidget(self.brand_ver)
        side_v.addLayout(brand_box)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)

        nav_keys = (
            "settings.nav.general",
            "settings.nav.typography",
            "settings.nav.macros",
            "settings.nav.shortcuts",
            "settings.nav.about",
        )
        for idx, nkey in enumerate(nav_keys):
            btn = QPushButton(btn_text(self._tr(nkey)))
            btn.setProperty("navBtn", "true")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFont(make_ui_font(13, QFont.Normal))
            btn.setFixedHeight(35)
            self.nav_group.addButton(btn, idx)
            self._nav_buttons.append(btn)
            side_v.addWidget(btn)

        side_v.addStretch(1)
        body.addWidget(self.sidebar)

        # --- Right Content Stack + Bottom Action Bar ---
        right_wrap = QWidget(self)
        right_v = QVBoxLayout(right_wrap)
        right_v.setContentsMargins(0, 0, 0, 0)
        right_v.setSpacing(0)

        self.pages = QStackedWidget(right_wrap)
        self.pages.addWidget(self._build_page_general())
        self.pages.addWidget(self._build_page_typography())
        self.pages.addWidget(self._build_page_macros())
        self.pages.addWidget(self._build_page_shortcuts())
        self.pages.addWidget(self._build_page_about())
        right_v.addWidget(self.pages, 1)

        self.footer_bar = QFrame(right_wrap)
        self.footer_bar.setObjectName("FooterBar")
        foot_h = QHBoxLayout(self.footer_bar)
        foot_h.setContentsMargins(24, 11, 24, 11)
        foot_h.setSpacing(10)

        self.status_hint = QLabel(self._tr("settings.status_default"))
        self.status_hint.setFont(make_ui_font(12, QFont.Normal))
        foot_h.addWidget(self.status_hint, 1)

        self.btn_cancel = QPushButton(self._tr("settings.btn.reset_all"))
        self.btn_cancel.setProperty("secondaryBtn", "true")
        self.btn_cancel.setFont(make_ui_font(12, QFont.Normal))
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.setMinimumSize(88, 32)
        self.btn_cancel.clicked.connect(self._on_reset_all_defaults)
        foot_h.addWidget(self.btn_cancel)

        self.btn_save = QPushButton(self._tr("settings.btn.done"))
        self.btn_save.setProperty("primaryBtn", "true")
        self.btn_save.setFont(make_ui_font(12, QFont.Normal))
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.setMinimumSize(92, 32)
        self.btn_save.setDefault(True)
        self.btn_save.clicked.connect(self._save_and_accept)
        foot_h.addWidget(self.btn_save)

        right_v.addWidget(self.footer_bar)
        body.addWidget(right_wrap, 1)
        outer.addLayout(body, 1)

        self.nav_group.button(0).setChecked(True)
        self.nav_group.idClicked.connect(self._on_nav_clicked)

    def _wrap_scroll_page(self, title: str, subtitle: str, cards: List[QWidget]) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        container = QWidget()
        container.setObjectName("PageCanvas")
        v = QVBoxLayout(container)
        v.setContentsMargins(24, 18, 24, 18)
        v.setSpacing(11)

        hdr_col = QVBoxLayout()
        hdr_col.setSpacing(3)
        t_lbl = QLabel(title)
        t_lbl.setProperty("role", "pageTitle")
        t_lbl.setFont(make_ui_font(18, QFont.DemiBold))
        s_lbl = QLabel(subtitle)
        s_lbl.setProperty("role", "pageSub")
        s_lbl.setFont(make_ui_font(12, QFont.Normal))
        s_lbl.setWordWrap(True)
        hdr_col.addWidget(t_lbl)
        hdr_col.addWidget(s_lbl)
        v.addLayout(hdr_col)
        scroll.title_label = t_lbl  # type: ignore[attr-defined]
        scroll.subtitle_label = s_lbl  # type: ignore[attr-defined]

        for c in cards:
            v.addWidget(c)
        v.addStretch(1)
        scroll.setWidget(container)
        return scroll

    def _on_nav_clicked(self, idx: int) -> None:
        self.pages.setCurrentIndex(idx)

    def select_page(self, index: int) -> None:
        if 0 <= index < len(self._nav_buttons):
            self._nav_buttons[index].setChecked(True)
            self.pages.setCurrentIndex(index)

    def _set_about_nav_badge(self, has_update: bool) -> None:
        self._has_update_badge = bool(has_update)
        if len(self._nav_buttons) > 4:
            key = "settings.nav.about_badge" if has_update else "settings.nav.about"
            self._nav_buttons[4].setText(btn_text(self._tr(key)))

    def retranslate_ui(self) -> None:
        """Retranslate every Settings Center widget in place without destroying controls or signals."""
        self.setWindowTitle(self._tr("settings.window_title"))
        nav_keys = (
            "settings.nav.general",
            "settings.nav.typography",
            "settings.nav.macros",
            "settings.nav.shortcuts",
        )
        for idx, nkey in enumerate(nav_keys):
            if idx < len(self._nav_buttons):
                self._nav_buttons[idx].setText(btn_text(self._tr(nkey)))
        self._set_about_nav_badge(self._has_update_badge)
        self.btn_cancel.setText(self._tr("settings.btn.reset_all"))
        self.btn_save.setText(self._tr("settings.btn.done"))
        self._set_status(self._tr("settings.status_default"))

        was_loading = self._loading_ui
        self._loading_ui = True
        try:
            self._retranslate_general_page()
            self._retranslate_typography_page()
            self._retranslate_macros_page()
            self._retranslate_diagnostics_page()
            self._retranslate_about_page()
            self._retranslate_update_ui()
        finally:
            self._loading_ui = was_loading

    def apply_pending_update(self, res: UpdateCheckResult) -> None:
        # A running manual check brings its own, newer result
        if self._update_state in ("checking", "downloading", "ready"):
            return
        self._on_update_check_done(res)

    def _wire_instant_apply_signals(self) -> None:
        """Connect all controls so every adjustment applies immediately in real time."""
        for cmb in (
            self.cmb_trigger,
            self.cmb_edit_hotkey,
            self.cmb_macro_expand,
            self.cmb_theme,
            self.cmb_language,
            self.cmb_font_size,
            self.cmb_numbering,
        ):
            cmb.currentIndexChanged.connect(lambda _idx: self._instant_apply_settings())
        # A picked font applies at once; a typed name only when editing finishes (never `A`, `As`, ...)
        self.cmb_font.currentIndexChanged.connect(lambda _idx: self._on_math_font_committed())
        self.cmb_font.lineEdit().editingFinished.connect(self._commit_typed_font)
        for sw in (self.sw_preview, self.sw_autopair, self.sw_display_style, self.sw_auto_update):
            sw.toggled.connect(lambda _c: self._instant_apply_settings())
        self.sw_autostart.toggled.connect(self._on_autostart_toggled)
        self.tbl_macros.itemChanged.connect(self._on_macro_table_item_changed)

    def _on_autostart_toggled(self, checked: bool) -> None:
        if self._loading_ui:
            return
        if not self._auto_persist:
            self._set_status(self._tr("settings.autostart.no_persist"))
        elif set_autostart_enabled(bool(checked)):
            self._set_status(self._tr("settings.autostart.ok"))
        else:
            self._loading_ui = True
            self.sw_autostart.setChecked(is_autostart_enabled())
            self._loading_ui = False
            self._set_status(self._tr("settings.autostart.fail"), error=True)

    def _instant_apply_settings(self, silent_macro_error: bool = True) -> bool:
        """Apply and save every control. An invalid macro row only keeps the macro table unsaved.
        Returns whether everything, including the macros, was accepted and written."""
        if self._loading_ui:
            return False
        problems = self._macro_row_problems()
        self._mark_macro_problems(problems)
        macro_error = problems[0][1] if problems else ""

        self.config.trigger_mode = str(self.cmb_trigger.currentData() or "backslash")
        self.config.edit_hotkey = str(self.cmb_edit_hotkey.currentData() or "Ctrl+\\")
        self.config.macro_expand_mode = str(self.cmb_macro_expand.currentData() or "keep")
        self.config.theme = "dark" if str(self.cmb_theme.currentData()) == "dark" else "light"
        self.config.language = normalize_language(self.cmb_language.currentData())
        self.config.popup_skin = self._selected_popup_skin
        self.config.math_font = self._selected_font_name()
        sz_data = self.cmb_font_size.currentData()
        self.config.font_size_pt = float(sz_data if sz_data is not None else 12.0)
        self.config.display_math_style = self.sw_display_style.isChecked()
        self.config.numbering_style = str(self.cmb_numbering.currentData() or "paren")
        self.config.show_live_preview = self.sw_preview.isChecked()
        self.config.auto_pair_braces = self.sw_autopair.isChecked()
        self.config.auto_check_updates = self.sw_auto_update.isChecked()
        if not problems:
            macros, cats, _err = self._collect_table_macros_with_categories()
            self.config.custom_macros = macros or {}
            self.config.macro_categories = cats
            self._update_macro_category_counts()

        save_error = ""
        if self._auto_persist:
            try:
                self.config.save()
            except OSError as exc:
                _log.warning("Could not save settings: %s", exc)
                save_error = self._tr("settings.status_save_failed", exc=exc)
        self._on_save_cb(self.config)

        if macro_error and not silent_macro_error:
            QMessageBox.warning(
                self,
                self._tr("macros.dlg_fmt_title"),
                self._tr("macros.dlg_fmt_body_save", err=macro_error),
            )
        if save_error:
            self._set_status(f"! {save_error}", error=True)
        elif macro_error:
            self._set_status(self._tr("settings.status_macro_partial", err=macro_error), error=True)
        else:
            self._set_status(self._tr("settings.status_applied"))
        return not macro_error and not save_error

    def _apply_settings_theme(self, dark: bool) -> None:
        self._dark = dark
        pal: ThemePalette = DARK_PALETTE if dark else SETTINGS_LIGHT_PALETTE
        self._pal = pal
        self._sync_native_backing_palette(pal)
        for area in self.findChildren(QScrollArea):
            vp = area.viewport()
            if vp is not None:
                vp_pal = vp.palette()
                vp_pal.setColor(QPalette.Window, QColor(pal.bg_window))
                vp_pal.setColor(QPalette.Base, QColor(pal.bg_window))
                vp.setPalette(vp_pal)

        skin_pal = get_skin_palette(self._selected_popup_skin)
        self.skin_name_lbl.setText(
            self._tr("general.skin_selected", name=skin_name(skin_pal.skin_id, skin_pal.name, self._lang))
        )

        for sw in (self.sw_preview, self.sw_autopair, self.sw_autostart, self.sw_display_style, self.sw_auto_update):
            sw.set_theme(pal.accent, dark, knob_on_hex=pal.accent_fg)

        for cmb in (
            self.cmb_trigger,
            self.cmb_edit_hotkey,
            self.cmb_macro_expand,
            self.cmb_theme,
            self.cmb_language,
            self.cmb_font,
            self.cmb_font_size,
            self.cmb_numbering,
        ):
            cmb.set_theme_mode(dark, pal.text_secondary)

        for chip in self._swatch_buttons.values():
            chip.set_settings_dark(dark)
        if hasattr(self, "_macro_prev_delegate"):
            self._macro_prev_delegate.set_dark(dark)
            self.tbl_macros.viewport().update()
        if hasattr(self, "_macro_cat_delegate"):
            self._macro_cat_delegate.set_dark(dark)

        self.setStyleSheet(build_qss(pal, dark))
        self.brand_title.setStyleSheet(f"color: {pal.text_primary}; font-weight: 600;")
        self._set_label_color(self.brand_ver, "muted")
        self._set_label_color(self.status_hint, "danger" if getattr(self, "_status_is_error", False) else "muted")
        for lbl, role in list(getattr(self, "_themed_labels", {}).items()):
            try:
                self._set_label_color(lbl, role)
            except RuntimeError:
                self._themed_labels.pop(lbl, None)
        for lbl_name in ("batch_result_lbl", "convert_result_lbl", "export_result_lbl"):
            lbl = getattr(self, lbl_name, None)
            if lbl is not None and lbl not in getattr(self, "_themed_labels", {}):
                self._set_label_color(lbl, "primary")
        if hasattr(self, "lbl_update_status"):
            self._set_update_status_role(getattr(self, "_update_status_role", "muted"))
        if hasattr(self, "_last_diag"):
            self._render_diag_rows(self._last_diag.get("rows", []))
        self._update_font_preview_strip(self._selected_font_name())
        apply_win11_window_frame(self, dark=dark, caption_hex=pal.bg_window)

    def _load_values(self) -> None:
        idx_trig = self.cmb_trigger.findData(self.config.trigger_mode)
        if idx_trig >= 0:
            self.cmb_trigger.setCurrentIndex(idx_trig)

        idx_mexp = self.cmb_macro_expand.findData(self.config.macro_expand_mode)
        if idx_mexp >= 0:
            self.cmb_macro_expand.setCurrentIndex(idx_mexp)

        idx_hk = self.cmb_edit_hotkey.findData(self.config.edit_hotkey)
        if idx_hk >= 0:
            self.cmb_edit_hotkey.setCurrentIndex(idx_hk)
        else:
            disp = format_hotkey_display(self.config.edit_hotkey)
            self.cmb_edit_hotkey.addItem(disp, self.config.edit_hotkey)
            self.cmb_edit_hotkey.setCurrentIndex(self.cmb_edit_hotkey.count() - 1)
        self._on_edit_hotkey_selection_changed()

        self._selected_popup_skin = normalize_skin_id(self.config.popup_skin)
        if self._selected_popup_skin in self._swatch_buttons:
            self._swatch_buttons[self._selected_popup_skin].setChecked(True)

        settings_mode = "dark" if self.config.theme == "dark" else "light"
        idx_theme = self.cmb_theme.findData(settings_mode)
        if idx_theme >= 0:
            self.cmb_theme.setCurrentIndex(idx_theme)

        lang_code = normalize_language(getattr(self.config, "language", DEFAULT_LANGUAGE))
        idx_lang = self.cmb_language.findData(lang_code)
        if idx_lang >= 0:
            self.cmb_language.setCurrentIndex(idx_lang)

        idx_font = self.cmb_font.findData(self.config.math_font)
        if idx_font >= 0:
            self.cmb_font.setCurrentIndex(idx_font)
        else:
            self.cmb_font.setEditText(self.config.math_font)
        self._on_math_font_text_changed()

        target_pt = float(self.config.font_size_pt)
        matched_sz_idx = -1
        for i in range(self.cmb_font_size.count()):
            item_val = self.cmb_font_size.itemData(i)
            if item_val is not None and abs(float(item_val) - target_pt) < 0.05:
                matched_sz_idx = i
                break
        if matched_sz_idx >= 0:
            self.cmb_font_size.setCurrentIndex(matched_sz_idx)
        else:
            self.cmb_font_size.addItem(f"{target_pt:g} pt", target_pt)
            self.cmb_font_size.setCurrentIndex(self.cmb_font_size.count() - 1)

        self.sw_display_style.setChecked(self.config.display_math_style)

        num_style = "chapter_dot" if self.config.numbering_style == "chapter" else self.config.numbering_style
        idx_num = self.cmb_numbering.findData(num_style)
        if idx_num >= 0:
            self.cmb_numbering.setCurrentIndex(idx_num)

        self.sw_preview.setChecked(self.config.show_live_preview)
        self.sw_autopair.setChecked(self.config.auto_pair_braces)
        self.sw_autostart.setChecked(is_autostart_enabled())
        self.sw_auto_update.setChecked(bool(self.config.auto_check_updates))

        self._populate_macros_table(self.config.custom_macros, self.config.macro_categories)

    def _on_reset_all_defaults(self) -> None:
        ans = QMessageBox.question(
            self,
            self._tr("settings.dlg.reset_title"),
            self._tr("settings.dlg.reset_body"),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return
        defaults = WordTeXConfig()
        self.config.trigger_mode = defaults.trigger_mode
        self.config.edit_hotkey = defaults.edit_hotkey
        self.config.macro_expand_mode = defaults.macro_expand_mode
        self.config.theme = defaults.theme
        self.config.language = defaults.language
        self.config.popup_skin = defaults.popup_skin
        self.config.math_font = defaults.math_font
        self.config.font_size_pt = defaults.font_size_pt
        self.config.display_math_style = defaults.display_math_style
        self.config.numbering_style = defaults.numbering_style
        self.config.show_live_preview = defaults.show_live_preview
        self.config.auto_pair_braces = defaults.auto_pair_braces
        self.config.auto_check_updates = defaults.auto_check_updates
        self.config.custom_macros = dict(DEFAULT_MACROS)
        self.config.macro_categories = dict(DEFAULT_MACRO_CATEGORIES)
        self._lang = normalize_language(self.config.language)
        self._loading_ui = True
        self._load_values()
        self._loading_ui = False
        self.retranslate_ui()
        self._apply_settings_theme(self.config.theme == "dark")
        applied = self._instant_apply_settings()
        self._refresh_diagnostics_card()
        if applied:
            self._set_status(self._tr("settings.status_reset_done"))

    def _save_and_accept(self) -> None:
        if not self._instant_apply_settings(silent_macro_error=False):
            if self._macro_row_problems():
                return
            # Staying open would not help (e.g. the config folder is offline): say so, then close
            QMessageBox.warning(
                self,
                self._tr("settings.dlg.save_failed_title"),
                self.status_hint.text().lstrip("! "),
            )
        # Re-register so the startup entry follows a moved or upgraded installation
        if self._auto_persist and self.sw_autostart.isChecked() and not set_autostart_enabled(True):
            QMessageBox.warning(
                self,
                self._tr("settings.dlg.autostart_failed_title"),
                self._tr("settings.dlg.autostart_failed_body"),
            )
        self.accept()
