"""Generate high-DPI brand logo (.png + multi-size .ico) and README showcase screenshots
for WordTeX without any Pillow/matplotlib dependency."""

from __future__ import annotations

import ctypes
import os
import struct
import sys
from pathlib import Path

os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "1"
os.environ["QT_AUTO_SCREEN_SCALE_FACTOR"] = "1"
os.environ["QT_SCALE_FACTOR_ROUNDING_POLICY"] = "PassThrough"

if sys.platform == "win32":
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass

from PyQt5.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import QApplication

QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
if hasattr(QApplication, "setHighDpiScaleFactorRoundingPolicy"):
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from wordtex.config import DEFAULT_MACROS, WordTeXConfig, ensure_bundled_fonts_loaded_in_qt
from wordtex.preview_renderer import render_latex_preview_image
from wordtex.ui.floating_window import WordTeXPopup
from wordtex.ui.settings_dialog import SettingsDialog
from wordtex.ui.win11_dwm import configure_font_fallbacks, make_ui_font
from wordtex.word_bridge import check_word_uipi_and_health


def render_brand_logo_qimage(size: int = 256) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    s = float(size)
    margin = s * 0.06
    bw = max(1.8, s * 0.055)
    radius = s * 0.22
    card_rect = QRectF(margin, margin, s - 2 * margin, s - 2 * margin)

    p.setPen(QPen(QColor("#111111"), bw))
    p.setBrush(QColor("#FFFFFF"))
    p.drawRoundedRect(card_rect, radius, radius)

    # Geometric Sigma (∑) emblem
    sig_pen = QPen(QColor("#111111"), max(2.0, s * 0.075))
    sig_pen.setCapStyle(Qt.RoundCap)
    sig_pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(sig_pen)
    p.setBrush(Qt.NoBrush)

    l_x = s * 0.30
    r_x = s * 0.70
    t_y = s * 0.26
    b_y = s * 0.74
    m_x = s * 0.53
    m_y = s * 0.50
    serif = s * 0.055

    path = QPainterPath()
    path.moveTo(QPointF(r_x, t_y + serif))
    path.lineTo(QPointF(r_x, t_y))
    path.lineTo(QPointF(l_x, t_y))
    path.lineTo(QPointF(m_x, m_y))
    path.lineTo(QPointF(l_x, b_y))
    path.lineTo(QPointF(r_x, b_y))
    path.lineTo(QPointF(r_x, b_y - serif))
    p.drawPath(path)
    p.end()
    return img


def qimage_to_png_bytes(img: QImage) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def write_multisize_ico(ico_path: Path, sizes=(16, 32, 48, 64, 256)) -> None:
    png_blobs = []
    for sz in sizes:
        im = render_brand_logo_qimage(sz)
        png_blobs.append((sz, qimage_to_png_bytes(im)))

    header = struct.pack("<HHH", 0, 1, len(png_blobs))
    offset = 6 + 16 * len(png_blobs)
    entries = []
    payloads = []
    for sz, blob in png_blobs:
        w_byte = 0 if sz >= 256 else sz
        h_byte = 0 if sz >= 256 else sz
        entry = struct.pack("<BBBBHHII", w_byte, h_byte, 0, 0, 1, 32, len(blob), offset)
        entries.append(entry)
        payloads.append(blob)
        offset += len(blob)

    ico_path.parent.mkdir(parents=True, exist_ok=True)
    ico_path.write_bytes(header + b"".join(entries) + b"".join(payloads))


def main() -> None:
    app = QApplication(sys.argv)
    configure_font_fallbacks()
    ensure_bundled_fonts_loaded_in_qt()
    app.setFont(make_ui_font(13))

    assets_dir = REPO / "docs" / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    # 1. Logo PNG + ICO
    logo_img = render_brand_logo_qimage(256)
    logo_img.save(str(assets_dir / "wordtex-logo.png"), "PNG")
    write_multisize_ico(assets_dir / "wordtex-logo.ico")

    # 2. Popup live preview + completion showcase (unified light theme matching Settings)
    cfg_light = WordTeXConfig(theme="light", popup_skin="mono_light", display_math_style=False)
    popup = WordTeXPopup(
        cfg_light,
        xref_provider_cb=lambda: [
            ("(1-1)", "_WTXREF_1", r"\int_0^\infty \frac{\sin x}{x}\,\mathrm{d}x = \frac{\pi}{2}"),
            ("(1-2)", "_WTXREF_2", r"\mathcal{L}(\theta) = \frac{1}{n}\sum_{i=1}^n (y_i - \hat{y}_i)^2"),
        ],
    )
    input_tex = r"\int_0^\infty \frac{\sin x}{x}\,\dd x + \fr"
    preview_tex = r"\int_0^\infty \frac{\sin x}{x}\,\dd x"
    popup.summon(220, 180, initial_text=input_tex, opened_via_backslash=False)
    img_prev, err_prev = render_latex_preview_image(
        preview_tex, fg_hex="#111111", macros=DEFAULT_MACROS, dpr=popup._current_screen_dpr()
    )
    assert err_prev is None and img_prev is not None
    pix_prev = QPixmap.fromImage(img_prev)
    pix_prev.setDevicePixelRatio(popup._current_screen_dpr())
    popup._on_preview_ready(pix_prev, None)
    app.processEvents()
    popup.grab().save(str(assets_dir / "popup-preview.png"), "PNG")

    # 3. Popup `\ref` cross-reference showcase
    popup.summon(220, 180, initial_text=r"\ref", opened_via_backslash=True)
    app.processEvents()
    popup.grab().save(str(assets_dir / "popup-xref.png"), "PNG")
    popup.hide()
    popup.shutdown()

    # 4. Settings Center 4 pages (unified light minimalist theme matching popup-preview & logo)
    dlg = SettingsDialog(
        config=cfg_light,
        on_save_cb=lambda _c: None,
        on_batch_font_cb=lambda _f: (True, "OK", 0),
        on_convert_selection_cb=lambda: (True, "OK", 0),
        on_export_selection_cb=lambda: (True, "OK", 0),
        on_diag_cb=lambda: check_word_uipi_and_health(math_font="Latin Modern Math", hook_active=True),
        auto_persist=False,
    )
    dlg.show()
    app.processEvents()

    page_names = [
        "settings-general.png",
        "settings-typography.png",
        "settings-macros.png",
        "settings-shortcuts.png",
        "settings-about.png",
    ]
    for idx, fname in enumerate(page_names):
        dlg.nav_group.button(idx).click()
        app.processEvents()
        dlg.grab().save(str(assets_dir / fname), "PNG")

    dlg.close()
    print("Generated all WordTeX logo and showcase assets in:", assets_dir)


if __name__ == "__main__":
    main()
