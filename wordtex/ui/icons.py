"""Crisp HiDPI vector icons & modern Fluent UI widgets (ToggleSwitch) drawn via QPainter."""

from __future__ import annotations

import struct
from pathlib import Path

from PyQt5.QtCore import QBuffer, QIODevice, QPointF, QPropertyAnimation, QRectF, QSize, Qt, pyqtProperty, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import QAbstractButton, QApplication, QWidget


def _current_dpr() -> float:
    scr = QApplication.primaryScreen()
    return max(2.0, scr.devicePixelRatio() if scr else 2.0)


def create_wordtex_brand_pixmap(
    size: int = 32,
    paused: bool = False,
    bg_hex: str = "#FFFFFF",
    fg_hex: str = "#111111",
) -> QPixmap:
    """Render a crisp @2x/@3x vector brand icon tinted to the active skin."""
    dpr = _current_dpr()
    px = int(round(size * dpr))
    pix = QPixmap(px, px)
    pix.fill(Qt.transparent)

    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    p.scale(dpr, dpr)

    stroke_w = max(1.4, size * 0.08)
    pad = stroke_w * 0.5 + size * 0.04
    rect = QRectF(pad, pad, size - 2 * pad, size - 2 * pad)
    radius = size * 0.22

    bg_col = QColor("#E5E5E5") if paused else QColor(bg_hex)
    fg_col = QColor("#737373") if paused else QColor(fg_hex)

    border_pen = QPen(fg_col, stroke_w)
    border_pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(border_pen)
    p.setBrush(bg_col)
    p.drawRoundedRect(rect, radius, radius)

    # Crisp geometric Sigma `∑` path in pure ink-black
    pen = QPen(fg_col, max(1.6, size * 0.085))
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)

    left = size * 0.31
    right = size * 0.69
    top = size * 0.27
    bot = size * 0.73
    mid_x = size * 0.50
    mid_y = size * 0.50

    path = QPainterPath()
    path.moveTo(right, top + size * 0.04)
    path.lineTo(right, top)
    path.lineTo(left, top)
    path.lineTo(mid_x, mid_y)
    path.lineTo(left, bot)
    path.lineTo(right, bot)
    path.lineTo(right, bot - size * 0.04)
    p.drawPath(path)

    p.end()
    pix.setDevicePixelRatio(dpr)
    return pix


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


def render_line_icon(kind: str, color_hex: str, size: int = 16) -> QPixmap:
    """Draw razor-sharp 1.5px-stroke monochrome Fluent line icons at HiDPI."""
    dpr = _current_dpr()
    px = int(round(size * dpr))
    pix = QPixmap(px, px)
    pix.fill(Qt.transparent)

    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.scale(dpr, dpr)

    col = QColor(color_hex)
    pen = QPen(col, 1.5)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    s = float(size)
    if kind == "formula":
        # Stylized `fx` / Sigma symbol
        path = QPainterPath()
        path.moveTo(s * 0.75, s * 0.22)
        path.lineTo(s * 0.25, s * 0.22)
        path.lineTo(s * 0.52, s * 0.50)
        path.lineTo(s * 0.25, s * 0.78)
        path.lineTo(s * 0.75, s * 0.78)
        p.drawPath(path)
    elif kind == "font":
        # Crisp `Aa` glyph
        f = QFont("Segoe UI", 1)
        f.setPixelSize(int(s * 0.76))
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.drawText(QRectF(0, -1, s, s), Qt.AlignCenter, "Aa")
    elif kind == "settings":
        # Minimalist gear / sliders icon (3 horizontal tuning sliders like modern apps)
        for idx, (y_frac, knob_x) in enumerate([(0.26, 0.36), (0.50, 0.66), (0.74, 0.42)]):
            y = s * y_frac
            cx = s * knob_x
            p.drawLine(QPointF(s * 0.16, y), QPointF(cx - 2.2, y))
            p.drawLine(QPointF(cx + 2.2, y), QPointF(s * 0.84, y))
            p.drawEllipse(QPointF(cx, y), 2.0, 2.0)
    elif kind == "macro":
        # Code brackets `{ }` / `</>`
        path = QPainterPath()
        path.moveTo(s * 0.36, s * 0.24)
        path.lineTo(s * 0.18, s * 0.50)
        path.lineTo(s * 0.36, s * 0.76)
        path.moveTo(s * 0.64, s * 0.24)
        path.lineTo(s * 0.82, s * 0.50)
        path.lineTo(s * 0.64, s * 0.76)
        p.drawPath(path)
    elif kind == "keyboard":
        p.drawRoundedRect(QRectF(s * 0.12, s * 0.24, s * 0.76, s * 0.52), 2.5, 2.5)
        p.drawLine(QPointF(s * 0.32, s * 0.60), QPointF(s * 0.68, s * 0.60))
        for x_f in (0.28, 0.50, 0.72):
            p.drawPoint(QPointF(s * x_f, s * 0.41))
    elif kind == "quit":
        # Clean power icon
        p.drawArc(QRectF(s * 0.20, s * 0.22, s * 0.60, s * 0.60), 130 * 16, 280 * 16)
        p.drawLine(QPointF(s * 0.50, s * 0.14), QPointF(s * 0.50, s * 0.48))
    elif kind == "pause":
        p.drawLine(QPointF(s * 0.36, s * 0.26), QPointF(s * 0.36, s * 0.74))
        p.drawLine(QPointF(s * 0.64, s * 0.26), QPointF(s * 0.64, s * 0.74))
    elif kind == "check":
        path = QPainterPath()
        path.moveTo(s * 0.20, s * 0.52)
        path.lineTo(s * 0.42, s * 0.74)
        path.lineTo(s * 0.80, s * 0.28)
        p.drawPath(path)

    p.end()
    pix.setDevicePixelRatio(dpr)
    return pix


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
        rect = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)

        if self.isChecked():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(self._accent))
            p.drawRoundedRect(rect, 9.25, 9.25)
            knob_col = QColor(self._knob_on)
        else:
            off_bg = QColor("#1C1C1C") if self._dark else QColor("#F3F4F6")
            off_bd = QColor("#525252") if self._dark else QColor("#C4C9D4")
            p.setPen(QPen(off_bd, 1.2))
            p.setBrush(off_bg)
            p.drawRoundedRect(rect, 9.25, 9.25)
            knob_col = QColor("#8A8A8A") if self._dark else QColor("#8B93A1")

        travel = self.width() - 20.0
        kx = 3.0 + travel * self._offset
        p.setPen(Qt.NoPen)
        p.setBrush(knob_col)
        p.drawEllipse(QRectF(kx, 3.0, 14.0, 14.0))
        p.end()
