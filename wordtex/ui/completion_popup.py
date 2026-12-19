"""Compact skin-aware LaTeX autocomplete list embedded inside the unified WordTeXPopup
(plus backward-compatible standalone wrapper)."""

from __future__ import annotations

import re
from typing import List, Optional

from PyQt5.QtCore import QModelIndex, QPoint, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen, QStandardItem, QStandardItemModel
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from wordtex.latex_catalog import CompletionItem
from wordtex.ui.win11_dwm import (
    LIGHT_PALETTE,
    UI_FONT_CSS,
    ThemePalette,
    apply_win11_window_frame,
    get_palette,
    make_code_font,
    make_ui_font,
)

ROLE_COMPLETION_ITEM = Qt.UserRole + 1
COMPACT_ROW_H = 28


def _pretty_snippet_hint(snippet: str) -> str:
    s = snippet.replace("$0", "")
    s = re.sub(r"\$\{\d+:([^{}]*)\}", lambda m: m.group(1) or "□", s)
    return re.sub(r"\$\d+", "□", s)


def _concise_detail(detail: str) -> str:
    """Keep Chinese label concise in the compact 436px unified card."""
    text = (detail or "").strip()
    # If bilingual like `定积分/不定积分 Integral`, keep the concise Chinese lead when space is tight
    m = re.match(r"^([^\x00-\x7F0-9A-Za-z]*[\u4e00-\u9fff][^\sA-Za-z]{0,14})\s+[A-Z][A-Za-z\s/-]+$", text)
    if m:
        return m.group(1).strip()
    return text


class CompletionItemDelegate(QStyledItemDelegate):
    """Skin-aware minimalist item renderer for the integrated completion list."""

    def __init__(self, parent: QWidget | None = None, palette: ThemePalette | None = None) -> None:
        super().__init__(parent)
        self.pal: ThemePalette = palette or LIGHT_PALETTE
        self.code_font = make_code_font(12, bold=False)
        self.code_font_bold = make_code_font(13, bold=False)
        self.ui_font = make_ui_font(11, QFont.Normal)
        self.kbd_font = make_ui_font(10, QFont.Normal)
        self.sym_font = QFont("Cambria Math")
        if hasattr(self.sym_font, "setFamilies"):
            self.sym_font.setFamilies(["Cambria Math", "Segoe UI Symbol", "Microsoft YaHei UI"])
        self.sym_font.setPixelSize(13)
        self.sym_font.setHintingPreference(QFont.PreferFullHinting)

    def set_palette(self, pal: ThemePalette) -> None:
        self.pal = pal

    def set_dark(self, dark: bool) -> None:
        self.pal = get_palette(dark)

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        return QSize(410, COMPACT_ROW_H)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        item: Optional[CompletionItem] = index.data(ROLE_COMPLETION_ITEM)
        if item is None:
            return

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        rect = option.rect.adjusted(5, 1, -5, -1)

        is_selected = bool(option.state & QStyle.State_Selected)
        is_hover = bool(option.state & QStyle.State_MouseOver)
        pal = self.pal

        if is_selected:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(pal.bg_selected))
            painter.drawRoundedRect(QRectF(rect), 4.5, 4.5)
        elif is_hover:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(pal.bg_hover))
            painter.drawRoundedRect(QRectF(rect), 4.5, 4.5)

        fg_main = QColor(pal.fg_selected if is_selected else pal.text_primary)
        fg_sub = QColor(pal.fg_selected_muted if is_selected else pal.text_muted)

        # 1. Left minimalist math symbol (no boxy background clutter)
        sym_rect = QRect(rect.left() + 5, rect.top(), 32, rect.height())
        painter.setPen(fg_main if is_selected else QColor(pal.text_secondary))
        is_cjk_sym = any("\u4e00" <= c <= "\u9fff" for c in item.symbol)
        painter.setFont(self.ui_font if is_cjk_sym else self.sym_font)
        painter.drawText(sym_rect, Qt.AlignCenter, item.symbol[:4])

        # 2. Command trigger (`\frac`)
        x_cursor = sym_rect.right() + 6
        painter.setFont(self.code_font_bold)
        painter.setPen(fg_main)
        fm_bold = QFontMetrics(self.code_font_bold)
        trig_w = fm_bold.horizontalAdvance(item.trigger)
        trig_rect = QRect(x_cursor, rect.top(), trig_w + 4, rect.height())
        painter.drawText(trig_rect, Qt.AlignVCenter | Qt.AlignLeft, item.trigger)
        x_cursor += trig_w + 8

        # 3. Rightmost `Tab` keycap on active row + concise description
        right_edge = rect.right() - 8
        if is_selected:
            painter.setFont(self.kbd_font)
            kbd_w = 28
            kbd_h = 16
            kbd_rect = QRectF(right_edge - kbd_w, rect.top() + (rect.height() - kbd_h) / 2.0, kbd_w, kbd_h)
            kbd_pen = QPen(fg_sub, 1.0)
            painter.setPen(kbd_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(kbd_rect, 3.0, 3.0)
            painter.setPen(fg_main)
            painter.drawText(kbd_rect, Qt.AlignCenter, "Tab")
            right_edge -= kbd_w + 7

        painter.setFont(self.ui_font)
        fm_ui = QFontMetrics(self.ui_font)
        max_desc_w = 188 if item.action_kind == "xref" else 128
        short_desc = item.detail if item.action_kind == "xref" else _concise_detail(item.detail)
        elided_desc = fm_ui.elidedText(short_desc, Qt.ElideRight, max_desc_w)
        desc_w = fm_ui.horizontalAdvance(elided_desc)
        desc_rect = QRect(right_edge - desc_w, rect.top(), desc_w + 2, rect.height())
        painter.setPen(fg_sub)
        painter.drawText(desc_rect, Qt.AlignVCenter | Qt.AlignRight, elided_desc)

        # 4. Middle snippet signature hint (omitted for `xref` items so formula summary has full room)
        hint = "" if item.action_kind == "xref" else _pretty_snippet_hint(item.snippet)
        if hint and hint != item.trigger and x_cursor < desc_rect.left() - 10:
            avail = desc_rect.left() - x_cursor - 8
            painter.setFont(self.code_font)
            fm_code = QFontMetrics(self.code_font)
            elided_hint = fm_code.elidedText(hint, Qt.ElideRight, avail)
            painter.setPen(fg_sub)
            hint_rect = QRect(x_cursor, rect.top(), avail, rect.height())
            painter.drawText(hint_rect, Qt.AlignVCenter | Qt.AlignLeft, elided_hint)

        painter.restore()


class EmbeddedCompletionList(QWidget):
    """Flush, zero-border completion list embedded directly inside `WordTeXPopup`."""

    item_chosen = pyqtSignal(object)

    MAX_VISIBLE_ROWS = 6

    def __init__(self, parent: QWidget | None = None, palette: ThemePalette | None = None) -> None:
        super().__init__(parent)
        self._pal: ThemePalette = palette or LIGHT_PALETTE
        self._items: List[CompletionItem] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 3, 0, 3)
        layout.setSpacing(0)

        self.list_view = QListView(self)
        self.list_view.setFocusPolicy(Qt.NoFocus)
        self.list_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list_view.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list_view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.list_view.setMouseTracking(True)
        self.list_view.setUniformItemSizes(True)

        self.model = QStandardItemModel(self.list_view)
        self.list_view.setModel(self.model)
        self.delegate = CompletionItemDelegate(self.list_view, palette=self._pal)
        self.list_view.setItemDelegate(self.delegate)
        self.list_view.clicked.connect(self._on_clicked)

        layout.addWidget(self.list_view)
        self.apply_palette(self._pal)
        self.hide()

    def apply_palette(self, pal: ThemePalette) -> None:
        self._pal = pal
        self.delegate.set_palette(pal)
        thumb = "#484848" if pal.dark else "#CFCFCF"
        self.setStyleSheet(
            f"""
            EmbeddedCompletionList {{
                background-color: {pal.bg_card};
                font-family: {UI_FONT_CSS};
            }}
            QListView {{
                background-color: {pal.bg_card};
                font-family: {UI_FONT_CSS};
                border: none;
                outline: none;
            }}
            QScrollBar:vertical {{
                background: transparent;
                width: 4px;
                margin: 2px 1px 2px 0px;
            }}
            QScrollBar::handle:vertical {{
                background: {thumb};
                border-radius: 2px;
                min-height: 20px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
            }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: transparent;
            }}
            """
        )
        self.list_view.viewport().update()

    def set_items(self, items: List[CompletionItem]) -> None:
        self._items = items
        self.model.clear()
        if not items:
            self.hide()
            return

        for it in items:
            row = QStandardItem()
            row.setData(it, ROLE_COMPLETION_ITEM)
            self.model.appendRow(row)

        first_idx = self.model.index(0, 0)
        self.list_view.setCurrentIndex(first_idx)
        self.list_view.scrollToTop()

        vis = min(self.MAX_VISIBLE_ROWS, len(items))
        self.setFixedHeight(vis * COMPACT_ROW_H + 6)
        self.show()
        self.list_view.viewport().update()

    def clear_and_hide(self) -> None:
        self._items = []
        self.model.clear()
        self.hide()

    def current_item(self) -> Optional[CompletionItem]:
        if not self.isVisible() or not self._items:
            return None
        idx = self.list_view.currentIndex()
        if not idx.isValid():
            return self._items[0]
        return idx.data(ROLE_COMPLETION_ITEM)

    def move_selection(self, delta: int) -> None:
        count = self.model.rowCount()
        if count == 0:
            return
        cur = self.list_view.currentIndex().row()
        nxt = (cur + delta) % count
        idx = self.model.index(nxt, 0)
        self.list_view.setCurrentIndex(idx)
        self.list_view.scrollTo(idx)

    def _on_clicked(self, index: QModelIndex) -> None:
        if index.isValid():
            item = index.data(ROLE_COMPLETION_ITEM)
            if item is not None:
                self.item_chosen.emit(item)


class VSCodeCompletionPopup(EmbeddedCompletionList):
    """Backward-compatible standalone alias preserving legacy test/import surface."""

    escape_pressed = pyqtSignal()

    def __init__(self, parent: QWidget | None = None, dark: bool = False) -> None:
        super().__init__(parent, palette=get_palette(dark))
        if parent is None:
            self.setWindowFlags(
                Qt.Tool
                | Qt.FramelessWindowHint
                | Qt.WindowStaysOnTopHint
                | Qt.WindowDoesNotAcceptFocus
            )

    def apply_theme(self, dark: bool = False) -> None:
        pal = get_palette(dark)
        self.apply_palette(pal)
        if self.isWindow():
            apply_win11_window_frame(self, dark=pal.dark, small_corners=False, border_hex=pal.border)

    def set_items(  # type: ignore[override]
        self,
        items: List[CompletionItem],
        anchor_x: int | QPoint = 0,
        parent_rect: Optional[QRect] = None,
    ) -> None:
        super().set_items(items)
        if self.isWindow() and items:
            self.reposition(anchor_x, parent_rect)

    def reposition(self, anchor_x: int | QPoint, parent_rect: Optional[QRect] = None) -> None:
        if not self._items or not self.isWindow():
            return
        ax = anchor_x.x() if isinstance(anchor_x, QPoint) else int(anchor_x)
        prect = parent_rect or QRect(ax, 0, 48, 36)
        h = self.height()
        w = 436
        screen = QGuiApplication.screenAt(prect.center()) or QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = min(max(avail.left() + 6, ax), avail.right() - w - 6)
            y = prect.bottom() + 6 if prect.bottom() + 6 + h <= avail.bottom() - 6 else max(avail.top() + 6, prect.top() - h - 6)
            self.setFixedWidth(w)
            self.move(x, y)
