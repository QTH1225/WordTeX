"""Settings page 1: popup skin, trigger keys, appearance, and input switches."""

from __future__ import annotations

from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import QButtonGroup, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from wordtex.config import EDIT_HOTKEY_PRESETS, MACRO_EXPAND_MODES, format_hotkey_display
from wordtex.i18n import (
    SUPPORTED_LANGUAGES,
    edit_hotkey_label,
    macro_expand_label,
    normalize_language,
    skin_name,
)
from wordtex.ui.icons import FluentToggleSwitch
from wordtex.ui.settings.widgets import (
    FluentComboBox,
    SkinSwatchChip,
    _make_card,
    _make_divider,
    _make_setting_row,
)
from wordtex.ui.win11_dwm import SKIN_PRESETS, get_skin_palette, make_ui_font, normalize_skin_id


class GeneralPageMixin:
    def _build_page_general(self) -> QWidget:
        # Card 0: 8 Classic Skins Visual Swatch Grid (exclusively for the Word Formula Popup!)
        card_skins = _make_card()
        cs_v = QVBoxLayout(card_skins)
        cs_v.setContentsMargins(16, 12, 16, 13)
        cs_v.setSpacing(9)

        skin_hdr = QHBoxLayout()
        skin_hdr.setSpacing(8)
        self._gen_skin_title = QLabel(self._tr("general.skin_title"))
        self._gen_skin_title.setProperty("role", "rowTitle")
        self._gen_skin_title.setFont(make_ui_font(13, QFont.Normal))
        self.skin_name_lbl = QLabel("")
        self.skin_name_lbl.setProperty("role", "rowSub")
        self.skin_name_lbl.setFont(make_ui_font(12, QFont.Normal))
        skin_hdr.addWidget(self._gen_skin_title)
        skin_hdr.addStretch(1)
        skin_hdr.addWidget(self.skin_name_lbl)
        cs_v.addLayout(skin_hdr)

        self.skin_group = QButtonGroup(self)
        self.skin_group.setExclusive(True)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)

        for idx, preset in enumerate(SKIN_PRESETS):
            chip = SkinSwatchChip(preset, card_skins)
            chip.set_labels(
                skin_name(preset.skin_id, preset.short_name, self._lang, short=True),
                skin_name(preset.skin_id, preset.name, self._lang, short=False),
            )
            self.skin_group.addButton(chip, idx)
            self._swatch_buttons[preset.skin_id] = chip
            chip.clicked.connect(lambda _checked=False, sid=preset.skin_id: self._on_popup_skin_selected(sid))
            grid.addWidget(chip, idx // 4, idx % 4)

        cs_v.addLayout(grid)

        # Card 1: Trigger, Edit Shortcut, Macro Expansion, Appearance & Language
        card1 = _make_card()
        c1_v = QVBoxLayout(card1)
        c1_v.setContentsMargins(0, 0, 0, 0)
        c1_v.setSpacing(0)

        self.cmb_trigger = FluentComboBox()
        self.cmb_trigger.setFixedWidth(276)
        self.cmb_trigger.addItem(self._tr("general.trigger.backslash"), "backslash")
        self.cmb_trigger.addItem(self._tr("general.trigger.dollar"), "dollar")
        self.cmb_trigger.addItem(self._tr("general.trigger.hotkey"), "hotkey")
        self._row_trigger = _make_setting_row(
            self._tr("general.trigger_title"),
            self._tr("general.trigger_subtitle"),
            self.cmb_trigger,
        )
        c1_v.addWidget(self._row_trigger)
        c1_v.addWidget(_make_divider())

        self.cmb_edit_hotkey = FluentComboBox()
        self.cmb_edit_hotkey.setFixedWidth(276)
        for spec, label in EDIT_HOTKEY_PRESETS:
            self.cmb_edit_hotkey.addItem(edit_hotkey_label(spec, label, self._lang), spec)
        self.cmb_edit_hotkey.currentIndexChanged.connect(self._on_edit_hotkey_selection_changed)
        self._row_edit_hotkey = _make_setting_row(
            self._tr("general.edit_hotkey_title"),
            self._tr("general.edit_hotkey_subtitle"),
            self.cmb_edit_hotkey,
        )
        c1_v.addWidget(self._row_edit_hotkey)
        c1_v.addWidget(_make_divider())

        self.cmb_macro_expand = FluentComboBox()
        self.cmb_macro_expand.setFixedWidth(276)
        for mode_val, mode_label in MACRO_EXPAND_MODES:
            self.cmb_macro_expand.addItem(macro_expand_label(mode_val, mode_label, self._lang), mode_val)
        self._row_macro_expand = _make_setting_row(
            self._tr("general.macro_expand_title"),
            self._tr("general.macro_expand_subtitle"),
            self.cmb_macro_expand,
        )
        c1_v.addWidget(self._row_macro_expand)
        c1_v.addWidget(_make_divider())

        self.cmb_theme = FluentComboBox()
        self.cmb_theme.setFixedWidth(276)
        self.cmb_theme.addItem(self._tr("general.theme.light"), "light")
        self.cmb_theme.addItem(self._tr("general.theme.dark"), "dark")
        self.cmb_theme.currentIndexChanged.connect(self._on_settings_theme_changed)
        self._row_theme = _make_setting_row(
            self._tr("general.theme_title"),
            self._tr("general.theme_subtitle"),
            self.cmb_theme,
        )
        c1_v.addWidget(self._row_theme)
        c1_v.addWidget(_make_divider())

        self.cmb_language = FluentComboBox()
        self.cmb_language.setFixedWidth(276)
        for lang_code, lang_name in SUPPORTED_LANGUAGES:
            self.cmb_language.addItem(lang_name, lang_code)
        self.cmb_language.currentIndexChanged.connect(self._on_language_changed)
        self._row_language = _make_setting_row(
            self._tr("general.language_title"),
            self._tr("general.language_subtitle"),
            self.cmb_language,
        )
        c1_v.addWidget(self._row_language)

        # Card 2: Input Switches
        card2 = _make_card()
        c2_v = QVBoxLayout(card2)
        c2_v.setContentsMargins(0, 0, 0, 0)
        c2_v.setSpacing(0)

        self.sw_preview = FluentToggleSwitch(checked=True)
        self._row_preview = _make_setting_row(
            self._tr("general.preview_title"),
            self._tr("general.preview_subtitle"),
            self.sw_preview,
        )
        c2_v.addWidget(self._row_preview)
        c2_v.addWidget(_make_divider())

        self.sw_autopair = FluentToggleSwitch(checked=True)
        self._row_autopair = _make_setting_row(
            self._tr("general.autopair_title"),
            self._tr("general.autopair_subtitle"),
            self.sw_autopair,
        )
        c2_v.addWidget(self._row_autopair)
        c2_v.addWidget(_make_divider())

        self.sw_autostart = FluentToggleSwitch(checked=False)
        self._row_autostart = _make_setting_row(
            self._tr("general.autostart_title"),
            self._tr("general.autostart_subtitle"),
            self.sw_autostart,
        )
        c2_v.addWidget(self._row_autostart)

        self._page_general = self._wrap_scroll_page(
            self._tr("general.title"),
            self._tr("general.subtitle"),
            [card_skins, card1, card2],
        )
        return self._page_general

    def _retranslate_general_page(self) -> None:
        self._page_general.title_label.setText(self._tr("general.title"))
        self._page_general.subtitle_label.setText(self._tr("general.subtitle"))
        self._gen_skin_title.setText(self._tr("general.skin_title"))
        skin_pal = get_skin_palette(self._selected_popup_skin)
        self.skin_name_lbl.setText(
            self._tr("general.skin_selected", name=skin_name(skin_pal.skin_id, skin_pal.name, self._lang))
        )
        for preset in SKIN_PRESETS:
            chip = self._swatch_buttons.get(preset.skin_id)
            if chip is not None:
                chip.set_labels(
                    skin_name(preset.skin_id, preset.short_name, self._lang, short=True),
                    skin_name(preset.skin_id, preset.name, self._lang, short=False),
                )

        self._row_trigger.title_label.setText(self._tr("general.trigger_title"))
        self._row_trigger.subtitle_label.setText(self._tr("general.trigger_subtitle"))
        for i, key in enumerate(
            ("general.trigger.backslash", "general.trigger.dollar", "general.trigger.hotkey")
        ):
            if i < self.cmb_trigger.count():
                self.cmb_trigger.setItemText(i, self._tr(key))

        self._row_edit_hotkey.title_label.setText(self._tr("general.edit_hotkey_title"))
        self._row_edit_hotkey.subtitle_label.setText(self._tr("general.edit_hotkey_subtitle"))
        preset_map = dict(EDIT_HOTKEY_PRESETS)
        for i in range(self.cmb_edit_hotkey.count()):
            spec = str(self.cmb_edit_hotkey.itemData(i) or "")
            raw_lbl = preset_map.get(spec, format_hotkey_display(spec))
            self.cmb_edit_hotkey.setItemText(i, edit_hotkey_label(spec, raw_lbl, self._lang))

        self._row_macro_expand.title_label.setText(self._tr("general.macro_expand_title"))
        self._row_macro_expand.subtitle_label.setText(self._tr("general.macro_expand_subtitle"))
        expand_map = dict(MACRO_EXPAND_MODES)
        for i in range(self.cmb_macro_expand.count()):
            mode_val = str(self.cmb_macro_expand.itemData(i) or "")
            self.cmb_macro_expand.setItemText(
                i, macro_expand_label(mode_val, expand_map.get(mode_val, mode_val), self._lang)
            )

        self._row_theme.title_label.setText(self._tr("general.theme_title"))
        self._row_theme.subtitle_label.setText(self._tr("general.theme_subtitle"))
        for i, key in enumerate(("general.theme.light", "general.theme.dark")):
            if i < self.cmb_theme.count():
                self.cmb_theme.setItemText(i, self._tr(key))

        self._row_language.title_label.setText(self._tr("general.language_title"))
        self._row_language.subtitle_label.setText(self._tr("general.language_subtitle"))

        self._row_preview.title_label.setText(self._tr("general.preview_title"))
        self._row_preview.subtitle_label.setText(self._tr("general.preview_subtitle"))
        self._row_autopair.title_label.setText(self._tr("general.autopair_title"))
        self._row_autopair.subtitle_label.setText(self._tr("general.autopair_subtitle"))
        self._row_autostart.title_label.setText(self._tr("general.autostart_title"))
        self._row_autostart.subtitle_label.setText(self._tr("general.autostart_subtitle"))
        self._on_edit_hotkey_selection_changed()

    def _on_popup_skin_selected(self, skin_id: str) -> None:
        sid = normalize_skin_id(skin_id)
        self._selected_popup_skin = sid
        if sid in self._swatch_buttons:
            self._swatch_buttons[sid].setChecked(True)
        skin_pal = get_skin_palette(sid)
        self.skin_name_lbl.setText(
            self._tr("general.skin_selected", name=skin_name(skin_pal.skin_id, skin_pal.name, self._lang))
        )
        for chip in self._swatch_buttons.values():
            chip.update()
        self._instant_apply_settings()

    def _on_settings_theme_changed(self) -> None:
        mode = str(self.cmb_theme.currentData() or "light")
        self._apply_settings_theme(mode == "dark")

    def _on_language_changed(self) -> None:
        if self._loading_ui:
            return
        new_lang = normalize_language(self.cmb_language.currentData())
        if new_lang == self._lang:
            return
        self._lang = new_lang
        self.retranslate_ui()

    def _on_edit_hotkey_selection_changed(self) -> None:
        spec = str(self.cmb_edit_hotkey.currentData() or self.config.edit_hotkey or "Ctrl+\\")
        self.edit_hotkey_cluster.set_shortcut(
            groups=[self._hotkey_to_keycap_group(spec)],
            scope_prefix=self._tr("diag.scope.word_body"),
        )
        self.edit_hotkey_cluster.style().unpolish(self.edit_hotkey_cluster)
        self.edit_hotkey_cluster.style().polish(self.edit_hotkey_cluster)
