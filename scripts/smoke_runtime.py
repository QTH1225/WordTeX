"""Check that a bundled runtime can really run WordTeX: imports, windows, and image plugins.

Run it with the runtime's own `python.exe`. Windows are created with the native platform plugin
but never appear on screen, and the configuration goes to a temporary directory."""

from __future__ import annotations

import ctypes
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GL_DLLS = ("opengl32sw.dll", "libEGL.dll", "libGLESv2.dll", "d3dcompiler_47.dll")


def main() -> int:
    sys.path.insert(0, str(ROOT))
    import ssl  # noqa: F401
    import urllib.request  # noqa: F401

    import lxml.etree  # noqa: F401
    import pythoncom  # noqa: F401
    import win32clipboard  # noqa: F401
    import win32com.client  # noqa: F401
    import win32gui  # noqa: F401
    from win32com.propsys import propsys, pscon  # noqa: F401

    from PyQt5.QtCore import QByteArray, Qt
    from PyQt5.QtGui import QImage, QImageReader
    from PyQt5.QtNetwork import QLocalServer  # noqa: F401
    from PyQt5.QtWidgets import QApplication

    app = QApplication(["wordtex-smoke"])
    assert app.platformName() == "windows", app.platformName()

    import wordtex.ui.tray_app  # noqa: F401
    import wordtex.updater  # noqa: F401
    import wordtex.word_bridge  # noqa: F401
    from wordtex.config import WordTeXConfig
    from wordtex.omml_engine import OMMLEngine
    from wordtex.preview_renderer import render_latex_preview_image
    from wordtex.ui.floating_window import WordTeXPopup

    formats = {bytes(f).decode() for f in QImageReader.supportedImageFormats()}
    assert {"jpg", "svg", "ico", "png"} <= formats, sorted(formats)
    assert not QImage(str(ROOT / "docs/assets/sponsor-qr.jpg")).isNull(), "jpeg plugin"
    assert not QImage(str(ROOT / "docs/assets/wordtex-logo.ico")).isNull(), "ico plugin"
    svg = QByteArray(b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><rect width="8" height="8"/></svg>')
    assert not QImage.fromData(svg, "svg").isNull(), "svg plugin"

    OMMLEngine(use_fallback_only=True)
    popup = WordTeXPopup(WordTeXConfig())
    popup.setAttribute(Qt.WA_DontShowOnScreen, True)
    popup.show()
    app.processEvents()
    assert not popup.grab().isNull()
    assert render_latex_preview_image(r"\frac{1}{2}") is not None
    popup.hide()

    from wordtex.ui.settings_dialog import SettingsDialog

    settings = SettingsDialog(
        config=WordTeXConfig(),
        on_save_cb=lambda _cfg: None,
        on_batch_font_cb=lambda _font: (True, "", 0),
        auto_persist=False,
    )
    settings.setAttribute(Qt.WA_DontShowOnScreen, True)
    settings.show()
    pages = settings.nav_group.buttons()
    assert len(pages) == 5, len(pages)
    for page in pages:
        page.click()
        app.processEvents()
        assert not settings.grab().isNull()
    settings.close()

    get_module = ctypes.windll.kernel32.GetModuleHandleW
    get_module.restype = ctypes.c_void_p
    loaded = [name for name in GL_DLLS if get_module(name)]
    assert not loaded, f"OpenGL back ends are in use and must be bundled: {loaded}"
    print(f"RUNTIME_OK python={sys.version.split()[0]} formats={','.join(sorted(formats))}")
    return 0


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="wtx-smoke-") as tmp:
        os.environ["WORDTEX_CONFIG_DIR"] = tmp
        code = main()
        sys.stdout.flush()
    raise SystemExit(code)
