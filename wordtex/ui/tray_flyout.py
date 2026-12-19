"""Ultra-minimalist skin-aware system tray context menu card."""

from __future__ import annotations

import winreg

from PyQt5.QtCore import QPoint, QRectF, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PyQt5.QtWidgets import (
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wordtex.config import WordTeXConfig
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
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, "SystemUsesLightTheme")
            return int(val) == 0
    except Exception:
        return is_windows_dark_mode()


class MinimalMenuRow(QPushButton):
    """Pure minimalist text-only menu item with clean rounded hover highlight."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.row_title = title
        self._hovered = False
        self._pal: ThemePalette = DARK_PALETTE

        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(35)
        self.setFlat(True)

    def set_palette(self, pal: ThemePalette) -> None:
        self._pal = pal
        self.update()

    def set_title(self, title: str) -> None:
        self.row_title = title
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
        if self._hovered:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(self._pal.bg_hover))
            p.drawRoundedRect(r, 6.0, 6.0)

        p.setFont(make_ui_font(13, QFont.Normal))
        p.setPen(QColor(self._pal.text_primary))

        text_rect = QRectF(15, 0, self.width() - 26, self.height())
        elided = p.fontMetrics().elidedText(self.row_title, Qt.ElideRight, int(text_rect.width()))
        p.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, elided)
        p.end()


class TrayFlyoutMenu(QWidget):
    """Minimalist DWM-rounded context menu card for the system tray."""

    summon_requested = pyqtSignal()
    convert_latex_requested = pyqtSignal()
    export_latex_requested = pyqtSignal()
    unify_font_requested = pyqtSignal()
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
        self._pal: ThemePalette = DARK_PALETTE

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

        self.row_summon = MinimalMenuRow("新建 / 编辑公式", parent=self)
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

        self.row_pause = MinimalMenuRow("暂停监听 Word", parent=self)
        self.row_pause.clicked.connect(self._on_toggle_pause_clicked)
        root.addWidget(self.row_pause)

        self.row_quit = MinimalMenuRow("退出", parent=self)
        self.row_quit.clicked.connect(self._trigger_and_close(self.quit_requested))
        root.addWidget(self.row_quit)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QColor(self._pal.bg_card))
        bw = 1.0
        half = bw / 2.0
        bd_col = QColor(self._pal.border if self._pal.dark else "#D4D8E0")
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

        for row in (
            self.row_settings,
            self.row_summon,
            self.row_convert,
            self.row_export,
            self.row_unify,
            self.row_pause,
            self.row_quit,
        ):
            row.set_palette(pal)

        apply_win11_window_frame(self, dark=pal.dark, small_corners=False, border_hex=pal.border)
        self.update()

    def popup_at_cursor(self, global_pos: QPoint) -> None:
        self.apply_config(self.config, paused=self._paused)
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
        apply_win11_window_frame(self, dark=self._pal.dark, small_corners=False, border_hex=self._pal.border)
        self.raise_()
        self.activateWindow()
