"""Settings page 3: the custom macro table with previews, categories, and JSON import / export."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional

from PyQt5.QtCore import QModelIndex, QRectF, Qt
from PyQt5.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from wordtex.config import (
    DEFAULT_MACRO_CATEGORIES,
    DEFAULT_MACROS,
    MACRO_CATEGORIES,
    import_macros_bundle_from_path,
    infer_macro_category,
)
from wordtex.i18n import DEFAULT_LANGUAGE, btn_text, macro_category_label
from wordtex.ui.settings.widgets import FluentComboBox
from wordtex.ui.win11_dwm import make_code_font, make_ui_font


class MacroPreviewDelegate(QStyledItemDelegate):
    """Renders crisp cached HiDPI OpenType Math previews inside the Macros table `预览` column."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._dark = False
        self._cache: Dict[tuple[str, bool, int], Optional[QPixmap]] = {}

    def set_dark(self, dark: bool) -> None:
        if dark != self._dark:
            self._dark = dark

    @staticmethod
    def _preview_tex_for_expansion(expansion: str) -> str:
        exp = (expansion or "").strip()
        if not exp:
            return ""
        # Prefix bare superscripts/subscripts with `x` so `^{2}`, `^{\mathrm{T}}`, `_{i+1}` look natural
        if exp.startswith(("^", "_")):
            return f"x{exp}"
        return exp

    def _get_pixmap(self, expansion: str, dpr: float) -> Optional[QPixmap]:
        eff_dpr = max(1.0, float(dpr))
        dpr_key = int(round(eff_dpr * 100))
        key = (expansion, self._dark, dpr_key)
        if key in self._cache:
            return self._cache[key]
        tex = self._preview_tex_for_expansion(expansion)
        if not tex:
            self._cache[key] = None
            return None
        try:
            from wordtex.preview_renderer import render_latex_preview_image

            fg = "#F5F5F5" if self._dark else "#1F2328"
            img, err = render_latex_preview_image(tex, fg_hex=fg, macros=None, dpr=eff_dpr)
            if err or img is None or img.isNull():
                self._cache[key] = None
                return None
            pix = QPixmap.fromImage(img)
            pix.setDevicePixelRatio(eff_dpr)
            self._cache[key] = pix
            return pix
        except Exception:
            self._cache[key] = None
            return None

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)

        expansion = str(index.data(Qt.UserRole) or index.data(Qt.DisplayRole) or "").strip()
        if not expansion:
            return
        dpr = float(opt.widget.devicePixelRatioF()) if opt.widget else 1.5
        pix = self._get_pixmap(expansion, dpr)
        if pix is None or pix.isNull():
            painter.save()
            painter.setPen(QColor("#8C959F" if not self._dark else "#8B949E"))
            painter.setFont(make_code_font(11, bold=False))
            painter.drawText(opt.rect, Qt.AlignCenter, "—")
            painter.restore()
            return

        avail_w = max(12.0, float(opt.rect.width() - 12))
        avail_h = max(12.0, float(opt.rect.height() - 6))
        log_w = float(pix.width()) / max(1.0, pix.devicePixelRatio())
        log_h = float(pix.height()) / max(1.0, pix.devicePixelRatio())
        # Cap gently at ~84% scale so macros sit harmoniously beside 12-13px code text
        scale = min(0.84, avail_w / max(1.0, log_w), avail_h / max(1.0, log_h))
        dw = log_w * scale
        dh = log_h * scale
        dx = opt.rect.left() + (opt.rect.width() - dw) * 0.5
        dy = opt.rect.top() + (opt.rect.height() - dh) * 0.5
        painter.save()
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.drawPixmap(QRectF(dx, dy, dw, dh), pix, QRectF(0.0, 0.0, float(pix.width()), float(pix.height())))
        painter.restore()


class MacroCategoryDelegate(QStyledItemDelegate):
    """Inline wheel-safe dropdown delegate for editing a macro's display category."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._dark = False
        self._lang = DEFAULT_LANGUAGE

    def set_dark(self, dark: bool) -> None:
        self._dark = dark

    def set_lang(self, lang: str) -> None:
        self._lang = lang

    def createEditor(self, parent: QWidget, _option: QStyleOptionViewItem, _index: QModelIndex) -> QWidget:
        cmb = FluentComboBox(parent)
        for cat in MACRO_CATEGORIES:
            cmb.addItem(macro_category_label(cat, self._lang), cat)
        cmb.set_theme_mode(self._dark, "#CCCCCC" if self._dark else "#4B5563")
        return cmb

    def setEditorData(self, editor: QWidget, index: QModelIndex) -> None:
        if isinstance(editor, QComboBox):
            cur = str(index.data(Qt.UserRole) or index.data(Qt.EditRole) or "自定义")
            i = editor.findData(cur)
            editor.setCurrentIndex(i if i >= 0 else editor.count() - 1)

    def setModelData(self, editor: QWidget, model, index: QModelIndex) -> None:
        if isinstance(editor, QComboBox):
            canon = str(editor.currentData() or "自定义")
            model.setData(index, canon, Qt.UserRole)
            model.setData(index, macro_category_label(canon, self._lang), Qt.EditRole)


class MacrosPageMixin:
    def _build_page_macros(self) -> QWidget:
        page = QWidget()
        page.setObjectName("PageCanvas")
        v = QVBoxLayout(page)
        v.setContentsMargins(24, 18, 24, 18)
        v.setSpacing(11)

        self._macros_title = QLabel(self._tr("macros.title"))
        self._macros_title.setProperty("role", "pageTitle")
        self._macros_title.setFont(make_ui_font(18, QFont.DemiBold))
        self._macros_sub = QLabel(self._tr("macros.subtitle"))
        self._macros_sub.setProperty("role", "pageSub")
        self._macros_sub.setFont(make_ui_font(12, QFont.Normal))
        self._macros_sub.setWordWrap(True)
        v.addWidget(self._macros_title)
        v.addWidget(self._macros_sub)

        # Compact 2-row category filter pill bar (全部 + 8 macro groups)
        cat_grid = QGridLayout()
        cat_grid.setContentsMargins(0, 2, 0, 2)
        cat_grid.setHorizontalSpacing(6)
        cat_grid.setVerticalSpacing(5)
        self._macro_cat_group = QButtonGroup(self)
        self._macro_cat_group.setExclusive(True)
        all_cats = ["全部", *MACRO_CATEGORIES]
        for idx, cat_name in enumerate(all_cats):
            btn_cat = QPushButton(btn_text(macro_category_label(cat_name, self._lang, short=True)))
            btn_cat.setProperty("catChip", "true")
            btn_cat.setCheckable(True)
            btn_cat.setCursor(Qt.PointingHandCursor)
            btn_cat.setFont(make_ui_font(11, QFont.Normal))
            btn_cat.setFixedHeight(27)
            if idx == 0:
                btn_cat.setChecked(True)
            btn_cat.clicked.connect(lambda _ck=False, c=cat_name: self._on_macro_category_clicked(c))
            self._macro_cat_group.addButton(btn_cat, idx)
            self._macro_cat_buttons[cat_name] = btn_cat
            cat_grid.addWidget(btn_cat, idx // 5, idx % 5)
        v.addLayout(cat_grid)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)
        self.macro_search = QLineEdit()
        self.macro_search.setObjectName("MacroSearch")
        self.macro_search.setFont(make_ui_font(12, QFont.Normal))
        self.macro_search.setPlaceholderText(self._tr("macros.search_placeholder"))
        self.macro_search.setFixedHeight(32)
        self.macro_search.textChanged.connect(self._filter_macros_table)
        toolbar.addWidget(self.macro_search, 1)

        self._btn_macro_add = QPushButton(self._tr("macros.btn_add"))
        self._btn_macro_add.setProperty("primaryBtn", "true")
        self._btn_macro_add.setFont(make_ui_font(12, QFont.Normal))
        self._btn_macro_add.setCursor(Qt.PointingHandCursor)
        self._btn_macro_add.setFixedHeight(32)
        self._btn_macro_add.clicked.connect(self._add_macro_row)
        toolbar.addWidget(self._btn_macro_add)

        self._btn_macro_del = QPushButton(self._tr("macros.btn_del"))
        self._btn_macro_del.setProperty("secondaryBtn", "true")
        self._btn_macro_del.setFont(make_ui_font(12, QFont.Normal))
        self._btn_macro_del.setCursor(Qt.PointingHandCursor)
        self._btn_macro_del.setFixedHeight(32)
        self._btn_macro_del.clicked.connect(self._remove_macro_row)
        toolbar.addWidget(self._btn_macro_del)

        self._btn_macro_import = QPushButton(self._tr("macros.btn_import"))
        self._btn_macro_import.setProperty("secondaryBtn", "true")
        self._btn_macro_import.setFont(make_ui_font(12, QFont.Normal))
        self._btn_macro_import.setCursor(Qt.PointingHandCursor)
        self._btn_macro_import.setFixedHeight(32)
        self._btn_macro_import.setToolTip(self._tr("macros.btn_import_tip"))
        self._btn_macro_import.clicked.connect(self._import_macros_json)
        toolbar.addWidget(self._btn_macro_import)

        self._btn_macro_export = QPushButton(self._tr("macros.btn_export"))
        self._btn_macro_export.setProperty("secondaryBtn", "true")
        self._btn_macro_export.setFont(make_ui_font(12, QFont.Normal))
        self._btn_macro_export.setCursor(Qt.PointingHandCursor)
        self._btn_macro_export.setFixedHeight(32)
        self._btn_macro_export.setToolTip(self._tr("macros.btn_export_tip"))
        self._btn_macro_export.clicked.connect(self._export_macros_json)
        toolbar.addWidget(self._btn_macro_export)

        self._btn_macro_reset = QPushButton(self._tr("macros.btn_reset"))
        self._btn_macro_reset.setProperty("secondaryBtn", "true")
        self._btn_macro_reset.setFont(make_ui_font(12, QFont.Normal))
        self._btn_macro_reset.setCursor(Qt.PointingHandCursor)
        self._btn_macro_reset.setFixedHeight(32)
        self._btn_macro_reset.clicked.connect(self._reset_default_macros)
        toolbar.addWidget(self._btn_macro_reset)
        v.addLayout(toolbar)

        self.tbl_macros = QTableWidget(0, 4)
        self.tbl_macros.setFont(make_code_font(13, bold=False))
        self.tbl_macros.horizontalHeader().setFont(make_ui_font(12, QFont.Normal))
        self.tbl_macros.setHorizontalHeaderLabels(
            [
                self._tr("macros.col_cmd"),
                self._tr("macros.col_exp"),
                self._tr("macros.col_preview"),
                self._tr("macros.col_cat"),
            ]
        )
        self.tbl_macros.horizontalHeader().setSectionResizeMode(0, QHeaderView.Interactive)
        self.tbl_macros.horizontalHeader().resizeSection(0, 108)
        self.tbl_macros.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tbl_macros.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
        self.tbl_macros.horizontalHeader().resizeSection(2, 108)
        self.tbl_macros.horizontalHeader().setSectionResizeMode(3, QHeaderView.Fixed)
        self.tbl_macros.horizontalHeader().resizeSection(3, 128 if self._lang == "en_US" else 108)
        self._macro_prev_delegate = MacroPreviewDelegate(self.tbl_macros)
        self.tbl_macros.setItemDelegateForColumn(2, self._macro_prev_delegate)
        self._macro_cat_delegate = MacroCategoryDelegate(self.tbl_macros)
        self._macro_cat_delegate.set_lang(self._lang)
        self.tbl_macros.setItemDelegateForColumn(3, self._macro_cat_delegate)
        self.tbl_macros.verticalHeader().setVisible(False)
        self.tbl_macros.verticalHeader().setDefaultSectionSize(38)
        self.tbl_macros.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_macros.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tbl_macros.setShowGrid(False)
        self.tbl_macros.setAlternatingRowColors(True)
        v.addWidget(self.tbl_macros, 1)
        return page

    def _retranslate_macros_page(self) -> None:
        self._macros_title.setText(self._tr("macros.title"))
        self._macros_sub.setText(self._tr("macros.subtitle"))
        self.macro_search.setPlaceholderText(self._tr("macros.search_placeholder"))
        self._btn_macro_add.setText(self._tr("macros.btn_add"))
        self._btn_macro_del.setText(self._tr("macros.btn_del"))
        self._btn_macro_import.setText(self._tr("macros.btn_import"))
        self._btn_macro_import.setToolTip(self._tr("macros.btn_import_tip"))
        self._btn_macro_export.setText(self._tr("macros.btn_export"))
        self._btn_macro_export.setToolTip(self._tr("macros.btn_export_tip"))
        self._btn_macro_reset.setText(self._tr("macros.btn_reset"))
        self.tbl_macros.setHorizontalHeaderLabels(
            [
                self._tr("macros.col_cmd"),
                self._tr("macros.col_exp"),
                self._tr("macros.col_preview"),
                self._tr("macros.col_cat"),
            ]
        )
        self.tbl_macros.horizontalHeader().resizeSection(3, 128 if self._lang == "en_US" else 108)
        if hasattr(self, "_macro_cat_delegate"):
            self._macro_cat_delegate.set_lang(self._lang)
        for r in range(self.tbl_macros.rowCount()):
            c_item = self.tbl_macros.item(r, 3)
            if c_item is not None:
                canon = self._canonical_cat_for_item(c_item)
                c_item.setData(Qt.UserRole, canon)
                c_item.setText(macro_category_label(canon, self._lang))
        self._update_macro_category_counts()
        self._filter_macros_table(self.macro_search.text())

    @staticmethod
    def _canonical_cat_for_item(c_item: Optional[QTableWidgetItem]) -> str:
        if c_item is None:
            return "自定义"
        raw_role = str(c_item.data(Qt.UserRole) or "").strip()
        if raw_role in MACRO_CATEGORIES:
            return raw_role
        raw_txt = c_item.text().strip()
        if raw_txt in MACRO_CATEGORIES:
            return raw_txt
        return "自定义"

    def _macro_row_problems(self) -> List[tuple[int, str]]:
        """Rows that cannot be saved. A completely empty row counts as unused."""
        problems: List[tuple[int, str]] = []
        seen: Dict[str, int] = {}
        for r in range(self.tbl_macros.rowCount()):
            k_item, v_item = self.tbl_macros.item(r, 0), self.tbl_macros.item(r, 1)
            k = (k_item.text() if k_item else "").strip()
            v = (v_item.text() if v_item else "").strip()
            if not k and not v:
                continue
            if k and not k.startswith("\\"):
                problems.append((r, self._tr("macros.err_prefix", cmd=k)))
                continue
            if k and not v:
                problems.append((r, self._tr("macros.err_empty_exp", cmd=k)))
                continue
            if k and k in seen:
                problems.append((r, self._tr("macros.err_duplicate", cmd=k)))
                continue
            if k:
                seen[k] = r
        return problems

    def _mark_macro_problems(self, problems: List[tuple[int, str]]) -> None:
        bad = dict(problems)
        tint = QBrush(QColor("#3D1E1E" if self._dark else "#FDECEC"))
        clear = QBrush()
        was_blocked = self.tbl_macros.blockSignals(True)
        try:
            for r in range(self.tbl_macros.rowCount()):
                item = self.tbl_macros.item(r, 0)
                exp_item = self.tbl_macros.item(r, 1)
                if item is None:
                    continue
                msg = bad.get(r, "")
                if item.toolTip() != msg:
                    # The style sheet fixes item colors, so mark the row with an icon, tooltip, and tint
                    item.setToolTip(msg)
                    icon = self.style().standardIcon(QStyle.SP_MessageBoxWarning) if msg else QIcon()
                    item.setIcon(icon)
                item.setBackground(tint if msg else clear)
                if exp_item is not None:
                    exp_item.setToolTip(msg if msg else "")
                    exp_item.setBackground(tint if msg else clear)
        finally:
            self.tbl_macros.blockSignals(was_blocked)

    def _on_macro_category_clicked(self, category: str) -> None:
        self._active_macro_category = category
        self._filter_macros_table(self.macro_search.text())

    def _make_preview_table_item(self, expansion: str) -> QTableWidgetItem:
        it = QTableWidgetItem("")
        it.setData(Qt.UserRole, (expansion or "").strip())
        it.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
        return it

    def _on_macro_table_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading_ui:
            return
        if item.column() == 1:
            row = item.row()
            self._loading_ui = True
            self.tbl_macros.setItem(row, 2, self._make_preview_table_item(item.text()))
            self._loading_ui = False
            self.tbl_macros.viewport().update()
        self._instant_apply_settings(silent_macro_error=True)

    def _collect_table_macros_with_categories(
        self,
    ) -> tuple[Optional[Dict[str, str]], Dict[str, str], Optional[str]]:
        macros: Dict[str, str] = {}
        cats: Dict[str, str] = {}
        for r in range(self.tbl_macros.rowCount()):
            k_item = self.tbl_macros.item(r, 0)
            v_item = self.tbl_macros.item(r, 1)
            c_item = self.tbl_macros.item(r, 3)
            k = (k_item.text() if k_item else "").strip()
            v = (v_item.text() if v_item else "").strip()
            if not k and not v:
                continue
            if k and not k.startswith("\\"):
                return None, {}, self._tr("macros.err_prefix", cmd=k)
            if k and not v:
                return None, {}, self._tr("macros.err_empty_exp", cmd=k)
            if not k:
                continue
            if k in macros:
                return None, {}, self._tr("macros.err_duplicate", cmd=k)
            macros[k] = v
            raw_cat = self._canonical_cat_for_item(c_item) if c_item is not None else ""
            cats[k] = raw_cat if raw_cat in MACRO_CATEGORIES else infer_macro_category(k, v)
        return macros, cats, None

    def _make_category_table_item(self, category: str) -> QTableWidgetItem:
        canon = category if category in MACRO_CATEGORIES else "自定义"
        it = QTableWidgetItem(macro_category_label(canon, self._lang))
        it.setData(Qt.UserRole, canon)
        it.setTextAlignment(Qt.AlignCenter)
        it.setFont(make_ui_font(11, QFont.Normal))
        return it

    def _populate_macros_table(
        self,
        macros: Dict[str, str],
        categories: Optional[Dict[str, str]] = None,
    ) -> None:
        cat_map = categories if categories is not None else getattr(self.config, "macro_categories", {})
        self.tbl_macros.setRowCount(0)
        for k, v in macros.items():
            r = self.tbl_macros.rowCount()
            self.tbl_macros.insertRow(r)
            self.tbl_macros.setItem(r, 0, QTableWidgetItem(k))
            self.tbl_macros.setItem(r, 1, QTableWidgetItem(v))
            self.tbl_macros.setItem(r, 2, self._make_preview_table_item(v))
            cat = cat_map.get(k) or infer_macro_category(k, v)
            self.tbl_macros.setItem(r, 3, self._make_category_table_item(cat))
        self._update_macro_category_counts()
        self._filter_macros_table(self.macro_search.text())

    def _update_macro_category_counts(self) -> None:
        counts: Dict[str, int] = {c: 0 for c in MACRO_CATEGORIES}
        total = 0
        for r in range(self.tbl_macros.rowCount()):
            k_item = self.tbl_macros.item(r, 0)
            v_item = self.tbl_macros.item(r, 1)
            c_item = self.tbl_macros.item(r, 3)
            if not k_item or not v_item or not k_item.text().strip() or not v_item.text().strip():
                continue
            total += 1
            cat = self._canonical_cat_for_item(c_item)
            if cat not in counts:
                cat = "自定义"
            counts[cat] += 1
        if "全部" in self._macro_cat_buttons:
            self._macro_cat_buttons["全部"].setText(btn_text(f"{macro_category_label('全部', self._lang)} ({total})"))
        for cat in MACRO_CATEGORIES:
            btn = self._macro_cat_buttons.get(cat)
            if btn is not None:
                lbl_base = macro_category_label(cat, self._lang, short=True)
                btn.setText(btn_text(f"{lbl_base} ({counts[cat]})" if counts[cat] else lbl_base))

    def _filter_macros_table(self, query: str) -> None:
        q = query.strip().lower()
        active_cat = self._active_macro_category
        for r in range(self.tbl_macros.rowCount()):
            k = (self.tbl_macros.item(r, 0).text() if self.tbl_macros.item(r, 0) else "").lower()
            v = (self.tbl_macros.item(r, 1).text() if self.tbl_macros.item(r, 1) else "").lower()
            c_item = self.tbl_macros.item(r, 3)
            c_canon = self._canonical_cat_for_item(c_item)
            c_disp = (c_item.text() if c_item else "").strip().lower()
            cat_mismatch = (active_cat != "全部") and (c_canon != active_cat)
            txt_mismatch = bool(q) and (q not in k and q not in v and q not in c_canon.lower() and q not in c_disp)
            self.tbl_macros.setRowHidden(r, cat_mismatch or txt_mismatch)

    def _add_macro_row(self) -> None:
        self.macro_search.clear()
        new_cat = self._active_macro_category if self._active_macro_category in MACRO_CATEGORIES else "自定义"
        self._loading_ui = True
        r = self.tbl_macros.rowCount()
        self.tbl_macros.insertRow(r)
        # Keep the command blank and defer persistence until the user edits the row
        self.tbl_macros.setItem(r, 0, QTableWidgetItem(""))
        self.tbl_macros.setItem(r, 1, QTableWidgetItem("\\mathrm{mycmd}"))
        self.tbl_macros.setItem(r, 2, self._make_preview_table_item("\\mathrm{mycmd}"))
        self.tbl_macros.setItem(r, 3, self._make_category_table_item(new_cat))
        self._loading_ui = False
        self.tbl_macros.setRowHidden(r, False)
        self.tbl_macros.scrollToBottom()
        self.tbl_macros.editItem(self.tbl_macros.item(r, 0))

    def _remove_macro_row(self) -> None:
        rows = sorted({idx.row() for idx in self.tbl_macros.selectedIndexes()}, reverse=True)
        if not rows:
            return
        for r in rows:
            self.tbl_macros.removeRow(r)
        self._instant_apply_settings()

    def _reset_default_macros(self) -> None:
        self.macro_search.clear()
        self._active_macro_category = "全部"
        if "全部" in self._macro_cat_buttons:
            self._macro_cat_buttons["全部"].setChecked(True)
        self._loading_ui = True
        self._populate_macros_table(DEFAULT_MACROS, DEFAULT_MACRO_CATEGORIES)
        self._loading_ui = False
        self._instant_apply_settings()

    def _import_macros_json(self) -> None:
        current, cur_cats, err = self._collect_table_macros_with_categories()
        if err:
            # Merging into an unreadable table would drop every existing macro
            QMessageBox.warning(
                self,
                self._tr("macros.dlg_fmt_title"),
                self._tr("macros.dlg_fmt_body_import", err=err),
            )
            return
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            self._tr("macros.dlg_import_title"),
            str(Path.home()),
            self._tr("macros.dlg_file_filter"),
        )
        if not path_str:
            return
        try:
            merged, merged_cats, added = import_macros_bundle_from_path(
                Path(path_str),
                base_macros=current or {},
                base_categories=cur_cats or {},
            )
            self.macro_search.clear()
            self._loading_ui = True
            self._populate_macros_table(merged, merged_cats)
            self._loading_ui = False
            if self._instant_apply_settings():
                self._set_status(self._tr("macros.import_ok", count=added))
        except Exception as exc:
            QMessageBox.warning(
                self,
                self._tr("macros.import_fail_title"),
                self._tr("macros.import_fail_body", exc=exc),
            )

    def _export_macros_json(self) -> None:
        macros, cats, err = self._collect_table_macros_with_categories()
        if err:
            QMessageBox.warning(self, self._tr("macros.dlg_fmt_title"), err)
            return
        default_file = str(Path.home() / "WordTeX_macros.json")
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            self._tr("macros.dlg_export_title"),
            default_file,
            self._tr("macros.dlg_file_filter"),
        )
        if not path_str:
            return
        try:
            payload = {"app": "WordTeX", "custom_macros": macros or {}, "macro_categories": cats}
            Path(path_str).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            self._set_status(self._tr("macros.export_ok", count=len(macros or {}), name=Path(path_str).name))
        except Exception as exc:
            QMessageBox.warning(
                self,
                self._tr("macros.export_fail_title"),
                self._tr("macros.export_fail_body", exc=exc),
            )
