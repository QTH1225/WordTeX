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

# 2. Initialize stdlib rotating log & crash hook BEFORE importing PyQt5 so missing
#    dependencies or DLL load errors are NEVER swallowed silently under pythonw.exe!
def _show_fatal_startup_dialog(title: str, message: str) -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(None, message, title, 0x00000010)
            return
        except Exception:
            pass
    try:
        sys.stderr.write(f"{title}: {message}\n")
    except Exception:
        pass


_EARLY_LOG = None
try:
    from wordtex.logger import configure_logging, get_logger, install_exception_hook

    configure_logging()
    install_exception_hook()
    _EARLY_LOG = get_logger("main")
except Exception:
    _EARLY_LOG = None

# 3. Configure native fractional High-DPI BEFORE importing PyQt5!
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

try:
    from PyQt5.QtCore import Qt
    from PyQt5.QtNetwork import QLocalSocket
    from PyQt5.QtWidgets import QApplication, QMessageBox
except Exception as _qt_exc:
    if _EARLY_LOG is not None:
        _EARLY_LOG.exception("Failed to import PyQt5 runtime")
    _show_fatal_startup_dialog(
        "WordTeX 启动失败（缺少运行依赖）",
        f"无法加载 PyQt5 界面组件：{_qt_exc}\n\n"
        f"当前 Python：{sys.executable}\n"
        "请执行 pip install -r requirements.txt 补齐依赖，"
        "或改用免 Python 的 Setup.exe：https://github.com/QTH1225/WordTeX/releases/latest",
    )
    raise SystemExit(1)

QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
if hasattr(QApplication, "setHighDpiScaleFactorRoundingPolicy"):
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

try:
    from wordtex.config import ensure_bundled_fonts_loaded_in_qt
    from wordtex.ui.icons import create_wordtex_icon
    from wordtex.ui.win11_dwm import configure_font_fallbacks, make_ui_font

    if sys.platform == "linux":
        from wordtex.ui.linux_app import run_linux
    else:
        from wordtex.ui.tray_app import WordTeXTrayApp
except Exception as _mod_exc:
    if _EARLY_LOG is not None:
        _EARLY_LOG.exception("Failed to import WordTeX modules")
    _show_fatal_startup_dialog(
        "WordTeX 启动失败（缺少运行依赖）",
        f"无法加载运行组件：{_mod_exc}\n\n"
        f"当前 Python：{sys.executable}\n"
        "请执行 pip install -r requirements.txt 补齐依赖，"
        "或改用免 Python 的 Setup.exe：https://github.com/QTH1225/WordTeX/releases/latest",
    )
    raise SystemExit(1)

MUTEX_NAME = "Local\\WordTeX_SingleInstance_Mutex_v1"
IPC_SERVER_NAME = "WordTeX_IPC_v1"
ERROR_ACCESS_DENIED = 5
ERROR_ALREADY_EXISTS = 183

if sys.platform == "win32":
    # `use_last_error` keeps the code of our own call; a separate `GetLastError()` may read a later one
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    _kernel32.CreateMutexW.restype = ctypes.c_void_p
    _kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    _kernel32.CloseHandle.restype = ctypes.c_int


def _acquire_single_instance_mutex() -> tuple[int | None, bool]:
    """Return `(mutex handle or None, whether another instance is running)`."""
    ctypes.set_last_error(0)
    handle = _kernel32.CreateMutexW(None, False, MUTEX_NAME)
    error = ctypes.get_last_error()
    if handle:
        if error != ERROR_ALREADY_EXISTS:
            return handle, False
        _kernel32.CloseHandle(handle)
        return None, True
    # Access denied: the mutex belongs to an instance running as administrator. Any other failure
    # says nothing about a second instance and must not keep the app from starting.
    return None, error == ERROR_ACCESS_DENIED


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
    if sys.platform == "linux" and not any(
        os.environ.get(key) for key in ("DISPLAY", "WAYLAND_DISPLAY", "QT_QPA_PLATFORM")
    ):
        _show_fatal_startup_dialog("WordTeX", "请在图形桌面启动 WordTeX (X11 / Wayland)。")
        return 1
    app = QApplication(sys.argv)
    app.setApplicationName("WordTeX")
    log = _EARLY_LOG if _EARLY_LOG is not None else get_logger("main")
    # Global window icon so taskbar, Alt+Tab, and dialogs always display WordTeX's ∑ emblem
    app.setWindowIcon(create_wordtex_icon(paused=False))
    # Global crisp ClearType UI font + explicit YaHei UI CJK substitutions (zero SimSun fallback!)
    configure_font_fallbacks()
    ensure_bundled_fonts_loaded_in_qt()
    app.setFont(make_ui_font(13))

    if sys.platform == "linux":
        return run_linux(app, popup="--popup" in sys.argv)

    mutex, already_running = _acquire_single_instance_mutex()
    if already_running:
        if not _notify_existing_instance():
            QMessageBox.information(
                None,
                "WordTeX 已在运行",
                "WordTeX 已经在电脑右下角系统托盘运行中！\n"
                "单击或右键托盘中的 ∑ 图标即可打开快捷面板。",
            )
        return 0

    if mutex is None:
        log.warning("Could not create the single-instance mutex")
    log.info("Starting WordTeX (python=%s)", sys.executable)
    try:
        controller = WordTeXTrayApp(app)
        controller.start()
        return app.exec_()
    finally:
        if mutex:
            _kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    raise SystemExit(main())
