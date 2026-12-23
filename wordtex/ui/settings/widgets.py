"""Custom widgets and small layout helpers shared by the settings pages."""

from __future__ import annotations

from typing import Sequence

from PyQt5.QtCore import QEvent, QModelIndex, QPointF, QRect, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QWheelEvent
from PyQt5.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from wordtex.ui.win11_dwm import UI_FONT_CSS, ThemePalette, make_code_font, make_ui_font


class ComboPopupDelegate(QStyledItemDelegate):
    """Custom QPainter item delegate for QComboBox popups so hovered/pre-selected rows
    are 100% legible in both Light and Dark modes without heavy bold thickening."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._dark = False
        self._font = make_ui_font(12, QFont.Normal)

    def set_dark(self, dark: bool) -> None:
        self._dark = dark

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        return QSize(280, 30)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        text = str(index.data(Qt.DisplayRole) or "")
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)

        bg_base = QColor("#1E1E1E" if self._dark else "#FFFFFF")
        painter.fillRect(option.rect, bg_base)

        active = bool(option.state & (QStyle.State_Selected | QStyle.State_MouseOver))
        pill = QRectF(option.rect.adjusted(4, 2, -4, -2))
        if active:
            hi_bg = QColor("#363636" if self._dark else "#EBEEF3")
            painter.setPen(Qt.NoPen)
            painter.setBrush(hi_bg)
            painter.drawRoundedRect(pill, 4.0, 4.0)
            fg = QColor("#FFFFFF" if self._dark else "#1F2328")
        else:
            fg = QColor("#E5E5E5" if self._dark else "#1F2328")

        painter.setFont(self._font)
        painter.setPen(fg)
        txt_rect = QRect(option.rect.left() + 12, option.rect.top(), option.rect.width() - 20, option.rect.height())
        elided = painter.fontMetrics().elidedText(text, Qt.ElideRight, txt_rect.width())
        painter.drawText(txt_rect, Qt.AlignVCenter | Qt.AlignLeft, elided)
        painter.restore()


class FluentComboBox(QComboBox):
    """Minimalist QComboBox with a crisp vector `▾` chevron, dark/light safe popup,
    and mouse-wheel option changing disabled so scrolling settings pages never mutates values."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._chevron_color = QColor("#4B5563")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFont(make_ui_font(12, QFont.Normal))
        popup_view = QListView(self)
        popup_view.setFont(make_ui_font(12, QFont.Normal))
        popup_view.setMouseTracking(True)
        popup_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._delegate = ComboPopupDelegate(popup_view)
        popup_view.setItemDelegate(self._delegate)
        self.setView(popup_view)
        self.view().setMinimumWidth(300)

    def setEditable(self, editable: bool) -> None:
        super().setEditable(editable)
        le = self.lineEdit()
        if le is not None:
            le.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.lineEdit() and event.type() == QEvent.Wheel:
            event.ignore()
            return True
        return super().eventFilter(obj, event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        # Never mutate combo selection via mouse wheel; let parent QScrollArea scroll smoothly.
        event.ignore()

    def set_theme_mode(self, dark: bool, chevron_hex: str) -> None:
        self._chevron_color = QColor(chevron_hex)
        self._delegate.set_dark(dark)
        bg = "#1E1E1E" if dark else "#FFFFFF"
        bd = "#4A4A4A" if dark else "#D0D5DD"
        self.view().setStyleSheet(
            f"QListView {{ background-color: {bg}; font-family: {UI_FONT_CSS}; "
            f"border: 1px solid {bd}; outline: none; padding: 3px 0px; }}"
        )
        self.view().viewport().update()
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(self._chevron_color, 1.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        cx = self.width() - 15.0
        cy = self.height() / 2.0 + 0.5
        path = QPainterPath()
        path.moveTo(QPointF(cx - 4.2, cy - 2.0))
        path.lineTo(QPointF(cx, cy + 2.2))
        path.lineTo(QPointF(cx + 4.2, cy - 2.0))
        p.drawPath(path)
        p.end()


class SkinSwatchChip(QAbstractButton):
    """Interactive skin-picker chip whose body matches Settings Light/Dark mode
    while a left dual-tone circular swatch previews the formula popup skin."""

    def __init__(self, skin: ThemePalette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.skin = skin
        self._display_short_name: str = skin.short_name
        self._hovered = False
        self._settings_dark = False
        self._label_font = make_ui_font(12, QFont.Normal)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(33)
        self.setToolTip(skin.name)

    def set_labels(self, short_name: str, full_name: str) -> None:
        self._display_short_name = short_name
        self.setToolTip(full_name)
        self.update()

    def set_settings_dark(self, dark: bool) -> None:
        self._settings_dark = dark
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        s = self.skin
        checked = self.isChecked()
        dark_ui = self._settings_dark

        if dark_ui:
            chip_bg = QColor("#2C2C2C" if checked else ("#262626" if self._hovered else "#1F1F1F"))
            chip_bd = QColor("#F2F2F2" if checked else ("#595959" if self._hovered else "#383838"))
            txt_col = QColor("#F5F5F5" if checked else "#D0D0D0")
            check_col = QColor("#F2F2F2")
            ring_rim = QColor("#666666")
            bw = 1.6 if checked else (1.2 if self._hovered else 1.0)
        else:
            chip_bg = QColor("#F3F5F8" if checked else ("#F8F9FB" if self._hovered else "#FFFFFF"))
            chip_bd = QColor("#374151" if checked else ("#B8C0CC" if self._hovered else "#DCE0E8"))
            txt_col = QColor("#1F2328" if checked else "#374151")
            check_col = QColor("#1F2328")
            ring_rim = QColor("#C4C9D4")
            bw = 1.45 if checked else 1.0
        half = bw / 2.0
        rect = QRectF(half, half, self.width() - bw, self.height() - bw)
        p.setPen(QPen(chip_bd, bw))
        p.setBrush(chip_bg)
        p.drawRoundedRect(rect, 5.5, 5.5)

        # Left 14px dual-tone circular swatch: outer ring = skin accent/border, inner core = skin paper
        outer_d = 14.0
        cy = self.height() / 2.0
        outer_rect = QRectF(10.0, cy - outer_d / 2.0, outer_d, outer_d)
        p.setPen(QPen(ring_rim, 0.9))
        p.setBrush(QColor(s.accent))
        p.drawEllipse(outer_rect)

        inner_d = 7.2
        inner_rect = QRectF(10.0 + (outer_d - inner_d) / 2.0, cy - inner_d / 2.0, inner_d, inner_d)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(s.bg_card))
        p.drawEllipse(inner_rect)

        # Crisp Regular UI typography (never heavy bold CJK!)
        p.setFont(self._label_font)
        p.setPen(txt_col)
        txt_rect = QRectF(30.0, 0.0, self.width() - 48.0, self.height())
        elided = p.fontMetrics().elidedText(self._display_short_name, Qt.ElideRight, int(txt_rect.width()))
        p.drawText(txt_rect, Qt.AlignVCenter | Qt.AlignLeft, elided)

        if checked:
            ck_pen = QPen(check_col, 1.65)
            ck_pen.setCapStyle(Qt.RoundCap)
            ck_pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(ck_pen)
            cx = self.width() - 13.5
            path = QPainterPath()
            path.moveTo(QPointF(cx - 3.8, cy + 0.2))
            path.lineTo(QPointF(cx - 1.1, cy + 2.9))
            path.lineTo(QPointF(cx + 3.6, cy - 2.7))
            p.drawPath(path)

        p.end()


class KeycapCluster(QWidget):
    """Modern shortcut display cluster combining an optional muted Chinese context label
    (`Word 正文` / `空框再按`) with crisp individual keycaps (`Ctrl`, `\\`, `Tab`, `Enter`),
    using Segoe UI + Microsoft YaHei UI Regular so SimSun (`宋体`) never appears."""

    def __init__(
        self,
        groups: Sequence[Sequence[str]],
        scope_prefix: str = "",
        group_sep: str = "/",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(5)
        self.set_shortcut(groups=groups, scope_prefix=scope_prefix, group_sep=group_sep)

    def set_shortcut(
        self,
        groups: Sequence[Sequence[str]],
        scope_prefix: str = "",
        group_sep: str = "/",
    ) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        if scope_prefix:
            scope_lbl = QLabel(scope_prefix)
            scope_lbl.setProperty("role", "kbdScope")
            scope_lbl.setFont(make_ui_font(12, QFont.Normal))
            self._layout.addWidget(scope_lbl)

        for g_idx, key_group in enumerate(groups):
            if g_idx > 0:
                sep_lbl = QLabel(group_sep)
                sep_lbl.setProperty("role", "kbdSep")
                sep_lbl.setFont(make_ui_font(11, QFont.Normal))
                self._layout.addWidget(sep_lbl)

            for k_idx, key_txt in enumerate(key_group):
                if k_idx > 0:
                    plus_lbl = QLabel("+")
                    plus_lbl.setProperty("role", "kbdSep")
                    plus_lbl.setFont(make_ui_font(11, QFont.Normal))
                    self._layout.addWidget(plus_lbl)

                cap = QLabel(key_txt)
                cap.setProperty("kbdBadge", "true")
                cap.setAlignment(Qt.AlignCenter)
                has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in key_txt)
                cap.setFont(make_ui_font(12, QFont.Normal) if has_cjk else make_code_font(12, bold=False))
                self._layout.addWidget(cap)


def _make_card(parent: QWidget | None = None) -> QFrame:
    card = QFrame(parent)
    card.setProperty("card", "true")
    return card


def _make_setting_row(
    title: str,
    subtitle: str,
    control: QWidget,
    parent: QWidget | None = None,
) -> QWidget:
    row = QWidget(parent)
    h = QHBoxLayout(row)
    h.setContentsMargins(16, 10, 16, 10)
    h.setSpacing(16)

    text_col = QVBoxLayout()
    text_col.setContentsMargins(0, 0, 0, 0)
    text_col.setSpacing(3)

    lbl_t = QLabel(title)
    lbl_t.setProperty("role", "rowTitle")
    lbl_t.setFont(make_ui_font(13, QFont.Normal))
    lbl_t.setWordWrap(True)
    text_col.addWidget(lbl_t)
    row.title_label = lbl_t  # type: ignore[attr-defined]

    lbl_s = None
    if subtitle:
        lbl_s = QLabel(subtitle)
        lbl_s.setProperty("role", "rowSub")
        lbl_s.setFont(make_ui_font(12, QFont.Normal))
        lbl_s.setWordWrap(True)
        text_col.addWidget(lbl_s)
    row.subtitle_label = lbl_s  # type: ignore[attr-defined]

    h.addLayout(text_col, 1)
    h.addWidget(control, 0, Qt.AlignVCenter)
    return row


def _make_divider(parent: QWidget | None = None) -> QFrame:
    line = QFrame(parent)
    line.setProperty("divider", "true")
    line.setFixedHeight(1)
    return line
