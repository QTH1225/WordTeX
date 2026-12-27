"""Windows 11 DWM rounded corners, reliable foreground focus acquisition,
classic designer color skins, and crisp ClearType font helpers."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import sys
from dataclasses import dataclass
from typing import Dict, List

from PyQt5.QtGui import QFont, QFontDatabase
from PyQt5.QtWidgets import QWidget

DWMWA_CLOAK = 13
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36

DWMWCP_DEFAULT = 0
DWMWCP_DONOTROUND = 1
DWMWCP_ROUND = 2       # Standard 8px Win11 rounded corners + native elevation shadow
DWMWCP_ROUNDSMALL = 3  # Compact 4px Win11 rounded corners + native shadow

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
SW_SHOW = 5
ASFW_ANY = 0xFFFFFFFF

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
GCLP_HBRBACKGROUND = -10
GCLP_HICON = -14
GCLP_HICONSM = -34

WORDTEX_AUMID = "QTH1225.WordTeX.Desktop"
_LOADED_HICONS: Dict[tuple[str, int], int] = {}
_BG_HBRUSH_CACHE: Dict[str, int] = {}

LONG_PTR = ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long

try:
    dwmapi = ctypes.windll.dwmapi
    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
    _gdi32.CreateSolidBrush.restype = wintypes.HANDLE

    _u32.GetForegroundWindow.argtypes = []
    _u32.GetForegroundWindow.restype = wintypes.HWND
    _u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _k32.GetCurrentThreadId.argtypes = []
    _k32.GetCurrentThreadId.restype = wintypes.DWORD
    # Without these types the pseudo handle (-1) is truncated to 32 bits and the calls below fail
    _k32.GetCurrentProcess.argtypes = []
    _k32.GetCurrentProcess.restype = wintypes.HANDLE
    _k32.SetProcessWorkingSetSize.argtypes = [wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t]
    _k32.SetProcessWorkingSetSize.restype = wintypes.BOOL
    _u32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    _u32.AttachThreadInput.restype = wintypes.BOOL
    _u32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
    _u32.AllowSetForegroundWindow.restype = wintypes.BOOL
    _u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _u32.ShowWindow.restype = wintypes.BOOL
    _u32.BringWindowToTop.argtypes = [wintypes.HWND]
    _u32.BringWindowToTop.restype = wintypes.BOOL
    _u32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _u32.SetForegroundWindow.restype = wintypes.BOOL
    _u32.SetActiveWindow.argtypes = [wintypes.HWND]
    _u32.SetActiveWindow.restype = wintypes.HWND
    _u32.SetFocus.argtypes = [wintypes.HWND]
    _u32.SetFocus.restype = wintypes.HWND
    _u32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
    _u32.keybd_event.restype = None

    if hasattr(_u32, "GetWindowLongPtrW"):
        _get_window_long_ptr = _u32.GetWindowLongPtrW
        _set_window_long_ptr = _u32.SetWindowLongPtrW
    else:
        _get_window_long_ptr = _u32.GetWindowLongW
        _set_window_long_ptr = _u32.SetWindowLongW
    _get_window_long_ptr.argtypes = [wintypes.HWND, ctypes.c_int]
    _get_window_long_ptr.restype = LONG_PTR
    _set_window_long_ptr.argtypes = [wintypes.HWND, ctypes.c_int, LONG_PTR]
    _set_window_long_ptr.restype = LONG_PTR

    _u32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
    ]
    _u32.SetWindowPos.restype = wintypes.BOOL
    _u32.LoadImageW.argtypes = [
        wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT
    ]
    _u32.LoadImageW.restype = wintypes.HANDLE
    _u32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _u32.SendMessageW.restype = LONG_PTR
    if hasattr(_u32, "SetClassLongPtrW"):
        _set_class_long_ptr = _u32.SetClassLongPtrW
    else:
        _set_class_long_ptr = _u32.SetClassLongW
    _set_class_long_ptr.argtypes = [wintypes.HWND, ctypes.c_int, LONG_PTR]
    _set_class_long_ptr.restype = LONG_PTR
except Exception:
    dwmapi = None
    _u32 = None
    _k32 = None
    _gdi32 = None
    _get_window_long_ptr = None
    _set_window_long_ptr = None
    _set_class_long_ptr = None


def trim_process_working_set() -> bool:
    """Gently trim unused OS working-set pages while WordTeX sits idle in the system tray.
    Returns whether Windows accepted the request."""
    if sys.platform != "win32" or _k32 is None:
        return False
    try:
        import gc
        gc.collect()
        # `(SIZE_T)-1` twice asks Windows to empty the working set (same effect as `EmptyWorkingSet`)
        everything = ctypes.c_size_t(-1)
        return bool(_k32.SetProcessWorkingSetSize(_k32.GetCurrentProcess(), everything, everything))
    except Exception:
        return False


def apply_toolwindow_exstyle(hwnd: int) -> None:
    """Hide a top-level `Qt.Window` from the Windows taskbar and Alt+Tab switcher
    without triggering Qt5's `Qt.Tool` `SW_SHOWNOACTIVATE` focus bug."""
    if not hwnd or _get_window_long_ptr is None or _set_window_long_ptr is None:
        return
    try:
        ex = int(_get_window_long_ptr(hwnd, GWL_EXSTYLE))
        new_ex = (ex | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
        if new_ex != ex:
            _set_window_long_ptr(hwnd, GWL_EXSTYLE, new_ex)
            if _u32 is not None:
                _u32.SetWindowPos(
                    hwnd,
                    0,
                    0,
                    0,
                    0,
                    0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
                )
    except Exception:
        pass


def apply_native_window_icon(widget: QWidget, ico_path_str: str) -> None:
    """Bind native Win32 `HICON` (`WM_SETICON` + `GCLP_HICON`) and Windows 11 Shell
    `IPropertyStore` (`PKEY_AppUserModel_ID` + `PKEY_AppUserModel_RelaunchIconResource`)
    directly to `widget`'s HWND so Windows 11 Taskbar always displays WordTeX's ∑ icon
    even when running under Anaconda's `python.exe` / `pythonw.exe`."""
    if sys.platform != "win32" or _u32 is None or not ico_path_str:
        return
    try:
        hwnd = int(widget.winId())
        if not hwnd:
            return

        for sz, wparam, gclp_idx in ((48, ICON_BIG, GCLP_HICON), (16, ICON_SMALL, GCLP_HICONSM)):
            key = (ico_path_str, sz)
            hicon = _LOADED_HICONS.get(key, 0)
            if not hicon:
                handle = _u32.LoadImageW(None, ico_path_str, IMAGE_ICON, sz, sz, LR_LOADFROMFILE)
                hicon = int(handle or 0)
                if hicon:
                    _LOADED_HICONS[key] = hicon
            if hicon:
                _u32.SendMessageW(hwnd, WM_SETICON, wparam, hicon)
                if _set_class_long_ptr is not None:
                    _set_class_long_ptr(hwnd, gclp_idx, hicon)

        # Also set per-window Shell Property Store (`PKEY_AppUserModel_ID` & `RelaunchIconResource`)
        try:
            from win32com.propsys import propsys, pscon

            store = propsys.SHGetPropertyStoreForWindow(hwnd)
            store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(WORDTEX_AUMID))
            store.SetValue(
                pscon.PKEY_AppUserModel_RelaunchIconResource,
                propsys.PROPVARIANTType(f"{ico_path_str},0"),
            )
            store.SetValue(
                pscon.PKEY_AppUserModel_RelaunchDisplayNameResource,
                propsys.PROPVARIANTType("WordTeX"),
            )
            store.Commit()
        except Exception:
            pass
    except Exception:
        pass


def force_foreground_focus(hwnd: int) -> bool:
    """Reliably transfer Win32 foreground keyboard focus from Microsoft Word to `hwnd`,
    bypassing Windows 10/11 `ForegroundLockTimeout` restrictions cleanly."""
    if not hwnd or _u32 is None or _k32 is None or sys.platform != "win32":
        return False
    try:
        fg_hwnd = int(_u32.GetForegroundWindow() or 0)
        if fg_hwnd == hwnd:
            _u32.SetActiveWindow(hwnd)
            _u32.SetFocus(hwnd)
            return True

        cur_tid = int(_k32.GetCurrentThreadId())
        fg_tid = int(_u32.GetWindowThreadProcessId(fg_hwnd, None)) if fg_hwnd else 0
        attached = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached = bool(_u32.AttachThreadInput(cur_tid, fg_tid, True))

            _u32.AllowSetForegroundWindow(ASFW_ANY)
            # Zero-VK key event unlocks win32k foreground lock without emitting any character
            _u32.keybd_event(0, 0, 0, 0)
            _u32.ShowWindow(hwnd, SW_SHOW)
            _u32.BringWindowToTop(hwnd)
            _u32.SetForegroundWindow(hwnd)
            _u32.SetActiveWindow(hwnd)
            _u32.SetFocus(hwnd)
        finally:
            if attached:
                _u32.AttachThreadInput(cur_tid, fg_tid, False)

        return int(_u32.GetForegroundWindow() or 0) == hwnd
    except Exception:
        return False


def is_windows_dark_mode() -> bool:
    """Read Windows 10/11 Personalize registry to detect system dark mode."""
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(val) == 0
    except Exception:
        return False


def _rgb_to_colorref(hex_color: str) -> int:
    """Convert `#RRGGBB` to Win32 `0x00BBGGRR` COLORREF."""
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return 0
    r = int(h[0:2], 16)
    g = int(h[2:4], 16)
    b = int(h[4:6], 16)
    return (b << 16) | (g << 8) | r


def set_win32_window_bg_brush(widget: QWidget, bg_hex: str) -> None:
    """Replace Qt's default white Win32 `WNDCLASS.hbrBackground` with a solid brush matching
    `bg_hex` (`#141414` in dark mode) so Windows `WM_ERASEBKGND` and DWM window-open
    animations NEVER flash white before Qt's first `WM_PAINT`."""
    if sys.platform != "win32" or _gdi32 is None or _set_class_long_ptr is None or not bg_hex:
        return
    try:
        hwnd = int(widget.winId())
        if not hwnd:
            return
        key = bg_hex.strip().lower()
        hbrush = _BG_HBRUSH_CACHE.get(key, 0)
        if not hbrush:
            handle = _gdi32.CreateSolidBrush(_rgb_to_colorref(bg_hex))
            hbrush = int(handle or 0)
            if hbrush:
                _BG_HBRUSH_CACHE[key] = hbrush
        if hbrush:
            _set_class_long_ptr(hwnd, GCLP_HBRBACKGROUND, hbrush)
    except Exception:
        pass


def set_window_cloaked(widget: QWidget, cloaked: bool) -> None:
    """Cloak or uncloak a Win32 HWND via `DWMWA_CLOAK` so Qt can synchronously allocate and
    repaint its dark backing store while invisible to DWM composition, then reveal atomically."""
    if dwmapi is None or sys.platform != "win32":
        return
    try:
        hwnd = int(widget.winId())
        if not hwnd:
            return
        val = ctypes.c_int(1 if cloaked else 0)
        dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_CLOAK, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


def apply_win11_window_frame(
    widget: QWidget,
    dark: bool,
    small_corners: bool = False,
    border_hex: str | None = None,
    caption_hex: str | None = None,
) -> None:
    """Apply hardware-accelerated Windows 11 DWM rounded corners, drop shadow,
    1px border color, and dark/light titlebar attribute."""
    if dwmapi is None or sys.platform != "win32":
        return
    try:
        hwnd = int(widget.winId())
        if not hwnd:
            return

        dark_val = ctypes.c_int(1 if dark else 0)
        dwmapi.DwmSetWindowAttribute(
            hwnd,
            DWMWA_USE_IMMERSIVE_DARK_MODE,
            ctypes.byref(dark_val),
            ctypes.sizeof(dark_val),
        )

        corner_val = ctypes.c_int(DWMWCP_ROUNDSMALL if small_corners else DWMWCP_ROUND)
        dwmapi.DwmSetWindowAttribute(
            hwnd,
            DWMWA_WINDOW_CORNER_PREFERENCE,
            ctypes.byref(corner_val),
            ctypes.sizeof(corner_val),
        )

        if border_hex:
            col = ctypes.c_uint32(_rgb_to_colorref(border_hex))
            dwmapi.DwmSetWindowAttribute(
                hwnd,
                DWMWA_BORDER_COLOR,
                ctypes.byref(col),
                ctypes.sizeof(col),
            )

        if caption_hex:
            set_win32_window_bg_brush(widget, caption_hex)
            cap_col = ctypes.c_uint32(_rgb_to_colorref(caption_hex))
            dwmapi.DwmSetWindowAttribute(
                hwnd,
                DWMWA_CAPTION_COLOR,
                ctypes.byref(cap_col),
                ctypes.sizeof(cap_col),
            )
            txt_hex = "#F2F2F2" if dark else "#111111"
            txt_col = ctypes.c_uint32(_rgb_to_colorref(txt_hex))
            dwmapi.DwmSetWindowAttribute(
                hwnd,
                DWMWA_TEXT_COLOR,
                ctypes.byref(txt_col),
                ctypes.sizeof(txt_col),
            )
    except Exception:
        pass


@dataclass(frozen=True)
class ThemePalette:
    skin_id: str
    name: str
    short_name: str
    dark: bool
    popup_border_width: float
    bg_window: str
    bg_card: str
    bg_input: str
    bg_subtle: str
    bg_hover: str
    bg_selected: str
    fg_selected: str
    fg_selected_muted: str
    border: str
    border_control: str
    border_focus: str
    divider: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_fg: str
    accent_soft: str
    preview_ink: str
    success: str
    danger_hover: str
    danger_text: str


SKIN_PRESETS: List[ThemePalette] = [
    # 1. Paper & Ink Monochrome (Default)
    ThemePalette(
        skin_id="mono_light",
        name="极简纯白 · 粗黑框 (默认)",
        short_name="极简黑白",
        dark=False,
        popup_border_width=2.4,
        bg_window="#FFFFFF",
        bg_card="#FFFFFF",
        bg_input="#FFFFFF",
        bg_subtle="#F7F7F7",
        bg_hover="#EFEFEF",
        bg_selected="#111111",
        fg_selected="#FFFFFF",
        fg_selected_muted="#B8B8B8",
        border="#111111",
        border_control="#111111",
        border_focus="#000000",
        divider="#EAEAEA",
        text_primary="#111111",
        text_secondary="#404040",
        text_muted="#6E6E6E",
        accent="#111111",
        accent_hover="#2B2B2B",
        accent_fg="#FFFFFF",
        accent_soft="#F2F2F2",
        preview_ink="#111111",
        success="#111111",
        danger_hover="#EFEFEF",
        danger_text="#111111",
    ),
    # 2. Warm Ivory / Solarized Paper
    ThemePalette(
        skin_id="warm_ivory",
        name="暖白羊皮纸 · 经典护眼",
        short_name="暖白护眼",
        dark=False,
        popup_border_width=2.3,
        bg_window="#FAF6EE",
        bg_card="#FDFBF7",
        bg_input="#FDFBF7",
        bg_subtle="#F2ECE1",
        bg_hover="#EAE2D3",
        bg_selected="#3A2E25",
        fg_selected="#FDFBF7",
        fg_selected_muted="#CFC3B4",
        border="#3A2E25",
        border_control="#544438",
        border_focus="#261E18",
        divider="#E6DED0",
        text_primary="#261E18",
        text_secondary="#4F4238",
        text_muted="#736559",
        accent="#3A2E25",
        accent_hover="#4F4034",
        accent_fg="#FDFBF7",
        accent_soft="#EFE8DC",
        preview_ink="#261E18",
        success="#3A2E25",
        danger_hover="#EAE2D3",
        danger_text="#261E18",
    ),
    # 3. Oxford Academic Navy
    ThemePalette(
        skin_id="oxford_navy",
        name="牛津深蓝 · 学术经典",
        short_name="牛津深蓝",
        dark=False,
        popup_border_width=2.3,
        bg_window="#FFFFFF",
        bg_card="#FFFFFF",
        bg_input="#FFFFFF",
        bg_subtle="#F3F6FA",
        bg_hover="#E8EEF6",
        bg_selected="#162F59",
        fg_selected="#FFFFFF",
        fg_selected_muted="#B8C7E0",
        border="#162F59",
        border_control="#1E3F75",
        border_focus="#0F213E",
        divider="#E2E8F0",
        text_primary="#0F213E",
        text_secondary="#334A6E",
        text_muted="#5B6F8F",
        accent="#162F59",
        accent_hover="#20427A",
        accent_fg="#FFFFFF",
        accent_soft="#EDF2F9",
        preview_ink="#0F213E",
        success="#162F59",
        danger_hover="#E8EEF6",
        danger_text="#0F213E",
    ),
    # 4. Pine & Sage Classic Green
    ThemePalette(
        skin_id="forest_sage",
        name="松霜墨绿 · 雅致书院",
        short_name="松霜墨绿",
        dark=False,
        popup_border_width=2.3,
        bg_window="#F9FBF9",
        bg_card="#FFFFFF",
        bg_input="#FFFFFF",
        bg_subtle="#EFF4F1",
        bg_hover="#E3ECE7",
        bg_selected="#1B4332",
        fg_selected="#FFFFFF",
        fg_selected_muted="#B7D1C4",
        border="#1B4332",
        border_control="#265943",
        border_focus="#102A1F",
        divider="#DDE7E1",
        text_primary="#112A1F",
        text_secondary="#355244",
        text_muted="#587265",
        accent="#1B4332",
        accent_hover="#265C45",
        accent_fg="#FFFFFF",
        accent_soft="#EAF2ED",
        preview_ink="#112A1F",
        success="#1B4332",
        danger_hover="#E3ECE7",
        danger_text="#112A1F",
    ),
    # 5. Bordeaux Classic Ink
    ThemePalette(
        skin_id="bordeaux_ink",
        name="波尔多红 · 复古印书",
        short_name="波尔多红",
        dark=False,
        popup_border_width=2.3,
        bg_window="#FDFBFB",
        bg_card="#FFFFFF",
        bg_input="#FFFFFF",
        bg_subtle="#F7F0F1",
        bg_hover="#EFE4E6",
        bg_selected="#5C1A27",
        fg_selected="#FFFFFF",
        fg_selected_muted="#DEC0C6",
        border="#5C1A27",
        border_control="#732434",
        border_focus="#3D1019",
        divider="#EADCE0",
        text_primary="#2B0D13",
        text_secondary="#572C35",
        text_muted="#856269",
        accent="#5C1A27",
        accent_hover="#752333",
        accent_fg="#FFFFFF",
        accent_soft="#F4E9EB",
        preview_ink="#2B0D13",
        success="#5C1A27",
        danger_hover="#EFE4E6",
        danger_text="#2B0D13",
    ),
    # 6. Nordic Cool Slate
    ThemePalette(
        skin_id="nordic_slate",
        name="北欧雾灰 · 冷调极简",
        short_name="北欧雾灰",
        dark=False,
        popup_border_width=2.2,
        bg_window="#F7F9FB",
        bg_card="#FFFFFF",
        bg_input="#FFFFFF",
        bg_subtle="#EEF2F6",
        bg_hover="#E3E8EF",
        bg_selected="#334155",
        fg_selected="#FFFFFF",
        fg_selected_muted="#CBD5E1",
        border="#334155",
        border_control="#475569",
        border_focus="#0F172A",
        divider="#E2E8F0",
        text_primary="#0F172A",
        text_secondary="#334155",
        text_muted="#5C6C82",
        accent="#334155",
        accent_hover="#475569",
        accent_fg="#FFFFFF",
        accent_soft="#ECEFF4",
        preview_ink="#0F172A",
        success="#334155",
        danger_hover="#E3E8EF",
        danger_text="#0F172A",
    ),
    # 7. Obsidian Pure Dark Monochrome
    ThemePalette(
        skin_id="mono_dark",
        name="曜石纯黑 · 暗夜极简",
        short_name="曜石纯黑",
        dark=True,
        popup_border_width=2.0,
        bg_window="#141414",
        bg_card="#1B1B1B",
        bg_input="#141414",
        bg_subtle="#181818",
        bg_hover="#2A2A2A",
        bg_selected="#F2F2F2",
        fg_selected="#111111",
        fg_selected_muted="#525252",
        border="#4A4A4A",
        border_control="#3D3D3D",
        border_focus="#F2F2F2",
        divider="#292929",
        text_primary="#F2F2F2",
        text_secondary="#BDBDBD",
        text_muted="#848484",
        accent="#F2F2F2",
        accent_hover="#DADADA",
        accent_fg="#111111",
        accent_soft="#262626",
        preview_ink="#F2F2F2",
        success="#E5E5E5",
        danger_hover="#2A2A2A",
        danger_text="#F2F2F2",
    ),
    # 8. Midnight Slate Dark
    ThemePalette(
        skin_id="midnight_slate",
        name="静谧夜蓝 · 极客深色",
        short_name="静谧夜蓝",
        dark=True,
        popup_border_width=2.0,
        bg_window="#171A21",
        bg_card="#1E222B",
        bg_input="#151820",
        bg_subtle="#1A1E26",
        bg_hover="#282F3C",
        bg_selected="#324D7A",
        fg_selected="#FFFFFF",
        fg_selected_muted="#B8CAE8",
        border="#4B5B78",
        border_control="#3A4559",
        border_focus="#88AEF2",
        divider="#2A313E",
        text_primary="#E6EDF3",
        text_secondary="#B1BAC4",
        text_muted="#828A96",
        accent="#88AEF2",
        accent_hover="#A3C2F7",
        accent_fg="#0F172A",
        accent_soft="#253147",
        preview_ink="#E6EDF3",
        success="#88AEF2",
        danger_hover="#282F3C",
        danger_text="#E6EDF3",
    ),
]

SKIN_MAP: Dict[str, ThemePalette] = {s.skin_id: s for s in SKIN_PRESETS}
LIGHT_PALETTE: ThemePalette = SKIN_MAP["mono_light"]
DARK_PALETTE: ThemePalette = SKIN_MAP["mono_dark"]


def normalize_skin_id(theme_setting: str) -> str:
    """Resolve legacy `'light'` / `'dark'` / `'auto'` or a skin_id into a valid skin_id."""
    key = (theme_setting or "").strip()
    if key in SKIN_MAP:
        return key
    if key == "dark":
        return "mono_dark"
    if key == "auto":
        return "mono_dark" if is_windows_dark_mode() else "mono_light"
    return "mono_light"


def get_skin_palette(theme_setting: str) -> ThemePalette:
    return SKIN_MAP[normalize_skin_id(theme_setting)]


UI_FONT_CSS = '"Segoe UI", "Segoe UI Variable Text", "Microsoft YaHei UI", "Microsoft YaHei", sans-serif'
CODE_FONT_CSS = '"Cascadia Code", "JetBrains Mono", "Consolas", "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", monospace'

_FONT_FALLBACK_STATE: Dict[str, bool] = {"configured": False}
_CACHED_UI_CHAIN: List[str] | None = None
_CACHED_CODE_CHAIN: List[str] | None = None


def configure_font_fallbacks() -> None:
    """Register global Qt5 font substitutions so Latin/monospace fonts (`Cascadia Code`,
    `Consolas`, `Segoe UI`) always fall back to `Microsoft YaHei UI` for CJK glyphs
    and NEVER trigger Windows GDI's legacy `SimSun` (`宋体`) fallback."""
    global _CACHED_UI_CHAIN, _CACHED_CODE_CHAIN
    if _FONT_FALLBACK_STATE["configured"]:
        return
    _FONT_FALLBACK_STATE["configured"] = True
    if sys.platform == "linux":
        _CACHED_UI_CHAIN = [QFontDatabase.systemFont(QFontDatabase.GeneralFont).family(), "Noto Sans CJK SC"]
        _CACHED_CODE_CHAIN = [QFontDatabase.systemFont(QFontDatabase.FixedFont).family(), "Noto Sans Mono CJK SC"]
        return
    try:
        cjk_fallbacks = ["Microsoft YaHei UI", "Microsoft YaHei"]
        for latin_fam in (
            "Cascadia Code",
            "JetBrains Mono",
            "Consolas",
            "Courier New",
            "Segoe UI",
            "Segoe UI Variable Text",
            "Segoe UI Variable Display",
        ):
            QFont.insertSubstitutions(latin_fam, cjk_fallbacks)

        db = QFontDatabase()
        installed = set(db.families())

        ui_chain = [
            fam
            for fam in ("Segoe UI", "Segoe UI Variable Text", "Microsoft YaHei UI", "Microsoft YaHei")
            if fam in installed
        ]
        if "Microsoft YaHei UI" not in ui_chain:
            ui_chain.append("Microsoft YaHei UI")
        _CACHED_UI_CHAIN = ui_chain

        chosen_mono = "Consolas"
        for candidate in ("Cascadia Code", "JetBrains Mono", "Consolas"):
            if candidate in installed:
                chosen_mono = candidate
                break
        code_chain = [chosen_mono]
        for extra in ("Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei"):
            if extra in installed and extra not in code_chain:
                code_chain.append(extra)
        if "Microsoft YaHei UI" not in code_chain:
            code_chain.append("Microsoft YaHei UI")
        _CACHED_CODE_CHAIN = code_chain
    except Exception:
        _CACHED_UI_CHAIN = ["Segoe UI", "Microsoft YaHei UI"]
        _CACHED_CODE_CHAIN = ["Consolas", "Microsoft YaHei UI"]


def make_ui_font(pixel_size: int = 13, weight: int = QFont.Normal) -> QFont:
    """Create a ClearType-optimized modern Windows 11 UI font (`Segoe UI` + `Microsoft YaHei UI`)."""
    configure_font_fallbacks()
    chain = _CACHED_UI_CHAIN or ["Segoe UI", "Microsoft YaHei UI"]
    f = QFont(chain[0])
    if hasattr(f, "setFamilies"):
        f.setFamilies(chain)
    f.setPixelSize(pixel_size)
    f.setWeight(weight)
    f.setHintingPreference(QFont.PreferVerticalHinting)
    f.setStyleStrategy(QFont.PreferAntialias | QFont.PreferQuality)
    return f


def make_code_font(pixel_size: int = 14, bold: bool = False) -> QFont:
    """Create a ClearType-optimized monospace font (`Cascadia Code`/`Consolas` + `Microsoft YaHei UI` CJK fallback)."""
    configure_font_fallbacks()
    chain = _CACHED_CODE_CHAIN or ["Consolas", "Microsoft YaHei UI"]
    f = QFont(chain[0])
    if hasattr(f, "setFamilies"):
        f.setFamilies(chain)
    f.setPixelSize(pixel_size)
    f.setWeight(QFont.DemiBold if bold else QFont.Normal)
    f.setHintingPreference(QFont.PreferVerticalHinting)
    f.setStyleStrategy(QFont.PreferAntialias | QFont.PreferQuality)
    return f
