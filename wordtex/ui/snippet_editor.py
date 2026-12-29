"""LaTeX code editor widget with automatic English IME mode switching, nested VS Code-style
`$1` / `$2` / `$0` snippet tabstop navigation, structural LaTeX `{}` / matrix cell Tab jumping,
brace auto-pairing, and backslash token detection."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import re
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from PyQt5.QtCore import QEvent, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QFocusEvent,
    QFontMetricsF,
    QGuiApplication,
    QKeyEvent,
    QKeySequence,
    QPainter,
    QPaintEvent,
    QPen,
)
from PyQt5.QtWidgets import QLineEdit, QWidget

from wordtex.ui.win11_dwm import make_code_font

try:
    user32 = ctypes.windll.user32
    imm32 = ctypes.windll.imm32
except Exception:
    user32 = None
    imm32 = None

WM_IME_CONTROL = 0x0283
IMC_GETCONVERSIONMODE = 0x0001
IMC_SETCONVERSIONMODE = 0x0002
IMC_SETOPENSTATUS = 0x0006
IME_CMODE_ALPHANUMERIC = 0x0000

if user32 is not None:
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = wintypes.LPARAM

if imm32 is not None:
    imm32.ImmGetContext.argtypes = [wintypes.HWND]
    imm32.ImmGetContext.restype = ctypes.c_void_p
    imm32.ImmSetOpenStatus.argtypes = [ctypes.c_void_p, wintypes.BOOL]
    imm32.ImmSetOpenStatus.restype = wintypes.BOOL
    imm32.ImmSetConversionStatus.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
    imm32.ImmSetConversionStatus.restype = wintypes.BOOL
    imm32.ImmReleaseContext.argtypes = [wintypes.HWND, ctypes.c_void_p]
    imm32.ImmReleaseContext.restype = wintypes.BOOL
    imm32.ImmGetDefaultIMEWnd.argtypes = [wintypes.HWND]
    imm32.ImmGetDefaultIMEWnd.restype = wintypes.HWND


def switch_ime_to_english_mode(hwnd: int) -> None:
    """Switch the user's CURRENT active input method (e.g. WeChat IME 微信输入法,
    Microsoft Pinyin, Sogou, Rime) into its native English mode (`中` -> `英`)
    WITHOUT adding or switching Windows keyboard layouts (`ENG US`)."""
    if not hwnd or imm32 is None:
        return

    try:
        ime_wnd = imm32.ImmGetDefaultIMEWnd(wintypes.HWND(hwnd))
        if ime_wnd and user32 is not None:
            user32.SendMessageW(wintypes.HWND(ime_wnd), WM_IME_CONTROL, IMC_SETCONVERSIONMODE, IME_CMODE_ALPHANUMERIC)
            user32.SendMessageW(wintypes.HWND(ime_wnd), WM_IME_CONTROL, IMC_SETOPENSTATUS, 0)
    except Exception:
        pass

    try:
        himc = imm32.ImmGetContext(wintypes.HWND(hwnd))
        if himc:
            imm32.ImmSetConversionStatus(himc, IME_CMODE_ALPHANUMERIC, 0)
            imm32.ImmSetOpenStatus(himc, False)
            imm32.ImmReleaseContext(wintypes.HWND(hwnd), himc)
    except Exception:
        pass


# Alias kept for internal callers
force_english_input_for_hwnd = switch_ime_to_english_mode


@dataclass
class TabStopAnchor:
    index: int                   # 1, 2, ..., or 0 for final exit position
    pos: int                     # Character index in editor text
    length: int = 0              # Optional default text selection length (`${1:cc}` -> length=2)
    is_final_exit: bool = False  # True ONLY for the outermost final `$0` exit stop


def parse_snippet_template(snippet: str) -> Tuple[str, List[TabStopAnchor]]:
    """Parse a VS Code snippet template like `\\frac{$1}{$2}$0` or
    `\\begin{array}{${1:cc}} ...` into `(clean_text, ordered_tabstops)`."""
    out_chars: List[str] = []
    stops: List[TabStopAnchor] = []
    i = 0
    while i < len(snippet):
        if snippet[i] == "$" and not _is_char_escaped(snippet, i) and i + 1 < len(snippet):
            if snippet[i + 1].isdigit():
                j = i + 1
                while j < len(snippet) and snippet[j].isdigit():
                    j += 1
                num = int(snippet[i + 1 : j])
                stops.append(TabStopAnchor(index=num, pos=len(out_chars), length=0))
                i = j
                continue
            if snippet[i + 1] == "{":
                m = re.match(r"\$\{(\d+)(?::([^{}]*))?\}", snippet[i:])
                if m:
                    num = int(m.group(1))
                    default_val = m.group(2) or ""
                    start_pos = len(out_chars)
                    out_chars.extend(default_val)
                    stops.append(TabStopAnchor(index=num, pos=start_pos, length=len(default_val)))
                    i += m.end()
                    continue
        out_chars.append(snippet[i])
        i += 1

    nonzero = sorted([s for s in stops if s.index != 0], key=lambda s: s.index)
    zeros = [s for s in stops if s.index == 0]
    if not zeros and nonzero:
        zeros = [TabStopAnchor(index=0, pos=len(out_chars), length=0, is_final_exit=True)]
    elif zeros:
        zeros[-1].is_final_exit = True
    return "".join(out_chars), nonzero + zeros


# `\ref` / `\eqref` plus an equation number, whose brackets, `-` and `.` end every other command
_XREF_TOKEN_RE = re.compile(r"(?<!\\)\\(?:eq)?ref(?:[(\[][0-9A-Za-z.\-]*[)\]]?|\d[0-9A-Za-z.\-]*)$", re.IGNORECASE)


def _is_char_escaped(txt: str, pos: int) -> bool:
    """Return True if `txt[pos]` is preceded by an odd number of backslashes."""
    bs = 0
    k = pos - 1
    while k >= 0 and txt[k] == "\\":
        bs += 1
        k -= 1
    return (bs % 2) == 1


def _parse_group_spans(txt: str) -> List[Tuple[int, int, str, str]]:
    """Return all matched unescaped `(...)`, `[...]`, `{...}` spans `(open_idx, close_idx, o_ch, c_ch)`."""
    pairs = {"{": "}", "[": "]", "(": ")"}
    closing = {"}": "{", "]": "[", ")": "("}
    stack: List[Tuple[int, str]] = []
    spans: List[Tuple[int, int, str, str]] = []
    for idx, ch in enumerate(txt):
        if ch in pairs and not _is_char_escaped(txt, idx):
            stack.append((idx, ch))
        elif ch in closing and not _is_char_escaped(txt, idx):
            want_open = closing[ch]
            for s_i in range(len(stack) - 1, -1, -1):
                if stack[s_i][1] == want_open:
                    o_idx, o_ch = stack[s_i]
                    del stack[s_i:]
                    spans.append((o_idx, idx, o_ch, ch))
                    break
    spans.sort(key=lambda sp: (sp[1] - sp[0], sp[0]))
    return spans


def find_matched_bracket_pair(txt: str, cursor_pos: int) -> Optional[Tuple[int, int]]:
    """Find the `(open_idx, close_idx)` bracket pair (`{...}`, `[...]`, `(...)`) adjacent to
    or innermost-enclosing `cursor_pos`."""
    if not txt:
        return None
    spans = _parse_group_spans(txt)
    if not spans:
        return None

    # 1. Immediately adjacent bracket (left of cursor `cursor_pos - 1` or under cursor `cursor_pos`)
    for probe in (cursor_pos - 1, cursor_pos):
        if 0 <= probe < len(txt) and txt[probe] in "{}[]()" and not _is_char_escaped(txt, probe):
            for o_idx, c_idx, _och, _cch in spans:
                if o_idx == probe or c_idx == probe:
                    return (o_idx, c_idx)

    # 2. Innermost enclosing group around cursor
    for o_idx, c_idx, _och, _cch in spans:
        if o_idx < cursor_pos <= c_idx:
            return (o_idx, c_idx)
    return None


_MATRIX_CELL_TOKEN_RE = re.compile(
    r"^(?:[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?|[A-Za-z][A-Za-z0-9_]*)$"
)
# Without tab delimiters, require numeric or clear math-variable cells so short equal-word prose
# like "hello world\nfoo bar" is never wrapped into a matrix on paste.
_STRICT_MATH_CELL_RE = re.compile(
    r"^(?:[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?|[A-Za-z]\d*|[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+)$"
)


def format_tabular_clipboard_as_bmatrix(clip_text: str) -> Optional[str]:
    """If `clip_text` is a 2D tab-separated or whitespace-aligned number/variable grid
    copied from Excel, MATLAB, NumPy, or a paper table, convert it automatically into
    `\\begin{bmatrix} ... \\end{bmatrix}`; return `None` for ordinary text or LaTeX."""
    raw = (clip_text or "").strip("\r\n")
    if not raw or "\\" in raw or "$" in raw or "{" in raw or "}" in raw:
        return None

    lines = [ln.rstrip("\r\n") for ln in raw.splitlines() if ln.strip()]
    if not lines:
        return None

    has_tabs = any("\t" in ln for ln in lines)
    if len(lines) == 1 and not has_tabs:
        return None

    parsed_rows: List[List[str]] = []
    expected_cols = -1
    for ln in lines:
        # Strip optional outer MATLAB/Python brackets `[1 2; 3 4]` row wrappers without dropping trailing `\t`
        clean_ln = ln.strip(" ")
        if clean_ln.startswith("[") and clean_ln.endswith("]"):
            clean_ln = clean_ln[1:-1]
        if "\t" in clean_ln:
            # Preserve interior and trailing empty cells in sparse Excel/TSV matrices
            cells = [c.strip() for c in clean_ln.split("\t")]
            if not any(cells):
                return None
        elif "," in clean_ln:
            cells = [c.strip() for c in clean_ln.split(",") if c.strip() != ""]
        else:
            cells = [c.strip() for c in clean_ln.split() if c.strip() != ""]

        if not cells:
            return None
        if expected_cols < 0:
            expected_cols = len(cells)
        elif len(cells) != expected_cols:
            return None

        if not all((c == "" if has_tabs else False) or _MATRIX_CELL_TOKEN_RE.match(c) for c in cells):
            return None
        parsed_rows.append(cells)

    if len(parsed_rows) == 1 and expected_cols < 2:
        return None
    if len(parsed_rows) >= 2 and expected_cols < 1:
        return None
    # Avoid turning two plain words on two lines into a 2x1 matrix unless numeric or tab-separated
    if expected_cols == 1 and not has_tabs:
        if not all(re.match(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)", r[0]) for r in parsed_rows):
            return None
    if not has_tabs:
        if not all(_STRICT_MATH_CELL_RE.match(c) for r in parsed_rows for c in r):
            return None

    row_strs = [" & ".join(r) for r in parsed_rows]
    body = r" \\ ".join(row_strs)
    return rf"\begin{{bmatrix}} {body} \end{{bmatrix}}"


def normalize_pasted_latex(clip_text: str) -> str:
    """Clean pasted text: convert tabular Excel/MATLAB grids to `\\begin{bmatrix}`,
    or strip outer `$$...$$` / `$...$` / `\\[...\\]` / `\\(...\\)` wrappers and collapse newlines."""
    mat = format_tabular_clipboard_as_bmatrix(clip_text)
    if mat is not None:
        return mat
    s = (clip_text or "").strip()
    if len(s) >= 4 and s.startswith("$$") and s.endswith("$$"):
        s = s[2:-2].strip()
    elif len(s) >= 4 and (
        (s.startswith(r"\[") and s.endswith(r"\]"))
        or (s.startswith(r"\(") and s.endswith(r"\)"))
    ):
        s = s[2:-2].strip()
    elif len(s) >= 2 and s.startswith("$") and s.endswith("$") and s.count("$") == 2:
        s = s[1:-1].strip()
    if "\n" in s or "\r" in s:
        s = re.sub(r"\s*[\r\n]+\s*", " ", s).strip()
    return s


def _compute_edit_interval(old_text: str, new_text: str, cursor_after: int) -> Tuple[int, int, int]:
    """Compute `(change_start, old_change_end, delta)` between `old_text` and `new_text`
    anchored cleanly around `cursor_after`."""
    delta = len(new_text) - len(old_text)
    max_pref = min(len(old_text), len(new_text), max(0, cursor_after - max(0, delta)))
    p = 0
    while p < max_pref and old_text[p] == new_text[p]:
        p += 1

    old_rem = len(old_text) - p
    new_rem = len(new_text) - max(p, cursor_after)
    max_suf = min(old_rem, max(0, new_rem))
    s = 0
    while s < max_suf and old_text[len(old_text) - 1 - s] == new_text[len(new_text) - 1 - s]:
        s += 1

    old_end = len(old_text) - s
    return p, old_end, delta


def _python_index(text: str, qt_pos: int) -> int:
    """Convert Qt's UTF-16 position to the code point index used by snippets and regexes."""
    if qt_pos <= 0 or text.isascii():
        return qt_pos
    prefix = text.encode("utf-16-le", "surrogatepass")[:qt_pos * 2]
    return len(prefix.decode("utf-16-le", "surrogatepass"))


def _qt_position(text: str, index: int) -> int:
    if text.isascii():
        return index
    return len(text[:index].encode("utf-16-le", "surrogatepass")) // 2


class SnippetLineEdit(QLineEdit):
    """Single-line LaTeX code input supporting nested VS Code autocomplete & structural Tab navigation."""

    submit_requested = pyqtSignal(str)              # mode: "inline" | "display" | "numbered"
    cancel_requested = pyqtSignal()
    literal_backslash_requested = pyqtSignal()      # Double `\` escape hatch
    literal_dollar_requested = pyqtSignal()         # Double `$` escape hatch (`$` trigger mode)
    tabstop_status_changed = pyqtSignal(str)        # e.g. "Tab 下一空位 (1/2)"
    backslash_query_changed = pyqtSignal(str, int)  # (token e.g. `\fr`, start_char_index)

    def __init__(self, parent: QWidget | None = None, auto_pair_braces: bool = True) -> None:
        super().__init__(parent)
        self.auto_pair_braces = auto_pair_braces
        self._opened_with_backslash = False
        self._untouched_since_open = False

        self._tabstops: List[TabStopAnchor] = []
        self._active_stop_idx: int = -1
        self._prev_text: str = ""
        self._internal_change: bool = False
        self._redo_was_available: bool = False
        self._last_query_state: Optional[Tuple[str, int]] = None

        self._history: List[str] = []
        self._history_idx: int = -1
        self._history_draft: str = ""
        self._brace_highlight_color: QColor = QColor("#2563EB")

        self.setFont(make_code_font(15, bold=False))
        self.setInputMethodHints(Qt.ImhNoAutoUppercase | Qt.ImhNoPredictiveText)

        self.textEdited.connect(self._on_user_text_edited)
        self.cursorPositionChanged.connect(self._on_cursor_moved)
        self.textChanged.connect(lambda _t: self.update())

    def cursor_index(self) -> int:
        """Cursor position in Python string indices, like get_active_backslash_token()."""
        return _python_index(self.text(), self.cursorPosition())

    def _set_cursor_index(self, index: int) -> None:
        self.setCursorPosition(_qt_position(self.text(), index))

    def _select_range(self, start: int, length: int) -> None:
        text = self.text()
        qt_start = _qt_position(text, start)
        self.setSelection(qt_start, _qt_position(text, start + length) - qt_start)

    def set_brace_highlight_color(self, hex_color: str) -> None:
        col = QColor(hex_color)
        if col.isValid():
            self._brace_highlight_color = col
            self.update()

    def matched_bracket_pair(self) -> Optional[Tuple[int, int]]:
        return find_matched_bracket_pair(self.text(), self.cursor_index())

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self.hasSelectedText():
            return
        pair = self.matched_bracket_pair()
        if pair is None:
            return
        txt = self.text()
        cpos = self.cursor_index()
        cr = self.cursorRect()
        caret_x = float(cr.center().x())
        fm = QFontMetricsF(self.font())
        bounds = QRectF(self.contentsRect())

        fill = QColor(self._brace_highlight_color)
        fill.setAlpha(32)
        stroke = QColor(self._brace_highlight_color)
        stroke.setAlpha(155)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setClipRect(bounds)
        pen = QPen(stroke, 1.15)
        painter.setPen(pen)
        painter.setBrush(fill)

        box_top = max(bounds.top() + 1.0, float(cr.top()) + 1.0)
        box_h = max(12.0, min(bounds.height() - 2.0, float(cr.height()) - 2.0))

        for idx in pair:
            if idx < 0 or idx >= len(txt):
                continue
            if idx >= cpos:
                x_pos = caret_x + fm.horizontalAdvance(txt[cpos:idx])
            else:
                x_pos = caret_x - fm.horizontalAdvance(txt[idx:cpos])
            ch_w = max(6.0, fm.horizontalAdvance(txt[idx]))
            r = QRectF(x_pos - 0.5, box_top, ch_w + 1.0, box_h)
            if r.right() >= bounds.left() and r.left() <= bounds.right():
                painter.drawRoundedRect(r, 2.5, 2.5)
        painter.end()

    def _disable_win32_ime(self) -> None:
        top = self.window()
        if top is not None:
            try:
                force_english_input_for_hwnd(int(top.winId()))
            except Exception:
                pass

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        self._disable_win32_ime()
        QTimer.singleShot(10, self._disable_win32_ime)
        QTimer.singleShot(45, self._disable_win32_ime)

    def reset_for_session(
        self,
        initial_text: str = "",
        opened_via_backslash: bool = False,
        select_all: bool = False,
        opened_via_dollar: bool = False,
    ) -> None:
        self._internal_change = True
        self._tabstops.clear()
        self._active_stop_idx = -1
        self._history_idx = -1
        self._history_draft = initial_text
        # `setText` deliberately drops the undo stack here: undo must never reach a previous session.
        self.setText(initial_text)
        self._prev_text = initial_text
        self._redo_was_available = False
        self._last_query_state = None
        self._opened_with_backslash = opened_via_backslash
        self._untouched_since_open = (opened_via_backslash and initial_text == "\\") or (
            opened_via_dollar and not initial_text
        )
        if select_all and initial_text:
            self.selectAll()
        else:
            self._set_cursor_index(len(initial_text))
        self._internal_change = False
        self._disable_win32_ime()
        self._emit_tabstop_hint()
        self._update_backslash_query()

    def _separate_undo_step(self) -> None:
        """Close the current undo group. `QLineEdit` only does so when the cursor moves,
        so nudge it one character and back (callers hold `_internal_change`)."""
        if not self.text():
            return
        pos = self.cursor_index()
        self._set_cursor_index(pos - 1 if pos > 0 else 1)
        self._set_cursor_index(pos)

    def _replace_range(self, start: int, end: int, replacement: str) -> None:
        """Replace `[start:end]` as one undoable step (`setText` would wipe the undo stack).
        Callers hold `_internal_change` and reposition the cursor / tabstops afterwards."""
        self._set_cursor_index(end)
        self._separate_undo_step()
        if end > start:
            self._select_range(start, end - start)
        self.insert(replacement)
        self._separate_undo_step()
        self._prev_text = self.text()
        self._redo_was_available = self.isRedoAvailable()

    def has_active_tabstops(self) -> bool:
        return 0 <= self._active_stop_idx < len(self._tabstops)

    def can_tab_navigate(self) -> bool:
        """Return True if pressing Tab would jump to an active tabstop or structural LaTeX `{}` / cell."""
        if self._tabstops and (self._active_stop_idx + 1 < len(self._tabstops)):
            return True
        return self._find_structural_jump_target(forward=True) is not None

    def clear_tabstops(self) -> None:
        self._tabstops.clear()
        self._active_stop_idx = -1
        self._emit_tabstop_hint()

    def set_history(self, items: Sequence[str]) -> None:
        self._history = [str(x).strip() for x in items if str(x).strip()]
        self._history_idx = -1

    def navigate_history(self, older: bool = True) -> bool:
        """Cycle through recent submitted formulas (`older=True` for `↑`, `False` for `↓`),
        preserving the user's unsaved current input draft at index `-1`."""
        if not self._history:
            return False
        if older:
            if self._history_idx == -1:
                self._history_draft = self.text()
            nxt = self._history_idx + 1
            if nxt >= len(self._history):
                return True
            self._history_idx = nxt
            chosen = self._history[nxt]
        else:
            if self._history_idx < 0:
                return False
            nxt = self._history_idx - 1
            self._history_idx = nxt
            chosen = self._history_draft if nxt < 0 else self._history[nxt]

        self._internal_change = True
        self._untouched_since_open = False
        self._tabstops.clear()
        self._active_stop_idx = -1
        self._replace_range(0, len(self.text()), chosen)
        self._set_cursor_index(len(chosen))
        self._internal_change = False
        self._emit_tabstop_hint()
        self._clear_backslash_query()
        return True

    def paste(self) -> None:
        clip = QGuiApplication.clipboard()
        raw = clip.text() if clip is not None else ""
        if raw:
            cleaned = normalize_pasted_latex(raw)
            if cleaned != raw:
                self.insert(cleaned)
                return
        super().paste()

    def apply_completion_snippet(self, token_start: int, token_end: int, snippet: str) -> None:
        """Replace `[token_start:token_end]` with parsed `snippet`, preserving outer
        snippet placeholders cleanly when autocompleting inside `$1` / `$2`."""
        clean_ins, local_stops = parse_snippet_template(snippet)
        self._insert_parsed_snippet(token_start, token_end, clean_ins, local_stops)

    def insert_literal_text(self, token_start: int, token_end: int, text: str) -> None:
        """Like `apply_completion_snippet`, but for user formulas, where `$0` or `$1` is plain text."""
        self._insert_parsed_snippet(token_start, token_end, text, [])

    def _insert_parsed_snippet(
        self,
        token_start: int,
        token_end: int,
        clean_ins: str,
        local_stops: List[TabStopAnchor],
    ) -> None:
        delta = len(clean_ins) - (token_end - token_start)

        prior_outer: List[TabStopAnchor] = []
        after_outer: List[TabStopAnchor] = []
        had_outer = self.has_active_tabstops()

        if had_outer:
            cur_outer_index = self._tabstops[self._active_stop_idx].index
            for s in self._tabstops[: self._active_stop_idx]:
                p = s.pos + delta if s.pos >= token_end else min(s.pos, token_start)
                prior_outer.append(TabStopAnchor(index=s.index, pos=p, length=0, is_final_exit=False))
            for s in self._tabstops[self._active_stop_idx + 1 :]:
                p = (s.pos + delta) if s.pos >= token_end else (token_start + len(clean_ins))
                after_outer.append(
                    TabStopAnchor(index=s.index, pos=p, length=s.length, is_final_exit=s.is_final_exit)
                )

        shifted_local = [
            TabStopAnchor(
                index=s.index,
                pos=token_start + s.pos,
                length=s.length,
                is_final_exit=s.is_final_exit,
            )
            for s in local_stops
        ]
        local_non_zero = [s for s in shifted_local if s.index != 0]
        local_zero = [s for s in shifted_local if s.index == 0]

        self._internal_change = True
        self._untouched_since_open = False
        self._replace_range(token_start, token_end, clean_ins)

        target_len = 0
        if local_non_zero:
            if after_outer:
                # Nested multi-arg snippet (e.g. `\frac` inside `\int`'s lower limit):
                # Visit inner `$1`, `$2`, then advance directly to outer `$2`, ..., outer `$0`!
                for s in local_non_zero:
                    s.is_final_exit = False
                combined = prior_outer + local_non_zero + after_outer
            else:
                for s in local_non_zero:
                    s.is_final_exit = False
                if local_zero:
                    for s in local_zero[:-1]:
                        s.is_final_exit = False
                    local_zero[-1].is_final_exit = True
                combined = prior_outer + local_non_zero + local_zero

            self._tabstops = combined
            self._active_stop_idx = len(prior_outer)
            target_pos = self._tabstops[self._active_stop_idx].pos
            target_len = self._tabstops[self._active_stop_idx].length
        else:
            # Leaf symbol completion (e.g. `\alpha`, `\infty`, `\mathbb{R}`) with no inner `$1`:
            target_pos = local_zero[0].pos if local_zero else (token_start + len(clean_ins))
            if had_outer and (prior_outer or after_outer):
                # Keep an anchor at the current placeholder position so pressing Tab next
                # jumps cleanly to `after_outer[0]` (e.g. the second `{}` in `\int_{\alpha}^{}`)!
                cur_anchor = TabStopAnchor(
                    index=cur_outer_index,
                    pos=target_pos,
                    length=0,
                    is_final_exit=False,
                )
                self._tabstops = prior_outer + [cur_anchor] + after_outer
                self._active_stop_idx = len(prior_outer)
            else:
                self._tabstops = []
                self._active_stop_idx = -1

        if target_len > 0:
            self._select_range(target_pos, target_len)
        else:
            self._set_cursor_index(target_pos)
        self._internal_change = False
        self._emit_tabstop_hint()
        self._clear_backslash_query()

    def _find_structural_jump_target(self, forward: bool = True) -> Optional[int]:
        """Smart LaTeX structural navigation when no snippet tabstops are active:
        jumps directly into adjacent `{...}` / `^{...}` / `_{...}` arguments or matrix cells,
        or cleanly exits closing delimiters."""
        txt = self.text()
        if not txt:
            return None
        cpos = self.cursor_index()
        spans = _parse_group_spans(txt)

        if forward:
            # 1. Innermost `{...}`, `[...]`, or `(...)` containing cursor (`open_i < cpos <= close_i`)
            enclosing = [sp for sp in spans if sp[0] < cpos <= sp[1]]
            if enclosing:
                _open_i, close_i, _och, _cch = enclosing[0]
                k = close_i + 1
                while k < len(txt) and txt[k] == " ":
                    k += 1
                # Adjacent `{...}` argument (e.g. `\frac{a|}{b}`, `\sqrt[3|]{x}`, `\binom{n|}{k}`)
                if k < len(txt) and txt[k] == "{" and not _is_char_escaped(txt, k):
                    return k + 1
                # Adjacent `^{...}` or `_{...}` limit (e.g. `\int_{\alpha|}^{\beta}`, `\sum_{i=1|}^{n}`)
                if (
                    k + 1 < len(txt)
                    and txt[k] in ("^", "_")
                    and txt[k + 1] == "{"
                    and not _is_char_escaped(txt, k + 1)
                ):
                    return k + 2
                # Otherwise step cleanly outside the closing delimiter
                out_pos = close_i + 1
                if out_pos < len(txt) and txt[out_pos] == " " and out_pos + 1 == len(txt):
                    return len(txt)
                return out_pos

            # 2. Not inside a group: jump into the next `{...}` argument ahead if any (e.g. `\int_{\alpha}|^{}`)
            ahead_braces = sorted([sp for sp in spans if sp[2] == "{" and sp[0] >= cpos], key=lambda sp: sp[0])
            if ahead_braces:
                return ahead_braces[0][0] + 1

            # 3. Matrix / cases / aligned cell navigation: jump past next `&` or `\\`
            m_cell = re.search(r"(?:&|\\\\)\s*", txt[cpos:])
            if m_cell:
                end_env = txt.find(r"\end{", cpos)
                cell_target = cpos + m_cell.end()
                if end_env < 0 or cell_target <= end_env:
                    return cell_target
            if r"\end{" in txt[cpos:]:
                m_end = re.search(r"\\end\{[^{}]+\}", txt[cpos:])
                if m_end:
                    return cpos + m_end.end()
            return None

        # Backward (`Shift + Tab`) structural jump
        enclosing = [sp for sp in spans if sp[0] < cpos <= sp[1]]
        if enclosing:
            open_i, _close_i, _och, _cch = enclosing[0]
            k = open_i - 1
            while k >= 0 and txt[k] == " ":
                k -= 1
            if k >= 0 and txt[k] in ("^", "_"):
                k -= 1
                while k >= 0 and txt[k] == " ":
                    k -= 1
            if k >= 0 and txt[k] in ("}", "]") and not _is_char_escaped(txt, k):
                return k
            return open_i

        # If sitting outside a previous `{...}` group, jump back inside its closing `}`
        prev_groups = [sp for sp in spans if sp[2] in ("{", "[") and sp[1] < cpos]
        if prev_groups:
            last_sp = max(prev_groups, key=lambda sp: sp[1])
            return last_sp[1]
        return None

    def jump_tabstop(self, forward: bool = True) -> bool:
        """Advance (`Tab`) or rewind (`Shift+Tab`) through snippet placeholders,
        falling back to smart LaTeX structural `{}` / matrix cell navigation."""
        if self._tabstops:
            if forward:
                nxt = self._active_stop_idx + 1
                if nxt < len(self._tabstops):
                    # Update current stop's position before leaving so Shift+Tab returns accurately
                    if 0 <= self._active_stop_idx < len(self._tabstops):
                        self._tabstops[self._active_stop_idx].pos = self.cursor_index()
                        self._tabstops[self._active_stop_idx].length = 0

                    self._active_stop_idx = nxt
                    stop = self._tabstops[nxt]
                    pos = max(0, min(len(self.text()), stop.pos))
                    self._internal_change = True
                    if stop.length > 0 and pos + stop.length <= len(self.text()):
                        self._select_range(pos, stop.length)
                    else:
                        self._set_cursor_index(pos)
                    self._internal_change = False

                    if (stop.is_final_exit or stop.index == 0) and nxt == len(self._tabstops) - 1:
                        self._tabstops.clear()
                        self._active_stop_idx = -1
                    self._emit_tabstop_hint()
                    self._update_backslash_query()
                    return True
                else:
                    self._tabstops.clear()
                    self._active_stop_idx = -1
                    self._emit_tabstop_hint()
            else:
                prev = self._active_stop_idx - 1
                if prev >= 0:
                    self._tabstops[self._active_stop_idx].pos = self.cursor_index()
                    self._tabstops[self._active_stop_idx].length = 0
                    self._active_stop_idx = prev
                    pos = max(0, min(len(self.text()), self._tabstops[prev].pos))
                    self._internal_change = True
                    self._set_cursor_index(pos)
                    self._internal_change = False
                    self._emit_tabstop_hint()
                    self._update_backslash_query()
                    return True

        target = self._find_structural_jump_target(forward=forward)
        if target is not None:
            self._set_cursor_index(target)
            return True
        return False

    def get_active_backslash_token(self) -> Tuple[str, int, int]:
        """Inspect text left of cursor for an active `\\command` token.
        Returns `(token, start_idx, cursor_idx)` or `("", -1, -1)`."""
        txt = self.text()
        cpos = self.cursor_index()
        prefix = txt[:cpos]
        m_ref = _XREF_TOKEN_RE.search(prefix)
        if m_ref:
            return (m_ref.group(0), m_ref.start(), cpos)
        m = re.search(r"(\\[A-Za-z0-9_@:()\[\]{}|]*)$", prefix)
        if m and not _is_char_escaped(prefix, m.start(1)):
            token = m.group(1)
            if any(ch in token[1:] for ch in "()[]{}|") and not (
                token.startswith(r"\lr") or token.startswith(r"\xrightarrow") or token.startswith(r"\xleftarrow")
            ):
                return ("", -1, -1)
            return (token, m.start(1), cpos)
        return ("", -1, -1)

    def _on_user_text_edited(self, new_text: str) -> None:
        if self._internal_change:
            return
        self._untouched_since_open = False
        redo_available = self.isRedoAvailable()
        came_from_undo_stack = redo_available or self._redo_was_available
        self._redo_was_available = redo_available
        if came_from_undo_stack:
            # Undo / redo (keyboard or context menu) can change several places at once, so saved
            # placeholder offsets are meaningless; Tab falls back to structural `{}` navigation.
            if self._tabstops:
                self.clear_tabstops()
            token, tok_start, tok_end = self.get_active_backslash_token()
            if token and self.selectedText() == token and _python_index(new_text, self.selectionStart()) == tok_start:
                # Undoing a completion re-selects the typed prefix; the next key must extend it.
                self._internal_change = True
                self._set_cursor_index(tok_end)
                self._internal_change = False

        cpos = self.cursor_index()
        change_start, old_change_end, delta = _compute_edit_interval(self._prev_text, new_text, cpos)

        if self._tabstops:
            for idx, stop in enumerate(self._tabstops):
                if idx == self._active_stop_idx:
                    stop.pos = cpos
                    stop.length = 0
                elif stop.pos > old_change_end or (stop.pos == old_change_end and idx > self._active_stop_idx):
                    stop.pos = max(0, min(len(new_text), stop.pos + delta))
                elif change_start < stop.pos <= old_change_end:
                    stop.pos = max(0, min(len(new_text), change_start + max(0, delta)))

        self._prev_text = new_text
        self._update_backslash_query()

    def _sync_active_stop_to_cursor(self, new_pos: int) -> None:
        """If the user manually clicks or arrows into another active `{...}` placeholder,
        synchronize `_active_stop_idx` to that placeholder so pressing Tab next advances naturally."""
        if not self.has_active_tabstops():
            return
        txt = self.text()
        if txt != self._prev_text:
            return

        # 1. Exact position match on a tabstop
        for idx, stop in enumerate(self._tabstops):
            if stop.pos == new_pos and not stop.is_final_exit:
                if idx != self._active_stop_idx:
                    self._active_stop_idx = idx
                    self._emit_tabstop_hint()
                return

        # 2. Innermost `{...}` / `[...]` group match (handling multi-stop spans like `\lim_{$1 \to $2}`)
        spans = [sp for sp in _parse_group_spans(txt) if sp[2] in ("{", "[")]
        cur_enc = [sp for sp in spans if sp[0] < new_pos <= sp[1]]
        if cur_enc:
            target_span = cur_enc[0]
            candidates: List[int] = []
            for idx, stop in enumerate(self._tabstops):
                if stop.is_final_exit:
                    continue
                stop_enc = [sp for sp in spans if sp[0] < stop.pos <= sp[1]]
                if stop_enc and stop_enc[0] == target_span:
                    candidates.append(idx)
            if candidates:
                best_idx = min(candidates, key=lambda i: abs(self._tabstops[i].pos - new_pos))
                if best_idx != self._active_stop_idx:
                    self._active_stop_idx = best_idx
                    self._emit_tabstop_hint()
                return

    def _on_cursor_moved(self, _old: int, new_pos: int) -> None:
        self.update()
        if self._internal_change:
            return
        self._sync_active_stop_to_cursor(_python_index(self.text(), new_pos))
        self._update_backslash_query()

    def _update_backslash_query(self) -> None:
        # One keystroke fires both `textEdited` and `cursorPositionChanged`; query only once.
        state = (self.text(), self.cursorPosition())
        if state == self._last_query_state:
            return
        self._last_query_state = state
        token, start, _end = self.get_active_backslash_token()
        self.backslash_query_changed.emit(token, start)

    def _clear_backslash_query(self) -> None:
        self._last_query_state = None
        self.backslash_query_changed.emit("", -1)

    def _emit_tabstop_hint(self) -> None:
        editable_stops = [
            i for i, s in enumerate(self._tabstops) if not s.is_final_exit and s.index != 0
        ]
        if self.has_active_tabstops() and editable_stops and self._active_stop_idx in editable_stops:
            cur_num = editable_stops.index(self._active_stop_idx) + 1
            self.tabstop_status_changed.emit(f"Tab 下一空位 ({cur_num}/{len(editable_stops)})")
            return
        self.tabstop_status_changed.emit("")

    def event(self, ev: QEvent) -> bool:
        if ev.type() == QEvent.ShortcutOverride and isinstance(ev, QKeyEvent):
            if ev.key() in (Qt.Key_Escape, Qt.Key_Tab, Qt.Key_Backtab):
                ev.accept()
                return True
        return super().event(ev)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        ch = event.text()

        # 1. Double-`\` escape hatch: opened via `\` in Word, still untouched `"\\"`, user presses `\` again
        if ch == "\\" and self._untouched_since_open and self.text() == "\\":
            self.literal_backslash_requested.emit()
            event.accept()
            return
        # 1b. Same for `$`: an empty box is only untouched when `$` opened it; any later `$` is typed
        if ch == "$" and self._untouched_since_open and not self.text():
            self.literal_dollar_requested.emit()
            event.accept()
            return

        # 2. Submission shortcuts (Ctrl+Shift+Enter, Ctrl+Enter, plain Enter)
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if (mods & Qt.ControlModifier) and (mods & Qt.ShiftModifier):
                self.submit_requested.emit("numbered")
                event.accept()
                return
            if mods & Qt.ControlModifier:
                self.submit_requested.emit("display")
                event.accept()
                return
            self.submit_requested.emit("inline")
            event.accept()
            return

        if key == Qt.Key_Escape:
            self.cancel_requested.emit()
            event.accept()
            return

        # 3. Tab / Shift+Tab snippet placeholder & structural LaTeX navigation
        if key == Qt.Key_Backtab or (key == Qt.Key_Tab and (mods & Qt.ShiftModifier)):
            if self.jump_tabstop(forward=False):
                event.accept()
                return
        if key == Qt.Key_Tab and not (mods & (Qt.ControlModifier | Qt.ShiftModifier)):
            if self.jump_tabstop(forward=True):
                event.accept()
                return

        # 3b. Smart Clipboard Paste (Excel/MATLAB 2D grids -> `\begin{bmatrix}`, strip outer `$$...$$`)
        if event.matches(QKeySequence.Paste):
            self.paste()
            event.accept()
            return

        # 4a. Selection Surround & `/` Fraction Builder (`a+b` + `/` -> `\frac{a+b}{|}`)
        if self.auto_pair_braces and self.hasSelectedText() and not (mods & (Qt.ControlModifier | Qt.AltModifier)):
            sel_start = _python_index(self.text(), self.selectionStart())
            sel_txt = self.selectedText()
            sel_end = sel_start + len(sel_txt)

            surround_pairs = {"{": ("{", "}"), "(": ("(", ")"), "[": ("[", "]")}
            if ch in surround_pairs:
                o_ch, c_ch = surround_pairs[ch]
                wrapped = f"{o_ch}{sel_txt}{c_ch}"
                self._internal_change = True
                self._untouched_since_open = False
                self._replace_range(sel_start, sel_end, wrapped)
                new_cpos = sel_start + len(wrapped)
                self._set_cursor_index(new_cpos)
                if self._tabstops:
                    for idx, stop in enumerate(self._tabstops):
                        if idx == self._active_stop_idx:
                            stop.pos = new_cpos
                            stop.length = 0
                        elif stop.pos >= sel_end:
                            stop.pos += 2
                self._internal_change = False
                self._update_backslash_query()
                event.accept()
                return

            if ch == "/":
                # Build the stops directly: the numerator is user text and may contain `$digit`
                fraction = rf"\frac{{{sel_txt}}}{{}}"
                self._insert_parsed_snippet(
                    sel_start,
                    sel_end,
                    fraction,
                    [
                        TabStopAnchor(index=1, pos=len(fraction) - 1),
                        TabStopAnchor(index=0, pos=len(fraction), is_final_exit=True),
                    ],
                )
                event.accept()
                return

        # 4b. Smart brace auto-pairing `{` -> `{}` and step-over `}` (skip when escaped `\{` / `\}`)
        if self.auto_pair_braces and not self.hasSelectedText():
            txt = self.text()
            cpos = self.cursor_index()
            is_escaped = _is_char_escaped(txt, cpos)

            if ch == "{" and not is_escaped:
                self._internal_change = True
                self._separate_undo_step()  # so one undo removes `{}` but keeps earlier typing
                self._internal_change = False
                super().keyPressEvent(event)
                p = self.cursor_index()
                self._internal_change = True
                self.insert("}")
                self._set_cursor_index(p)
                if self._tabstops:
                    for idx, stop in enumerate(self._tabstops):
                        if idx != self._active_stop_idx and stop.pos >= p:
                            stop.pos += 1
                self._prev_text = self.text()
                self._internal_change = False
                return

            if ch == "}" and not is_escaped and cpos < len(txt) and txt[cpos] == "}":
                self._set_cursor_index(cpos + 1)
                event.accept()
                return

            if (
                key == Qt.Key_Backspace
                and not (mods & Qt.ControlModifier)
                and not is_escaped
                and 0 < cpos < len(txt)
                and txt[cpos - 1] == "{"
                and txt[cpos] == "}"
                and not _is_char_escaped(txt, cpos - 1)
            ):
                self._internal_change = True
                self._replace_range(cpos - 1, cpos + 1, "")
                self._set_cursor_index(cpos - 1)
                if self._tabstops:
                    for idx, stop in enumerate(self._tabstops):
                        if idx == self._active_stop_idx:
                            stop.pos = cpos - 1
                        elif stop.pos > cpos:
                            stop.pos = max(0, stop.pos - 2)
                        elif stop.pos == cpos:
                            stop.pos = max(0, cpos - 1)
                self._internal_change = False
                self._update_backslash_query()
                event.accept()
                return

        super().keyPressEvent(event)
