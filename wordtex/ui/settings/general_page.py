"""Settings page 1: popup skin, trigger keys, appearance, and input switches."""

from __future__ import annotations

from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import QButtonGroup, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from wordtex.config import EDIT_HOTKEY_PRESETS, MACRO_EXPAND_MODES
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
        sk_title = QLabel("Word 公式输入框皮肤")
        sk_title.setProperty("role", "rowTitle")
        sk_title.setFont(make_ui_font(13, QFont.Normal))
        self.skin_name_lbl = QLabel("")
        self.skin_name_lbl.setProperty("role", "rowSub")
        self.skin_name_lbl.setFont(make_ui_font(12, QFont.Normal))
        skin_hdr.addWidget(sk_title)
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
            self.skin_group.addButton(chip, idx)
            self._swatch_buttons[preset.skin_id] = chip
            chip.clicked.connect(lambda _checked=False, sid=preset.skin_id: self._on_popup_skin_selected(sid))
            grid.addWidget(chip, idx // 4, idx % 4)

        cs_v.addLayout(grid)

        # Card 1: Trigger, Edit Shortcut & Settings Light/Dark Appearance
        card1 = _make_card()
        c1_v = QVBoxLayout(card1)
        c1_v.setContentsMargins(0, 0, 0, 0)
        c1_v.setSpacing(0)

        self.cmb_trigger = FluentComboBox()
        self.cmb_trigger.setFixedWidth(268)
        self.cmb_trigger.addItem(r"直接按 \ 键唤起 (推荐)", "backslash")
        self.cmb_trigger.addItem("按 $ 键唤起 (Markdown 风格)", "dollar")
        self.cmb_trigger.addItem("仅通过快捷键唤起", "hotkey")
        c1_v.addWidget(
            _make_setting_row(
                "公式唤起方式",
                r"仅在 Word 正文生效；连按两次触发键（\ 或 $）输出原字符",
                self.cmb_trigger,
            )
        )
        c1_v.addWidget(_make_divider())

        self.cmb_edit_hotkey = FluentComboBox()
        self.cmb_edit_hotkey.setFixedWidth(268)
        for spec, label in EDIT_HOTKEY_PRESETS:
            self.cmb_edit_hotkey.addItem(label, spec)
        self.cmb_edit_hotkey.currentIndexChanged.connect(self._on_edit_hotkey_selection_changed)
        c1_v.addWidget(
            _make_setting_row(
                "唤起 / 二次编辑快捷键",
                "光标位于已有公式内按此键可无损还原 LaTeX 二次编辑，其他位置则新建公式",
                self.cmb_edit_hotkey,
            )
        )
        c1_v.addWidget(_make_divider())

        self.cmb_macro_expand = FluentComboBox()
        self.cmb_macro_expand.setFixedWidth(268)
        for mode_val, mode_label in MACRO_EXPAND_MODES:
            self.cmb_macro_expand.addItem(mode_label, mode_val)
        c1_v.addWidget(
            _make_setting_row(
                "自定义宏展开时机",
                r"可选输 \aa 后自动展开为 \alpha、仅 Tab 展开，或不展开（输入框保留简写，预览与上屏自动转换）",
                self.cmb_macro_expand,
            )
        )
        c1_v.addWidget(_make_divider())

        self.cmb_theme = FluentComboBox()
        self.cmb_theme.setFixedWidth(268)
        self.cmb_theme.addItem("明色模式 (清爽浅色)", "light")
        self.cmb_theme.addItem("暗色模式 (深色沉浸)", "dark")
        self.cmb_theme.currentIndexChanged.connect(self._on_settings_theme_changed)
        c1_v.addWidget(
            _make_setting_row(
                "设置界面外观",
                "切换设置中心窗口的明色或暗色外观",
                self.cmb_theme,
            )
        )

        # Card 2: Input Switches
        card2 = _make_card()
        c2_v = QVBoxLayout(card2)
        c2_v.setContentsMargins(0, 0, 0, 0)
        c2_v.setSpacing(0)

        self.sw_preview = FluentToggleSwitch(checked=True)
        c2_v.addWidget(
            _make_setting_row(
                "实时公式渲染预览",
                "输入公式后自动展开实时排版预览，空态自动收起保持小巧",
                self.sw_preview,
            )
        )
        c2_v.addWidget(_make_divider())

        self.sw_autopair = FluentToggleSwitch(checked=True)
        c2_v.addWidget(
            _make_setting_row(
                "括号自动配对与选区包裹",
                "输入 { 自动补全 }；选中表达式按 /、{、(、[ 自动包裹为分式或括号",
                self.sw_autopair,
            )
        )
        c2_v.addWidget(_make_divider())

        self.sw_autostart = FluentToggleSwitch(checked=False)
        c2_v.addWidget(
            _make_setting_row(
                "开机自动启动",
                "登录系统时静默常驻托盘，打开 Word 即可直接输入公式",
                self.sw_autostart,
            )
        )

        return self._wrap_scroll_page(
            "常规与输入",
            "切换经典界面皮肤，配置触发按键、编辑快捷键与输入辅助选项。",
            [card_skins, card1, card2],
        )

    def _on_popup_skin_selected(self, skin_id: str) -> None:
        sid = normalize_skin_id(skin_id)
        self._selected_popup_skin = sid
        if sid in self._swatch_buttons:
            self._swatch_buttons[sid].setChecked(True)
        skin_pal = get_skin_palette(sid)
        self.skin_name_lbl.setText(f"已选：{skin_pal.name}")
        for chip in self._swatch_buttons.values():
            chip.update()
        self._instant_apply_settings()

    def _on_settings_theme_changed(self) -> None:
        mode = str(self.cmb_theme.currentData() or "light")
        self._apply_settings_theme(mode == "dark")

    def _on_edit_hotkey_selection_changed(self) -> None:
        spec = str(self.cmb_edit_hotkey.currentData() or self.config.edit_hotkey or "Ctrl+\\")
        self.edit_hotkey_cluster.set_shortcut(
            groups=[self._hotkey_to_keycap_group(spec)],
            scope_prefix="Word 正文",
        )
        self.edit_hotkey_cluster.style().unpolish(self.edit_hotkey_cluster)
        self.edit_hotkey_cluster.style().polish(self.edit_hotkey_cluster)
