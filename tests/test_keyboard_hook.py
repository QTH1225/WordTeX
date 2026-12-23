"""Tests for `WordKeyboardHook` with every Win32 call replaced: no hook is installed and no key is
sent. Physical keys are fed straight into the hook callback."""

from __future__ import annotations

import ctypes
import sys
import threading
from types import SimpleNamespace

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

from wordtex import keyboard_hook as kh

_app = QApplication.instance() or QApplication(sys.argv)

WORD, POPUP, OTHER = 10, 20, 30
A, B = ord("A"), ord("B")


class Desk:
    """Fake desktop: foreground window, system key state, clock, and what each window received."""

    def __init__(self, monkeypatch):
        self.fg = WORD
        self.now = 100.0
        self.down = set()
        self.received = []  # (window, vk, is_up, shift held)
        self.on_send = None
        self.timers = 0
        self.timer_works = True
        self.send_fails = False
        self.popup_open = False
        self.signals = []

        def _set_timer(*_a):
            self.timers += self.timer_works
            return int(self.timer_works)

        def _kill_timer(*_a):
            self.timers -= 1

        monkeypatch.setattr(kh, "user32", SimpleNamespace(
            CallNextHookEx=lambda *_a: 0,
            AllowSetForegroundWindow=lambda _pid: 1,
            SetTimer=_set_timer,
            KillTimer=_kill_timer,
        ))
        monkeypatch.setattr(kh, "time", SimpleNamespace(monotonic=lambda: self.now))
        monkeypatch.setattr(kh, "_is_vk_down", self._is_down)
        monkeypatch.setattr(kh, "_foreground_window", lambda: self.fg)
        monkeypatch.setattr(kh, "_is_own_window", lambda h: h == POPUP)
        monkeypatch.setattr(kh, "is_word_canvas_focused", lambda: self.fg == WORD)
        monkeypatch.setattr(kh, "_send_key_events", self._send)
        self.hook = kh.WordKeyboardHook(is_popup_visible_cb=lambda: self.popup_open)
        for name in ("backslash_triggered", "dollar_triggered", "edit_hotkey_triggered"):
            getattr(self.hook, name).connect(lambda n=name: self.signals.append(n))

    def _is_down(self, vk):
        generic = {
            kh.VK_SHIFT: (kh.VK_LSHIFT, kh.VK_RSHIFT),
            kh.VK_CONTROL: (kh.VK_LCONTROL, kh.VK_RCONTROL),
            kh.VK_MENU: (kh.VK_LMENU, kh.VK_RMENU),
        }
        return any(k in self.down for k in generic.get(vk, (vk,)))

    def _deliver(self, vk, is_up):
        (self.down.discard if is_up else self.down.add)(vk)
        self.received.append((self.fg, vk, is_up, self._is_down(kh.VK_SHIFT)))

    def _send(self, events):
        if self.send_fails:
            return 0
        for ev in events:
            self._deliver(ev.vk, ev.is_up)
        if self.on_send:
            callback, self.on_send = self.on_send, None
            callback()
        return len(events)

    def key(self, vk, is_up=False, injected=False):
        """Press or release a physical key; return True if the hook swallowed it."""
        kb = kh.KBDLLHOOKSTRUCT(vkCode=vk, scanCode=1, flags=kh.LLKHF_INJECTED if injected else 0)
        swallowed = self.hook._low_level_proc(0, kh.WM_KEYUP if is_up else kh.WM_KEYDOWN, ctypes.addressof(kb))
        if not swallowed:
            self._deliver(vk, is_up)
        return bool(swallowed)

    def tap(self, vk):
        self.key(vk)
        self.key(vk, is_up=True)

    def handled(self):
        self.hook._dispatch_thread_message(kh.WM_APP_TRIGGER_HANDLED)

    def tick(self, seconds=0.0):
        self.now += seconds
        self.hook._dispatch_thread_message(kh.WM_TIMER)

    def typed(self, window):
        """Letters that arrived in `window`, upper case when Shift was down."""
        return "".join(
            chr(vk) if shift else chr(vk).lower()
            for win, vk, is_up, shift in self.received if win == window and not is_up and 65 <= vk <= 90
        )


@pytest.fixture
def desk(monkeypatch):
    return Desk(monkeypatch)


def test_trigger_matching(desk):
    assert not desk.key(A)
    assert desk.key(kh.VK_OEM_5) and desk.signals == ["backslash_triggered"]


@pytest.mark.parametrize("mode, mods, vk, signal", [
    ("backslash", [kh.VK_LCONTROL], kh.VK_OEM_5, "edit_hotkey_triggered"),
    ("hotkey", [kh.VK_LCONTROL], kh.VK_OEM_5, "edit_hotkey_triggered"),
    ("dollar", [kh.VK_LSHIFT], kh.VK_4, "dollar_triggered"),
    ("backslash", [kh.VK_LSHIFT], kh.VK_OEM_5, None),
    ("hotkey", [], kh.VK_OEM_5, None),
    ("dollar", [], kh.VK_4, None),
])
def test_trigger_modes(desk, mode, mods, vk, signal):
    desk.hook.trigger_mode = mode
    for mod in mods:
        desk.key(mod)
    assert desk.key(vk) is (signal is not None)
    assert desk.signals == ([signal] if signal else [])


@pytest.mark.parametrize("state", ["other_window", "paused", "popup_open", "injected"])
def test_trigger_key_stays_native_when_it_should(desk, state):
    if state == "other_window":
        desk.fg = OTHER
    desk.hook.paused = state == "paused"
    desk.popup_open = state == "popup_open"
    assert not desk.key(kh.VK_OEM_5, injected=state == "injected")
    assert desk.signals == []


def test_keys_typed_while_opening_reach_the_popup_in_order(desk):
    desk.tap(kh.VK_OEM_5)
    desk.tap(A)
    desk.key(kh.VK_LSHIFT)
    desk.tap(B)
    desk.key(kh.VK_LSHIFT, is_up=True)
    desk.tap(A)
    assert desk.typed(WORD) == ""
    desk.popup_open = True
    desk.handled()
    desk.tick(0.1)  # shown, but Word still has the focus: keep waiting
    assert desk.typed(WORD) == desk.typed(POPUP) == ""
    desk.fg = POPUP
    desk.tick(0.01)
    assert desk.typed(POPUP) == "aBa" and desk.typed(WORD) == ""
    assert desk.down == set() and desk.timers == 0
    assert not desk.key(A)  # back to normal


def test_popup_gets_time_to_take_focus_after_a_slow_start(desk):
    desk.tap(kh.VK_OEM_5)
    desk.tap(A)
    desk.now += kh.PENDING_TIMEOUT_S - 0.05
    desk.popup_open = True
    desk.handled()
    desk.tick(0.2)
    assert desk.typed(WORD) == ""
    desk.fg = POPUP
    desk.tick()
    assert desk.typed(POPUP) == "a"


def test_keys_arriving_during_replay_stay_behind_the_earlier_ones(desk):
    desk.tap(kh.VK_OEM_5)
    desk.tap(A)
    desk.fg, desk.popup_open = POPUP, True
    desk.on_send = lambda: desk.tap(B)
    desk.handled()
    assert desk.typed(POPUP) == "ab"


def test_slot_failure_gives_the_keys_back_to_word(desk):
    desk.tap(kh.VK_OEM_5)
    desk.tap(A)
    desk.handled()  # the slot raised: no popup, but `finally` reported back
    assert desk.typed(WORD) == "a" and desk.timers == 0


def test_timeout_releases_keys_and_blocks_a_second_trigger_until_the_ui_answers(desk):
    desk.tap(kh.VK_OEM_5)
    desk.tap(A)
    desk.tick(kh.PENDING_TIMEOUT_S - 0.01)
    assert desk.typed(WORD) == ""
    desk.tick(0.02)
    assert desk.typed(WORD) == "a" and desk.timers == 0
    desk.now += 0.5
    assert not desk.key(kh.VK_OEM_5)
    desk.key(kh.VK_OEM_5, is_up=True)
    desk.handled()
    assert desk.key(kh.VK_OEM_5)
    assert desk.signals == ["backslash_triggered"] * 2


def test_repeated_trigger_fires_once(desk):
    desk.key(kh.VK_OEM_5)
    for _ in range(5):
        desk.now += 0.05
        assert desk.key(kh.VK_OEM_5)
    desk.key(kh.VK_OEM_5, is_up=True)
    desk.tap(kh.VK_OEM_5)  # pressed again before the popup is there: typed into it, no second popup
    assert desk.signals == ["backslash_triggered"]
    desk.fg, desk.popup_open = POPUP, True
    desk.handled()
    assert [vk for win, vk, up, _s in desk.received if win == POPUP and not up] == [kh.VK_OEM_5]


def test_modifier_release_is_never_swallowed(desk):
    desk.key(kh.VK_LCONTROL)
    assert desk.key(kh.VK_OEM_5) and desk.signals == ["edit_hotkey_triggered"]
    assert not desk.key(kh.VK_LCONTROL, is_up=True)
    for mod in (kh.VK_LSHIFT, kh.VK_RCONTROL, kh.VK_LMENU):
        desk.key(mod)
        assert not desk.key(mod, is_up=True)
    desk.handled()
    assert desk.down == set()


def test_modifier_still_held_after_replay_is_down_for_the_system(desk):
    desk.tap(kh.VK_OEM_5)
    desk.key(kh.VK_LSHIFT)
    desk.tap(A)
    desk.fg, desk.popup_open = POPUP, True
    desk.handled()
    assert desk.typed(POPUP) == "A" and desk.down == {kh.VK_LSHIFT}
    desk.key(kh.VK_LSHIFT, is_up=True)
    assert desk.down == set()


def test_alt_and_win_shortcuts_are_not_held_back(desk):
    desk.tap(kh.VK_OEM_5)
    assert not desk.key(kh.VK_LMENU) and not desk.key(0x09)
    desk.key(0x09, is_up=True)
    desk.key(kh.VK_LMENU, is_up=True)
    assert not desk.key(kh.VK_LWIN) and not desk.key(ord("D"))


def test_other_applications_are_unaffected(desk):
    desk.tap(kh.VK_OEM_5)
    desk.tap(A)
    desk.fg = OTHER
    assert not desk.key(B)
    assert desk.typed(OTHER) == "b" and desk.typed(WORD) == ""
    assert not desk.hook._gate.active and desk.timers == 0


@pytest.mark.parametrize("fault", ["callback", "send", "timer"])
def test_errors_never_block_the_keyboard(desk, monkeypatch, fault):
    if fault == "timer":
        desk.timer_works = False
    desk.key(kh.VK_OEM_5)
    desk.key(kh.VK_OEM_5, is_up=True)
    if fault == "callback":
        monkeypatch.setattr(desk.hook._gate, "handle", lambda _ev: 1 / 0)
    elif fault == "send":
        desk.key(A)
        desk.send_fails = True
        desk.handled()
    assert not desk.key(B)
    assert not desk.key(B, is_up=True)
    assert not desk.hook._gate.active and desk.timers == 0


def test_popup_callback_error_counts_as_closed(monkeypatch):
    desk = Desk(monkeypatch)
    desk.hook._is_popup_visible_cb = lambda: 1 / 0
    assert desk.key(kh.VK_OEM_5)


# --- Keyboard layouts -------------------------------------------------------------------------

ALTGR = 0x600  # `VkKeyScanExW` state bits for Ctrl+Alt
VK_SZ = 0xDB  # German `ß` key


def _use_layout(monkeypatch, keys, unshifted=None, layout=0x04070407):
    """Pretend the foreground window uses `layout`, where `VkKeyScanExW` answers from `keys`."""
    lookups = []

    def _scan(ch, hkl):
        assert hkl == layout
        lookups.append(ch)
        return keys.get(ch, -1)

    monkeypatch.setattr(kh, "_CHAR_KEY_CACHE", {})
    kh.user32.GetWindowThreadProcessId = lambda _hwnd, _pid: 7
    kh.user32.GetKeyboardLayout = lambda _tid: layout
    kh.user32.VkKeyScanExW = _scan
    kh.user32.MapVirtualKeyExW = lambda vk, _kind, _hkl: (unshifted or {}).get(vk, 0)
    return lookups


def test_german_backslash_needs_altgr_and_the_caret_key_stays_native(desk, monkeypatch):
    lookups = _use_layout(monkeypatch, {"\\": ALTGR | VK_SZ})
    assert not desk.key(kh.VK_OEM_5)  # types `^` on a German keyboard
    desk.key(kh.VK_OEM_5, is_up=True)
    assert not desk.key(VK_SZ)
    desk.key(VK_SZ, is_up=True)
    desk.key(kh.VK_LCONTROL)
    desk.key(kh.VK_RMENU)
    assert desk.key(VK_SZ) and desk.signals == ["backslash_triggered"]
    assert lookups == ["\\"], "a layout must be resolved only once"


def test_french_dollar_key_is_plain_and_digit_four_stays_native(desk, monkeypatch):
    vk_dollar = 0xBA
    _use_layout(monkeypatch, {"$": vk_dollar}, layout=0x040C040C)
    desk.hook.trigger_mode = "dollar"
    desk.key(kh.VK_LSHIFT)
    assert not desk.key(kh.VK_4)  # types `4` on a French keyboard
    desk.key(kh.VK_4, is_up=True)
    desk.key(kh.VK_LSHIFT, is_up=True)
    assert desk.key(vk_dollar) and desk.signals == ["dollar_triggered"]


def test_usual_backslash_key_is_kept_when_a_layout_has_two(desk, monkeypatch):
    _use_layout(monkeypatch, {"\\": 0xE2}, unshifted={kh.VK_OEM_5: ord("\\")}, layout=0x04110411)
    assert desk.key(kh.VK_OEM_5) and desk.signals == ["backslash_triggered"]


@pytest.mark.parametrize("fault", ["no_layout", "no_such_key", "error"])
def test_unresolved_layout_falls_back_to_the_us_keys(desk, monkeypatch, fault):
    _use_layout(monkeypatch, {})
    if fault == "no_layout":
        kh.user32.GetKeyboardLayout = lambda _tid: 0
    elif fault == "error":
        kh.user32.VkKeyScanExW = lambda *_a: 1 / 0
    assert desk.key(kh.VK_OEM_5) and desk.signals == ["backslash_triggered"]


def test_real_layout_functions_accept_our_signatures():
    layout = kh.user32.GetKeyboardLayout(0)
    assert layout and kh.user32.VkKeyScanExW("a", layout) != 0
    kh.user32.MapVirtualKeyExW(kh.VK_OEM_5, kh.MAPVK_VK_TO_CHAR, layout)


@pytest.mark.parametrize("held, expected", [
    ((), [(kh.VK_LSHIFT, False), (kh.VK_4, False), (kh.VK_4, True), (kh.VK_LSHIFT, True)]),
    ((kh.VK_LSHIFT,), [(kh.VK_4, False), (kh.VK_4, True)]),
])
def test_literal_dollar_adds_only_the_missing_shift(desk, held, expected):
    desk.down.update(held)
    kh.send_synthetic_dollar_key()
    assert [(vk, up) for _w, vk, up, _s in desk.received] == expected
    assert desk.down == set(held)


def test_input_struct_has_the_size_sendinput_expects():
    assert ctypes.sizeof(kh.INPUT) == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)


def test_hook_runs_on_its_own_thread_and_ui_slots_do_not(monkeypatch):
    """Start / notify / reinstall / stop with a fake message queue."""
    queue, wake = [], threading.Condition()
    calls = []

    def _post(_tid, message, _w, _l):
        with wake:
            queue.append(message)
            wake.notify()
        return 1

    def _get(msg_ref, *_a):
        with wake:
            assert wake.wait_for(lambda: queue, timeout=5)
            msg_ref._obj.message = queue.pop(0)
        return int(msg_ref._obj.message != kh.WM_QUIT)

    def _install(*_a):
        calls.append(("install", threading.current_thread().name))
        return 100 + len(calls)

    monkeypatch.setattr(kh, "user32", SimpleNamespace(
        PeekMessageW=lambda *_a: 0,
        GetMessageW=_get,
        PostThreadMessageW=_post,
        SetWindowsHookExW=_install,
        UnhookWindowsHookEx=lambda h: calls.append(("remove", h)),
    ))
    hook = kh.WordKeyboardHook()
    slots = []
    hook.backslash_triggered.connect(lambda: slots.append(threading.current_thread()), Qt.QueuedConnection)
    handled = threading.Event()
    monkeypatch.setattr(hook._gate, "on_trigger_handled", handled.set)

    assert hook.start() and hook.is_active
    emitter = threading.Thread(target=hook.backslash_triggered.emit)
    emitter.start()
    emitter.join()
    assert slots == []
    _app.processEvents()
    assert slots == [threading.main_thread()]
    hook.notify_trigger_handled()
    assert handled.wait(5)
    assert hook.reinstall()
    hook.stop()
    assert not hook.is_active
    assert calls == [
        ("install", "WordTeXKeyboardHook"), ("install", "WordTeXKeyboardHook"), ("remove", 101), ("remove", 102),
    ]
