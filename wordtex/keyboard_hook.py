"""64-bit safe Windows Low-Level Keyboard Hook (`WH_KEYBOARD_LL`) scoped strictly
to Microsoft Word's document editing canvas (`_WwG`)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
import threading
import time
from typing import Callable, Dict, FrozenSet, List, NamedTuple, Optional, Set, Tuple

from PyQt5.QtCore import QObject, QTimer, pyqtSignal

from wordtex._focus_tracker import is_word_canvas_focused
from wordtex.config import split_hotkey_tokens
from wordtex.logger import get_logger

_log = get_logger("keyboard_hook")

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

WH_KEYBOARD_LL = 13
WM_QUIT = 0x0012
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_TIMER = 0x0113
WM_APP_REINSTALL = 0x8001
WM_APP_TRIGGER_HANDLED = 0x8002
LLKHF_EXTENDED = 0x00000001
LLKHF_INJECTED = 0x00000010

# Longest time keystrokes may be held back while the popup opens
PENDING_TIMEOUT_S = 1.5
# Minimum time the popup gets to take focus once the UI has shown it
FOCUS_GRACE_S = 0.4
# After that timeout, trigger keys stay native until the UI reports back (or this much time passes)
LATE_TRIGGER_LOCK_S = 5.0
# Longer than Windows' slowest auto-repeat delay (1 s): a later key-down is a new press
TRIGGER_REPEAT_WINDOW_S = 1.2
_TICK_MS = 15

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12         # Alt
VK_SPACE = 0x20
VK_4 = 0x34            # `4` / `$` key
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5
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
MAPVK_VK_TO_CHAR = 2
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002

_CTRL_VKS = frozenset((VK_LCONTROL, VK_RCONTROL))
_ALT_VKS = frozenset((VK_LMENU, VK_RMENU))
_MODIFIER_SCAN = {
    VK_LSHIFT: (0x2A, False),
    VK_RSHIFT: (0x36, False),
    VK_LCONTROL: (0x1D, False),
    VK_RCONTROL: (0x1D, True),
    VK_LMENU: (0x38, False),
    VK_RMENU: (0x38, True),
}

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
    # Padded to `sizeof(MOUSEINPUT)`; `SendInput` rejects any other `INPUT` size
    _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * (32 if ctypes.sizeof(ctypes.c_void_p) == 8 else 24))]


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
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.PeekMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT,
]
user32.PeekMessageW.restype = wintypes.BOOL
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL
user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
user32.SetTimer.restype = ctypes.c_size_t
user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
user32.KillTimer.restype = wintypes.BOOL
user32.GetKeyboardLayout.argtypes = [wintypes.DWORD]
user32.GetKeyboardLayout.restype = wintypes.HKL
user32.VkKeyScanExW.argtypes = [wintypes.WCHAR, wintypes.HKL]
user32.VkKeyScanExW.restype = ctypes.c_short
user32.MapVirtualKeyExW.argtypes = [wintypes.UINT, wintypes.UINT, wintypes.HKL]
user32.MapVirtualKeyExW.restype = wintypes.UINT


class KeyEvent(NamedTuple):
    vk: int
    scan: int
    extended: bool
    is_up: bool
    mods: FrozenSet[int] = frozenset()  # modifiers held when the key went down


def _is_vk_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def _send_key_events(events: List[KeyEvent]) -> int:
    """Inject `events` as one uninterrupted `SendInput` batch; return how many were accepted."""
    inputs = (INPUT * len(events))()
    for slot, ev in zip(inputs, events):
        flags = (KEYEVENTF_EXTENDEDKEY if ev.extended else 0) | (KEYEVENTF_KEYUP if ev.is_up else 0)
        slot.type = INPUT_KEYBOARD
        slot.u.ki = KEYBDINPUT(wVk=ev.vk, wScan=ev.scan, dwFlags=flags, time=0, dwExtraInfo=0)
    return int(user32.SendInput(len(events), inputs, ctypes.sizeof(INPUT)))


def _foreground_window() -> int:
    return int(user32.GetForegroundWindow() or 0)


def _is_own_window(hwnd: int) -> bool:
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return int(pid.value) == os.getpid()


class CharKey(NamedTuple):
    """The key that types a character, with the exact modifiers it needs (`Ctrl+Alt` is AltGr)."""

    vk: int
    shift: bool = False
    ctrl: bool = False
    alt: bool = False


# US layout, also used whenever the active layout cannot be resolved
_DEFAULT_CHAR_KEYS = {"\\": CharKey(VK_OEM_5), "$": CharKey(VK_4, shift=True)}
_DIRECT_TRIGGER_CHARS = {"backslash": "\\", "dollar": "$"}
_CHAR_KEY_CACHE: Dict[Tuple[int, str], CharKey] = {}


def _key_for_char(ch: str) -> CharKey:
    """Find the key typing `ch` in the foreground window's keyboard layout.

    Called from the hook callback: only a few in-memory lookups, and each layout is resolved once."""
    default = _DEFAULT_CHAR_KEYS[ch]
    try:
        tid = user32.GetWindowThreadProcessId(wintypes.HWND(_foreground_window()), None)
        layout = int(user32.GetKeyboardLayout(tid) or 0) if tid else 0
        if not layout:
            return default
        key = _CHAR_KEY_CACHE.get((layout, ch))
        if key is None:
            scan = int(user32.VkKeyScanExW(ch, layout))  # -1 when the layout cannot type `ch`
            vk, state = scan & 0xFF, (scan >> 8) & 0xFF
            # Plain, Shift, AltGr, and Shift+AltGr are the only states a user can type directly
            usable = scan != -1 and vk and state in (0, 1, 6, 7)
            # Some layouts have two such keys (Japanese): keep the usual one if it types `ch` unshifted
            if not default.shift and user32.MapVirtualKeyExW(default.vk, MAPVK_VK_TO_CHAR, layout) == ord(ch):
                usable = False
            key = CharKey(vk, bool(state & 1), bool(state & 2), bool(state & 4)) if usable else default
            _CHAR_KEY_CACHE[(layout, ch)] = key
        return key
    except Exception:
        return default


def _send_literal_char_key(ch: str) -> None:
    """Replay the physical keystroke for `ch` marked as injected (`LLKHF_INJECTED`), adding only the
    modifiers that are not held right now."""
    key = _key_for_char(ch)
    scan = {VK_OEM_5: 0x2B, VK_4: 0x05}.get(key.vk, 0)
    extra = [
        mod
        for needed, generic, mod in (
            (key.shift, VK_SHIFT, VK_LSHIFT),
            (key.ctrl, VK_CONTROL, VK_LCONTROL),
            (key.alt, VK_MENU, VK_RMENU),
        )
        if needed and not _is_vk_down(generic)
    ]
    _send_key_events([
        *(KeyEvent(mod, *_MODIFIER_SCAN[mod], False) for mod in extra),
        KeyEvent(key.vk, scan, False, False),
        KeyEvent(key.vk, scan, False, True),
        *(KeyEvent(mod, *_MODIFIER_SCAN[mod], True) for mod in reversed(extra)),
    ])


def send_synthetic_backslash_key() -> None:
    """Type `\\` as the keyboard would, so English mode outputs `\\` and Chinese IME naturally
    outputs `、` (顿号)."""
    _send_literal_char_key("\\")


def send_synthetic_dollar_key() -> None:
    """Type `$` as the keyboard would (Chinese IME may turn it into `￥`)."""
    _send_literal_char_key("$")


class _PendingInputGate:
    """Holds back what the user types between a trigger key and the popup being ready, then
    replays it in order to whichever window took focus.

    Used only on the hook thread, so it needs no locks. Key-ups of modifiers always reach the
    system, `Alt` / `Win` shortcuts are never held back, and other apps' input is left alone."""

    def __init__(self, is_popup_visible: Callable[[], bool]) -> None:
        self._is_popup_visible = is_popup_visible
        self.active = False
        self._timer_id = 0
        self._late_until = 0.0
        self._reset()

    def _reset(self) -> None:
        self._origin_hwnd = 0
        self._deadline = 0.0
        self._handled = False
        self._draining = False
        self._events: List[KeyEvent] = []
        self._down_vks: Set[int] = set()
        self._held_mods: Set[int] = set()
        self._withheld_mods: Set[int] = set()

    def is_locked_after_timeout(self) -> bool:
        return time.monotonic() < self._late_until

    def begin(self) -> None:
        self._reset()
        self._origin_hwnd = _foreground_window()
        self._deadline = time.monotonic() + PENDING_TIMEOUT_S
        self._held_mods = {vk for vk in _MODIFIER_SCAN if _is_vk_down(vk)}
        self._timer_id = int(user32.SetTimer(None, 0, _TICK_MS, None) or 0)
        # Without the timer nothing could end the wait, so never hold keys back in that case
        self.active = bool(self._timer_id)

    def _is_foreign_window(self, hwnd: int) -> bool:
        # No foreground window at all is a normal transient state while focus moves
        return bool(hwnd) and hwnd != self._origin_hwnd and not _is_own_window(hwnd)

    def handle(self, ev: KeyEvent) -> bool:
        """Return True when `ev` was taken over and must not reach the focused window."""
        if self._is_foreign_window(_foreground_window()):
            if not self._draining:
                self.finish(replay=False)
            return False

        if ev.vk in _MODIFIER_SCAN:
            if ev.is_up:
                self._held_mods.discard(ev.vk)
                self._withheld_mods.discard(ev.vk)
                return False
            if ev.vk in self._held_mods:
                return ev.vk in self._withheld_mods
            # Withhold the press: a lone Shift tap would toggle the Chinese IME inside Word.
            # A plain Alt goes through so Alt+Tab works; Ctrl+Alt is AltGr and types characters.
            passes = ev.vk in _ALT_VKS and not (self._held_mods & _CTRL_VKS)
            self._held_mods.add(ev.vk)
            if not passes:
                self._withheld_mods.add(ev.vk)
            return not passes

        if ev.is_up:
            if ev.vk not in self._down_vks:
                return False
            self._down_vks.discard(ev.vk)
            self._events.append(ev)
            return True

        if ev.vk in (VK_LWIN, VK_RWIN) or _is_vk_down(VK_LWIN) or _is_vk_down(VK_RWIN):
            return False
        if self._held_mods & _ALT_VKS and not self._held_mods & _CTRL_VKS:
            return False
        self._down_vks.add(ev.vk)
        self._events.append(ev._replace(mods=frozenset(self._held_mods)))
        return True

    def on_trigger_handled(self) -> None:
        self._late_until = 0.0
        if self.active and not self._handled:
            self._handled = True
            # The popup is shown but may not have focus yet, however long opening it took
            self._deadline = max(self._deadline, time.monotonic() + FOCUS_GRACE_S)
            self.tick()

    def tick(self) -> None:
        if not self.active or self._draining:
            return
        hwnd = _foreground_window()
        if self._is_foreign_window(hwnd):
            self.finish(replay=False)
        elif time.monotonic() >= self._deadline:
            if not self._handled:
                _log.warning("Popup did not open within %.1fs; releasing held keystrokes", PENDING_TIMEOUT_S)
            self.finish(replay=True)
        elif self._handled and hwnd:
            # Popup shown but not focused yet: wait, or the keys would land in Word
            if _is_own_window(hwnd) or not self._is_popup_visible():
                self.finish(replay=True)

    def finish(self, replay: bool) -> None:
        """Stop holding keys. `replay=False` discards them (the user moved to another app)."""
        if not self.active or self._draining:
            return
        self._draining = True
        if not self._handled:
            self._late_until = time.monotonic() + LATE_TRIGGER_LOCK_S
        try:
            if not replay:
                dropped = len(self._events)
                self._events = []
                if dropped:
                    _log.info("Discarded %d held key events after the user switched windows", dropped)
                return
            # Keys arriving while a batch is being injected are queued and sent in the next round
            while True:
                batch, self._events = self._events, []
                out = self._with_modifier_changes(batch)
                if out and _send_key_events(out) != len(out):
                    _log.warning("SendInput rejected part of the held keystrokes")
                    break
                if not self._events:
                    break
        finally:
            self.abort()

    def abort(self) -> None:
        """Drop all state immediately so that no later key can be held back."""
        self.active = False
        timer_id, self._timer_id = self._timer_id, 0
        self._reset()
        if timer_id:
            user32.KillTimer(None, timer_id)

    def _with_modifier_changes(self, batch: List[KeyEvent]) -> List[KeyEvent]:
        """Surround each key with the modifiers it was typed with, then restore those held now."""
        current = {vk for vk in _MODIFIER_SCAN if _is_vk_down(vk)}
        out: List[KeyEvent] = []

        def _switch_to(wanted) -> None:
            for vk, (scan, extended) in _MODIFIER_SCAN.items():
                if (vk in current) != (vk in wanted):
                    out.append(KeyEvent(vk, scan, extended, is_up=vk in current))
            current.clear()
            current.update(wanted)

        for ev in batch:
            if not ev.is_up:
                _switch_to(ev.mods)
            out.append(ev)
        _switch_to(self._held_mods)
        return out


class WordKeyboardHook(QObject):
    """Runs a `WH_KEYBOARD_LL` hook on its own message-loop thread and emits Qt signals when
    trigger keys are pressed inside Microsoft Word's document body.

    A dedicated thread keeps the callback fast even while the UI thread is busy with COM or lazy
    imports; otherwise Windows would time the hook out, leak keys into Word, and remove the hook.
    Receivers must connect with `Qt.QueuedConnection` and call `notify_trigger_handled()` when done."""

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
        self._thread: Optional[threading.Thread] = None
        self._thread_id: int = 0
        self._gate = _PendingInputGate(self._popup_visible)
        self._held_trigger_vk: int = 0
        self._held_trigger_ts: float = 0.0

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

    def _popup_visible(self) -> bool:
        try:
            return bool(self._is_popup_visible_cb()) if self._is_popup_visible_cb else False
        except Exception:
            return False  # e.g. the popup's C++ object is already deleted during shutdown

    def _post(self, message: int) -> bool:
        return bool(self._thread_id and user32.PostThreadMessageW(self._thread_id, message, 0, 0))

    def notify_trigger_handled(self) -> None:
        """Call from the UI once a trigger's slot has finished, even if it raised, so that
        keystrokes typed meanwhile are delivered to the popup (or back to Word if none opened)."""
        self._post(WM_APP_TRIGGER_HANDLED)

    def start(self) -> bool:
        self._wanted_active = True
        if self._thread is None or not self._thread.is_alive():
            ready = threading.Event()
            self._thread = threading.Thread(
                target=self._run_hook_thread, args=(ready,), name="WordTeXKeyboardHook", daemon=True
            )
            self._thread.start()
            ready.wait(3.0)
        elif not self._hhook:
            self._post(WM_APP_REINSTALL)
        if not self._watchdog_timer.isActive():
            self._watchdog_timer.start()
        return bool(self._hhook)

    def reinstall(self) -> bool:
        """Re-register `WH_KEYBOARD_LL` so sleep/wake, UAC desktop switches, or Windows
        `LowLevelHooksTimeout` drops heal automatically. Runs on the hook thread, new hook first."""
        if not self._wanted_active:
            return False
        return self._post(WM_APP_REINSTALL)

    def _install_hook(self) -> None:
        """Hook thread only: a low-level hook is served by the thread that installed it."""
        old_hook, old_proc = self._hhook, self._hook_proc_ref
        new_proc = HOOKPROC(self._low_level_proc)
        new_hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, new_proc, None, 0)
        if not new_hook:
            _log.warning("SetWindowsHookExW failed (error=%s)", kernel32.GetLastError())
            return
        self._hhook, self._hook_proc_ref = new_hook, new_proc
        self._last_key_seen_ts = time.monotonic()
        if old_hook:
            user32.UnhookWindowsHookEx(old_hook)
        del old_proc  # must stay alive until the old hook is gone

    def _run_hook_thread(self, ready: threading.Event) -> None:
        msg = wintypes.MSG()
        try:
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # creates the thread's message queue
            self._thread_id = int(kernel32.GetCurrentThreadId())
            self._install_hook()
            ready.set()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                try:
                    self._dispatch_thread_message(int(msg.message))
                except Exception:
                    _log.exception("Keyboard hook thread failed to process a message")
                    self._gate.abort()
        except Exception:
            _log.exception("Keyboard hook thread stopped unexpectedly")
        finally:
            self._thread_id = 0
            try:
                self._gate.finish(replay=True)
            except Exception:
                self._gate.abort()
            if self._hhook:
                user32.UnhookWindowsHookEx(self._hhook)
            self._hhook = None
            self._hook_proc_ref = None
            ready.set()

    def _dispatch_thread_message(self, message: int) -> None:
        if message == WM_TIMER:
            self._gate.tick()
        elif message == WM_APP_TRIGGER_HANDLED:
            self._gate.on_trigger_handled()
        elif message == WM_APP_REINSTALL:
            self._install_hook()

    def _check_hook_health(self) -> None:
        if not self._wanted_active:
            return
        if not self._hhook or self._thread is None or not self._thread.is_alive():
            self.start()
            return
        # If >150s elapsed without any low-level key callback (e.g. system resumed from sleep
        # or Windows silently unhooked due to timeout), perform an atomic zero-gap refresh.
        if time.monotonic() - self._last_key_seen_ts > 150.0:
            self.reinstall()

    def stop(self) -> None:
        self._wanted_active = False
        self._watchdog_timer.stop()
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive():
            self._post(WM_QUIT)
            thread.join(2.0)

    def _low_level_proc(self, n_code: int, w_param: int, l_param: int) -> int:
        self._last_key_seen_ts = time.monotonic()
        if n_code >= 0:
            try:
                if self._process_key(w_param, l_param):
                    return 1
            except Exception:
                # A failure here must never block the user's keyboard
                _log.exception("Keyboard hook callback failed")
                self._gate.abort()
        return user32.CallNextHookEx(self._hhook, n_code, w_param, l_param)

    def _process_key(self, w_param: int, l_param: int) -> bool:
        """Return True to swallow the key."""
        if w_param not in (WM_KEYDOWN, WM_SYSKEYDOWN, WM_KEYUP, WM_SYSKEYUP):
            return False
        kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
        # Never intercept synthetic keystrokes, including our own (`SendInput`)
        if kb.flags & LLKHF_INJECTED:
            return False
        vk = int(kb.vkCode)
        is_up = w_param in (WM_KEYUP, WM_SYSKEYUP)

        # Auto-repeat of a held trigger key must not type `\` or `$` into Word or the popup
        if vk == self._held_trigger_vk:
            now = time.monotonic()
            if not is_up and now - self._held_trigger_ts < TRIGGER_REPEAT_WINDOW_S:
                self._held_trigger_ts = now
                return True
            self._held_trigger_vk = 0
            if is_up:
                return False

        if self._gate.active:
            return self._gate.handle(KeyEvent(vk, int(kb.scanCode), bool(kb.flags & LLKHF_EXTENDED), is_up))

        if is_up or self.paused:
            return False
        signal = self._match_trigger(vk)
        if signal is None or self._popup_visible() or self._gate.is_locked_after_timeout():
            return False
        if not is_word_canvas_focused():
            return False
        try:
            user32.AllowSetForegroundWindow(os.getpid())
        except Exception:
            pass
        self._held_trigger_vk, self._held_trigger_ts = vk, time.monotonic()
        self._gate.begin()
        signal.emit()
        return True

    def _match_trigger(self, vk: int):
        is_hotkey_vk = bool(self._hotkey_vk) and vk == self._hotkey_vk
        trigger_char = _DIRECT_TRIGGER_CHARS.get(self.trigger_mode)
        direct = _key_for_char(trigger_char) if trigger_char else None
        is_direct_vk = direct is not None and vk == direct.vk
        if not is_hotkey_vk and not is_direct_vk:
            return None
        shift = _is_vk_down(VK_SHIFT)
        ctrl = _is_vk_down(VK_CONTROL)
        alt = _is_vk_down(VK_MENU)
        win = _is_vk_down(VK_LWIN) or _is_vk_down(VK_RWIN)

        # 1. Configurable Word shortcut (default `Ctrl + \`): New equation or Re-edit
        if is_hotkey_vk and (ctrl, alt, shift, win) == (
            self._hotkey_ctrl, self._hotkey_alt, self._hotkey_shift, self._hotkey_win
        ):
            return self.edit_hotkey_triggered
        # 2. Direct `\` or `$` trigger, only with exactly the modifiers that type it (US: none / Shift)
        if not is_direct_vk or win or (shift, ctrl, alt) != (direct.shift, direct.ctrl, direct.alt):
            return None
        return self.backslash_triggered if trigger_char == "\\" else self.dollar_triggered
