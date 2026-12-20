"""Application entry point for WordTeX.

CRITICAL HIGH-DPI ORDERING:
Windows Per-Monitor DPI v2 (`SetProcessDpiAwarenessContext(-4)`) and Qt5
`QT_SCALE_FACTOR_ROUNDING_POLICY=PassThrough` MUST be initialized BEFORE
importing `PyQt5`, otherwise Qt5 rounds 125%/150% scale factors and bitmap-stretches
text ("字体发虚").
"""

from __future__ import annotations

import ctypes
import os
import sys

# 1. Guard `pythonw.exe` windowless stdout/stderr
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

# 2. Configure native fractional High-DPI BEFORE importing PyQt5!
os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "1"
os.environ["QT_AUTO_SCREEN_SCALE_FACTOR"] = "1"
os.environ["QT_SCALE_FACTOR_ROUNDING_POLICY"] = "PassThrough"

WORDTEX_APP_USER_MODEL_ID = "QTH1225.WordTeX.Desktop"

if sys.platform == "win32":
    try:
        # Must be set BEFORE QApplication creates any HWND so Windows 11 Taskbar never groups
        # WordTeX under Anaconda/Jupyter's Start Menu python.exe shortcut icon!
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(WORDTEX_APP_USER_MODEL_ID)
    except Exception:
        pass
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass

from PyQt5.QtCore import Qt
from PyQt5.QtNetwork import QLocalSocket
from PyQt5.QtWidgets import QApplication, QMessageBox

QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
if hasattr(QApplication, "setHighDpiScaleFactorRoundingPolicy"):
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

from wordtex.config import ensure_bundled_fonts_loaded_in_qt
from wordtex.logger import configure_logging, get_logger, install_exception_hook
from wordtex.ui.icons import create_wordtex_icon
from wordtex.ui.tray_app import WordTeXTrayApp
from wordtex.ui.win11_dwm import configure_font_fallbacks, make_ui_font

MUTEX_NAME = "Local\\WordTeX_SingleInstance_Mutex_v1"
IPC_SERVER_NAME = "WordTeX_IPC_v1"
ERROR_ALREADY_EXISTS = 183


def _notify_existing_instance() -> bool:
    sock = QLocalSocket()
    sock.connectToServer(IPC_SERVER_NAME)
    if not sock.waitForConnected(400):
        return False
    sock.write(b"show_settings\n")
    sock.flush()
    sock.waitForBytesWritten(400)
    sock.disconnectFromServer()
    return True


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("WordTeX")
    configure_logging()
    install_exception_hook()
    log = get_logger("main")
    # Global window icon so taskbar, Alt+Tab, and dialogs always display WordTeX's ∑ emblem
    app.setWindowIcon(create_wordtex_icon(paused=False))
    # Global crisp ClearType UI font + explicit YaHei UI CJK substitutions (zero SimSun fallback!)
    configure_font_fallbacks()
    ensure_bundled_fonts_loaded_in_qt()
    app.setFont(make_ui_font(13))

    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.windll.kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        if not _notify_existing_instance():
            QMessageBox.information(
                None,
                "WordTeX 已在运行",
                "WordTeX 已经在电脑右下角系统托盘运行中！\n"
                "单击或右键托盘中的 ∑ 图标即可打开快捷面板。",
            )
        return 0

    log.info("Starting WordTeX (python=%s)", sys.executable)
    try:
        controller = WordTeXTrayApp(app)
        controller.start()
        return app.exec_()
    finally:
        if mutex:
            ctypes.windll.kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    raise SystemExit(main())
