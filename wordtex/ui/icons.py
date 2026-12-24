"""Crisp HiDPI vector icons & modern Fluent UI widgets (ToggleSwitch) drawn via QPainter."""

from __future__ import annotations

import struct
from pathlib import Path

from PyQt5.QtCore import QBuffer, QIODevice, QPropertyAnimation, QRectF, QSize, Qt, pyqtProperty
from PyQt5.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import QAbstractButton, QWidget


def _render_brand_qimage_1x(
    px: int = 64,
    paused: bool = False,
    bg_hex: str = "#FFFFFF",
    fg_hex: str = "#111111",
) -> QImage:
    """Render a native 1.0-DPR `QImage` of exact `px x px` dimensions so Win32 `HICON`
    conversion (`WM_SETICON` / `.ico` files) never suffers fractional-DPR scaling artifacts."""
    img = QImage(px, px, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    s = float(px)
    stroke_w = max(1.3, s * 0.068)
    pad = stroke_w * 0.5 + s * 0.045
    rect = QRectF(pad, pad, s - 2 * pad, s - 2 * pad)
    radius = s * 0.22

    bg_col = QColor("#E5E5E5") if paused else QColor(bg_hex)
    fg_col = QColor("#737373") if paused else QColor(fg_hex)

    border_pen = QPen(fg_col, stroke_w)
    border_pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(border_pen)
    p.setBrush(bg_col)
    p.drawRoundedRect(rect, radius, radius)

    pen = QPen(fg_col, max(1.5, s * 0.082))
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    left = s * 0.30
    right = s * 0.70
    top = s * 0.26
    bot = s * 0.74
    mid_x = s * 0.53
    mid_y = s * 0.50
    serif = s * 0.052

    path = QPainterPath()
    path.moveTo(right, top + serif)
    path.lineTo(right, top)
    path.lineTo(left, top)
    path.lineTo(mid_x, mid_y)
    path.lineTo(left, bot)
    path.lineTo(right, bot)
    path.lineTo(right, bot - serif)
    p.drawPath(path)
    p.end()
    return img


def ensure_wordtex_ico_path() -> Path:
    """Return path to a multi-resolution Windows `.ico` file (`16..256px`) for Win32
    taskbar `HICON` and Shell `AppUserModel` icon binding, auto-generating one if needed."""
    from wordtex.config import WordTeXConfig

    bundled = WordTeXConfig.app_root() / "docs" / "assets" / "wordtex-logo.ico"
    if bundled.exists() and bundled.stat().st_size > 200:
        return bundled

    cached = WordTeXConfig.data_dir() / "wordtex-logo.ico"
    if cached.exists() and cached.stat().st_size > 200:
        return cached

    sizes = (16, 24, 32, 48, 64, 256)
    blobs = []
    for sz in sizes:
        im = _render_brand_qimage_1x(sz, paused=False)
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        im.save(buf, "PNG")
        blobs.append((sz, bytes(buf.data())))

    header = struct.pack("<HHH", 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries = []
    payloads = []
    for sz, data in blobs:
        wb = 0 if sz >= 256 else sz
        hb = 0 if sz >= 256 else sz
        entries.append(struct.pack("<BBBBHHII", wb, hb, 0, 0, 1, 32, len(data), offset))
        payloads.append(data)
        offset += len(data)

    try:
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_bytes(header + b"".join(entries) + b"".join(payloads))
    except OSError:
        pass
    return cached


def create_wordtex_icon(paused: bool = False, bg_hex: str = "#FFFFFF", fg_hex: str = "#111111") -> QIcon:
    if not paused and bg_hex.upper() == "#FFFFFF" and fg_hex.upper() == "#111111":
        ico_file = ensure_wordtex_ico_path()
        if ico_file.exists():
            ic = QIcon(str(ico_file))
            if not ic.isNull():
                return ic
    icon = QIcon()
    for sz in (16, 20, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(QPixmap.fromImage(_render_brand_qimage_1x(sz, paused=paused, bg_hex=bg_hex, fg_hex=fg_hex)))
    return icon


class FluentToggleSwitch(QAbstractButton):
    """Modern Windows 11 / iOS pill toggle switch replacing legacy checkboxes."""

    def __init__(
        self,
        checked: bool = False,
        accent_hex: str = "#111111",
        dark: bool = False,
        knob_on_hex: str = "#FFFFFF",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(38, 20)
        self._accent = accent_hex
        self._knob_on = knob_on_hex
        self._dark = dark
        self._offset = 1.0 if checked else 0.0

        self._anim = QPropertyAnimation(self, b"knobOffset", self)
        self._anim.setDuration(140)
        self.toggled.connect(self._animate)

    @pyqtProperty(float)
    def knobOffset(self) -> float:
        return self._offset

    @knobOffset.setter
    def knobOffset(self, val: float) -> None:
        self._offset = val
        self.update()

    def set_theme(self, accent_hex: str, dark: bool, knob_on_hex: str | None = None) -> None:
        self._accent = accent_hex
        self._dark = dark
        if knob_on_hex is not None:
            self._knob_on = knob_on_hex
        else:
            self._knob_on = "#111111" if (dark and accent_hex.upper() in ("#F2F2F2", "#FFFFFF")) else "#FFFFFF"
        self.update()

    def _animate(self, checked: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._offset)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.start()

    def sizeHint(self) -> QSize:
        return QSize(38, 20)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0)
        radius = rect.height() / 2.0

        if self.hasFocus():
            focus_col = QColor(self._accent)
            focus_col.setAlpha(185)
            p.setPen(QPen(focus_col, 1.4))
            p.setBrush(Qt.NoBrush)
            focus_rect = QRectF(0.7, 0.7, self.width() - 1.4, self.height() - 1.4)
            p.drawRoundedRect(focus_rect, focus_rect.height() / 2.0, focus_rect.height() / 2.0)

        if self.isChecked():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(self._accent))
            p.drawRoundedRect(rect, radius, radius)
            knob_col = QColor(self._knob_on)
        else:
            off_bg = QColor("#1C1C1C") if self._dark else QColor("#F3F4F6")
            off_bd = QColor("#525252") if self._dark else QColor("#C4C9D4")
            p.setPen(QPen(off_bd, 1.2))
            p.setBrush(off_bg)
            p.drawRoundedRect(rect, radius, radius)
            knob_col = QColor("#8A8A8A") if self._dark else QColor("#8B93A1")

        travel = self.width() - 20.0
        kx = 3.0 + travel * self._offset
        p.setPen(Qt.NoPen)
        p.setBrush(knob_col)
        p.drawEllipse(QRectF(kx, 3.0, 14.0, 14.0))
        p.end()
