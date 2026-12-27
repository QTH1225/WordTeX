"""X11 shortcuts scoped to the active document window. Never grab keys on the root."""

from __future__ import annotations

import re
from dataclasses import dataclass

from PyQt5.QtCore import QObject, QSocketNotifier, pyqtSignal
from Xlib import XK, X, display, error
from Xlib.ext import xtest

from wordtex.config import WordTeXConfig, split_hotkey_tokens
from wordtex.logger import get_logger

_log = get_logger("linux_x11")
_DOCUMENT = re.compile(r"\.(?:docx?|docm|odt|rtf|dotx?|wps|wpt)(?=$|[\s*—–-])", re.IGNORECASE)
_MODS = {"Ctrl": X.ControlMask, "Alt": X.Mod1Mask, "Shift": X.ShiftMask, "Win": X.Mod4Mask}


def identify_editor(wm_class: tuple[str, str], title: str) -> str | None:
    names = {name.lower() for name in wm_class}
    title = title.lower().strip()
    if "libreoffice-writer" in names or ("libreoffice" in names and title.endswith("libreoffice writer")):
        return "libreoffice"
    if names & {"onlyoffice", "desktopeditors", "onlyoffice-desktopeditors", "org.onlyoffice.desktopeditors"}:
        if _DOCUMENT.search(title) or re.match(r"^(?:document|文档)\s*\d+\b", title):
            return "onlyoffice"
    if names & {"wps", "wps-office", "wpsoffice", "wps-office-wps", "wpswriter", "cn.wps.wps-office"}:
        if _DOCUMENT.search(title) or re.match(r"^(?:新建文档|文字文稿|文档|document)\s*\d+", title):
            return "wps"
    return None


@dataclass(frozen=True)
class Target:
    xid: int
    host: str
    title: str  # tabs in ONLYOFFICE and WPS can share the same XID


class OfficeShortcuts(QObject):
    triggered = pyqtSignal(object, str)

    def __init__(self, config: WordTeXConfig):
        super().__init__()
        self.dpy = display.Display()
        self.root = self.dpy.screen().root
        self.active = self.dpy.intern_atom("_NET_ACTIVE_WINDOW")
        self.name = self.dpy.intern_atom("_NET_WM_NAME")
        self.has_xtest = self.dpy.has_extension("XTEST")
        self.window = None
        self.bindings = {}
        self.paused = False
        self.root.change_attributes(event_mask=X.PropertyChangeMask)
        self.notifier = QSocketNotifier(self.dpy.fileno(), QSocketNotifier.Read, self)
        self.notifier.activated.connect(self._drain)
        self.configure(config, False)

    def configure(self, config: WordTeXConfig, paused: bool):
        self.paused = paused
        self.config = config
        self._refresh()

    def _key(self, symbol: str) -> tuple[int, int]:
        # Resolve the actual Shift level of '$' and backslash on the current layout.
        lower = symbol.lower()
        sym = ord(lower) if len(lower) == 1 else XK.string_to_keysym(symbol)
        if not sym:
            return 0, 0
        for code, level in self.dpy.keysym_to_keycodes(sym):
            if level in (0, 1):
                return code, X.ShiftMask if level else 0
        return 0, 0

    def _shortcuts(self):
        mode = self.config.trigger_mode
        if mode in ("backslash", "dollar"):
            yield self._key("\\" if mode == "backslash" else "$"), mode
        mods, key = split_hotkey_tokens(self.config.edit_hotkey)
        code, mask = self._key(key)
        for mod in mods:
            mask |= _MODS[mod]
        if mods:
            yield (code, mask), "hotkey"

    def _active_window(self):
        prop = self.root.get_full_property(self.active, X.AnyPropertyType)
        if prop and len(prop.value) and prop.value[0]:
            return self.dpy.create_resource_object("window", prop.value[0])
        return None

    def current_target(self) -> Target | None:
        try:
            win = self._active_window()
            if win is None or win.get_wm_transient_for():
                return None
            title = win.get_full_text_property(self.name) or win.get_wm_name() or ""
            if isinstance(title, bytes):
                title = title.decode(errors="replace")
            host = identify_editor(win.get_wm_class() or (), title)
            if host:
                return Target(win.id, host, title)
        except (error.XError, UnicodeError):
            pass  # the window may already have closed
        return None

    @staticmethod
    def _on_error(exc, request):
        if not isinstance(exc, error.BadWindow):
            _log.warning("X11 shortcut unavailable: %s", exc)
        return True

    def _refresh(self):
        if self.window is not None:
            self.window.ungrab_key(X.AnyKey, X.AnyModifier, onerror=self._on_error)
            self.window.change_attributes(event_mask=0, onerror=self._on_error)
        self.bindings.clear()
        self.window = None if self.paused else self._active_window()
        if self.window is not None:
            # Also watch title changes when the editor switches tabs.
            self.window.change_attributes(event_mask=X.PropertyChangeMask, onerror=self._on_error)
            target = self.current_target()
            if target and target.xid == self.window.id:
                for (code, mask), mode in self._shortcuts():
                    if not code:
                        continue
                    for lock in (0, X.LockMask, X.Mod2Mask, X.Mod2Mask | X.LockMask):
                        self.window.grab_key(
                            code, mask | lock, False, X.GrabModeAsync, X.GrabModeSync, onerror=self._on_error
                        )
                        self.bindings[code, mask | lock] = mode
        self.dpy.flush()

    def _drain(self):
        while self.dpy.pending_events():
            event = self.dpy.next_event()
            if event.type == X.PropertyNotify and event.atom in (self.active, self.name):
                self._refresh()
            elif event.type == X.MappingNotify:
                self.dpy.refresh_keyboard_mapping(event)
                self._refresh()
            elif event.type == X.KeyPress:
                mode = self.bindings.get((event.detail, event.state & 0xFF))
                target = self.current_target()
                if not mode or not target or target.xid != event.window.id:
                    self.dpy.allow_events(X.ReplayKeyboard, event.time)
                else:
                    self.dpy.ungrab_keyboard(event.time)
                    self.dpy.flush()
                    self.triggered.emit(target, mode)
                self.dpy.flush()

    def paste(self, target: Target) -> bool:
        """Only send Ctrl+V after the window manager returned focus to the original tab."""
        if not self.has_xtest or self.current_target() != target:
            return False
        try:
            focus = self.dpy.get_input_focus().focus
            while hasattr(focus, "id") and focus.id != target.xid:
                focus = focus.query_tree().parent
            if getattr(focus, "id", None) != target.xid:
                return False
            if self.root.query_pointer().mask & (X.ShiftMask | X.ControlMask | X.Mod1Mask | X.Mod4Mask):
                return False
            ctrl = self.dpy.keysym_to_keycode(XK.XK_Control_L)
            v, shift = self._key("v")
            if not ctrl or not v or shift:
                return False
            for action, code in (
                (X.KeyPress, ctrl),
                (X.KeyPress, v),
                (X.KeyRelease, v),
                (X.KeyRelease, ctrl),
            ):
                # WPS duplicates a paste if the whole chord has one X timestamp.
                xtest.fake_input(self.dpy, action, code, time=8)
            self.dpy.flush()
            return True
        except error.XError:
            return False

    def close(self):
        self.notifier.setEnabled(False)
        self.dpy.close()
