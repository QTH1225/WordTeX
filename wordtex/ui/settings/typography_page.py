"""Settings page 2: math font, size, numbering style, and document batch tools."""

from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from wordtex.config import (
    FONT_SIZE_PRESETS,
    KNOWN_MATH_FONTS,
    bundled_font_path,
    detect_installed_math_fonts,
    install_bundled_math_font,
)
from wordtex.ui.icons import FluentToggleSwitch
from wordtex.ui.settings.widgets import FluentComboBox, _make_card, _make_divider, _make_setting_row
from wordtex.ui.win11_dwm import UI_FONT_CSS, make_ui_font


class TypographyPageMixin:
    def _build_page_typography(self) -> QWidget:
        card1 = _make_card()
        c1_v = QVBoxLayout(card1)
        c1_v.setContentsMargins(0, 0, 0, 0)
        c1_v.setSpacing(0)

        self.cmb_font = FluentComboBox()
        self.cmb_font.setEditable(True)
        self.cmb_font.setFixedWidth(268)
        installed_list = detect_installed_math_fonts()
        seen = set()
        for f in installed_list + KNOWN_MATH_FONTS:
            if f not in seen:
                seen.add(f)
                suffix = " (已安装)" if f in installed_list else ""
                self.cmb_font.addItem(f"{f}{suffix}", f)
        self.cmb_font.currentTextChanged.connect(self._on_math_font_text_changed)
        self.cmb_font.activated.connect(self._on_font_dropdown_item_picked)

        self._font_row = _make_setting_row(
            "默认 LaTeX 数学字体",
            "Latin Modern Math 还原经典 TeX 字形；STIX Two Math 适合搭配 Times 正文",
            self.cmb_font,
        )
        c1_v.addWidget(self._font_row)

        # Live OpenType Math Glyph Comparison Strip + One-Click Silent Font Installer
        self.font_preview_strip = QFrame()
        self.font_preview_strip.setObjectName("FontPreviewStrip")
        self.font_preview_strip.setFixedHeight(42)
        fp_h = QHBoxLayout(self.font_preview_strip)
        fp_h.setContentsMargins(16, 4, 16, 4)
        fp_h.setSpacing(12)

        fp_tag = QLabel("字形实时预览")
        fp_tag.setProperty("role", "rowSub")
        fp_tag.setFont(make_ui_font(11, QFont.Normal))
        fp_h.addWidget(fp_tag)

        self.font_glyph_sample = QLabel("∫ f(x) dx = √π / 2   ·   ∑ αᵢ = ∂ℒ/∂θ   ·   ∀x ∈ ℝⁿ")
        self.font_glyph_sample.setObjectName("FontGlyphSample")
        self.font_glyph_sample.setFixedHeight(32)
        self.font_glyph_sample.setMinimumWidth(80)
        self.font_glyph_sample.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        fp_h.addWidget(self.font_glyph_sample, 1)

        self.font_install_badge = QLabel("✓ 系统已安装")
        self.font_install_badge.setProperty("role", "rowSub")
        self.font_install_badge.setFont(make_ui_font(11, QFont.Normal))
        fp_h.addWidget(self.font_install_badge)

        self.btn_install_font = QPushButton("一键免权限安装")
        self.btn_install_font.setProperty("primaryBtn", "true")
        self.btn_install_font.setFont(make_ui_font(11, QFont.Normal))
        self.btn_install_font.setCursor(Qt.PointingHandCursor)
        self.btn_install_font.setFixedHeight(27)
        self.btn_install_font.clicked.connect(self._on_click_install_bundled_font)
        self.btn_install_font.hide()
        fp_h.addWidget(self.btn_install_font)

        c1_v.addWidget(self.font_preview_strip)
        c1_v.addWidget(_make_divider())

        self.cmb_font_size = FluentComboBox()
        self.cmb_font_size.setFixedWidth(268)
        for pt_val, label in FONT_SIZE_PRESETS:
            self.cmb_font_size.addItem(label, pt_val)
        c1_v.addWidget(
            _make_setting_row(
                "公式默认字号",
                "默认 12 pt（小四号）；选“跟随当前段落字号”则自动继承正文大小",
                self.cmb_font_size,
            )
        )
        c1_v.addWidget(_make_divider())

        self.sw_display_style = FluentToggleSwitch(checked=False)
        c1_v.addWidget(
            _make_setting_row(
                "行内公式强制使用展式尺寸 (Display Style)",
                r"默认关闭（推荐）：遵循 LaTeX 论文规范，行内用紧凑小字型不撑乱行距，行间自动用舒展大字型；个别行内分式可用 \dfrac 单独放大",
                self.sw_display_style,
            )
        )
        c1_v.addWidget(_make_divider())

        self.cmb_numbering = FluentComboBox()
        self.cmb_numbering.setFixedWidth(268)
        self.cmb_numbering.addItem("连续圆括号：(1), (2), (3)", "paren")
        self.cmb_numbering.addItem("章号连字符：(1-1), (1-2), (2-1)", "chapter_hyphen")
        self.cmb_numbering.addItem("章号圆点：(1.1), (1.2), (2.1)", "chapter_dot")
        self.cmb_numbering.addItem("连续方括号：[1], [2], [3]", "bracket")
        c1_v.addWidget(
            _make_setting_row(
                "论文右编号公式样式",
                r"自适应单栏、双栏与表格列宽；输入框键入 \ref 可快速插入公式交叉引用",
                self.cmb_numbering,
            )
        )

        # Card 2: Document Batch Tools (Unify Math Font + Convert $...$ LaTeX Text)
        card2 = _make_card()
        c2_v = QVBoxLayout(card2)
        c2_v.setContentsMargins(0, 0, 0, 0)
        c2_v.setSpacing(0)

        unify_wrap = QWidget()
        u_v = QVBoxLayout(unify_wrap)
        u_v.setContentsMargins(16, 11, 16, 11)
        u_v.setSpacing(6)
        top_h = QHBoxLayout()
        top_h.setSpacing(16)
        txt_v = QVBoxLayout()
        txt_v.setSpacing(3)
        t_lbl = QLabel("统一当前文档公式字体")
        t_lbl.setProperty("role", "rowTitle")
        t_lbl.setFont(make_ui_font(13, QFont.Normal))
        s_lbl = QLabel("将当前活动 Word 文档中的所有公式统一替换为上方所选字体，支持单次 Ctrl + Z 撤销。")
        s_lbl.setProperty("role", "rowSub")
        s_lbl.setFont(make_ui_font(12, QFont.Normal))
        s_lbl.setWordWrap(True)
        txt_v.addWidget(t_lbl)
        txt_v.addWidget(s_lbl)
        top_h.addLayout(txt_v, 1)

        self.btn_unify_doc = QPushButton("应用到当前文档")
        self.btn_unify_doc.setProperty("primaryBtn", "true")
        self.btn_unify_doc.setFont(make_ui_font(12, QFont.Normal))
        self.btn_unify_doc.setCursor(Qt.PointingHandCursor)
        self.btn_unify_doc.setMinimumSize(132, 32)
        self.btn_unify_doc.clicked.connect(self._on_click_unify_font)
        top_h.addWidget(self.btn_unify_doc, 0, Qt.AlignVCenter)
        u_v.addLayout(top_h)

        self.batch_result_lbl = QLabel("")
        self.batch_result_lbl.setFont(make_ui_font(11, QFont.Normal))
        self.batch_result_lbl.setWordWrap(True)
        self.batch_result_lbl.hide()
        u_v.addWidget(self.batch_result_lbl)
        c2_v.addWidget(unify_wrap)

        c2_v.addWidget(_make_divider())

        conv_wrap = QWidget()
        cv_v = QVBoxLayout(conv_wrap)
        cv_v.setContentsMargins(16, 11, 16, 11)
        cv_v.setSpacing(6)
        conv_h = QHBoxLayout()
        conv_h.setSpacing(16)
        ctxt_v = QVBoxLayout()
        ctxt_v.setSpacing(3)
        ct_lbl = QLabel("批量转换选中文本中的 LaTeX 公式")
        ct_lbl.setProperty("role", "rowTitle")
        ct_lbl.setFont(make_ui_font(13, QFont.Normal))
        cs_lbl = QLabel(
            r"自动识别 Word 选区（未选则扫描全文）中粘贴自 AI / Markdown 的 $...$、$$...$$、\(...\)、\[...\] 并转为原生公式。"
        )
        cs_lbl.setProperty("role", "rowSub")
        cs_lbl.setFont(make_ui_font(12, QFont.Normal))
        cs_lbl.setWordWrap(True)
        ctxt_v.addWidget(ct_lbl)
        ctxt_v.addWidget(cs_lbl)
        conv_h.addLayout(ctxt_v, 1)

        self.btn_convert_sel = QPushButton("转换选中 / 全文")
        self.btn_convert_sel.setProperty("secondaryBtn", "true")
        self.btn_convert_sel.setFont(make_ui_font(12, QFont.Normal))
        self.btn_convert_sel.setCursor(Qt.PointingHandCursor)
        self.btn_convert_sel.setMinimumSize(132, 32)
        self.btn_convert_sel.clicked.connect(self._on_click_convert_selection)
        conv_h.addWidget(self.btn_convert_sel, 0, Qt.AlignVCenter)
        cv_v.addLayout(conv_h)

        self.convert_result_lbl = QLabel("")
        self.convert_result_lbl.setFont(make_ui_font(11, QFont.Normal))
        self.convert_result_lbl.setWordWrap(True)
        self.convert_result_lbl.hide()
        cv_v.addWidget(self.convert_result_lbl)
        c2_v.addWidget(conv_wrap)

        c2_v.addWidget(_make_divider())

        exp_wrap = QWidget()
        ex_v = QVBoxLayout(exp_wrap)
        ex_v.setContentsMargins(16, 11, 16, 11)
        ex_v.setSpacing(6)
        exp_h = QHBoxLayout()
        exp_h.setSpacing(16)
        extxt_v = QVBoxLayout()
        extxt_v.setSpacing(3)
        ext_lbl = QLabel("反向导出选中内容为 LaTeX / Markdown")
        ext_lbl.setProperty("role", "rowTitle")
        ext_lbl.setFont(make_ui_font(13, QFont.Normal))
        exs_lbl = QLabel(
            "将 Word 选区中的图文与原生公式（含编号公式 \\tag）无损提取为 $...$ / $$...$$ 文本并复制到剪贴板。"
        )
        exs_lbl.setProperty("role", "rowSub")
        exs_lbl.setFont(make_ui_font(12, QFont.Normal))
        exs_lbl.setWordWrap(True)
        extxt_v.addWidget(ext_lbl)
        extxt_v.addWidget(exs_lbl)
        exp_h.addLayout(extxt_v, 1)

        self.btn_export_sel = QPushButton("复制为 LaTeX")
        self.btn_export_sel.setProperty("secondaryBtn", "true")
        self.btn_export_sel.setFont(make_ui_font(12, QFont.Normal))
        self.btn_export_sel.setCursor(Qt.PointingHandCursor)
        self.btn_export_sel.setMinimumSize(132, 32)
        self.btn_export_sel.clicked.connect(self._on_click_export_selection)
        exp_h.addWidget(self.btn_export_sel, 0, Qt.AlignVCenter)
        ex_v.addLayout(exp_h)

        self.export_result_lbl = QLabel("")
        self.export_result_lbl.setFont(make_ui_font(11, QFont.Normal))
        self.export_result_lbl.setWordWrap(True)
        self.export_result_lbl.hide()
        ex_v.addWidget(self.export_result_lbl)
        c2_v.addWidget(exp_wrap)

        return self._wrap_scroll_page(
            "字体与排版",
            "配置 OpenType 数学字体、字号比例、论文自动编号及双向批量转换。",
            [card1, card2],
        )

    def _on_font_dropdown_item_picked(self, _idx: int) -> None:
        le = self.cmb_font.lineEdit()
        if le is not None:
            le.deselect()
            le.clearFocus()
        self.cmb_font.clearFocus()
        self._commit_typed_font()  # re-picking the current entry after typing changes no index

    def _update_font_preview_strip(self, fname: str) -> None:
        clean_fam = (fname or "Cambria Math").replace('"', "").strip() or "Cambria Math"
        sample_font = QFont(clean_fam)
        sample_font.setPixelSize(16)
        sample_font.setStyleStrategy(QFont.PreferAntialias)
        self.font_glyph_sample.setFont(sample_font)
        self.font_glyph_sample.setStyleSheet(
            f'font-family: "{clean_fam}", "Cambria Math", {UI_FONT_CSS}; '
            f"font-size: 16px; color: {self._pal.text_primary}; background: transparent;"
        )

        is_inst = bool(fname and fname in self._installed_math_fonts)
        has_bundle = bool(fname and bundled_font_path(fname) is not None)
        if is_inst:
            self.btn_install_font.hide()
            self.font_install_badge.setText("✓ 系统已安装")
            self.font_install_badge.setToolTip(f"{fname} 已安装，Word 可直接使用该字体排版")
            self.font_install_badge.show()
        elif has_bundle:
            self.font_install_badge.hide()
            self.btn_install_font.setText("一键免权限安装")
            self.btn_install_font.setToolTip(f"免管理员权限一键安装内置开源字体 {fname}，无需重启 Word")
            self.btn_install_font.show()
        else:
            self.btn_install_font.hide()
            self.font_install_badge.setText("未安装 · 自动回退")
            self.font_install_badge.setToolTip(f"当前系统尚未检测到 {fname}，Word 将自动回退默认数学字体")
            self.font_install_badge.show()

    def _on_click_install_bundled_font(self) -> None:
        fname = self._selected_font_name()
        ok, msg = install_bundled_math_font(fname)
        if ok:
            self._installed_math_fonts = set(detect_installed_math_fonts(force_refresh=True))
            idx = self.cmb_font.findData(fname)
            if idx >= 0:
                self.cmb_font.setItemText(idx, f"{fname} (已安装)")
            self._update_font_preview_strip(fname)
            self._refresh_diagnostics_card()
            self._set_status(f"✓ {msg}")
        else:
            QMessageBox.warning(self, "安装字体提示", msg)

    def _on_math_font_text_changed(self, _txt: str = "") -> None:
        self._update_font_preview_strip(self._selected_font_name())

    def _on_math_font_committed(self) -> None:
        if self._loading_ui:
            return
        self._instant_apply_settings()
        self._refresh_diagnostics_card()  # reads the applied config, so it must come second

    def _commit_typed_font(self) -> None:
        if not self._loading_ui and self._selected_font_name() != self.config.math_font:
            self._on_math_font_committed()

    def _selected_font_name(self) -> str:
        idx = self.cmb_font.currentIndex()
        text = self.cmb_font.currentText().replace(" (已安装)", "").strip()
        if idx >= 0 and self.cmb_font.itemText(idx).replace(" (已安装)", "").strip() == text:
            return str(self.cmb_font.itemData(idx) or text)
        return text or "Latin Modern Math"

    def _on_click_unify_font(self) -> None:
        font_name = self._selected_font_name()
        ok, msg, _cnt = self._on_batch_font_cb(font_name)
        self.batch_result_lbl.setStyleSheet(f"color: {self._pal.text_primary};")
        self.batch_result_lbl.setText(("✓ " if ok else "! ") + msg)
        self.batch_result_lbl.show()

    def _on_click_convert_selection(self) -> None:
        if self._on_convert_selection_cb is None:
            return
        ok, msg, _cnt = self._on_convert_selection_cb()
        self.convert_result_lbl.setStyleSheet(f"color: {self._pal.text_primary};")
        self.convert_result_lbl.setText(("✓ " if ok else "! ") + msg)
        self.convert_result_lbl.show()

    def _on_click_export_selection(self) -> None:
        if self._on_export_selection_cb is None:
            return
        ok, msg, _cnt = self._on_export_selection_cb()
        self.export_result_lbl.setStyleSheet(f"color: {self._pal.text_primary};")
        self.export_result_lbl.setText(("✓ " if ok else "! ") + msg)
        self.export_result_lbl.show()
