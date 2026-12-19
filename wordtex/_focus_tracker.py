"""Zero-dependency ctypes tracker for active Microsoft Word (`OpusApp` / `_WwG`) HWNDs.

Kept separate from `word_bridge.py` so `WordKeyboardHook` can run in the background tray
without importing `win32com`, `lxml`, or `latex2mathml` at startup."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes

user32 = ctypes.windll.user32

LAST_OPUS_HWND: int = 0
LAST_WWG_HWND: int = 0


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


def get_hwnd_class_name(hwnd: int) -> str:
    if not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(64)
    n = user32.GetClassNameW(wintypes.HWND(hwnd), buf, 64)
    return buf.value if n > 0 else ""


def is_word_canvas_focused() -> bool:
    """Return True ONLY when keyboard focus is inside a Word document editing canvas (`_WwG`)."""
    global LAST_OPUS_HWND, LAST_WWG_HWND
    hwnd_fg = int(user32.GetForegroundWindow() or 0)
    if not hwnd_fg:
        return False
    if get_hwnd_class_name(hwnd_fg) != "OpusApp":
        return False

    tid = user32.GetWindowThreadProcessId(wintypes.HWND(hwnd_fg), None)
    gti = GUITHREADINFO()
    gti.cbSize = ctypes.sizeof(GUITHREADINFO)
    if user32.GetGUIThreadInfo(tid, ctypes.byref(gti)) and gti.hwndFocus:
        focus_hwnd = int(gti.hwndFocus)
        if get_hwnd_class_name(focus_hwnd) == "_WwG":
            LAST_OPUS_HWND = hwnd_fg
            LAST_WWG_HWND = focus_hwnd
            return True
    return False
