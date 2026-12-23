"""Settings page 3: the custom macro table with previews, categories, and JSON import / export."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional

from PyQt5.QtCore import QModelIndex, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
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

    def set_dark(self, dark: bool) -> None:
        self._dark = dark

    def createEditor(self, parent: QWidget, _option: QStyleOptionViewItem, _index: QModelIndex) -> QWidget:
        cmb = FluentComboBox(parent)
        cmb.addItems(MACRO_CATEGORIES)
        cmb.set_theme_mode(self._dark, "#CCCCCC" if self._dark else "#4B5563")
        return cmb

    def setEditorData(self, editor: QWidget, index: QModelIndex) -> None:
        if isinstance(editor, QComboBox):
            cur = str(index.data(Qt.EditRole) or "自定义")
            i = editor.findText(cur)
            editor.setCurrentIndex(i if i >= 0 else editor.count() - 1)

    def setModelData(self, editor: QWidget, model, index: QModelIndex) -> None:
        if isinstance(editor, QComboBox):
            model.setData(index, editor.currentText(), Qt.EditRole)


class MacrosPageMixin:
    def _build_page_macros(self) -> QWidget:
        page = QWidget()
        page.setObjectName("PageCanvas")
        v = QVBoxLayout(page)
        v.setContentsMargins(24, 18, 24, 18)
        v.setSpacing(11)

        t_lbl = QLabel("自定义宏")
        t_lbl.setProperty("role", "pageTitle")
        t_lbl.setFont(make_ui_font(18, QFont.DemiBold))
        s_lbl = QLabel(
            r"按类别管理缩写宏（已预置 104 个零冲突希腊字母、上下标、单位矢量与数学符号速写），自动加入 \ 补全列表并实时生效。"
        )
        s_lbl.setProperty("role", "pageSub")
        s_lbl.setFont(make_ui_font(12, QFont.Normal))
        s_lbl.setWordWrap(True)
        v.addWidget(t_lbl)
        v.addWidget(s_lbl)

        # Compact 2-row category filter pill bar (全部 + 8 macro groups)
        cat_grid = QGridLayout()
        cat_grid.setContentsMargins(0, 2, 0, 2)
        cat_grid.setHorizontalSpacing(6)
        cat_grid.setVerticalSpacing(5)
        self._macro_cat_group = QButtonGroup(self)
        self._macro_cat_group.setExclusive(True)
        all_cats = ["全部", *MACRO_CATEGORIES]
        for idx, cat_name in enumerate(all_cats):
            btn_cat = QPushButton(cat_name)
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
        self.macro_search.setPlaceholderText(r"搜索宏或展开式，如 \aa / \sr")
        self.macro_search.setFixedHeight(32)
        self.macro_search.textChanged.connect(self._filter_macros_table)
        toolbar.addWidget(self.macro_search, 1)

        btn_add = QPushButton("+ 新增")
        btn_add.setProperty("primaryBtn", "true")
        btn_add.setFont(make_ui_font(12, QFont.Normal))
        btn_add.setCursor(Qt.PointingHandCursor)
        btn_add.setFixedHeight(32)
        btn_add.clicked.connect(self._add_macro_row)
        toolbar.addWidget(btn_add)

        btn_del = QPushButton("删除")
        btn_del.setProperty("secondaryBtn", "true")
        btn_del.setFont(make_ui_font(12, QFont.Normal))
        btn_del.setCursor(Qt.PointingHandCursor)
        btn_del.setFixedHeight(32)
        btn_del.clicked.connect(self._remove_macro_row)
        toolbar.addWidget(btn_del)

        btn_import = QPushButton("导入")
        btn_import.setProperty("secondaryBtn", "true")
        btn_import.setFont(make_ui_font(12, QFont.Normal))
        btn_import.setCursor(Qt.PointingHandCursor)
        btn_import.setFixedHeight(32)
        btn_import.setToolTip("从 JSON 文件导入并合并自定义宏（兼容含分类包与纯映射）")
        btn_import.clicked.connect(self._import_macros_json)
        toolbar.addWidget(btn_import)

        btn_export = QPushButton("导出")
        btn_export.setProperty("secondaryBtn", "true")
        btn_export.setFont(make_ui_font(12, QFont.Normal))
        btn_export.setCursor(Qt.PointingHandCursor)
        btn_export.setFixedHeight(32)
        btn_export.setToolTip("将当前列表中的自定义宏与分类导出为 JSON 文件")
        btn_export.clicked.connect(self._export_macros_json)
        toolbar.addWidget(btn_export)

        btn_reset = QPushButton("恢复默认")
        btn_reset.setProperty("secondaryBtn", "true")
        btn_reset.setFont(make_ui_font(12, QFont.Normal))
        btn_reset.setCursor(Qt.PointingHandCursor)
        btn_reset.setFixedHeight(32)
        btn_reset.clicked.connect(self._reset_default_macros)
        toolbar.addWidget(btn_reset)
        v.addLayout(toolbar)

        self.tbl_macros = QTableWidget(0, 4)
        self.tbl_macros.setFont(make_code_font(13, bold=False))
        self.tbl_macros.horizontalHeader().setFont(make_ui_font(12, QFont.Normal))
        self.tbl_macros.setHorizontalHeaderLabels([r"缩写命令", r"展开 LaTeX", "预览", "分类 (双击修改)"])
        self.tbl_macros.horizontalHeader().setSectionResizeMode(0, QHeaderView.Interactive)
        self.tbl_macros.horizontalHeader().resizeSection(0, 108)
        self.tbl_macros.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tbl_macros.horizontalHeader().setSectionResizeMode(2, QHeaderView.Fixed)
        self.tbl_macros.horizontalHeader().resizeSection(2, 108)
        self.tbl_macros.horizontalHeader().setSectionResizeMode(3, QHeaderView.Fixed)
        self.tbl_macros.horizontalHeader().resizeSection(3, 108)
        self._macro_prev_delegate = MacroPreviewDelegate(self.tbl_macros)
        self.tbl_macros.setItemDelegateForColumn(2, self._macro_prev_delegate)
        self._macro_cat_delegate = MacroCategoryDelegate(self.tbl_macros)
        self.tbl_macros.setItemDelegateForColumn(3, self._macro_cat_delegate)
        self.tbl_macros.verticalHeader().setVisible(False)
        self.tbl_macros.verticalHeader().setDefaultSectionSize(38)
        self.tbl_macros.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl_macros.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tbl_macros.setShowGrid(False)
        self.tbl_macros.setAlternatingRowColors(True)
        v.addWidget(self.tbl_macros, 1)
        return page

    def _macro_row_problems(self) -> List[tuple[int, str]]:
        """Rows that cannot be saved. A completely empty row counts as unused."""
        problems: List[tuple[int, str]] = []
        for r in range(self.tbl_macros.rowCount()):
            k_item, v_item = self.tbl_macros.item(r, 0), self.tbl_macros.item(r, 1)
            k = (k_item.text() if k_item else "").strip()
            v = (v_item.text() if v_item else "").strip()
            if k and v and not k.startswith("\\"):
                problems.append((r, f"自定义宏名 `{k}` 必须以反斜杠 `\\` 开头。"))
        return problems

    def _mark_macro_problems(self, problems: List[tuple[int, str]]) -> None:
        bad = dict(problems)
        was_blocked = self.tbl_macros.blockSignals(True)
        try:
            for r in range(self.tbl_macros.rowCount()):
                item = self.tbl_macros.item(r, 0)
                if item is None:
                    continue
                msg = bad.get(r, "")
                if item.toolTip() != msg:
                    # The style sheet fixes item colors, so mark the row with an icon and a tooltip
                    item.setToolTip(msg)
                    icon = self.style().standardIcon(QStyle.SP_MessageBoxWarning) if msg else QIcon()
                    item.setIcon(icon)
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
            if not k or not v:
                continue
            if not k.startswith("\\"):
                return None, {}, f"自定义宏名 `{k}` 必须以反斜杠 `\\` 开头。"
            macros[k] = v
            raw_cat = (c_item.text() if c_item else "").strip()
            cats[k] = raw_cat if raw_cat in MACRO_CATEGORIES else infer_macro_category(k, v)
        return macros, cats, None

    def _make_category_table_item(self, category: str) -> QTableWidgetItem:
        it = QTableWidgetItem(category if category in MACRO_CATEGORIES else "自定义")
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
            cat = (c_item.text() if c_item else "").strip()
            if cat not in counts:
                cat = "自定义"
            counts[cat] += 1
        if "全部" in self._macro_cat_buttons:
            self._macro_cat_buttons["全部"].setText(f"全部 ({total})")
        short_labels = {"微积分与导数": "微积分"}
        for cat in MACRO_CATEGORIES:
            btn = self._macro_cat_buttons.get(cat)
            if btn is not None:
                lbl_base = short_labels.get(cat, cat)
                btn.setText(f"{lbl_base} ({counts[cat]})" if counts[cat] else lbl_base)

    def _filter_macros_table(self, query: str) -> None:
        q = query.strip().lower()
        active_cat = self._active_macro_category
        for r in range(self.tbl_macros.rowCount()):
            k = (self.tbl_macros.item(r, 0).text() if self.tbl_macros.item(r, 0) else "").lower()
            v = (self.tbl_macros.item(r, 1).text() if self.tbl_macros.item(r, 1) else "").lower()
            c_raw = (self.tbl_macros.item(r, 3).text() if self.tbl_macros.item(r, 3) else "").strip()
            cat_mismatch = (active_cat != "全部") and (c_raw != active_cat)
            txt_mismatch = bool(q) and (q not in k and q not in v and q not in c_raw.lower())
            self.tbl_macros.setRowHidden(r, cat_mismatch or txt_mismatch)

    def _add_macro_row(self) -> None:
        self.macro_search.clear()
        new_cat = self._active_macro_category if self._active_macro_category in MACRO_CATEGORIES else "自定义"
        self._loading_ui = True
        r = self.tbl_macros.rowCount()
        self.tbl_macros.insertRow(r)
        self.tbl_macros.setItem(r, 0, QTableWidgetItem("\\mycmd"))
        self.tbl_macros.setItem(r, 1, QTableWidgetItem("\\mathrm{mycmd}"))
        self.tbl_macros.setItem(r, 2, self._make_preview_table_item("\\mathrm{mycmd}"))
        self.tbl_macros.setItem(r, 3, self._make_category_table_item(new_cat))
        self._loading_ui = False
        self._instant_apply_settings()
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
            QMessageBox.warning(self, "宏格式提示", f"{err}\n\n请先修正或删除该行，再导入。")
            return
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "导入 WordTeX 宏配置文件",
            str(Path.home()),
            "JSON 宏文件 (*.json)",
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
                self._set_status(f"✓ 已导入并合并 {added} 条自定义宏（已实时生效）。")
        except Exception as exc:
            QMessageBox.warning(self, "导入宏失败", f"无法解析所选 JSON 文件：{exc}")

    def _export_macros_json(self) -> None:
        macros, cats, err = self._collect_table_macros_with_categories()
        if err:
            QMessageBox.warning(self, "宏格式提示", err)
            return
        default_file = str(Path.home() / "WordTeX_macros.json")
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "导出 WordTeX 宏配置文件",
            default_file,
            "JSON 宏文件 (*.json)",
        )
        if not path_str:
            return
        try:
            payload = {"app": "WordTeX", "custom_macros": macros or {}, "macro_categories": cats}
            Path(path_str).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            self._set_status(f"已导出 {len(macros or {})} 条宏及分类至 {Path(path_str).name}")
        except Exception as exc:
            QMessageBox.warning(self, "导出宏失败", f"写入文件失败：{exc}")
