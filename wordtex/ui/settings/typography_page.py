"""Settings page 2: math font, size, numbering style, and document batch tools."""

from __future__ import annotations

import threading

from PyQt5.QtCore import QByteArray, QObject, QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPen, QPixmap, QPolygonF
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from wordtex.config import (
    FONT_SIZE_PRESETS,
    KNOWN_MATH_FONTS,
    bundled_font_path,
    can_download_math_font,
    detect_installed_math_fonts,
    download_and_install_math_font,
    font_preview_specimen_path,
    install_bundled_math_font,
)
from wordtex.i18n import btn_text, font_size_label, localize_font_message, localize_word_action_message
from wordtex.ui.icons import FluentToggleSwitch
from wordtex.ui.settings.widgets import FluentComboBox, _make_card, _make_divider, _make_setting_row
from wordtex.ui.win11_dwm import UI_FONT_CSS, make_ui_font


class _FontDlSignals(QObject):
    progress = pyqtSignal(str, int, int)  # (font_name, downloaded, total)
    done = pyqtSignal(str, bool, str)     # (font_name, ok, message)


class TypographyPageMixin:
    def _build_page_typography(self) -> QWidget:
        card1 = _make_card()
        c1_v = QVBoxLayout(card1)
        c1_v.setContentsMargins(0, 0, 0, 0)
        c1_v.setSpacing(0)

        self.cmb_font = FluentComboBox()
        self.cmb_font.setEditable(True)
        self.cmb_font.setFixedWidth(276)
        installed_list = detect_installed_math_fonts()
        seen = set()
        for f in installed_list + KNOWN_MATH_FONTS:
            if f not in seen:
                seen.add(f)
                suffix = self._tr("typo.font_installed_suffix") if f in installed_list else ""
                self.cmb_font.addItem(f"{f}{suffix}", f)
        self.cmb_font.currentTextChanged.connect(self._on_math_font_text_changed)
        self.cmb_font.activated.connect(self._on_font_dropdown_item_picked)

        self._font_row = _make_setting_row(
            self._tr("typo.font_title"),
            self._tr("typo.font_subtitle"),
            self.cmb_font,
        )
        c1_v.addWidget(self._font_row)

        # Live OpenType Math Glyph Comparison Strip + One-Click Silent Font Installer / Downloader
        self._font_sample_cache: dict[tuple[str, str, int], QPixmap] = {}
        self._font_downloading_name: str = ""
        self._font_dl_cancel_event: threading.Event | None = None
        self._font_dl_signals = _FontDlSignals(self)
        self._font_dl_signals.progress.connect(self._on_font_download_progress)
        self._font_dl_signals.done.connect(self._on_font_download_done)
        self.font_preview_strip = QFrame()
        self.font_preview_strip.setObjectName("FontPreviewStrip")
        self.font_preview_strip.setFixedHeight(48)
        fp_h = QHBoxLayout(self.font_preview_strip)
        fp_h.setContentsMargins(16, 4, 16, 4)
        fp_h.setSpacing(12)

        self._fp_tag = QLabel(self._tr("typo.font_preview_tag"))
        self._fp_tag.setProperty("role", "rowSub")
        self._fp_tag.setFont(make_ui_font(11, QFont.Normal))
        self._fp_tag.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        fp_h.addWidget(self._fp_tag)

        self.font_glyph_sample = QLabel("")
        self.font_glyph_sample.setObjectName("FontGlyphSample")
        self.font_glyph_sample.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.font_glyph_sample.setFixedHeight(38)
        self.font_glyph_sample.setMinimumWidth(80)
        self.font_glyph_sample.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        fp_h.addWidget(self.font_glyph_sample, 1)

        self.font_install_badge = QLabel(self._tr("typo.font_installed_badge"))
        self.font_install_badge.setProperty("role", "rowSub")
        self.font_install_badge.setFont(make_ui_font(11, QFont.Normal))
        self.font_install_badge.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        fp_h.addWidget(self.font_install_badge)

        self.btn_install_font = QPushButton(self._tr("typo.font_install_btn"))
        self.btn_install_font.setProperty("primaryBtn", "true")
        self.btn_install_font.setFont(make_ui_font(11, QFont.Normal))
        self.btn_install_font.setCursor(Qt.PointingHandCursor)
        self.btn_install_font.setFixedHeight(27)
        self.btn_install_font.clicked.connect(self._on_click_install_bundled_font)
        self.btn_install_font.hide()
        fp_h.addWidget(self.btn_install_font)

        self.btn_refresh_fonts = QPushButton("")
        self.btn_refresh_fonts.setProperty("secondaryBtn", "true")
        self.btn_refresh_fonts.setStyleSheet("padding: 0px;")
        self.btn_refresh_fonts.setCursor(Qt.PointingHandCursor)
        self.btn_refresh_fonts.setFixedSize(28, 27)
        self.btn_refresh_fonts.setIconSize(QSize(14, 14))
        self.btn_refresh_fonts.setIcon(self._make_refresh_icon(self._pal.text_primary))
        self.btn_refresh_fonts.setToolTip(self._tr("typo.font_refresh_tip"))
        self.btn_refresh_fonts.setAccessibleName(self._tr("typo.font_refresh_tip"))
        self.btn_refresh_fonts.clicked.connect(self._on_refresh_math_fonts)
        fp_h.addWidget(self.btn_refresh_fonts)

        c1_v.addWidget(self.font_preview_strip)

        self.font_dl_bar = QWidget()
        fdb_h = QHBoxLayout(self.font_dl_bar)
        fdb_h.setContentsMargins(16, 0, 16, 8)
        fdb_h.setSpacing(10)
        self.font_dl_progress = QProgressBar()
        self.font_dl_progress.setRange(0, 100)
        self.font_dl_progress.setValue(0)
        self.font_dl_progress.setTextVisible(False)
        self.font_dl_progress.setFixedHeight(8)
        fdb_h.addWidget(self.font_dl_progress, 1)
        self.btn_cancel_font_dl = QPushButton(btn_text(self._tr("typo.font_cancel_btn")))
        self.btn_cancel_font_dl.setProperty("secondaryBtn", "true")
        self.btn_cancel_font_dl.setFont(make_ui_font(11, QFont.Normal))
        self.btn_cancel_font_dl.setCursor(Qt.PointingHandCursor)
        self.btn_cancel_font_dl.setFixedHeight(25)
        self.btn_cancel_font_dl.clicked.connect(self._on_cancel_font_download)
        fdb_h.addWidget(self.btn_cancel_font_dl)
        self.font_dl_bar.hide()
        c1_v.addWidget(self.font_dl_bar)

        c1_v.addWidget(_make_divider())

        self.cmb_font_size = FluentComboBox()
        self.cmb_font_size.setFixedWidth(276)
        for pt_val, label in FONT_SIZE_PRESETS:
            self.cmb_font_size.addItem(font_size_label(pt_val, label, self._lang), pt_val)
        self._row_font_size = _make_setting_row(
            self._tr("typo.font_size_title"),
            self._tr("typo.font_size_subtitle"),
            self.cmb_font_size,
        )
        c1_v.addWidget(self._row_font_size)
        c1_v.addWidget(_make_divider())

        self.sw_display_style = FluentToggleSwitch(checked=False)
        self._row_display_style = _make_setting_row(
            self._tr("typo.display_style_title"),
            self._tr("typo.display_style_subtitle"),
            self.sw_display_style,
        )
        c1_v.addWidget(self._row_display_style)
        c1_v.addWidget(_make_divider())

        self.cmb_numbering = FluentComboBox()
        self.cmb_numbering.setFixedWidth(276)
        self.cmb_numbering.addItem(self._tr("typo.numbering.paren"), "paren")
        self.cmb_numbering.addItem(self._tr("typo.numbering.chapter_hyphen"), "chapter_hyphen")
        self.cmb_numbering.addItem(self._tr("typo.numbering.chapter_dot"), "chapter_dot")
        self.cmb_numbering.addItem(self._tr("typo.numbering.bracket"), "bracket")
        self._row_numbering = _make_setting_row(
            self._tr("typo.numbering_title"),
            self._tr("typo.numbering_subtitle"),
            self.cmb_numbering,
        )
        c1_v.addWidget(self._row_numbering)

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
        self._unify_title = QLabel(self._tr("typo.unify_title"))
        self._unify_title.setProperty("role", "rowTitle")
        self._unify_title.setFont(make_ui_font(13, QFont.Normal))
        self._unify_sub = QLabel(self._tr("typo.unify_subtitle"))
        self._unify_sub.setProperty("role", "rowSub")
        self._unify_sub.setFont(make_ui_font(12, QFont.Normal))
        self._unify_sub.setWordWrap(True)
        txt_v.addWidget(self._unify_title)
        txt_v.addWidget(self._unify_sub)
        top_h.addLayout(txt_v, 1)

        self.btn_unify_doc = QPushButton(self._tr("typo.unify_btn"))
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
        self._conv_title = QLabel(self._tr("typo.convert_title"))
        self._conv_title.setProperty("role", "rowTitle")
        self._conv_title.setFont(make_ui_font(13, QFont.Normal))
        self._conv_sub = QLabel(self._tr("typo.convert_subtitle"))
        self._conv_sub.setProperty("role", "rowSub")
        self._conv_sub.setFont(make_ui_font(12, QFont.Normal))
        self._conv_sub.setWordWrap(True)
        ctxt_v.addWidget(self._conv_title)
        ctxt_v.addWidget(self._conv_sub)
        conv_h.addLayout(ctxt_v, 1)

        self.btn_convert_sel = QPushButton(self._tr("typo.convert_btn"))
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
        self._exp_title = QLabel(self._tr("typo.export_title"))
        self._exp_title.setProperty("role", "rowTitle")
        self._exp_title.setFont(make_ui_font(13, QFont.Normal))
        self._exp_sub = QLabel(self._tr("typo.export_subtitle"))
        self._exp_sub.setProperty("role", "rowSub")
        self._exp_sub.setFont(make_ui_font(12, QFont.Normal))
        self._exp_sub.setWordWrap(True)
        extxt_v.addWidget(self._exp_title)
        extxt_v.addWidget(self._exp_sub)
        exp_h.addLayout(extxt_v, 1)

        self.btn_export_sel = QPushButton(self._tr("typo.export_btn"))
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

        self._page_typography = self._wrap_scroll_page(
            self._tr("typo.title"),
            self._tr("typo.subtitle"),
            [card1, card2],
        )
        if self._on_batch_font_cb is None:
            card2.hide()
        return self._page_typography

    def _retranslate_typography_page(self) -> None:
        self._page_typography.title_label.setText(self._tr("typo.title"))
        self._page_typography.subtitle_label.setText(self._tr("typo.subtitle"))
        self._font_row.title_label.setText(self._tr("typo.font_title"))
        self._font_row.subtitle_label.setText(self._tr("typo.font_subtitle"))
        suffix_txt = self._tr("typo.font_installed_suffix")
        for i in range(self.cmb_font.count()):
            fname = str(self.cmb_font.itemData(i) or "")
            if fname:
                suffix = suffix_txt if fname in self._installed_math_fonts else ""
                self.cmb_font.setItemText(i, f"{fname}{suffix}")
        self._fp_tag.setText(self._tr("typo.font_preview_tag"))
        self.font_install_badge.setText(self._tr("typo.font_installed_badge"))
        self.btn_install_font.setText(self._tr("typo.font_install_btn"))
        self.btn_refresh_fonts.setToolTip(self._tr("typo.font_refresh_tip"))
        self.btn_refresh_fonts.setAccessibleName(self._tr("typo.font_refresh_tip"))
        self.btn_cancel_font_dl.setText(btn_text(self._tr("typo.font_cancel_btn")))
        self._update_font_preview_strip(self._selected_font_name())

        self._row_font_size.title_label.setText(self._tr("typo.font_size_title"))
        self._row_font_size.subtitle_label.setText(self._tr("typo.font_size_subtitle"))
        size_map = {float(pt): lbl for pt, lbl in FONT_SIZE_PRESETS}
        for i in range(self.cmb_font_size.count()):
            pt_val = self.cmb_font_size.itemData(i)
            if pt_val is not None:
                f_pt = float(pt_val)
                raw_lbl = size_map.get(f_pt, f"{f_pt:g} pt")
                self.cmb_font_size.setItemText(i, font_size_label(f_pt, raw_lbl, self._lang))

        self._row_display_style.title_label.setText(self._tr("typo.display_style_title"))
        self._row_display_style.subtitle_label.setText(self._tr("typo.display_style_subtitle"))

        self._row_numbering.title_label.setText(self._tr("typo.numbering_title"))
        self._row_numbering.subtitle_label.setText(self._tr("typo.numbering_subtitle"))
        for i, key in enumerate(
            (
                "typo.numbering.paren",
                "typo.numbering.chapter_hyphen",
                "typo.numbering.chapter_dot",
                "typo.numbering.bracket",
            )
        ):
            if i < self.cmb_numbering.count():
                self.cmb_numbering.setItemText(i, self._tr(key))

        self._unify_title.setText(self._tr("typo.unify_title"))
        self._unify_sub.setText(self._tr("typo.unify_subtitle"))
        self.btn_unify_doc.setText(self._tr("typo.unify_btn"))
        self._conv_title.setText(self._tr("typo.convert_title"))
        self._conv_sub.setText(self._tr("typo.convert_subtitle"))
        self.btn_convert_sel.setText(self._tr("typo.convert_btn"))
        self._exp_title.setText(self._tr("typo.export_title"))
        self._exp_sub.setText(self._tr("typo.export_subtitle"))
        self.btn_export_sel.setText(self._tr("typo.export_btn"))

    def _on_font_dropdown_item_picked(self, _idx: int) -> None:
        le = self.cmb_font.lineEdit()
        if le is not None:
            le.deselect()
            le.clearFocus()
        self.cmb_font.clearFocus()
        self._commit_typed_font()  # re-picking the current entry after typing changes no index

    _GLYPH_PREVIEW_LATEX = (
        r"\int f(x)\,\mathrm{d}x = \sqrt{\pi}/2 \quad\cdot\quad "
        r"\sum \alpha_i = \partial\mathcal{L}/\partial\theta \quad\cdot\quad "
        r"\forall x \in \mathbb{R}^n"
    )

    @staticmethod
    def _make_refresh_icon(color_hex: str) -> QIcon:
        """Render a crisp HiDPI circular-arrow refresh icon (never clipped by QSS padding/fonts)."""
        icon = QIcon()
        col = QColor(color_hex)
        for sz in (14, 28):
            pix = QPixmap(sz, sz)
            pix.fill(Qt.transparent)
            scale = sz / 14.0
            p = QPainter(pix)
            p.setRenderHint(QPainter.Antialiasing, True)
            pen = QPen(col, 1.35 * scale, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            rect = QRectF(2.5 * scale, 2.5 * scale, 9.0 * scale, 9.0 * scale)
            # 285-degree clockwise arc opening at upper-right
            p.drawArc(rect, 35 * 16, -285 * 16)
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            # Filled triangular arrowhead at upper-right tip (~35 deg on circle)
            head = QPolygonF([
                QPointF(11.7 * scale, 4.9 * scale),
                QPointF(8.3 * scale, 4.6 * scale),
                QPointF(10.8 * scale, 1.9 * scale),
            ])
            p.drawPolygon(head)
            p.end()
            pix.setDevicePixelRatio(scale)
            icon.addPixmap(pix)
        return icon

    def _update_font_preview_strip(self, fname: str) -> None:
        if hasattr(self, "btn_refresh_fonts"):
            self.btn_refresh_fonts.setIcon(self._make_refresh_icon(self._pal.text_primary))
        clean_fam = (fname or "Cambria Math").replace('"', "").strip() or "Cambria Math"
        fg_hex = self._pal.text_primary
        is_inst = bool(fname and fname in self._installed_math_fonts)
        has_bundle = bool(fname and bundled_font_path(fname) is not None)
        can_dl = bool(fname and can_download_math_font(fname))
        is_downloading = bool(fname and fname == self._font_downloading_name)
        specimen_path = None if (is_inst or has_bundle) else font_preview_specimen_path(fname)

        dpr = max(1.0, float(self.devicePixelRatioF() or 1.0))
        pix = None
        showing_specimen = False
        if specimen_path is not None:
            spec_key = (clean_fam, fg_hex, int(round(dpr * 100)), "svg")
            pix = self._font_sample_cache.get(spec_key)
            if pix is None:
                try:
                    from PyQt5.QtSvg import QSvgRenderer

                    raw_svg = specimen_path.read_bytes().replace(b"#000000", fg_hex.encode("ascii"))
                    renderer = QSvgRenderer(QByteArray(raw_svg))
                    if renderer.isValid():
                        def_sz = renderer.defaultSize()
                        def_w = max(1.0, float(def_sz.width()))
                        def_h = max(1.0, float(def_sz.height()))
                        max_h = max(24.0, float(self.font_glyph_sample.height() or 38) - 2.0)
                        fit = min(1.0, max_h / def_h)
                        log_w = def_w * fit
                        log_h = def_h * fit
                        img = QImage(
                            max(1, int(round(log_w * dpr))),
                            max(1, int(round(log_h * dpr))),
                            QImage.Format_ARGB32_Premultiplied,
                        )
                        img.fill(Qt.transparent)
                        painter = QPainter(img)
                        painter.setRenderHint(QPainter.Antialiasing, True)
                        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
                        renderer.render(painter, QRectF(0.0, 0.0, float(img.width()), float(img.height())))
                        painter.end()
                        pix = QPixmap.fromImage(img)
                        pix.setDevicePixelRatio(dpr)
                        self._font_sample_cache[spec_key] = pix
                except Exception:
                    pix = None
            showing_specimen = pix is not None and not pix.isNull()

        if not showing_specimen:
            cache_key = (clean_fam, fg_hex, int(round(dpr * 100)))
            pix = self._font_sample_cache.get(cache_key)
            if pix is None:
                try:
                    from wordtex.preview_renderer import render_latex_preview_image

                    img, err = render_latex_preview_image(
                        self._GLYPH_PREVIEW_LATEX,
                        fg_hex=fg_hex,
                        macros=None,
                        dpr=dpr,
                        preferred_font=clean_fam,
                        base_px=15.0,
                    )
                    if not err and img is not None and not img.isNull():
                        pix = QPixmap.fromImage(img)
                        pix.setDevicePixelRatio(dpr)
                        self._font_sample_cache[cache_key] = pix
                except Exception:
                    pix = None

        sample_font = QFont(clean_fam)
        sample_font.setPixelSize(16)
        sample_font.setStyleStrategy(QFont.PreferAntialias)
        self.font_glyph_sample.setFont(sample_font)

        if pix is not None and not pix.isNull():
            self.font_glyph_sample.setStyleSheet(
                f'font-family: "{clean_fam}", "Cambria Math", {UI_FONT_CSS}; background: transparent;'
            )
            self.font_glyph_sample.setText("")
            self.font_glyph_sample.setPixmap(pix)
        else:
            self.font_glyph_sample.setPixmap(QPixmap())
            self.font_glyph_sample.setStyleSheet(
                f'font-family: "{clean_fam}", "Cambria Math", {UI_FONT_CSS}; '
                f"font-size: 16px; color: {fg_hex}; background: transparent;"
            )
            self.font_glyph_sample.setText("∫ f(x) dx = π/2 · ∑ αᵢ = ∂ℒ/∂θ · ∀x ∈ ℝⁿ")

        if is_inst or has_bundle:
            tag_key = "typo.font_preview_tag"
        elif showing_specimen:
            tag_key = "typo.font_preview_specimen_tag"
        else:
            tag_key = "typo.font_preview_fallback_tag"
        self._fp_tag.setText(self._tr(tag_key))

        if is_inst:
            self.btn_install_font.hide()
            self.font_install_badge.setText(self._tr("typo.font_installed_badge"))
            self.font_install_badge.setToolTip(self._tr("typo.font_installed_tip", font=fname))
            self.font_install_badge.show()
        elif is_downloading:
            self.font_install_badge.hide()
            self.btn_install_font.setEnabled(False)
            self.btn_install_font.setText(btn_text(self._tr("typo.font_downloading_btn")))
            self.btn_install_font.setToolTip(self._tr("typo.font_download_started", font=fname))
            self.btn_install_font.show()
        elif has_bundle:
            self.font_install_badge.hide()
            self.btn_install_font.setEnabled(True)
            self.btn_install_font.setText(btn_text(self._tr("typo.font_install_btn")))
            self.btn_install_font.setToolTip(self._tr("typo.font_install_tip", font=fname))
            self.btn_install_font.show()
        elif can_dl:
            self.font_install_badge.hide()
            self.btn_install_font.setEnabled(not self._font_downloading_name)
            self.btn_install_font.setText(btn_text(self._tr("typo.font_download_btn")))
            tip_key = "typo.font_download_specimen_tip" if showing_specimen else "typo.font_download_tip"
            self.btn_install_font.setToolTip(self._tr(tip_key, font=fname))
            self.btn_install_font.show()
        else:
            self.btn_install_font.hide()
            self.font_install_badge.setText(self._tr("typo.font_missing_badge"))
            self.font_install_badge.setToolTip(self._tr("typo.font_missing_tip", font=fname))
            self.font_install_badge.show()

    def _finish_font_installed(self, fname: str, status_msg: str) -> None:
        from wordtex.preview_renderer import invalidate_preview_font_cache

        invalidate_preview_font_cache()
        self._font_sample_cache.clear()
        self._installed_math_fonts = set(detect_installed_math_fonts(force_refresh=True))
        idx = self.cmb_font.findData(fname)
        if idx >= 0:
            self.cmb_font.setItemText(idx, f"{fname}{self._tr('typo.font_installed_suffix')}")
        self._update_font_preview_strip(self._selected_font_name())
        self._refresh_diagnostics_card()
        self._set_status(f"✓ {status_msg}")

    def _on_refresh_math_fonts(self) -> None:
        try:
            from wordtex.preview_renderer import invalidate_preview_font_cache

            invalidate_preview_font_cache()
        except Exception:
            pass
        self._font_sample_cache.clear()
        cur_name = self._selected_font_name()
        installed_list = detect_installed_math_fonts(force_refresh=True)
        self._installed_math_fonts = set(installed_list)
        self._loading_ui = True
        try:
            self.cmb_font.clear()
            seen = set()
            suffix_txt = self._tr("typo.font_installed_suffix")
            for f in installed_list + KNOWN_MATH_FONTS:
                if f not in seen:
                    seen.add(f)
                    suffix = suffix_txt if f in self._installed_math_fonts else ""
                    self.cmb_font.addItem(f"{f}{suffix}", f)
            idx = self.cmb_font.findData(cur_name)
            if idx >= 0:
                self.cmb_font.setCurrentIndex(idx)
            else:
                self.cmb_font.setEditText(cur_name)
        finally:
            self._loading_ui = False
        self._update_font_preview_strip(self._selected_font_name())
        self._refresh_diagnostics_card()
        self._set_status(self._tr("typo.font_refreshed", count=len(self._installed_math_fonts)))

    def _on_click_install_bundled_font(self) -> None:
        fname = self._selected_font_name()
        if bundled_font_path(fname) is not None:
            ok, msg = install_bundled_math_font(fname, lang=self._lang)
            if ok:
                self._finish_font_installed(fname, msg)
            else:
                QMessageBox.warning(self, self._tr("typo.font_install_err_title"), msg)
            return

        if not can_download_math_font(fname) or self._font_downloading_name:
            return
        cancel_ev = threading.Event()
        self._font_dl_cancel_event = cancel_ev
        self._font_downloading_name = fname
        req_lang = self._lang
        self.btn_install_font.setEnabled(False)
        self.btn_install_font.setText(btn_text(self._tr("typo.font_downloading_btn")))
        self.font_dl_progress.setRange(0, 100)
        self.font_dl_progress.setValue(0)
        self.btn_cancel_font_dl.setEnabled(True)
        self.font_dl_bar.show()
        self._set_status(self._tr("typo.font_download_started", font=fname))
        signals = self._font_dl_signals

        def _worker() -> None:
            ok, msg = download_and_install_math_font(
                fname,
                progress_cb=lambda d, t: self._emit_font_signal(signals.progress, fname, d, t),
                lang=req_lang,
                cancel_event=cancel_ev,
            )
            self._emit_font_signal(signals.done, fname, ok, msg)

        threading.Thread(target=_worker, name="WordTeXFontDownload", daemon=True).start()

    def _on_cancel_font_download(self) -> None:
        ev = self._font_dl_cancel_event
        if ev is not None:
            ev.set()
        self.btn_cancel_font_dl.setEnabled(False)
        self._set_status(self._tr("typo.font_cancelling"))

    @staticmethod
    def _emit_font_signal(signal, *args) -> None:
        try:
            signal.emit(*args)
        except RuntimeError:
            pass

    def _on_font_download_progress(self, fname: str, downloaded: int, total: int) -> None:
        if fname != self._font_downloading_name or fname != self._selected_font_name():
            return
        if self._font_dl_cancel_event is not None and self._font_dl_cancel_event.is_set():
            return
        if total > 0:
            pct = max(0, min(100, int(downloaded * 100 / total)))
            self.font_dl_progress.setRange(0, 100)
            self.font_dl_progress.setValue(pct)
            self.btn_install_font.setText(btn_text(self._tr("typo.font_downloading_pct", pct=pct)))
        else:
            self.font_dl_progress.setRange(0, 0)

    def _on_font_download_done(self, fname: str, ok: bool, msg: str) -> None:
        ev = self._font_dl_cancel_event
        was_cancelled = (ev is not None and ev.is_set()) or msg in ("Font download cancelled", "已取消下载字体。")
        self._font_dl_cancel_event = None
        self._font_downloading_name = ""
        self.font_dl_progress.setRange(0, 100)
        self.btn_cancel_font_dl.setEnabled(True)
        self.font_dl_bar.hide()

        if was_cancelled and not ok:
            self._update_font_preview_strip(self._selected_font_name())
            self._set_status(self._tr("typo.font_download_cancelled"), error=False)
            return

        if ok:
            ok_msg = self._tr("typo.font_download_ok", font=fname)
            self._finish_font_installed(fname, ok_msg)
            if (self._dismissed or self.isMinimized()) and self._on_notify_cb is not None:
                self._on_notify_cb(self._tr("typo.font_install_err_title"), ok_msg)
        else:
            loc_msg = localize_font_message(msg, self._lang)
            err_txt = self._tr("typo.font_download_fail", font=fname, err=loc_msg)
            self._update_font_preview_strip(self._selected_font_name())
            self._set_status(f"! {err_txt}", error=True)
            if self._dismissed or self.isMinimized():
                # Avoid popping a modal dialog over Word after the user closed or minimized Settings
                if self._on_notify_cb is not None:
                    self._on_notify_cb(self._tr("typo.font_install_err_title"), err_txt)
            else:
                QMessageBox.warning(self, self._tr("typo.font_install_err_title"), err_txt)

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
        def _strip_suffix(val: str) -> str:
            return val.replace(" (已安装)", "").replace(" (Installed)", "").strip()
        text = _strip_suffix(self.cmb_font.currentText())
        if idx >= 0 and _strip_suffix(self.cmb_font.itemText(idx)) == text:
            return str(self.cmb_font.itemData(idx) or text)
        return text or "Latin Modern Math"

    def _on_click_unify_font(self) -> None:
        if self._on_batch_font_cb is None:
            return
        font_name = self._selected_font_name()
        ok, msg, _cnt = self._on_batch_font_cb(font_name)
        self._set_label_color(self.batch_result_lbl, "primary")
        self.batch_result_lbl.setText(("✓ " if ok else "! ") + localize_word_action_message(msg, self._lang))
        self.batch_result_lbl.show()

    def _on_click_convert_selection(self) -> None:
        if self._on_convert_selection_cb is None:
            return
        ok, msg, _cnt = self._on_convert_selection_cb()
        self._set_label_color(self.convert_result_lbl, "primary")
        self.convert_result_lbl.setText(("✓ " if ok else "! ") + localize_word_action_message(msg, self._lang))
        self.convert_result_lbl.show()

    def _on_click_export_selection(self) -> None:
        if self._on_export_selection_cb is None:
            return
        ok, msg, _cnt = self._on_export_selection_cb()
        self._set_label_color(self.export_result_lbl, "primary")
        self.export_result_lbl.setText(("✓ " if ok else "! ") + localize_word_action_message(msg, self._lang))
        self.export_result_lbl.show()
