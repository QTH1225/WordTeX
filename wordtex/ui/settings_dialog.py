"""Minimalist multi-page Settings Center for WordTeX with 8 classic popup skins
and modern Windows 11 ClearType typography (Segoe UI + Microsoft YaHei UI)."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

from PyQt5.QtCore import (
    QEvent,
    QEventLoop,
    QModelIndex,
    QObject,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
    pyqtSignal,
)
from PyQt5.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QIcon,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PyQt5.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListView,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from wordtex import __version__
from wordtex.config import (
    DEFAULT_MACRO_CATEGORIES,
    DEFAULT_MACROS,
    EDIT_HOTKEY_PRESETS,
    FONT_SIZE_PRESETS,
    KNOWN_MATH_FONTS,
    MACRO_CATEGORIES,
    MACRO_EXPAND_MODES,
    ConfigWriteBlockedError,
    WordTeXConfig,
    WordTeXUsageStore,
    bundled_font_path,
    config_dir_has_data,
    detect_installed_math_fonts,
    ensure_bundled_fonts_loaded_in_qt,
    format_hotkey_display,
    import_macros_bundle_from_path,
    infer_macro_category,
    install_bundled_math_font,
    is_autostart_enabled,
    migrate_config_data,
    set_autostart_enabled,
    split_hotkey_tokens,
)
from wordtex.logger import format_diagnostic_report, get_log_path, get_logger
from wordtex.ui.icons import (
    FluentToggleSwitch,
    create_wordtex_icon,
    ensure_wordtex_ico_path,
)
from wordtex.updater import (
    COPYRIGHT_NOTICE,
    GITHUB_ISSUES_URL,
    GITHUB_REPO,
    GITHUB_REPO_URL,
    GITHUB_RELEASES_URL,
    LICENSE_SPDX,
    ReleaseInfo,
    UpdateCheckResult,
    check_latest_release,
    detect_runtime_edition,
    download_update_installer,
    format_bytes_human,
    launch_silent_upgrade,
    read_license_document,
    resolve_upgrade_target_dir,
)
from wordtex.ui.win11_dwm import (
    CODE_FONT_CSS,
    DARK_PALETTE,
    SKIN_PRESETS,
    UI_FONT_CSS,
    ThemePalette,
    apply_native_window_icon,
    apply_win11_window_frame,
    get_skin_palette,
    make_code_font,
    make_ui_font,
    normalize_skin_id,
    set_win32_window_bg_brush,
    set_window_cloaked,
)

_log = get_logger("settings_dialog")

DEFAULT_STATUS_HINT = "✓ 所有更改自动实时生效，无需手动保存或重启 Word。"


# Soft, modern Windows 11 Light palette exclusively for SettingsDialog (no thick black borders;
# `SKIN_PRESETS["mono_light"]` remains untouched for the in-Word formula popup).
SETTINGS_LIGHT_PALETTE = ThemePalette(
    skin_id="settings_light",
    name="明色模式",
    short_name="明色",
    dark=False,
    popup_border_width=1.0,
    bg_window="#F5F6F8",
    bg_card="#FFFFFF",
    bg_input="#FFFFFF",
    bg_subtle="#EFF1F5",
    bg_hover="#E6E9EF",
    bg_selected="#1F2328",
    fg_selected="#FFFFFF",
    fg_selected_muted="#9CA3AF",
    border="#E2E5EA",
    border_control="#D0D5DD",
    border_focus="#6B7280",
    divider="#EEF0F4",
    text_primary="#1F2328",
    text_secondary="#4B5563",
    text_muted="#6E7781",
    accent="#1F2328",
    accent_hover="#323842",
    accent_fg="#FFFFFF",
    accent_soft="#F0F2F5",
    preview_ink="#1F2328",
    success="#1F2328",
    danger_hover="#FEE2E2",
    danger_text="#B91C1C",
)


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
        self._hovered = False
        self._settings_dark = False
        self._label_font = make_ui_font(12, QFont.Normal)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(33)
        self.setToolTip(skin.name)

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
        p.drawText(txt_rect, Qt.AlignVCenter | Qt.AlignLeft, s.short_name)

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

    if subtitle:
        lbl_s = QLabel(subtitle)
        lbl_s.setProperty("role", "rowSub")
        lbl_s.setFont(make_ui_font(12, QFont.Normal))
        lbl_s.setWordWrap(True)
        text_col.addWidget(lbl_s)

    h.addLayout(text_col, 1)
    h.addWidget(control, 0, Qt.AlignVCenter)
    return row


def _make_divider(parent: QWidget | None = None) -> QFrame:
    line = QFrame(parent)
    line.setProperty("divider", "true")
    line.setFixedHeight(1)
    return line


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


class _UpdateSignals(QObject):
    """Thread-safe signal bridge between background GitHub update tasks and SettingsDialog."""

    check_done = pyqtSignal(object)          # UpdateCheckResult
    dl_progress = pyqtSignal(int, int)       # (downloaded_bytes, total_bytes)
    dl_status = pyqtSignal(str)              # transient status string
    dl_done = pyqtSignal(bool, str, object)  # (ok, message, Path|None)


class LicenseViewerDialog(QDialog):
    """Clean themed modal viewer displaying verbatim GPL-3.0 or font license text."""

    def __init__(
        self,
        title: str,
        license_text: str,
        pal: ThemePalette,
        dark: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowIcon(create_wordtex_icon(paused=False))
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.resize(660, 520)
        self.setMinimumSize(480, 360)

        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(12)

        hdr = QLabel(title)
        hdr.setFont(make_ui_font(15, QFont.DemiBold))
        v.addWidget(hdr)

        text_box = QPlainTextEdit()
        text_box.setReadOnly(True)
        text_box.setFont(make_code_font(12, bold=False))
        text_box.setPlainText(license_text)
        v.addWidget(text_box, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_close = QPushButton("关闭")
        btn_close.setFont(make_ui_font(12, QFont.Normal))
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setMinimumSize(84, 32)
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        v.addLayout(btn_row)

        self.setStyleSheet(
            f"""
            QDialog {{
                background-color: {pal.bg_window};
                color: {pal.text_primary};
                font-family: {UI_FONT_CSS};
            }}
            QLabel {{
                color: {pal.text_primary};
                background: transparent;
            }}
            QPlainTextEdit {{
                background-color: {pal.bg_card};
                color: {pal.text_primary};
                border: 1px solid {pal.border};
                border-radius: 6px;
                padding: 10px;
                font-family: {CODE_FONT_CSS};
            }}
            QPushButton {{
                background-color: {pal.accent};
                color: {pal.accent_fg};
                border: 1px solid {pal.accent};
                border-radius: 5px;
                padding: 5px 14px;
            }}
            QPushButton:hover {{
                background-color: {pal.accent_hover};
                border-color: {pal.accent_hover};
            }}
            """
        )
        apply_win11_window_frame(self, dark=dark, caption_hex=pal.bg_window)


class SettingsDialog(QDialog):
    """Minimalist 5-page Settings Center with 8 classic popup skins:
    1. 常规与输入  2. 字体与排版  3. 自定义宏  4. 快捷键与诊断  5. 关于与更新"""

    def __init__(
        self,
        config: WordTeXConfig,
        on_save_cb: Callable[[WordTeXConfig], None],
        on_batch_font_cb: Callable[[str], tuple[bool, str, int]],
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
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("WordTeX 设置中心")
        self.setWindowIcon(create_wordtex_icon(paused=False))
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.resize(828, 716)
        self.setMinimumSize(768, 560)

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
        self._dismissed: bool = False  # closed by the user (background downloads keep running)
        # When False, neither `config.json` nor the autostart registry entry is written
        self._auto_persist: bool = auto_persist
        self._loading_ui: bool = True
        self._installed_math_fonts = set(detect_installed_math_fonts())
        self._nav_buttons: List[QPushButton] = []
        self._swatch_buttons: Dict[str, SkinSwatchChip] = {}
        self._macro_cat_buttons: Dict[str, QPushButton] = {}
        self._active_macro_category: str = "全部"
        self._diag_value_labels: List[QLabel] = []
        self._selected_popup_skin: str = normalize_skin_id(config.popup_skin)
        self._dark: bool = config.theme == "dark"
        self._pal: ThemePalette = DARK_PALETTE if self._dark else SETTINGS_LIGHT_PALETTE

        # In-app update state
        self._update_signals = _UpdateSignals(self)
        self._update_signals.check_done.connect(self._on_update_check_done)
        self._update_signals.dl_progress.connect(self._on_update_download_progress)
        self._update_signals.dl_status.connect(self._on_update_status_text)
        self._update_signals.dl_done.connect(self._on_update_download_done)
        self._update_state: str = "idle"  # idle | checking | up_to_date | manual | available | downloading | ready
        self._latest_release: Optional[ReleaseInfo] = None
        self._downloaded_installer: Optional[Path] = None
        self._cancel_download_flag: bool = False

        self._sync_native_backing_palette(self._pal)

        self._build_ui()
        self._load_values()
        self._loading_ui = False
        self._wire_instant_apply_signals()
        self._apply_settings_theme(self._dark)
        self._refresh_diagnostics_card()
        apply_native_window_icon(self, str(ensure_wordtex_ico_path()))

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
        self._loading_ui = True
        self._load_values()
        self._loading_ui = False
        if want_dark != self._dark:
            self._apply_settings_theme(want_dark)
        self._refresh_config_dir_display()
        self._refresh_diagnostics_card()
        self._set_status(DEFAULT_STATUS_HINT)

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

    def has_background_work(self) -> bool:
        """Whether destroying this window would lose a running check / download or a finished installer."""
        return self._update_state in ("checking", "downloading", "ready")

    def cancel_background_work(self) -> None:
        self._cancel_download_flag = True

    def _set_status(self, text: str, error: bool = False) -> None:
        self.status_hint.setStyleSheet(f"color: {self._pal.danger_text if error else self._pal.text_muted};")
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
        self.sidebar.setFixedWidth(174)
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

        for idx, label in enumerate(["常规与输入", "字体与排版", "自定义宏", "快捷键与诊断", "关于与更新"]):
            btn = QPushButton(label)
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

        self.status_hint = QLabel(DEFAULT_STATUS_HINT)
        self.status_hint.setFont(make_ui_font(12, QFont.Normal))
        foot_h.addWidget(self.status_hint, 1)

        self.btn_cancel = QPushButton("恢复默认")
        self.btn_cancel.setProperty("secondaryBtn", "true")
        self.btn_cancel.setFont(make_ui_font(12, QFont.Normal))
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.setMinimumSize(88, 32)
        self.btn_cancel.clicked.connect(self._on_reset_all_defaults)
        foot_h.addWidget(self.btn_cancel)

        self.btn_save = QPushButton("完成")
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

        for c in cards:
            v.addWidget(c)
        v.addStretch(1)
        scroll.setWidget(container)
        return scroll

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
                r"仅在 Word 正文生效；连按两次 \\ 输出原字符或中文顿号",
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

    @staticmethod
    def _hotkey_to_keycap_group(spec: str) -> List[str]:
        mods, key = split_hotkey_tokens(spec)
        return [*mods, key] if mods else [key]

    def _build_page_shortcuts(self) -> QWidget:
        card_shortcuts = _make_card()
        cs_v = QVBoxLayout(card_shortcuts)
        cs_v.setContentsMargins(0, 0, 0, 0)
        cs_v.setSpacing(0)

        self.edit_hotkey_cluster = KeycapCluster(
            groups=[self._hotkey_to_keycap_group(self.config.edit_hotkey)],
            scope_prefix="Word 正文",
        )
        shortcuts: List[tuple[str, KeycapCluster]] = [
            (
                "在光标处弹出极简公式框（自动切换输入法英文模式）",
                KeycapCluster(groups=[["\\"]], scope_prefix="Word 正文"),
            ),
            (
                r"关闭公式框并在 Word 原样输出 \ 或中文顿号 、",
                KeycapCluster(groups=[["\\"]], scope_prefix="空框再按"),
            ),
            (
                "光标位于公式内则无损还原 LaTeX 二次编辑；否则新建",
                self.edit_hotkey_cluster,
            ),
            (
                "接受补全项，或在 {} 空位及矩阵单元格之间前后跳转",
                KeycapCluster(groups=[["Tab"], ["Shift", "Tab"]], group_sep="/"),
            ),
            (
                r"选中表达式后快速包裹为分式 \frac{选中}{□} 或成对括号",
                KeycapCluster(groups=[["/"], ["{"], ["("], ["["]], scope_prefix="选中后按", group_sep="·"),
            ),
            (
                r"翻阅最近历史公式 / 复制当前公式为 $...$ LaTeX 源码",
                KeycapCluster(groups=[["Alt", "↑/↓"], ["Ctrl", "Shift", "C"]], group_sep="/"),
            ),
            (
                r"收藏常用公式 (输 \fav 调用) / 误关后恢复上次草稿",
                KeycapCluster(groups=[["Ctrl", "D"], ["Ctrl", "Z"]], group_sep="/"),
            ),
            (
                "在当前光标处插入行内公式 (Inline)",
                KeycapCluster(groups=[["Enter"]]),
            ),
            (
                "插入独占一行的居中行间公式 (Display)",
                KeycapCluster(groups=[["Ctrl", "Enter"]]),
            ),
            (
                "插入居中且带右侧自动递增编号的论文公式",
                KeycapCluster(groups=[["Ctrl", "Shift", "Enter"]]),
            ),
        ]
        for idx, (desc, cluster) in enumerate(shortcuts):
            cs_v.addWidget(_make_setting_row(desc, "", cluster))
            if idx < len(shortcuts) - 1:
                cs_v.addWidget(_make_divider())

        card_info = _make_card()
        ci_v = QVBoxLayout(card_info)
        ci_v.setContentsMargins(16, 11, 16, 11)
        ci_v.setSpacing(6)

        ci_top = QHBoxLayout()
        ci_top.setSpacing(10)
        ci_txt_col = QVBoxLayout()
        ci_txt_col.setSpacing(2)
        ci_title = QLabel("配置数据位置与迁移")
        ci_title.setProperty("role", "rowTitle")
        ci_title.setFont(make_ui_font(13, QFont.Normal))
        self.lbl_cfg_dir = QLabel("")
        self.lbl_cfg_dir.setProperty("role", "rowSub")
        self.lbl_cfg_dir.setFont(make_ui_font(12, QFont.Normal))
        self.lbl_cfg_dir.setWordWrap(True)
        ci_txt_col.addWidget(ci_title)
        ci_txt_col.addWidget(self.lbl_cfg_dir)
        ci_top.addLayout(ci_txt_col, 1)

        self.btn_restore_local_dir = QPushButton("迁回安装目录")
        self.btn_restore_local_dir.setProperty("secondaryBtn", "true")
        self.btn_restore_local_dir.setFont(make_ui_font(12, QFont.Normal))
        self.btn_restore_local_dir.setCursor(Qt.PointingHandCursor)
        self.btn_restore_local_dir.setFixedHeight(32)
        self.btn_restore_local_dir.clicked.connect(self._on_restore_config_to_install_dir)
        ci_top.addWidget(self.btn_restore_local_dir)

        btn_migrate_dir = QPushButton("迁移配置...")
        btn_migrate_dir.setProperty("secondaryBtn", "true")
        btn_migrate_dir.setFont(make_ui_font(12, QFont.Normal))
        btn_migrate_dir.setCursor(Qt.PointingHandCursor)
        btn_migrate_dir.setFixedHeight(32)
        btn_migrate_dir.clicked.connect(self._on_migrate_config_dir)
        ci_top.addWidget(btn_migrate_dir)

        btn_open_dir = QPushButton("打开目录")
        btn_open_dir.setProperty("secondaryBtn", "true")
        btn_open_dir.setFont(make_ui_font(12, QFont.Normal))
        btn_open_dir.setCursor(Qt.PointingHandCursor)
        btn_open_dir.setFixedHeight(32)
        btn_open_dir.clicked.connect(lambda: self._open_directory_safely(WordTeXConfig.data_dir(), "配置目录"))
        ci_top.addWidget(btn_open_dir)

        ci_v.addLayout(ci_top)
        self._refresh_config_dir_display()

        # Runtime Health & UIPI Diagnostics Card
        card_diag = _make_card()
        cd_v = QVBoxLayout(card_diag)
        cd_v.setContentsMargins(16, 11, 16, 11)
        cd_v.setSpacing(6)

        cd_hdr = QHBoxLayout()
        cd_hdr.setSpacing(10)
        cd_title = QLabel("运行环境与权限自检")
        cd_title.setProperty("role", "rowTitle")
        cd_title.setFont(make_ui_font(13, QFont.Normal))
        cd_hdr.addWidget(cd_title, 1)

        self._last_diag: dict = {}

        self.btn_open_log = QPushButton("打开日志")
        self.btn_open_log.setProperty("secondaryBtn", "true")
        self.btn_open_log.setFont(make_ui_font(12, QFont.Normal))
        self.btn_open_log.setCursor(Qt.PointingHandCursor)
        self.btn_open_log.setFixedHeight(28)
        self.btn_open_log.clicked.connect(self._on_open_log_clicked)
        cd_hdr.addWidget(self.btn_open_log)

        self.btn_copy_diag = QPushButton("复制诊断报告")
        self.btn_copy_diag.setProperty("secondaryBtn", "true")
        self.btn_copy_diag.setFont(make_ui_font(12, QFont.Normal))
        self.btn_copy_diag.setCursor(Qt.PointingHandCursor)
        self.btn_copy_diag.setFixedHeight(28)
        self.btn_copy_diag.clicked.connect(self._on_copy_diag_clicked)
        cd_hdr.addWidget(self.btn_copy_diag)

        self.btn_refresh_diag = QPushButton("重新检测")
        self.btn_refresh_diag.setProperty("secondaryBtn", "true")
        self.btn_refresh_diag.setFont(make_ui_font(12, QFont.Normal))
        self.btn_refresh_diag.setCursor(Qt.PointingHandCursor)
        self.btn_refresh_diag.setFixedHeight(28)
        self.btn_refresh_diag.clicked.connect(self._refresh_diagnostics_card)
        cd_hdr.addWidget(self.btn_refresh_diag)
        cd_v.addLayout(cd_hdr)

        self._diag_rows_box = QVBoxLayout()
        self._diag_rows_box.setContentsMargins(0, 2, 0, 0)
        self._diag_rows_box.setSpacing(4)
        cd_v.addLayout(self._diag_rows_box)

        self._diag_feedback_lbl = QLabel("")
        self._diag_feedback_lbl.setProperty("role", "rowSub")
        self._diag_feedback_lbl.setFont(make_ui_font(11, QFont.Normal))
        self._diag_feedback_lbl.hide()
        cd_v.addWidget(self._diag_feedback_lbl)

        return self._wrap_scroll_page(
            "快捷键与诊断",
            "查看常用公式按键速查、运行环境与 UIPI 权限自检，以及配置文件位置管理。",
            [card_shortcuts, card_diag, card_info],
        )

    def _build_page_about(self) -> QWidget:
        # Card 1: Version & In-App One-Click Upgrade
        card_ver = _make_card()
        cv_v = QVBoxLayout(card_ver)
        cv_v.setContentsMargins(0, 0, 0, 0)
        cv_v.setSpacing(0)

        hero_wrap = QWidget()
        hero_h = QHBoxLayout(hero_wrap)
        hero_h.setContentsMargins(16, 15, 16, 15)
        hero_h.setSpacing(14)

        self.about_logo_lbl = QLabel()
        self.about_logo_lbl.setFixedSize(46, 46)
        self.about_logo_lbl.setPixmap(create_wordtex_icon(paused=False).pixmap(QSize(46, 46)))
        self.about_logo_lbl.setAlignment(Qt.AlignCenter)
        hero_h.addWidget(self.about_logo_lbl, 0, Qt.AlignVCenter)

        hero_txt = QVBoxLayout()
        hero_txt.setSpacing(4)
        title_line = QHBoxLayout()
        title_line.setSpacing(8)

        about_name = QLabel("WordTeX")
        about_name.setProperty("role", "pageTitle")
        about_name.setFont(make_ui_font(17, QFont.DemiBold))
        title_line.addWidget(about_name)

        self.about_ver_badge = QLabel(f"v{__version__}")
        self.about_ver_badge.setProperty("versionPill", "true")
        self.about_ver_badge.setFont(make_ui_font(11, QFont.Normal))
        title_line.addWidget(self.about_ver_badge)
        title_line.addStretch(1)
        hero_txt.addLayout(title_line)

        about_sub = QLabel("TeX your Word · 原生 Word LaTeX 公式输入助手")
        about_sub.setProperty("role", "rowSub")
        about_sub.setFont(make_ui_font(12, QFont.Normal))
        about_sub.setWordWrap(True)
        hero_txt.addWidget(about_sub)
        hero_h.addLayout(hero_txt, 1)

        self.btn_update_action = QPushButton("检查更新")
        self.btn_update_action.setProperty("primaryBtn", "true")
        self.btn_update_action.setFont(make_ui_font(12, QFont.Normal))
        self.btn_update_action.setCursor(Qt.PointingHandCursor)
        self.btn_update_action.setMinimumSize(108, 34)
        self.btn_update_action.clicked.connect(self._on_update_action_clicked)
        hero_h.addWidget(self.btn_update_action, 0, Qt.AlignVCenter)
        cv_v.addWidget(hero_wrap)

        cv_v.addWidget(_make_divider())

        upd_wrap = QWidget()
        uv = QVBoxLayout(upd_wrap)
        uv.setContentsMargins(16, 11, 16, 12)
        uv.setSpacing(8)

        upd_top = QHBoxLayout()
        upd_top.setSpacing(10)
        self.lbl_update_status = QLabel("查询 GitHub Releases 最新版本，升级自动保留全部配置与宏。")
        self.lbl_update_status.setProperty("role", "rowSub")
        self.lbl_update_status.setFont(make_ui_font(12, QFont.Normal))
        self.lbl_update_status.setWordWrap(True)
        upd_top.addWidget(self.lbl_update_status, 1)

        self.btn_open_releases = QPushButton("前往 Releases")
        self.btn_open_releases.setProperty("secondaryBtn", "true")
        self.btn_open_releases.setFont(make_ui_font(11, QFont.Normal))
        self.btn_open_releases.setCursor(Qt.PointingHandCursor)
        self.btn_open_releases.setFixedHeight(28)
        self.btn_open_releases.clicked.connect(self._on_open_releases_page)
        upd_top.addWidget(self.btn_open_releases, 0, Qt.AlignVCenter)
        uv.addLayout(upd_top)

        self.update_progress = QProgressBar()
        self.update_progress.setObjectName("UpdateProgress")
        self.update_progress.setTextVisible(False)
        self.update_progress.setFixedHeight(6)
        self.update_progress.setRange(0, 100)
        self.update_progress.setValue(0)
        self.update_progress.hide()
        uv.addWidget(self.update_progress)

        self.update_notes_box = QPlainTextEdit()
        self.update_notes_box.setObjectName("UpdateNotes")
        self.update_notes_box.setReadOnly(True)
        self.update_notes_box.setFont(make_ui_font(11, QFont.Normal))
        self.update_notes_box.setMaximumHeight(112)
        self.update_notes_box.hide()
        uv.addWidget(self.update_notes_box)

        cv_v.addWidget(upd_wrap)

        # Card 2: Project Information
        card_proj = _make_card()
        cp_v = QVBoxLayout(card_proj)
        cp_v.setContentsMargins(0, 0, 0, 0)
        cp_v.setSpacing(0)

        edition_str = detect_runtime_edition()
        app_root_path = WordTeXConfig.app_root()

        btn_open_app = QPushButton("打开目录")
        btn_open_app.setProperty("secondaryBtn", "true")
        btn_open_app.setFont(make_ui_font(12, QFont.Normal))
        btn_open_app.setCursor(Qt.PointingHandCursor)
        btn_open_app.setFixedSize(88, 30)
        btn_open_app.clicked.connect(lambda: self._open_directory_safely(app_root_path, "程序目录"))
        cp_v.addWidget(
            _make_setting_row(
                f"当前运行版本 · {edition_str}",
                str(app_root_path),
                btn_open_app,
            )
        )
        cp_v.addWidget(_make_divider())

        btn_repo = QPushButton("访问仓库")
        btn_repo.setProperty("secondaryBtn", "true")
        btn_repo.setFont(make_ui_font(12, QFont.Normal))
        btn_repo.setCursor(Qt.PointingHandCursor)
        btn_repo.setFixedSize(88, 30)
        btn_repo.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_REPO_URL)))
        cp_v.addWidget(
            _make_setting_row(
                "项目主页与源码仓库",
                f"{GITHUB_REPO} · {COPYRIGHT_NOTICE}",
                btn_repo,
            )
        )
        cp_v.addWidget(_make_divider())

        btn_issues = QPushButton("反馈问题")
        btn_issues.setProperty("secondaryBtn", "true")
        btn_issues.setFont(make_ui_font(12, QFont.Normal))
        btn_issues.setCursor(Qt.PointingHandCursor)
        btn_issues.setFixedSize(88, 30)
        btn_issues.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_ISSUES_URL)))
        cp_v.addWidget(
            _make_setting_row(
                "问题反馈与功能建议",
                "遇到异常排版或兼容问题欢迎通过 GitHub Issues 提交",
                btn_issues,
            )
        )

        # Card 3: License & Third-Party Open-Source Notices
        card_lic = _make_card()
        cl_v = QVBoxLayout(card_lic)
        cl_v.setContentsMargins(0, 0, 0, 0)
        cl_v.setSpacing(0)

        btn_view_gpl = QPushButton("查看协议")
        btn_view_gpl.setProperty("secondaryBtn", "true")
        btn_view_gpl.setFont(make_ui_font(12, QFont.Normal))
        btn_view_gpl.setCursor(Qt.PointingHandCursor)
        btn_view_gpl.setFixedSize(88, 30)
        btn_view_gpl.clicked.connect(
            lambda: self._open_license_viewer(
                f"开源许可协议 — {LICENSE_SPDX}",
                read_license_document("LICENSE"),
            )
        )
        cl_v.addWidget(
            _make_setting_row(
                f"GNU GPL v3.0 开源协议 ({LICENSE_SPDX})",
                "自由使用、修改与再分发；创作的 Word 文档著作权完全归作者所有。",
                btn_view_gpl,
            )
        )
        cl_v.addWidget(_make_divider())

        btn_view_font_lic = QPushButton("字体许可")
        btn_view_font_lic.setProperty("secondaryBtn", "true")
        btn_view_font_lic.setFont(make_ui_font(12, QFont.Normal))
        btn_view_font_lic.setCursor(Qt.PointingHandCursor)
        btn_view_font_lic.setFixedSize(88, 30)
        btn_view_font_lic.clicked.connect(
            lambda: self._open_license_viewer(
                "随附字体授权说明 — Latin Modern Math",
                read_license_document("FONT-LICENSE.txt"),
            )
        )
        cl_v.addWidget(
            _make_setting_row(
                "随附字体与第三方依赖",
                "PyQt5 (GPL-3.0) · pywin32 (PSF) · lxml (BSD-3) · latex2mathml (MIT) · Latin Modern Math (GFL / LPPL 1.3c+)",
                btn_view_font_lic,
            )
        )

        # Card 4: Sponsor & Support
        card_sponsor = _make_card()
        sp_h = QHBoxLayout(card_sponsor)
        sp_h.setContentsMargins(16, 15, 16, 15)
        sp_h.setSpacing(18)

        sp_left = QVBoxLayout()
        sp_left.setSpacing(6)
        sp_title = QLabel("赞赏与支持")
        sp_title.setProperty("role", "rowTitle")
        sp_title.setFont(make_ui_font(13, QFont.DemiBold))
        sp_left.addWidget(sp_title)

        sp_desc = QLabel(
            "WordTeX 是完全免费且开源的项目。如果它帮你节省了写论文、排公式的时间，欢迎点一个 Star，或微信扫码请作者喝杯咖啡，感谢支持！"
        )
        sp_desc.setProperty("role", "rowSub")
        sp_desc.setFont(make_ui_font(12, QFont.Normal))
        sp_desc.setWordWrap(True)
        sp_left.addWidget(sp_desc)

        sp_btns = QHBoxLayout()
        sp_btns.setContentsMargins(0, 4, 0, 0)
        sp_btns.setSpacing(8)
        btn_star = QPushButton("前往点 Star")
        btn_star.setProperty("secondaryBtn", "true")
        btn_star.setFont(make_ui_font(12, QFont.Normal))
        btn_star.setCursor(Qt.PointingHandCursor)
        btn_star.setFixedHeight(30)
        btn_star.setMinimumWidth(96)
        btn_star.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GITHUB_REPO_URL)))
        sp_btns.addWidget(btn_star)

        btn_zoom_qr = QPushButton("放大赞赏码")
        btn_zoom_qr.setProperty("secondaryBtn", "true")
        btn_zoom_qr.setFont(make_ui_font(12, QFont.Normal))
        btn_zoom_qr.setCursor(Qt.PointingHandCursor)
        btn_zoom_qr.setFixedHeight(30)
        btn_zoom_qr.setMinimumWidth(96)
        btn_zoom_qr.clicked.connect(self._open_sponsor_qr_dialog)
        sp_btns.addWidget(btn_zoom_qr)
        sp_btns.addStretch(1)
        sp_left.addLayout(sp_btns)
        sp_left.addStretch(1)
        sp_h.addLayout(sp_left, 1)

        self._sponsor_qr_path = WordTeXConfig.app_root() / "docs" / "assets" / "sponsor-qr.jpg"
        self.sponsor_qr_frame = QFrame()
        self.sponsor_qr_frame.setObjectName("SponsorQrMat")
        self.sponsor_qr_frame.setStyleSheet(
            "QFrame#SponsorQrMat { background-color: #FFFFFF; border: 1px solid #E2E5EA; border-radius: 10px; }"
        )
        qr_v = QVBoxLayout(self.sponsor_qr_frame)
        qr_v.setContentsMargins(7, 7, 7, 6)
        qr_v.setSpacing(4)

        self.sponsor_qr_lbl = QLabel()
        self.sponsor_qr_lbl.setFixedSize(124, 124)
        self.sponsor_qr_lbl.setAlignment(Qt.AlignCenter)
        self.sponsor_qr_lbl.setCursor(Qt.PointingHandCursor)
        self.sponsor_qr_lbl.setToolTip("点击放大赞赏码")
        self.sponsor_qr_lbl.mousePressEvent = lambda _e: QTimer.singleShot(0, self._open_sponsor_qr_dialog)
        self._load_sponsor_qr_pixmap(self.sponsor_qr_lbl, 124)
        qr_v.addWidget(self.sponsor_qr_lbl, 0, Qt.AlignCenter)

        qr_cap = QLabel("微信扫码赞赏")
        qr_cap.setAlignment(Qt.AlignCenter)
        qr_cap.setFont(make_ui_font(10, QFont.Normal))
        qr_cap.setStyleSheet("color: #6B7280; background: transparent;")
        qr_v.addWidget(qr_cap, 0, Qt.AlignCenter)

        sp_h.addWidget(self.sponsor_qr_frame, 0, Qt.AlignVCenter)

        return self._wrap_scroll_page(
            "关于与更新",
            f"WordTeX v{__version__} · 查看版本更新、项目信息、开源许可与赞赏支持。",
            [card_ver, card_proj, card_lic, card_sponsor],
        )

    def _load_sponsor_qr_pixmap(self, target_lbl: QLabel, logical_size: int) -> None:
        if not self._sponsor_qr_path.exists():
            target_lbl.setText("赞赏码")
            return
        dpr = max(1.0, float(self.devicePixelRatioF() or 1.5))
        px = int(round(logical_size * dpr))
        src = QPixmap(str(self._sponsor_qr_path))
        if src.isNull():
            target_lbl.setText("赞赏码")
            return
        scaled = src.scaled(px, px, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        scaled.setDevicePixelRatio(dpr)
        target_lbl.setPixmap(scaled)

    def _open_sponsor_qr_dialog(self) -> None:
        pal = self._pal
        dlg = QDialog(self)
        dlg.setWindowTitle("赞赏与支持 — WordTeX")
        dlg.setWindowFlags(dlg.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        dlg.setStyleSheet(
            f"QDialog {{ background-color: {pal.bg_window}; font-family: {UI_FONT_CSS}; }}"
            f"QLabel {{ color: {pal.text_primary}; font-family: {UI_FONT_CSS}; }}"
        )
        root = QVBoxLayout(dlg)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(12)

        t_lbl = QLabel("感谢支持 WordTeX")
        t_lbl.setAlignment(Qt.AlignCenter)
        t_lbl.setFont(make_ui_font(15, QFont.DemiBold))
        root.addWidget(t_lbl)

        sub_lbl = QLabel("微信扫码请作者喝杯咖啡 · 开源项目持续维护中")
        sub_lbl.setAlignment(Qt.AlignCenter)
        sub_lbl.setFont(make_ui_font(11, QFont.Normal))
        sub_lbl.setStyleSheet(f"color: {pal.text_muted};")
        root.addWidget(sub_lbl)

        mat = QFrame()
        mat.setObjectName("SponsorQrBigMat")
        mat.setStyleSheet(
            "QFrame#SponsorQrBigMat { background-color: #FFFFFF; border: 1px solid #E2E5EA; border-radius: 12px; }"
            "QLabel { border: none; background: transparent; }"
        )
        mv = QVBoxLayout(mat)
        mv.setContentsMargins(12, 12, 12, 12)
        qr_big = QLabel()
        qr_big.setFixedSize(276, 276)
        qr_big.setAlignment(Qt.AlignCenter)
        self._load_sponsor_qr_pixmap(qr_big, 276)
        mv.addWidget(qr_big, 0, Qt.AlignCenter)
        root.addWidget(mat, 0, Qt.AlignCenter)

        btn_close = QPushButton("关闭")
        btn_close.setFont(make_ui_font(12, QFont.Normal))
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setFixedSize(96, 32)
        btn_close.setStyleSheet(
            f"QPushButton {{ background-color: {pal.bg_card}; color: {pal.text_primary}; "
            f"border: 1px solid {pal.border_control}; border-radius: 6px; }}"
            f"QPushButton:hover {{ background-color: {pal.bg_hover}; }}"
        )
        btn_close.clicked.connect(dlg.accept)
        root.addWidget(btn_close, 0, Qt.AlignCenter)

        dlg.adjustSize()
        apply_win11_window_frame(dlg, dark=self._dark, caption_hex=pal.bg_window)
        dlg.exec_()

    def _open_license_viewer(self, title: str, text: str) -> None:
        viewer = LicenseViewerDialog(title, text, pal=self._pal, dark=self._dark, parent=self)
        viewer.exec_()

    def _on_open_releases_page(self) -> None:
        url = self._latest_release.html_url if (self._latest_release and self._latest_release.html_url) else GITHUB_RELEASES_URL
        QDesktopServices.openUrl(QUrl(url))

    def _set_update_button_mode(self, text: str, primary: bool = True, enabled: bool = True) -> None:
        self.btn_update_action.setText(text)
        self.btn_update_action.setProperty("primaryBtn", "true" if primary else "false")
        self.btn_update_action.setProperty("secondaryBtn", "false" if primary else "true")
        self.btn_update_action.setEnabled(enabled)
        self.btn_update_action.style().unpolish(self.btn_update_action)
        self.btn_update_action.style().polish(self.btn_update_action)

    def _on_update_action_clicked(self) -> None:
        if self._update_state in ("idle", "up_to_date", "manual"):
            self._start_update_check()
        elif self._update_state == "available":
            self._start_update_download()
        elif self._update_state == "downloading":
            self._cancel_download_flag = True
            self.btn_update_action.setEnabled(False)
            self.lbl_update_status.setText("正在取消下载...")
        elif self._update_state == "ready" and self._downloaded_installer is not None:
            self._confirm_and_launch_upgrade(self._downloaded_installer)

    def _start_update_check(self) -> None:
        self._update_state = "checking"
        self._set_update_button_mode("检测中...", primary=False, enabled=False)
        self.update_progress.hide()
        self.lbl_update_status.setStyleSheet(f"color: {self._pal.text_muted};")
        self.lbl_update_status.setText("正在连接 GitHub Releases 检查最新版本...")

        check = self._on_check_update_cb or (lambda: check_latest_release(current_version=__version__))
        signals = self._update_signals

        def _worker() -> None:
            try:
                res = check()
            except Exception as exc:
                _log.exception("Update check failed")
                res = UpdateCheckResult(
                    ok=False, has_update=False, current_version=__version__, error=f"检查更新失败：{exc}"
                )
            self._emit_from_worker(signals.check_done, res)

        threading.Thread(target=_worker, name="WordTeXUpdateCheck", daemon=True).start()

    @staticmethod
    def _emit_from_worker(signal, *args) -> None:
        try:
            signal.emit(*args)
        except RuntimeError:
            # The window was destroyed while the application was quitting
            _log.info("Dropped an update result: the settings window no longer exists")

    def _on_update_check_done(self, res: UpdateCheckResult) -> None:
        if not res.ok:
            self._update_state = "idle"
            self._set_update_button_mode("重新检查", primary=True, enabled=True)
            self.lbl_update_status.setStyleSheet(f"color: {self._pal.danger_text};")
            self.lbl_update_status.setText("! " + (res.error or "检查更新失败，请稍后再试。"))
            return

        self._latest_release = res.release
        self.lbl_update_status.setStyleSheet(f"color: {self._pal.text_primary};")
        if res.has_update and res.release is not None:
            rel = res.release
            pub_info = f" · 发布于 {rel.published_at}" if rel.published_at else ""
            if rel.installer_url:
                self._update_state = "available"
                self._set_update_button_mode("立即下载升级", primary=True, enabled=True)
                self.lbl_update_status.setText(f"● {res.message}{pub_info}")
            else:
                self._update_state = "manual"
                self._set_update_button_mode("重新检查", primary=False, enabled=True)
                self.lbl_update_status.setText(f"● {res.message}{pub_info}（请前往 Releases 手动下载）")
            if rel.body:
                self.update_notes_box.setPlainText(rel.body)
                self.update_notes_box.show()
            else:
                self.update_notes_box.hide()
            self.status_hint.setText(f"发现新版本 WordTeX v{rel.version}，可在“关于与更新”中一键升级。")
        else:
            self._update_state = "up_to_date"
            self._set_update_button_mode("检查更新", primary=False, enabled=True)
            self.update_notes_box.hide()
            self.lbl_update_status.setText("✓ " + (res.message or f"当前已是最新版本 (v{__version__})"))

    def _start_update_download(self) -> None:
        rel = self._latest_release
        if rel is None or not rel.installer_url:
            self._on_open_releases_page()
            return
        self._cancel_download_flag = False
        self._update_state = "downloading"
        self._set_update_button_mode("取消下载", primary=False, enabled=True)
        self.update_progress.setRange(0, 100)
        self.update_progress.setValue(0)
        self.update_progress.show()
        self.lbl_update_status.setStyleSheet(f"color: {self._pal.text_muted};")
        self.lbl_update_status.setText(f"正在准备下载 {rel.installer_name or f'v{rel.version}'} ...")

        download = self._on_download_update_cb or (
            lambda release, progress_cb, status_cb, cancel_check: download_update_installer(
                release, progress_cb=progress_cb, status_cb=status_cb, cancel_check=cancel_check
            )
        )
        signals = self._update_signals

        def _worker() -> None:
            try:
                ok, msg, path = download(
                    rel,
                    lambda d, t: self._emit_from_worker(signals.dl_progress, d, t),
                    lambda s: self._emit_from_worker(signals.dl_status, s),
                    lambda: self._cancel_download_flag,
                )
            except Exception as exc:
                _log.exception("Update download failed")
                ok, msg, path = False, f"下载更新失败：{exc}", None
            self._emit_from_worker(signals.dl_done, ok, msg, path)

        threading.Thread(target=_worker, name="WordTeXUpdateDownload", daemon=True).start()

    def _on_update_download_progress(self, downloaded: int, total: int) -> None:
        if total > 0:
            pct = max(0, min(100, int(downloaded * 100 / total)))
            self.update_progress.setRange(0, 100)
            self.update_progress.setValue(pct)
            self.lbl_update_status.setText(
                f"正在下载更新 {pct}%（{format_bytes_human(downloaded)} / {format_bytes_human(total)}）..."
            )
        else:
            self.update_progress.setRange(0, 0)
            self.lbl_update_status.setText(f"正在下载更新（已接收 {format_bytes_human(downloaded)}）...")

    def _on_update_status_text(self, status_txt: str) -> None:
        self.lbl_update_status.setText(status_txt)

    def _on_update_download_done(self, ok: bool, msg: str, path_obj: object) -> None:
        self.update_progress.setRange(0, 100)
        if not ok or path_obj is None:
            self._update_state = "available" if self._latest_release is not None else "idle"
            self._set_update_button_mode(
                "立即下载升级" if self._update_state == "available" else "检查更新",
                primary=True,
                enabled=True,
            )
            self.update_progress.hide()
            self.lbl_update_status.setStyleSheet(
                f"color: {self._pal.text_muted if self._cancel_download_flag else self._pal.danger_text};"
            )
            self.lbl_update_status.setText(msg if self._cancel_download_flag else ("! " + msg))
            if self._dismissed and not self._cancel_download_flag and self._on_notify_cb is not None:
                self._on_notify_cb("WordTeX 更新下载失败", msg)
            return

        installer_path = Path(str(path_obj))
        self._downloaded_installer = installer_path
        self._update_state = "ready"
        self.update_progress.setValue(100)
        self._set_update_button_mode("立即安装升级", primary=True, enabled=True)
        self.lbl_update_status.setStyleSheet(f"color: {self._pal.text_primary};")
        self.lbl_update_status.setText(f"✓ {msg}，点击“立即安装升级”即可自动完成更新并重启。")
        if self._dismissed or self.isMinimized():
            # The user went back to Word: never pop a modal dialog over their typing
            if self._on_notify_cb is not None:
                self._on_notify_cb("WordTeX 更新已下载", "打开设置中心的“关于与更新”页，点击“立即安装升级”即可完成更新。")
            return
        self._confirm_and_launch_upgrade(installer_path)

    def _confirm_and_launch_upgrade(self, installer_path: Path) -> None:
        target_dir, is_src = resolve_upgrade_target_dir()
        rel_ver = f"v{self._latest_release.version}" if self._latest_release else "最新版本"
        verify_note = "已下载并通过 SHA-256 完整性校验。"
        if is_src:
            prompt_msg = (
                f"安装包（{rel_ver}）{verify_note}\n\n"
                f"检测到当前运行于源码仓库目录，为避免覆盖开发代码，升级将安装至：\n{target_dir}\n\n"
                "是否立即安装并重启 WordTeX？"
            )
        else:
            prompt_msg = (
                f"WordTeX {rel_ver} {verify_note}\n\n"
                f"目标目录：{target_dir}\n"
                "升级过程将保留全部个人配置、皮肤、自定义宏与迁移目录。\n\n"
                "是否立即退出当前版本并完成原地升级？"
            )
        ans = QMessageBox.question(
            self,
            "确认升级 WordTeX",
            prompt_msg,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return

        keep_auto = self.sw_autostart.isChecked()
        if self._on_launch_upgrade_cb is not None:
            ok, msg = self._on_launch_upgrade_cb(installer_path, target_dir, keep_auto)
        else:
            ok, msg = launch_silent_upgrade(
                installer_path,
                install_dir=target_dir,
                keep_autostart=keep_auto,
                relaunch=True,
            )
        if not ok:
            QMessageBox.warning(self, "启动升级失败", msg)
            return

        self.lbl_update_status.setText(msg)
        self.status_hint.setText("正在启动原地升级程序，WordTeX 将自动重启...")
        self.accept()
        if self._on_quit_for_upgrade_cb is not None:
            QTimer.singleShot(180, self._on_quit_for_upgrade_cb)

    def _on_nav_clicked(self, idx: int) -> None:
        self.pages.setCurrentIndex(idx)

    def _wire_instant_apply_signals(self) -> None:
        """Connect all controls so every adjustment applies immediately in real time."""
        for cmb in (
            self.cmb_trigger,
            self.cmb_edit_hotkey,
            self.cmb_macro_expand,
            self.cmb_theme,
            self.cmb_font_size,
            self.cmb_numbering,
        ):
            cmb.currentIndexChanged.connect(lambda _idx: self._instant_apply_settings())
        # A picked font applies at once; a typed name only when editing finishes (never `A`, `As`, ...)
        self.cmb_font.currentIndexChanged.connect(lambda _idx: self._on_math_font_committed())
        self.cmb_font.lineEdit().editingFinished.connect(self._commit_typed_font)
        for sw in (self.sw_preview, self.sw_autopair, self.sw_display_style):
            sw.toggled.connect(lambda _c: self._instant_apply_settings())
        self.sw_autostart.toggled.connect(self._on_autostart_toggled)
        self.tbl_macros.itemChanged.connect(self._on_macro_table_item_changed)

    def _on_autostart_toggled(self, checked: bool) -> None:
        if self._loading_ui:
            return
        if not self._auto_persist:
            self._set_status("开机自启设置未写入系统（当前窗口不保存设置）。")
        elif set_autostart_enabled(bool(checked)):
            self._set_status("✓ 开机自启设置已实时生效。")
        else:
            self._loading_ui = True
            self.sw_autostart.setChecked(is_autostart_enabled())
            self._loading_ui = False
            self._set_status("! 开机自启设置失败：无法写入系统启动项。", error=True)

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
        self.config.popup_skin = self._selected_popup_skin
        self.config.math_font = self._selected_font_name()
        sz_data = self.cmb_font_size.currentData()
        self.config.font_size_pt = float(sz_data if sz_data is not None else 12.0)
        self.config.display_math_style = self.sw_display_style.isChecked()
        self.config.numbering_style = str(self.cmb_numbering.currentData() or "paren")
        self.config.show_live_preview = self.sw_preview.isChecked()
        self.config.auto_pair_braces = self.sw_autopair.isChecked()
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
                save_error = f"设置已在本次运行中生效，但未能保存：{exc}"
        self._on_save_cb(self.config)

        if macro_error and not silent_macro_error:
            QMessageBox.warning(self, "宏格式提示", f"{macro_error}\n\n宏表的更改尚未保存，其他设置不受影响。")
        if save_error:
            self._set_status(f"! {save_error}", error=True)
        elif macro_error:
            self._set_status(f"! {macro_error}宏表的更改尚未保存，其他设置已生效。", error=True)
        else:
            self._set_status("✓ 设置更改已自动实时生效。")
        return not macro_error and not save_error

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
        self.skin_name_lbl.setText(f"已选：{skin_pal.name}")

        for sw in (self.sw_preview, self.sw_autopair, self.sw_autostart, self.sw_display_style):
            sw.set_theme(pal.accent, dark, knob_on_hex=pal.accent_fg)

        for cmb in (
            self.cmb_trigger,
            self.cmb_edit_hotkey,
            self.cmb_macro_expand,
            self.cmb_theme,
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

        card_border_px = "1px"
        ctrl_border_px = "1px"
        rail_border_col = pal.divider if dark else pal.border
        focus_border_col = "#6E6E6E" if dark else "#8B93A1"
        sel_bg = "#363636" if dark else "#1F2328"
        sel_fg = "#FFFFFF"
        kbd_bg = "#242424" if dark else "#F4F5F7"

        self.setStyleSheet(
            f"""
            QDialog, QMessageBox {{
                background-color: {pal.bg_window};
                color: {pal.text_primary};
                font-family: {UI_FONT_CSS};
            }}
            QFrame#Sidebar {{
                background-color: {pal.bg_subtle};
                border-right: {card_border_px} solid {rail_border_col};
            }}
            QWidget#PageCanvas, QScrollArea {{
                background-color: {pal.bg_window};
                border: none;
            }}
            QFrame#FooterBar {{
                background-color: {pal.bg_window};
                border-top: {card_border_px} solid {rail_border_col};
            }}
            QFrame[card="true"] {{
                background-color: {pal.bg_card};
                border: {card_border_px} solid {pal.border};
                border-radius: 6px;
            }}
            QFrame#FontPreviewStrip {{
                background-color: {pal.bg_subtle};
                border-top: 1px solid {pal.divider};
                border-bottom: none;
            }}
            QLabel#FontGlyphSample {{
                color: {pal.text_primary};
                background: transparent;
                padding: 1px 4px;
            }}
            QFrame[divider="true"] {{
                background-color: {pal.divider};
                border: none;
            }}
            QLabel {{
                background: transparent;
                color: {pal.text_primary};
                font-family: {UI_FONT_CSS};
                font-weight: normal;
            }}
            QLabel[role="pageTitle"] {{
                color: {pal.text_primary};
                font-weight: 600;
            }}
            QLabel[role="rowTitle"] {{
                color: {pal.text_primary};
                font-weight: normal;
            }}
            QLabel[role="pageSub"], QLabel[role="rowSub"], QLabel[role="kbdScope"], QLabel[role="kbdSep"] {{
                color: {pal.text_muted};
                font-weight: normal;
            }}
            QLabel[versionPill="true"] {{
                background-color: {kbd_bg};
                color: {pal.text_secondary};
                font-family: {CODE_FONT_CSS};
                border: 1px solid {pal.border_control};
                border-radius: 4px;
                padding: 1px 7px;
            }}
            QProgressBar#UpdateProgress {{
                background-color: {pal.bg_subtle};
                border: none;
                border-radius: 3px;
            }}
            QProgressBar#UpdateProgress::chunk {{
                background-color: {pal.accent};
                border-radius: 3px;
            }}
            QPlainTextEdit#UpdateNotes {{
                background-color: {pal.bg_subtle};
                color: {pal.text_secondary};
                border: 1px solid {pal.divider};
                border-radius: 5px;
                padding: 7px 9px;
                font-family: {UI_FONT_CSS};
            }}
            QLabel[kbdBadge="true"] {{
                background-color: {kbd_bg};
                color: {pal.text_primary};
                font-family: {CODE_FONT_CSS};
                font-weight: normal;
                border: 1px solid {pal.border_control};
                border-radius: 4px;
                padding: 2px 8px;
                min-width: 14px;
            }}
            QPushButton {{
                font-family: {UI_FONT_CSS};
                font-weight: normal;
            }}
            QPushButton[navBtn="true"] {{
                text-align: left;
                padding-left: 14px;
                border: none;
                border-radius: 5px;
                background: transparent;
                color: {pal.text_secondary};
                font-weight: normal;
            }}
            QPushButton[navBtn="true"]:hover {{
                background-color: {pal.bg_hover};
                color: {pal.text_primary};
            }}
            QPushButton[navBtn="true"]:checked {{
                background-color: {pal.bg_selected};
                color: {pal.fg_selected};
            }}
            QPushButton[catChip="true"] {{
                background-color: {pal.bg_card};
                color: {pal.text_secondary};
                border: 1px solid {pal.border};
                border-radius: 5px;
                padding: 2px 6px;
                font-family: {UI_FONT_CSS};
                font-weight: normal;
            }}
            QPushButton[catChip="true"]:hover {{
                background-color: {pal.bg_hover};
                color: {pal.text_primary};
                border-color: {pal.border_control};
            }}
            QPushButton[catChip="true"]:checked {{
                background-color: {pal.bg_selected};
                color: {pal.fg_selected};
                border-color: {pal.bg_selected};
            }}
            QPushButton[primaryBtn="true"], QMessageBox QPushButton {{
                background-color: {pal.accent};
                color: {pal.accent_fg};
                border: {ctrl_border_px} solid {pal.accent};
                border-radius: 5px;
                padding: 5px 14px;
            }}
            QPushButton[primaryBtn="true"]:hover, QMessageBox QPushButton:hover {{
                background-color: {pal.accent_hover};
                border-color: {pal.accent_hover};
            }}
            QPushButton[secondaryBtn="true"] {{
                background-color: {pal.bg_card};
                color: {pal.text_primary};
                border: {ctrl_border_px} solid {pal.border_control};
                border-radius: 5px;
                padding: 5px 12px;
            }}
            QPushButton[secondaryBtn="true"]:hover {{
                background-color: {pal.bg_hover};
            }}
            QPushButton[primaryBtn="true"]:disabled, QPushButton[secondaryBtn="true"]:disabled {{
                color: {pal.text_muted};
                background-color: {pal.bg_subtle};
                border-color: {pal.divider};
            }}
            QComboBox, QLineEdit {{
                background-color: {pal.bg_input};
                color: {pal.text_primary};
                font-family: {UI_FONT_CSS};
                font-weight: normal;
                border: {ctrl_border_px} solid {pal.border_control};
                border-radius: 5px;
                padding: 5px 28px 5px 10px;
                min-height: 20px;
                selection-background-color: {sel_bg};
                selection-color: {sel_fg};
            }}
            QLineEdit {{
                padding: 5px 10px;
            }}
            QComboBox QLineEdit {{
                background: transparent;
                color: {pal.text_primary};
                font-family: {UI_FONT_CSS};
                border: none;
                padding: 0px;
                margin: 0px;
                selection-background-color: {sel_bg};
                selection-color: {sel_fg};
            }}
            QComboBox::down-arrow {{
                image: none;
                width: 0px;
                height: 0px;
            }}
            QComboBox:focus, QLineEdit:focus {{
                border: 1px solid {focus_border_col};
            }}
            QComboBox::drop-down {{
                border: none;
                width: 24px;
            }}
            QTableWidget {{
                background-color: {pal.bg_card};
                alternate-background-color: {pal.bg_subtle};
                color: {pal.text_primary};
                font-family: {CODE_FONT_CSS};
                font-weight: normal;
                border: {card_border_px} solid {pal.border};
                border-radius: 6px;
                gridline-color: transparent;
                outline: none;
                selection-background-color: {sel_bg};
                selection-color: {sel_fg};
            }}
            QTableWidget::item {{
                padding: 2px 8px;
                color: {pal.text_primary};
            }}
            QTableWidget::item:hover {{
                background-color: {pal.bg_hover};
                color: {pal.text_primary};
            }}
            QTableWidget::item:selected {{
                background-color: {sel_bg};
                color: {sel_fg};
            }}
            QTableWidget QLineEdit {{
                background-color: {pal.bg_input};
                color: {pal.text_primary};
                font-family: {CODE_FONT_CSS};
                border: 1px solid {pal.border_focus};
                border-radius: 3px;
                padding: 1px 6px;
                selection-background-color: {sel_bg};
                selection-color: {sel_fg};
            }}
            QHeaderView, QTableCornerButton::section {{
                background-color: {pal.bg_subtle};
                font-family: {UI_FONT_CSS};
                border: none;
            }}
            QHeaderView::section {{
                background-color: {pal.bg_subtle};
                color: {pal.text_secondary};
                font-family: {UI_FONT_CSS};
                font-weight: normal;
                border: none;
                border-bottom: {card_border_px} solid {pal.border};
                padding: 7px 10px;
            }}
            QScrollBar:vertical {{
                background: transparent;
                width: 6px;
                margin: 2px;
                border: none;
            }}
            QScrollBar::handle:vertical {{
                background: {"#404040" if dark else "#CCCCCC"};
                border-radius: 3px;
                min-height: 24px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: {pal.text_muted};
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
                background: transparent;
                border: none;
            }}
            QScrollBar:horizontal {{
                background: transparent;
                height: 6px;
                margin: 2px;
                border: none;
            }}
            QScrollBar::handle:horizontal {{
                background: {"#404040" if dark else "#CCCCCC"};
                border-radius: 3px;
                min-width: 24px;
            }}
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
                width: 0px;
                background: transparent;
                border: none;
            }}
            QScrollBar::add-page:vertical,
            QScrollBar::sub-page:vertical,
            QScrollBar::add-page:horizontal,
            QScrollBar::sub-page:horizontal,
            QAbstractScrollArea::corner {{
                background: transparent;
                border: none;
            }}
            """
        )
        self.brand_title.setStyleSheet(f"color: {pal.text_primary}; font-weight: 600;")
        self.brand_ver.setStyleSheet(f"color: {pal.text_muted};")
        self.status_hint.setStyleSheet(f"color: {pal.text_muted};")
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

        self._populate_macros_table(self.config.custom_macros, self.config.macro_categories)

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

    def _selected_font_name(self) -> str:
        idx = self.cmb_font.currentIndex()
        text = self.cmb_font.currentText().replace(" (已安装)", "").strip()
        if idx >= 0 and self.cmb_font.itemText(idx).replace(" (已安装)", "").strip() == text:
            return str(self.cmb_font.itemData(idx) or text)
        return text or "Latin Modern Math"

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

    def _refresh_config_dir_display(self) -> None:
        cur_dir = WordTeXConfig.data_dir().resolve()
        default_dir = WordTeXConfig.default_install_config_dir().resolve()
        is_local = cur_dir == default_dir
        tag = "（安装路径下默认目录）" if is_local else "（自定义迁移目录）"
        warning = WordTeXConfig.load_warning()
        self.lbl_cfg_dir.setText(f"当前目录：{cur_dir} {tag}" + (f"\n! {warning}" if warning else ""))
        # While a custom folder is offline the install folder is only a temporary stand-in,
        # so switching to it for good must stay possible
        self.btn_restore_local_dir.setVisible(not is_local or bool(warning))

    def _on_migrate_config_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self,
            "选择新的 WordTeX 配置存放目录",
            str(WordTeXConfig.data_dir()),
        )
        if chosen:
            self._migrate_config_to(Path(chosen).resolve(), "配置迁移失败")

    def _on_restore_config_to_install_dir(self) -> None:
        self._migrate_config_to(WordTeXConfig.default_install_config_dir().resolve(), "迁回安装目录失败")

    def _migrate_config_to(self, dest: Path, error_title: str) -> None:
        if dest == WordTeXConfig.data_dir().resolve() and not WordTeXConfig.load_warning():
            return

        # Flush the in-memory state first, so that the files being moved are current
        try:
            self.config.save()
            config_flushed = True
        except ConfigWriteBlockedError:
            config_flushed = False  # e.g. the folder is offline: choosing another one is the way out
        except OSError as exc:
            QMessageBox.warning(self, error_title, f"当前设置无法保存，已取消迁移：\n{exc}")
            return
        usage_flushed = self._usage_store is None or self._usage_store.save()
        if not usage_flushed and config_flushed and not WordTeXConfig.load_warning():
            QMessageBox.warning(self, error_title, "历史与收藏无法保存，已取消迁移。详情请查看日志。")
            return

        adopt_existing = False
        if config_dir_has_data(dest):
            ans = QMessageBox.question(
                self,
                "发现已有配置",
                f"所选目录中已存在 WordTeX 数据：\n{dest}\n\n"
                "选“是(Yes)”直接加载该目录中的已有配置；\n"
                "选“否(No)”用当前配置替换它（原文件会备份为 .bak）。",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                QMessageBox.Yes,
            )
            if ans not in (QMessageBox.Yes, QMessageBox.No):
                return
            adopt_existing = ans == QMessageBox.Yes

        ok, msg, _final = migrate_config_data(
            dest,
            adopt_existing_if_present=adopt_existing,
            remove_old_files=not adopt_existing,
        )
        if not ok:
            QMessageBox.warning(self, error_title, msg)
            return

        problem = ""
        if adopt_existing:
            self.config = WordTeXConfig.load()
            if self._usage_store is not None:
                loaded_usage = WordTeXUsageStore.load()
                self._usage_store.formula_history = loaded_usage.formula_history
                self._usage_store.command_usage = loaded_usage.command_usage
                self._usage_store.pinned_formulas = loaded_usage.pinned_formulas
                self._usage_store.last_unsaved_draft = loaded_usage.last_unsaved_draft
            self._loading_ui = True
            self._load_values()
            self._loading_ui = False
            self._apply_settings_theme(self.config.theme == "dark")
            self._on_save_cb(self.config)
            self._refresh_diagnostics_card()
            problem = WordTeXConfig.load_warning() or ""
        elif not (config_flushed and usage_flushed):
            # What could not be written before now belongs in the new folder
            try:
                self.config.save()
            except OSError as exc:
                problem = f"当前设置未能保存到新目录：{exc}"
            if self._usage_store is not None and not self._usage_store.save():
                problem = problem or "历史与收藏未能保存到新目录，详情请查看日志。"

        self._refresh_config_dir_display()
        self._set_status(f"! {msg}。{problem}" if problem else msg, error=bool(problem))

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

    def _refresh_diagnostics_card(self) -> None:
        while self._diag_rows_box.count():
            item = self._diag_rows_box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        try:
            if self._on_diag_cb is not None:
                diag = self._on_diag_cb()
            else:
                from wordtex.host_health import check_word_uipi_and_health

                diag = check_word_uipi_and_health(math_font=self._selected_font_name(), hook_active=True)
        except Exception as exc:
            diag = {"rows": [("运行诊断", f"检测异常：{exc}", False)]}

        self._last_diag = diag if isinstance(diag, dict) else {}
        rows = self._last_diag.get("rows", [])
        for label, status_txt, is_ok in rows:
            row_w = QWidget()
            rh = QHBoxLayout(row_w)
            rh.setContentsMargins(0, 1, 0, 1)
            rh.setSpacing(10)
            k_lbl = QLabel(str(label))
            k_lbl.setProperty("role", "rowSub")
            k_lbl.setFont(make_ui_font(12, QFont.Normal))
            v_lbl = QLabel(("✓ " if is_ok else "! ") + str(status_txt))
            v_lbl.setProperty("role", "rowTitle" if is_ok else "rowSub")
            v_lbl.setFont(make_ui_font(12, QFont.Normal))
            if not is_ok:
                v_lbl.setStyleSheet(f"color: {self._pal.danger_text};")
            rh.addWidget(k_lbl, 1)
            rh.addWidget(v_lbl, 0, Qt.AlignRight)
            self._diag_rows_box.addWidget(row_w)

    def _open_directory_safely(self, target_dir: Path, label: str = "目录") -> None:
        try:
            if not target_dir.exists():
                QMessageBox.warning(self, f"无法打开{label}", f"{label}不存在或暂时无法访问：\n{target_dir}")
                return
            os.startfile(str(target_dir))
        except OSError as exc:
            QMessageBox.warning(self, f"无法打开{label}", f"打开{label}失败：\n{target_dir}\n\n{exc}")

    def _on_open_log_clicked(self) -> None:
        log_path = get_log_path()
        try:
            if log_path.exists():
                os.startfile(str(log_path))
                self._diag_feedback_lbl.setText(f"已打开日志：{log_path.name}")
            elif log_path.parent.exists():
                os.startfile(str(log_path.parent))
                self._diag_feedback_lbl.setText("日志文件尚未生成（当前尚无记录），已打开所在目录。")
            else:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                os.startfile(str(log_path.parent))
                self._diag_feedback_lbl.setText("日志文件尚未生成，已打开配置目录。")
        except OSError as exc:
            self._diag_feedback_lbl.setText(f"无法打开日志：{exc}")
        self._diag_feedback_lbl.show()

    def _on_copy_diag_clicked(self) -> None:
        report = format_diagnostic_report(
            self._last_diag,
            math_font=self._selected_font_name(),
            config_dir=WordTeXConfig.data_dir(),
        )
        clip = QApplication.clipboard()
        if clip is not None:
            clip.setText(report)
        msg = "✓ 已复制诊断报告到剪贴板（可用于提交 Issue）。"
        self._diag_feedback_lbl.setText(msg)
        self._diag_feedback_lbl.show()
        self.status_hint.setText(msg)

    def _on_reset_all_defaults(self) -> None:
        ans = QMessageBox.question(
            self,
            "恢复默认设置",
            "确定将界面皮肤、触发按键、排版参数与自定义宏全部恢复为推荐默认值吗？",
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
        self.config.popup_skin = defaults.popup_skin
        self.config.math_font = defaults.math_font
        self.config.font_size_pt = defaults.font_size_pt
        self.config.display_math_style = defaults.display_math_style
        self.config.numbering_style = defaults.numbering_style
        self.config.show_live_preview = defaults.show_live_preview
        self.config.auto_pair_braces = defaults.auto_pair_braces
        self.config.custom_macros = dict(DEFAULT_MACROS)
        self.config.macro_categories = dict(DEFAULT_MACRO_CATEGORIES)
        self._loading_ui = True
        self._load_values()
        self._loading_ui = False
        self._apply_settings_theme(self.config.theme == "dark")
        applied = self._instant_apply_settings()
        self._refresh_diagnostics_card()
        if applied:
            self._set_status("✓ 已恢复全部默认设置并实时生效。")

    def _save_and_accept(self) -> None:
        if not self._instant_apply_settings(silent_macro_error=False):
            if self._macro_row_problems():
                return
            # Staying open would not help (e.g. the config folder is offline): say so, then close
            QMessageBox.warning(self, "设置未能保存", self.status_hint.text().lstrip("! "))
        # Re-register so the startup entry follows a moved or upgraded installation
        if self._auto_persist and self.sw_autostart.isChecked() and not set_autostart_enabled(True):
            QMessageBox.warning(self, "开机自启设置失败", "无法写入系统启动项，WordTeX 可能不会随系统启动。")
        self.accept()
