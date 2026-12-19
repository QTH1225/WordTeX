"""64-bit safe Windows Low-Level Keyboard Hook (`WH_KEYBOARD_LL`) scoped strictly
to Microsoft Word's document editing canvas (`_WwG`)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
import time
from typing import Callable, Optional

from PyQt5.QtCore import QObject, QTimer, pyqtSignal

from wordtex._focus_tracker import is_word_canvas_focused
from wordtex.config import split_hotkey_tokens

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
LLKHF_INJECTED = 0x00000010

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12         # Alt
VK_SPACE = 0x20
VK_4 = 0x34            # `4` / `$` key
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_F1 = 0x70
VK_OEM_1 = 0xBA        # `;` / `:` key
VK_OEM_PLUS = 0xBB     # `=` / `+` key
VK_OEM_COMMA = 0xBC    # `,` / `<` key
VK_OEM_MINUS = 0xBD    # `-` / `_` key
VK_OEM_PERIOD = 0xBE   # `.` / `>` key
VK_OEM_2 = 0xBF        # `/` / `?` key
VK_OEM_3 = 0xC0        # `` ` `` / `~` key
VK_OEM_4 = 0xDB        # `[` / `{` key
VK_OEM_5 = 0xDC        # `\` / `|` key
VK_OEM_6 = 0xDD        # `]` / `}` key
VK_OEM_7 = 0xDE        # `'` / `"` key

_SPECIAL_KEY_VKS = {
    "\\": VK_OEM_5,
    "backslash": VK_OEM_5,
    "|": VK_OEM_5,
    ";": VK_OEM_1,
    ":": VK_OEM_1,
    "=": VK_OEM_PLUS,
    "+": VK_OEM_PLUS,
    ",": VK_OEM_COMMA,
    "<": VK_OEM_COMMA,
    "-": VK_OEM_MINUS,
    "_": VK_OEM_MINUS,
    ".": VK_OEM_PERIOD,
    ">": VK_OEM_PERIOD,
    "/": VK_OEM_2,
    "?": VK_OEM_2,
    "`": VK_OEM_3,
    "~": VK_OEM_3,
    "[": VK_OEM_4,
    "{": VK_OEM_4,
    "]": VK_OEM_6,
    "}": VK_OEM_6,
    "'": VK_OEM_7,
    '"': VK_OEM_7,
    "space": VK_SPACE,
}


def parse_edit_hotkey(spec: str) -> tuple[int, bool, bool, bool, bool]:
    """Compile a shortcut spec like `'Ctrl+\\\\'` into `(vk, ctrl, alt, shift, win)`."""
    mods, key = split_hotkey_tokens(spec)
    ctrl = "Ctrl" in mods
    alt = "Alt" in mods
    shift = "Shift" in mods
    win = "Win" in mods

    k_low = key.lower()
    vk = _SPECIAL_KEY_VKS.get(k_low, 0)
    if not vk:
        if len(key) == 1 and key.isascii() and key.isalnum():
            vk = ord(key.upper())
        elif k_low.startswith("f") and k_low[1:].isdigit():
            fn = int(k_low[1:])
            if 1 <= fn <= 12:
                vk = VK_F1 + (fn - 1)

    if not vk:
        return (VK_OEM_5, True, False, False, False)
    return (vk, ctrl, alt, shift, win)

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002

LRESULT = ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long
ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT


def _is_vk_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def send_synthetic_backslash_key() -> None:
    """Replay a physical `VK_OEM_5` (`\\`) keystroke marked as injected (`LLKHF_INJECTED`),
    so English mode outputs `\\` and Chinese IME naturally outputs `、` (顿号)."""
    inputs = (INPUT * 2)()
    inputs[0].type = INPUT_KEYBOARD
    inputs[0].u.ki = KEYBDINPUT(wVk=VK_OEM_5, wScan=0x2B, dwFlags=0, time=0, dwExtraInfo=0)
    inputs[1].type = INPUT_KEYBOARD
    inputs[1].u.ki = KEYBDINPUT(wVk=VK_OEM_5, wScan=0x2B, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
    user32.SendInput(2, inputs, ctypes.sizeof(INPUT))


class WordKeyboardHook(QObject):
    """Installs a zero-allocation `WH_KEYBOARD_LL` hook that emits queued Qt signals
    when trigger keys are pressed inside Microsoft Word's document body."""

    backslash_triggered = pyqtSignal()
    dollar_triggered = pyqtSignal()
    edit_hotkey_triggered = pyqtSignal()

    def __init__(
        self,
        trigger_mode: str = "backslash",
        is_popup_visible_cb: Optional[Callable[[], bool]] = None,
        parent: QObject | None = None,
        edit_hotkey: str = "Ctrl+\\",
    ) -> None:
        super().__init__(parent)
        self.trigger_mode = trigger_mode
        self.paused = False
        self._is_popup_visible_cb = is_popup_visible_cb
        self._hhook: Optional[int] = None
        self._hook_proc_ref: Optional[HOOKPROC] = None
        self._wanted_active: bool = False
        self._last_key_seen_ts: float = time.monotonic()

        self._watchdog_timer = QTimer(self)
        self._watchdog_timer.setInterval(30_000)
        self._watchdog_timer.timeout.connect(self._check_hook_health)

        self._edit_hotkey_str: str = "Ctrl+\\"
        self._hotkey_vk: int = VK_OEM_5
        self._hotkey_ctrl: bool = True
        self._hotkey_alt: bool = False
        self._hotkey_shift: bool = False
        self._hotkey_win: bool = False
        self.edit_hotkey = edit_hotkey

    @property
    def is_active(self) -> bool:
        """Return True when the Win32 `WH_KEYBOARD_LL` hook is installed and not paused."""
        return bool(self._hhook) and not self.paused

    @property
    def edit_hotkey(self) -> str:
        return self._edit_hotkey_str

    @edit_hotkey.setter
    def edit_hotkey(self, value: str) -> None:
        self._edit_hotkey_str = (value or "Ctrl+\\").strip() or "Ctrl+\\"
        (
            self._hotkey_vk,
            self._hotkey_ctrl,
            self._hotkey_alt,
            self._hotkey_shift,
            self._hotkey_win,
        ) = parse_edit_hotkey(self._edit_hotkey_str)

    def start(self) -> bool:
        self._wanted_active = True
        if self._hhook:
            if not self._watchdog_timer.isActive():
                self._watchdog_timer.start()
            return True
        self._hook_proc_ref = HOOKPROC(self._low_level_proc)
        self._hhook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._hook_proc_ref, None, 0)
        self._last_key_seen_ts = time.monotonic()
        if self._hhook and not self._watchdog_timer.isActive():
            self._watchdog_timer.start()
        return bool(self._hhook)

    def reinstall(self) -> bool:
        """Atomically re-register `WH_KEYBOARD_LL` so sleep/wake, UAC desktop switches,
        or Windows `LowLevelHooksTimeout` drops heal automatically with zero downtime."""
        if not self._wanted_active:
            return False
        old_hook = self._hhook
        new_proc = HOOKPROC(self._low_level_proc)
        new_hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, new_proc, None, 0)
        if new_hook:
            self._hhook = new_hook
            self._hook_proc_ref = new_proc
            self._last_key_seen_ts = time.monotonic()
            if old_hook:
                try:
                    user32.UnhookWindowsHookEx(old_hook)
                except Exception:
                    pass
            return True
        return bool(self._hhook)

    def _check_hook_health(self) -> None:
        if not self._wanted_active:
            return
        if not self._hhook:
            self.start()
            return
        # If >150s elapsed without any low-level key callback (e.g. system resumed from sleep
        # or Windows silently unhooked due to timeout), perform an atomic zero-gap refresh.
        if time.monotonic() - self._last_key_seen_ts > 150.0:
            self.reinstall()

    def stop(self) -> None:
        self._wanted_active = False
        self._watchdog_timer.stop()
        if self._hhook:
            user32.UnhookWindowsHookEx(self._hhook)
            self._hhook = None
            self._hook_proc_ref = None

    def _low_level_proc(self, n_code: int, w_param: int, l_param: int) -> int:
        self._last_key_seen_ts = time.monotonic()
        if n_code >= 0 and not self.paused and w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
            kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents

            # Never intercept our own synthetic keystrokes (`SendInput`)
            if not (kb.flags & LLKHF_INJECTED):
                # Do not intercept while WordTeX popup itself is already open
                popup_open = self._is_popup_visible_cb() if self._is_popup_visible_cb else False
                if not popup_open:
                    vk = kb.vkCode
                    shift = _is_vk_down(VK_SHIFT)
                    ctrl = _is_vk_down(VK_CONTROL)
                    alt = _is_vk_down(VK_MENU)
                    win = _is_vk_down(VK_LWIN) or _is_vk_down(VK_RWIN)

                    # 1. Configurable Word shortcut (default `Ctrl + \`): New equation or Re-edit
                    if (
                        self._hotkey_vk
                        and vk == self._hotkey_vk
                        and ctrl == self._hotkey_ctrl
                        and alt == self._hotkey_alt
                        and shift == self._hotkey_shift
                        and win == self._hotkey_win
                    ):
                        if is_word_canvas_focused():
                            try:
                                user32.AllowSetForegroundWindow(os.getpid())
                            except Exception:
                                pass
                            self.edit_hotkey_triggered.emit()
                            return 1

                    # 2. Direct `\` trigger (bare backslash without Shift/Ctrl/Alt/Win)
                    if (
                        self.trigger_mode == "backslash"
                        and vk == VK_OEM_5
                        and not shift
                        and not ctrl
                        and not alt
                        and not win
                    ):
                        if is_word_canvas_focused():
                            try:
                                user32.AllowSetForegroundWindow(os.getpid())
                            except Exception:
                                pass
                            self.backslash_triggered.emit()
                            return 1

                    # 3. `$` trigger (`Shift + 4` without Ctrl/Alt/Win)
                    if (
                        self.trigger_mode == "dollar"
                        and vk == VK_4
                        and shift
                        and not ctrl
                        and not alt
                        and not win
                    ):
                        if is_word_canvas_focused():
                            try:
                                user32.AllowSetForegroundWindow(os.getpid())
                            except Exception:
                                pass
                            self.dollar_triggered.emit()
                            return 1

        return user32.CallNextHookEx(self._hhook, n_code, w_param, l_param)
