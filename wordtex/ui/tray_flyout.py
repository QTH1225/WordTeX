"""Ultra-minimalist skin-aware system tray context menu card."""

from __future__ import annotations

from PyQt5.QtCore import QPoint, QRectF, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QGuiApplication, QKeyEvent, QPainter, QPen
from PyQt5.QtWidgets import (
    QFrame,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wordtex.config import WordTeXConfig, format_hotkey_display
from wordtex.ui.win11_dwm import (
    DARK_PALETTE,
    UI_FONT_CSS,
    ThemePalette,
    apply_win11_window_frame,
    get_skin_palette,
    is_windows_dark_mode,
    make_ui_font,
)


def _is_taskbar_dark() -> bool:
    """Detect Windows 11 taskbar/system tray dark mode (`SystemUsesLightTheme`)."""
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, "SystemUsesLightTheme")
            return int(val) == 0
    except Exception:
        return is_windows_dark_mode()


class MinimalMenuRow(QPushButton):
    """Pure minimalist text-only menu item with rounded hover/keyboard focus highlight
    and optional right-aligned shortcut hint."""

    def __init__(self, title: str, shortcut_hint: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.row_title = title
        self.shortcut_hint = shortcut_hint
        self._badge_dot = False
        self._hovered = False
        self._kb_active = False
        self._pal: ThemePalette = DARK_PALETTE

        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedHeight(35)
        self.setFlat(True)
        self.setAccessibleName(title)

    def set_palette(self, pal: ThemePalette) -> None:
        self._pal = pal
        self.update()

    def set_title(self, title: str) -> None:
        self.row_title = title
        self.setAccessibleName(title)
        self.update()

    def set_shortcut_hint(self, hint: str) -> None:
        self.shortcut_hint = hint
        self.update()

    def set_badge_dot(self, visible: bool) -> None:
        if self._badge_dot != visible:
            self._badge_dot = visible
            self.update()

    def set_kb_active(self, active: bool) -> None:
        if self._kb_active != active:
            self._kb_active = active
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

        r = QRectF(2, 1, self.width() - 4, self.height() - 2)
        if self._hovered or self._kb_active:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(self._pal.bg_hover))
            p.drawRoundedRect(r, 6.0, 6.0)

        right_pad = 12.0
        if self.shortcut_hint:
            p.setFont(make_ui_font(10, QFont.Normal))
            p.setPen(QColor(self._pal.text_muted))
            hint_w = p.fontMetrics().horizontalAdvance(self.shortcut_hint) + 2.0
            hint_rect = QRectF(self.width() - right_pad - hint_w, 0, hint_w, self.height())
            p.drawText(hint_rect, Qt.AlignVCenter | Qt.AlignRight, self.shortcut_hint)
            right_pad += hint_w + 6.0
        if self._badge_dot:
            dot_d = 6.0
            dot_x = self.width() - right_pad - dot_d
            dot_y = (self.height() - dot_d) / 2.0
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#3B82F6" if self._pal.dark else "#2563EB"))
            p.drawEllipse(QRectF(dot_x, dot_y, dot_d, dot_d))
            right_pad += dot_d + 8.0

        p.setFont(make_ui_font(13, QFont.Normal))
        p.setPen(QColor(self._pal.text_primary))

        text_rect = QRectF(15, 0, max(10.0, self.width() - 15.0 - right_pad), self.height())
        elided = p.fontMetrics().elidedText(self.row_title, Qt.ElideRight, int(text_rect.width()))
        p.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, elided)
        p.end()


class TrayFlyoutMenu(QWidget):
    """Minimalist DWM-rounded context menu card for the system tray."""

    summon_requested = pyqtSignal()
    convert_latex_requested = pyqtSignal()
    export_latex_requested = pyqtSignal()
    unify_font_requested = pyqtSignal()
    refresh_fields_requested = pyqtSignal()
    pause_toggled = pyqtSignal(bool)  # True = paused
    settings_requested = pyqtSignal()
    quit_requested = pyqtSignal()

    def __init__(self, config: WordTeXConfig, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.Popup | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint,
        )
        self.config = config
        self._paused = False
        self._available_update_version = ""
        self._pal: ThemePalette = DARK_PALETTE
        self._rows: list[MinimalMenuRow] = []
        self._kb_index: int = -1

        self._build_ui()
        self.apply_config(config, paused=False)

    def _build_ui(self) -> None:
        self.setFixedWidth(204)
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 7, 6, 7)
        root.setSpacing(2)

        self.row_settings = MinimalMenuRow("打开设置中心", parent=self)
        self.row_settings.clicked.connect(self._trigger_and_close(self.settings_requested))
        root.addWidget(self.row_settings)

        self.row_summon = MinimalMenuRow(
            "新建 / 编辑公式",
            shortcut_hint=format_hotkey_display(self.config.edit_hotkey, spaced=False),
            parent=self,
        )
        self.row_summon.clicked.connect(self._trigger_and_close(self.summon_requested))
        root.addWidget(self.row_summon)

        self.row_convert = MinimalMenuRow("转换选中文本公式", parent=self)
        self.row_convert.clicked.connect(self._trigger_and_close(self.convert_latex_requested))
        root.addWidget(self.row_convert)

        self.row_export = MinimalMenuRow("复制选区为 LaTeX", parent=self)
        self.row_export.clicked.connect(self._trigger_and_close(self.export_latex_requested))
        root.addWidget(self.row_export)

        self.row_unify = MinimalMenuRow("统一文档公式字体", parent=self)
        self.row_unify.clicked.connect(self._trigger_and_close(self.unify_font_requested))
        root.addWidget(self.row_unify)

        self.row_refresh_fields = MinimalMenuRow("刷新全文编号与引用", parent=self)
        self.row_refresh_fields.clicked.connect(self._trigger_and_close(self.refresh_fields_requested))
        root.addWidget(self.row_refresh_fields)

        root.addSpacing(3)
        self._pause_separator = QFrame(self)
        self._pause_separator.setObjectName("MenuSeparator")
        self._pause_separator.setFixedHeight(1)
        root.addWidget(self._pause_separator)
        root.addSpacing(3)

        self.row_pause = MinimalMenuRow("暂停监听 Word", parent=self)
        self.row_pause.clicked.connect(self._on_toggle_pause_clicked)
        root.addWidget(self.row_pause)

        self.row_quit = MinimalMenuRow("退出", parent=self)
        self.row_quit.clicked.connect(self._trigger_and_close(self.quit_requested))
        root.addWidget(self.row_quit)

        self._rows = [
            self.row_settings,
            self.row_summon,
            self.row_convert,
            self.row_export,
            self.row_unify,
            self.row_refresh_fields,
            self.row_pause,
            self.row_quit,
        ]

    def _set_kb_index(self, idx: int) -> None:
        self._kb_index = idx
        for i, row in enumerate(self._rows):
            row.set_kb_active(i == idx)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        count = len(self._rows)
        if key == Qt.Key_Escape:
            self.hide()
            event.accept()
            return
        if count and key == Qt.Key_Down:
            nxt = 0 if self._kb_index < 0 else (self._kb_index + 1) % count
            self._set_kb_index(nxt)
            event.accept()
            return
        if count and key == Qt.Key_Up:
            nxt = count - 1 if self._kb_index < 0 else (self._kb_index - 1) % count
            self._set_kb_index(nxt)
            event.accept()
            return
        if count and key == Qt.Key_Home:
            self._set_kb_index(0)
            event.accept()
            return
        if count and key == Qt.Key_End:
            self._set_kb_index(count - 1)
            event.accept()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and 0 <= self._kb_index < count:
            self._rows[self._kb_index].click()
            event.accept()
            return
        super().keyPressEvent(event)

    @staticmethod
    def _frame_border_hex(pal: ThemePalette) -> str:
        return pal.border if pal.dark else "#D4D8E0"

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QColor(self._pal.bg_card))
        bw = 1.0
        half = bw / 2.0
        bd_col = QColor(self._frame_border_hex(self._pal))
        pen = QPen(bd_col, bw)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(half, half, self.width() - bw, self.height() - bw), 8.0 - half, 8.0 - half)
        p.end()

    def _trigger_and_close(self, sig):
        def _handler():
            self.hide()
            QTimer.singleShot(0, sig.emit)
        return _handler

    def _on_toggle_pause_clicked(self) -> None:
        self._paused = not self._paused
        self._refresh_pause_label()
        self.hide()
        self.pause_toggled.emit(self._paused)

    def _refresh_pause_label(self) -> None:
        self.row_pause.set_title("开始监听 Word" if self._paused else "暂停监听 Word")

    def _resolve_tray_palette(self, config: WordTeXConfig) -> ThemePalette:
        if config.theme == "dark" or _is_taskbar_dark():
            return DARK_PALETTE
        return get_skin_palette("mono_light")

    def set_update_available(self, version: str) -> None:
        clean = (version or "").strip().lstrip("vV")
        self._available_update_version = clean
        if clean:
            self.row_settings.set_shortcut_hint(f"v{clean}")
            self.row_settings.set_badge_dot(True)
        else:
            self.row_settings.set_shortcut_hint("")
            self.row_settings.set_badge_dot(False)

    def apply_config(self, config: WordTeXConfig, paused: bool | None = None) -> None:
        self.config = config
        if paused is not None:
            self._paused = paused
        self._refresh_pause_label()

        pal = self._resolve_tray_palette(config)
        self._pal = pal
        self.setStyleSheet(
            f"TrayFlyoutMenu {{ background-color: {pal.bg_card}; font-family: {UI_FONT_CSS}; }}"
        )
        self._pause_separator.setStyleSheet(
            f"background-color: {pal.divider}; border: none; margin: 0px 8px;"
        )

        for row in self._rows:
            row.set_palette(pal)
        self.row_summon.set_shortcut_hint(format_hotkey_display(config.edit_hotkey, spaced=False))

        apply_win11_window_frame(self, dark=pal.dark, small_corners=False, border_hex=self._frame_border_hex(pal))
        self.update()

    def popup_at_cursor(self, global_pos: QPoint) -> None:
        self.apply_config(self.config, paused=self._paused)
        self._set_kb_index(-1)
        self.adjustSize()
        w = self.width()
        h = self.sizeHint().height()
        self.setFixedHeight(h)

        screen = QGuiApplication.screenAt(global_pos) or QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = min(max(avail.left() + 8, global_pos.x() - w // 2), avail.right() - w - 8)
            if global_pos.y() + h > avail.bottom() - 6:
                y = max(avail.top() + 8, min(avail.bottom() - h - 8, global_pos.y() - h - 8))
            else:
                y = global_pos.y() + 6
            self.move(x, y)
        else:
            self.move(global_pos)

        self.show()
        apply_win11_window_frame(self, dark=self._pal.dark, small_corners=False, border_hex=self._frame_border_hex(self._pal))
        self.raise_()
        self.activateWindow()
