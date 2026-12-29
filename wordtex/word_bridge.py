"""Microsoft Word COM & Win32 bridge for caret location, equation insertion,
academic auto-numbering, lossless re-editing, and batch font unification."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import hashlib
import re
import time
import unicodedata
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable, Dict, Iterator, List, NamedTuple, Optional, Tuple

import lxml.etree as ET
import pythoncom
import win32com.client
import win32gui

import wordtex._focus_tracker as _ft
from wordtex.host_health import _get_pid_process_name
from wordtex.host_health import check_word_uipi_and_health as check_word_uipi_and_health  # re-exported
from wordtex.host_health import detect_host_app_name as detect_host_app_name  # re-exported
from wordtex.logger import get_logger
from wordtex.omml_engine import (
    M_NS,
    PKG_NS,
    W15_NS,
    W_NS,
    WORDTEX_TAG_PREFIX,
    LatexSyntaxError,
    OMMLEngine,
)

_log = get_logger("word_bridge")

GUITHREADINFO = _ft.GUITHREADINFO
get_hwnd_class_name = _ft.get_hwnd_class_name

# Leading underscore makes Word bookmarks hidden by default in Word's Bookmark dialog UI
WTX_BOOKMARK_PREFIX = "_WTX_"
WTX_XREF_BOOKMARK_PREFIX = "_WTXREF_"
# `doc.Variables` suffix holding the fingerprint of the equation as WordTeX inserted it
WTX_FINGERPRINT_SUFFIX = "_FP"
# Marks a cross-reference target that has no bookmark yet (`insert_equation_cross_reference` makes it)
XREF_PENDING_PREFIX = "pending:"
# How long the user may take to confirm a whole-document conversion
BATCH_CONFIRM_TTL_S = 300.0
# RPC_E_CALL_REJECTED and RPC_E_SERVERCALL_RETRYLATER: Word was busy and did not run the call
_BUSY_HRESULTS = frozenset((-2147418111, -2147417846))
# Total time one edit may wait for a busy Word while closing; this blocks the UI thread
CLOSE_RETRY_S = 0.6
CLOSE_RETRY_STEP_S = 0.05
# How often settings that could not be restored in that time are tried again
PENDING_CLEANUP_MS = 2000
WORD_BUSY_TEXT = "Word 正忙或暂时无法访问，文档未作改动，请稍后重试"
NO_DOCUMENT_TEXT = "未检测到已打开的 Word / WPS 文档，或无法确认当前窗口对应的文档"
GA_ROOT = 2

# Word constants
WD_OMATH_DISPLAY = 0
WD_OMATH_INLINE = 1
WD_ALIGN_PARAGRAPH_LEFT = 0
WD_ALIGN_PARAGRAPH_CENTER = 1
WD_ALIGN_TAB_CENTER = 1
WD_ALIGN_TAB_RIGHT = 2
WD_TAB_LEADER_SPACES = 0
WD_FIELD_EMPTY = -1
WD_COLLAPSE_START = 1
WD_COLLAPSE_END = 0
WD_LINE_SPACE_AT_LEAST = 3
WD_LINE_SPACE_EXACTLY = 4
WD_OUTLINE_LEVEL_1 = 1
WD_STYLE_HEADING_1 = -2
WD_LINE = 5
WD_FIND_STOP = 0
WD_MAIN_TEXT_STORY = 1
WD_TEXT_FRAME_STORY = 5
# wdFormatDocument and wdFormatTemplate: the Word 97-2003 formats, which cannot store equations
_LEGACY_SAVE_FORMATS = frozenset((0, 1))

# Main text, footnotes, endnotes, text frames, headers and footers
_SUPPORTED_STORIES = frozenset((1, 2, 3, 5, 6, 7, 8, 9, 10, 11))
# `SEQ` numbering is unreliable in headers / footers, which repeat on every page
_NUMBERING_STORIES = frozenset((1, 2, 3, 5))

# Characters that may be cleared around an equation. Page (`\x0c`), column (`\x0e`) and similar
# breaks are document content and must stay.
_BLANK_CHARS = " \t\r\n\x07\x0b\xa0\u2002\u2003\u2009\u200b\u2060\u3000"


_CURRENCY_ONLY_RE = re.compile(r"^\d[\d,.]*(?:\s+[A-Za-z]{2,})[\sA-Za-z0-9,.'-]*$")
_DISPLAY_DOLLAR_RE = re.compile(r"(?<!\\)\$\$(.+?)(?<!\\)\$\$", re.DOTALL)
_DISPLAY_BRACKET_RE = re.compile(r"\\\[(.+?)\\\]", re.DOTALL)
_TEXT_COMMAND_RE = re.compile(r"\\(?:text|textrm|textbf|textit|mbox|hbox|tag)\*?\s*\{[^{}]*\}")
_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_CJK_PUNCT_RE = re.compile("[，。；：、！？“”《》【】]")


def _is_display_math_body(inner: str, after_stray: bool = False) -> bool:
    """Tell a formula from prose caught between two unrelated `$$` markers.

    LaTeX allows no blank line inside display math. A paragraph of Chinese text without any math
    character is not part of a formula either, and `\\x01` / `\\x02` / `\\x07` / `\\x0c` / `\\x0e`
    are Word objects, notes, table cells and page/column breaks that must never be replaced."""
    if re.search(r"[\x01\x02\x07\x0c\x0e]|\r\s*\r|\n\s*\n", inner):
        return False
    lines = re.split(r"[\r\n\x0b]+", _TEXT_COMMAND_RE.sub("", inner))
    return not any(_CJK_RE.search(line) and not re.search(r"[\\=^_&{}<>+]", line) for line in lines)


def _is_inline_prose(inner: str, suspicious: bool = False) -> bool:
    """Tell Chinese prose caught between two unrelated inline markers, e.g. `US$5 元和 US$`.

    `\\text{中文}`, `速度/时间` and a bare `速度` stay formulas. `suspicious` marks text that starts
    like an amount or follows a stray marker, where a bare word is more likely prose."""
    body = _TEXT_COMMAND_RE.sub("", inner)
    if not _CJK_RE.search(body) or re.search(r"[\\=^_&{}<>+≤≥≠≈×÷·−∈]", body):
        return False
    if _CJK_PUNCT_RE.search(body):
        return True
    if re.search(r"[-*/|]", body):
        return False
    return suspicious


def extract_latex_math_spans(text: str) -> List[Tuple[str, str, str]]:
    """Parse prose containing `$$...$$`, `\\[...\\]`, `\\(...\\)`, and `$...$` into
    ordered `(full_match_str, inner_latex, mode)` tuples while filtering out `$100` currency text."""
    return [(full, inner, mode) for _start, full, inner, mode in _locate_latex_math_spans(text)]


def _locate_latex_math_spans(text: str) -> List[Tuple[int, str, str, str]]:
    """Like `extract_latex_math_spans()`, with the offset of each match in `text` in front."""
    if not text:
        return []

    spans: List[Tuple[int, int, str, str, str]] = []
    occupied: List[Tuple[int, int]] = []

    def _overlaps(a: int, b: int) -> bool:
        return any(not (b <= s or a >= e) for s, e in occupied)

    # 1. Display math: `$$ ... $$` and `\[ ... \]`
    for pat in (_DISPLAY_DOLLAR_RE, _DISPLAY_BRACKET_RE):
        m = pat.search(text)
        stray_at = -1
        while m is not None:
            inner = m.group(1).strip()
            resume = m.end()
            if not _overlaps(m.start(), m.end()):
                has_nested_open = pat is _DISPLAY_BRACKET_RE and bool(re.search(r"(?<!\\)\\\[", m.group(1)))
                if inner and not has_nested_open and _is_display_math_body(inner, after_stray=m.start() == stray_at):
                    occupied.append((m.start(), m.end()))
                    spans.append((m.start(), m.end(), m.group(0), inner, "display"))
                elif pat is _DISPLAY_DOLLAR_RE:
                    # The closing `$$` of a stray or empty pair may open the next real formula
                    resume = stray_at = m.end() - 2
                else:
                    resume = m.start() + 2
            m = pat.search(text, resume)

    # 2. Explicit inline math: `\( ... \)`, never across paragraphs or control breaks
    bracket_re = re.compile(r"\\\((.+?)\\\)", re.DOTALL)
    m = bracket_re.search(text)
    while m is not None:
        inner = m.group(1).strip()
        resume = m.end()
        if inner and not _overlaps(m.start(), m.end()):
            if re.search(r"[\r\n\x0b\x0c\x0e]|(?<!\\)\\\(", m.group(1)) or _is_inline_prose(inner):
                resume = m.start() + 2  # a stray `\(`: the real formula may start further on
            else:
                occupied.append((m.start(), m.end()))
                spans.append((m.start(), m.end(), m.group(0), inner, "inline"))
        m = bracket_re.search(text, resume)

    # 3. Pandoc-safe `$...$` inline math:
    #    - Opening `$` not preceded by `\` or `$`, not followed by whitespace or `$`
    #    - Closing `$` not preceded by whitespace or `\`, not followed by `$` or ASCII digit
    #    - Cannot cross paragraph breaks (`\r` / `\n`) or line/page/column breaks
    inline_dollar_re = re.compile(
        r"(?<![\\$])\$(?!\$|\s)([^\r\n\x0b\x0c\x0e$]*?(?<![\\$\s]))\$(?![\d$])"
    )
    pos, stray_at = 0, -1
    while (m := inline_dollar_re.search(text, pos)) is not None:
        pos = m.end()
        if _overlaps(m.start(), m.end()):
            continue
        inner = m.group(1).strip()
        if not inner:
            continue
        # Reject obvious currency false-positives like `$100 per user and $` if no math operators
        if _CURRENCY_ONLY_RE.match(inner) and not any(op in inner for op in ("\\", "=", "+", "^", "_", "{", "}")):
            continue
        if _is_inline_prose(inner, suspicious=m.start() == stray_at or inner[0].isdigit()):
            pos = stray_at = m.end() - 1  # the closing `$` may open the next real formula
            continue
        occupied.append((m.start(), m.end()))
        spans.append((m.start(), m.end(), m.group(0), inner, "inline"))

    spans.sort(key=lambda item: item[0])
    return [(start, full, inner, mode) for start, _e, full, inner, mode in spans]


class BridgeError(Exception):
    """A failure whose message can be shown to the user as is."""


def _sub_range(anchor, start: int, end: int):
    """Return `[start, end]` in the same story as `anchor`.

    Offsets restart at 0 in every story (body, footnotes, headers, text boxes), while
    `doc.Range(start, end)` always addresses the body, so ranges must be derived this way."""
    rng = anchor.Duplicate
    rng.SetRange(int(start), int(end))
    return rng


def _story_range(anchor):
    rng = anchor.Duplicate
    rng.WholeStory()
    return rng


def _para_body_end(para) -> int:
    """Return the end offset of `para`'s body, before its `\\r` or table-cell `\\r\\x07` marker.

    Word COM assigns the two-character `\\r\\x07` end-of-cell marker a single range offset unit,
    so `Range.End - 1` lands immediately before it (trimming 2 would clip the last body char)."""
    rng = para.Range
    return max(int(rng.Start), int(rng.End) - 1)


def _text_with_hidden(rng, field_codes: bool = False) -> str:
    """Return the text of `rng` including hidden text, which `Range.Text` leaves out unless the
    user displays it. Hosts without `TextRetrievalMode` return their plain text."""
    rng = rng.Duplicate
    for option, wanted in (("IncludeHiddenText", True), ("IncludeFieldCodes", field_codes)):
        if wanted:
            try:
                setattr(rng.TextRetrievalMode, option, True)
            except Exception:
                _log.debug("Host cannot include %s", option, exc_info=True)
    return rng.Text or ""


def _is_busy_error(exc: Optional[Exception]) -> bool:
    return isinstance(exc, pythoncom.com_error) and exc.hresult in _BUSY_HRESULTS


def _finish(step, deadline: float) -> Optional[Exception]:
    """Run `step`, repeating it while Word is busy until `deadline`. Returns the last error.

    Only for calls that are safe to repeat, such as restoring a setting; never for edits."""
    while True:
        try:
            step()
            return None
        except Exception as exc:
            if not _is_busy_error(exc) or time.monotonic() >= deadline:
                return exc
        time.sleep(CLOSE_RETRY_STEP_S)


# `(app, step)` for settings that a busy Word did not let us restore yet
_pending_cleanup: List[Tuple[object, Callable[[], None]]] = []
_cleanup_timer_active = False


def _run_pending_cleanup() -> None:
    batch = _pending_cleanup[:]
    _pending_cleanup.clear()
    for app, step in batch:
        if _is_busy_error(_finish(step, 0.0)):
            _pending_cleanup.append((app, step))


def _schedule_pending_cleanup() -> None:
    """Try again from the event loop, so Word is not left frozen until the next edit."""
    global _cleanup_timer_active
    if _cleanup_timer_active or not _pending_cleanup:
        return
    try:
        from PyQt5.QtCore import QCoreApplication, QTimer

        if QCoreApplication.instance() is not None:
            QTimer.singleShot(PENDING_CLEANUP_MS, _on_cleanup_timer)
            _cleanup_timer_active = True
    except Exception:
        _log.warning("Could not schedule the pending clean-up", exc_info=True)


def _on_cleanup_timer() -> None:
    global _cleanup_timer_active
    _cleanup_timer_active = False
    _run_pending_cleanup()
    _schedule_pending_cleanup()


def _story_type(obj) -> int:
    try:
        return int(obj.StoryType)
    except Exception:
        return WD_MAIN_TEXT_STORY


def _require_editable_story(sel, numbered: bool = False) -> int:
    """Return the story holding the cursor, or raise before anything in the document is touched."""
    story = _story_type(sel)
    if story == WD_MAIN_TEXT_STORY:
        return story
    if story not in _SUPPORTED_STORIES:
        raise BridgeError("光标所在区域（如批注）不支持插入公式，请把光标移到正文后重试")
    if numbered and story not in _NUMBERING_STORIES:
        raise BridgeError("页眉、页脚不支持自动编号公式，请改用行内或行间公式")
    # Confirm that this host really keeps derived positions inside the story
    anchor = sel.Range
    start, end = int(sel.Start), int(sel.End)
    probe = _sub_range(anchor, start, end)
    sel.SetRange(start, end)
    if (
        _story_type(probe) != story
        or (int(probe.Start), int(probe.End)) != (start, end)
        or _story_type(sel) != story
        or (int(sel.Start), int(sel.End)) != (start, end)
    ):
        anchor.Select()
        raise BridgeError("当前程序无法在脚注、页眉或文本框中可靠定位，文档未作改动")
    return story


@contextmanager
def _hidden_bookmarks(doc) -> Iterator[None]:
    """Expose `_WTX*` bookmarks in the object model, then restore the user's setting."""
    prev_show = False
    try:
        prev_show = bool(doc.Bookmarks.ShowHidden)
        doc.Bookmarks.ShowHidden = True
    except Exception:
        pass
    try:
        yield
    finally:
        try:
            doc.Bookmarks.ShowHidden = prev_show
        except Exception:
            pass


# Properties that change what an OMML structure means, with the default Word omits when saving
_OMML_MEANINGFUL_PROPS = {
    "f": (("type", "bar"),),
    "nary": (("chr", "\u222b"),),
    "d": (("begChr", "("), ("endChr", ")"), ("sepChr", "|")),
    "acc": (("chr", "\u0302"),),
    "groupChr": (("chr", "\u23df"), ("pos", "bot")),
    "bar": (("pos", "bot"),),
}


def prune_orphan_wtx_variables(doc) -> int:
    """Remove `_WTX_*` / `_WTX_*_FP` entries in `doc.Variables` whose bookmark no longer exists.

    Never touches non-`_WTX_` variables or variables whose base bookmark is still present.
    Returns the count of deleted variables."""
    removed = 0
    try:
        variables = doc.Variables
    except Exception:
        return 0

    names: List[str] = []
    try:
        cnt = int(variables.Count)
        for i in range(cnt, 0, -1):
            try:
                nm = str(variables.Item(i).Name or "")
                if nm:
                    names.append(nm)
            except Exception:
                continue
    except Exception:
        try:
            for var in variables:
                try:
                    nm = str(var.Name or "")
                    if nm:
                        names.append(nm)
                except Exception:
                    continue
        except Exception:
            return 0

    orphan_names: List[str] = []
    with _hidden_bookmarks(doc):
        for nm in names:
            if not nm.startswith(WTX_BOOKMARK_PREFIX):
                continue
            base_bm = (
                nm[: -len(WTX_FINGERPRINT_SUFFIX)]
                if nm.endswith(WTX_FINGERPRINT_SUFFIX)
                else nm
            )
            try:
                if not doc.Bookmarks.Exists(base_bm):
                    orphan_names.append(nm)
            except Exception:
                continue

    for nm in orphan_names:
        try:
            variables(nm).Delete()
            removed += 1
        except Exception:
            _log.debug("Could not delete orphan variable %s", nm, exc_info=True)
    return removed


def _is_field_error_text(text: str) -> bool:
    """Return True if a Word field result string looks like a localized Word error message."""
    low = (text or "").lower()
    if not low:
        return False
    return bool(
        "!" in low
        or "！" in low
        or re.search(
            r"(?:错误|エラー|오류|ошибка|\b(?:error|fehler|erreur|errore|erro|błąd|fout|fel|chyba)\b)",
            low,
        )
    )


def omml_fingerprint(word_open_xml: str) -> Optional[str]:
    """Hash the structure and characters of the first equation, ignoring fonts, sizes, run splits,
    whitespace and omitted defaults, so only a real edit of the formula changes the result.

    Deliberately independent of the OMML -> LaTeX decompiler: its output may change between
    versions, which would make every stored fingerprint look like a manual edit."""
    try:
        root = ET.fromstring(word_open_xml.encode("utf-8"))
    except Exception:
        return None
    body = root.find(f".//{{{W_NS}}}body")
    omath = (body if body is not None else root).find(f".//{{{M_NS}}}oMath")
    if omath is None:
        return None

    def _run_style(node) -> str:
        parts: List[str] = []
        rpr = node.find(f"{{{M_NS}}}rPr")
        if rpr is not None:
            nor = rpr.find(f"{{{M_NS}}}nor")
            if nor is not None and nor.get(f"{{{M_NS}}}val", "1") not in ("0", "false", "off"):
                parts.append("nor=1")
            scr = rpr.find(f"{{{M_NS}}}scr")
            if scr is not None:
                val = scr.get(f"{{{M_NS}}}val", "")
                if val and val != "roman":
                    parts.append(f"scr={val}")
            sty = rpr.find(f"{{{M_NS}}}sty")
            if sty is not None:
                val = sty.get(f"{{{M_NS}}}val", "")
                if val and val != "i":
                    parts.append(f"sty={val}")
        wrpr = node.find(f"{{{W_NS}}}rPr")
        if wrpr is not None:
            bold = wrpr.find(f"{{{W_NS}}}b")
            if bold is not None and bold.get(f"{{{W_NS}}}val", "1") not in ("0", "false", "off"):
                parts.append("b=1")
        return "|".join(parts)

    def _walk(node) -> str:
        if not isinstance(node.tag, str):
            return ""
        qname = ET.QName(node)
        tag = qname.localname
        if tag.endswith("Pr") or (qname.namespace == W_NS and tag in ("del", "moveFrom")):
            return ""
        if tag == "t":
            # NFC preserves Unicode math alphanumerics (e.g. ℝ, 𝐚, 𝑥) that NFKC collapses to ASCII
            text = unicodedata.normalize("NFC", node.text or "")
            return "".join(ch for ch in text if not ch.isspace() and unicodedata.category(ch) not in ("Cf", "Cc"))
        inner = "".join(_walk(child) for child in node)
        if qname.namespace == M_NS and tag == "r":
            style = _run_style(node)
            return f"<r|{style}>{inner}</r>" if style else inner
        if qname.namespace != M_NS or tag in ("oMath", "box"):
            return inner
        props = ""
        for name, default in _OMML_MEANINGFUL_PROPS.get(tag, ()):
            el = node.find(f"{{{M_NS}}}{tag}Pr/{{{M_NS}}}{name}")
            props += f"|{name}={el.get(f'{{{M_NS}}}val', '') if el is not None else default}"
        if not inner and not props:
            return "" if tag in ("sub", "sup", "deg") else f"<{tag}/>"
        return f"<{tag}{props}>{inner}</{tag}>"

    return "v1:" + hashlib.sha256(_walk(omath).encode("utf-8")).hexdigest()[:24]


class _DocEdit:
    """One user-visible change: groups it into a single `Ctrl+Z` step, pauses repainting, and can
    put the document back if the change fails half-way.

    `Undo` is used only when our own record was really open and the text really changed; otherwise
    it would revert the user's last action. Hosts without `UndoRecord` get an XML backup instead."""

    def __init__(self, app, doc, anchor, title: str) -> None:
        self._app = app
        self._doc = doc
        self._anchor = anchor.Duplicate
        self._title = title
        self._undo = None
        self._owns_record = False
        self._prev_updating = True
        self._options = None
        self._prev_smart_cut_paste: Optional[bool] = None
        self._backup: Optional[Tuple[int, int, str]] = None  # (start, characters after it, XML)
        self._old_variables: Dict[str, Optional[str]] = {}
        self._touched = False
        self._deferred: List = []
        self._committed: List = []  # deferred steps of changes that a rollback keeps
        self._is_open = False

    def __enter__(self) -> "_DocEdit":
        return self if self._is_open else self.open()

    def open(self) -> "_DocEdit":
        """Start the edit. Raises only while neither the document nor any setting was changed, so
        callers can open it where they still report "nothing changed", then use `with`."""
        _run_pending_cleanup()
        if any(app is self._app or app == self._app for app, _step in _pending_cleanup):
            # Reading the settings now would take our own temporary values for the user's
            _schedule_pending_cleanup()
            raise BridgeError(WORD_BUSY_TEXT)
        self._before = self._story_text()
        self._is_open = True
        try:
            undo = self._app.UndoRecord
            already_open = bool(undo.IsRecordingCustomRecord)
            if not already_open:
                undo.StartCustomRecord(self._title)
                self._undo = undo
                try:
                    # Looked up now: pywin32 hides a busy error behind `AttributeError` on first use
                    undo._FlagAsMethod("EndCustomRecord")
                except Exception:
                    pass
                self._owns_record = bool(undo.IsRecordingCustomRecord)
            else:
                self._undo = None
                self._owns_record = False
        except Exception:
            self._owns_record = False
        try:
            self._prev_updating = bool(self._app.ScreenUpdating)
            self._app.ScreenUpdating = False
        except Exception:
            self._prev_updating = True
        try:
            # SmartCutPaste collapses adjacent spaces on Range.Delete(), shifting subsequent offsets
            self._options = self._app.Options
            self._prev_smart_cut_paste = bool(self._options.SmartCutPaste)
            self._options.SmartCutPaste = False
        except Exception:
            self._prev_smart_cut_paste = None
        return self

    def __exit__(self, *_exc) -> None:
        self._close()

    def _story_text(self) -> str:
        return _story_range(self._anchor).Text or ""

    def _restore_smart_cut_paste(self) -> None:
        self._options.SmartCutPaste = self._prev_smart_cut_paste

    def _restore_updating(self) -> None:
        self._app.ScreenUpdating = self._prev_updating

    def _end_record(self) -> None:
        self._undo.EndCustomRecord()

    def _close(self) -> None:
        if not self._is_open:
            return
        self._is_open = False
        steps = [self._restore_updating]
        if self._prev_smart_cut_paste is not None:
            steps.insert(0, self._restore_smart_cut_paste)
        if self._undo is not None and self._owns_record:
            steps.append(self._end_record)
        deadline = time.monotonic() + CLOSE_RETRY_S
        for step in steps:
            exc = _finish(step, deadline)
            if exc is None:
                continue
            if step == self._end_record:
                self._owns_record = False
            if _is_busy_error(exc):
                _pending_cleanup.append((self._app, step))
            _log.warning("Closing an edit: %s failed: %s", step.__name__, exc)
        _schedule_pending_cleanup()
        deferred, self._committed, self._deferred = self._committed + self._deferred, [], []
        for fn in deferred:
            try:
                fn()
            except Exception:
                _log.debug("Deferred post-edit step skipped", exc_info=True)

    def defer_after_close(self, fn) -> None:
        """Run `fn` once the custom undo record has closed, unless its change is rolled back."""
        self._deferred.append(fn)

    @property
    def reverts_everything(self) -> bool:
        """True if `rollback()` undoes the whole change, not just the part since `protect()`."""
        return self._owns_record

    def protect(self, start: int, end: int) -> None:
        """Call before replacing `[start, end]`. Without a usable undo record this saves the
        affected paragraphs; everything changed before this call is then considered final."""
        if self._owns_record:
            return
        self._before = self._story_text()
        self._backup = None
        self._touched = False
        self._old_variables.clear()
        self._committed += self._deferred
        self._deferred.clear()
        try:
            paras = _sub_range(self._anchor, start, end).Paragraphs
            first = int(paras.Item(1).Range.Start)
            last = max(first, _para_body_end(paras.Item(paras.Count)))
            xml = _sub_range(self._anchor, first, last).WordOpenXML if last > first else ""
            self._backup = (first, int(_story_range(self._anchor).End) - last, xml)
        except Exception:
            # Refusing here would disable editing on hosts that offer neither mechanism
            _log.warning("Host offers no undo record and no XML backup", exc_info=True)

    def mark_changed(self) -> None:
        self._touched = True

    def delete(self, rng) -> None:
        """Delete `rng` and make sure it is really gone, e.g. not kept by document protection."""
        start, end, old_text = int(rng.Start), int(rng.End), rng.Text
        if end <= start:
            return
        old_story_end = int(_story_range(self._anchor).End)
        rng.Delete()
        if int(_story_range(self._anchor).End) == old_story_end:
            left = _sub_range(self._anchor, start, end)
            if left.Text == old_text:
                # With tracked changes the text stays in place, marked as a deletion
                try:
                    is_tracked = bool(self._doc.TrackRevisions) and int(left.Revisions.Count) > 0
                except Exception:
                    is_tracked = False
                if not is_tracked:
                    raise BridgeError("无法删除原内容，文档可能受保护或为只读")
        self._touched = True

    def set_variable(self, name: str, value: str) -> None:
        """Set a document variable and remember the old value, which `Undo` does not restore."""
        try:
            old: Optional[str] = str(self._doc.Variables(name).Value)
        except Exception:
            old = None
        if old is None:
            self._doc.Variables.Add(name, value)
        else:
            self._doc.Variables(name).Value = value
        self._old_variables.setdefault(name, old)

    def rollback(self) -> bool:
        """Undo this change after a failure. Returns False if the original could not be restored."""
        self._deferred.clear()
        self._close()
        restored = False
        try:
            changed = self._touched or self._story_text() != self._before
            if not changed:
                restored = True
            elif self._owns_record:
                self._doc.Undo(1)
                restored = self._story_text() == self._before
            elif self._backup is not None:
                restored = self._restore_backup()
        except Exception:
            _log.exception("Restoring the document after a failed edit did not work")
        for name, old in self._old_variables.items():
            try:
                if old is None:
                    self._doc.Variables(name).Delete()
                else:
                    self._doc.Variables(name).Value = old
            except Exception:
                _log.warning("Could not restore document variable %s", name)
        if not restored:
            _log.error("Document text differs from its state before the failed edit")
        return restored

    def _restore_backup(self) -> bool:
        start, chars_after, xml = self._backup
        end = int(_story_range(self._anchor).End) - chars_after
        if end > start:
            _sub_range(self._anchor, start, end).Delete()
        if xml:
            _sub_range(self._anchor, start, start).InsertXML(xml)
            # `InsertXML` may append a paragraph mark of its own
            tail = int(_story_range(self._anchor).End) - chars_after
            if self._story_text() != self._before and tail > start:
                extra = _sub_range(self._anchor, tail - 1, tail)
                if extra.Text == "\r":
                    extra.Delete()
        return self._story_text() == self._before

    def failure_text(self, prefix: str, exc: Exception) -> str:
        if self.rollback():
            return f"{prefix}: {exc}（文档已恢复原状）"
        return f"{prefix}: {exc}（原内容未能自动恢复，请立即按 Ctrl+Z 撤销并核对）"


user32 = ctypes.windll.user32
oleacc = ctypes.windll.oleacc

OBJID_NATIVEOM = 0xFFFFFFF0


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


_IID_IDISPATCH = _GUID(
    0x00020400,
    0x0000,
    0x0000,
    (ctypes.c_ubyte * 8)(0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46),
)


def _release_raw_com_ptr(ptr_val: int) -> None:
    """Call `IUnknown::Release` (vtable slot 2) on a raw COM pointer returned by `oleacc`
    after `pythoncom.ObjectFromAddress` has taken its own `QueryInterface` reference."""
    if not ptr_val:
        return
    try:
        vtbl_ptr = ctypes.c_void_p.from_address(ptr_val).value
        if vtbl_ptr:
            rel_addr = ctypes.c_void_p.from_address(vtbl_ptr + 2 * ctypes.sizeof(ctypes.c_void_p)).value
            if rel_addr:
                 RELEASE_FN = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
                 RELEASE_FN(rel_addr)(ptr_val)
    except Exception:
        pass


def _find_visible_wwg_hwnd(preferred_opus: int = 0) -> int:
    """Locate the `_WwG` canvas of the Word / WPS window the user is working in: the foreground
    one, else the topmost one that is not minimized. The last trigger's window is only a tie-breaker."""
    opuses: List[int] = []
    if preferred_opus and user32.IsWindow(preferred_opus):
        opuses.append(preferred_opus)

    def _enum_top(h: int, _extra) -> None:
        if user32.IsWindowVisible(h):
            try:
                if win32gui.GetClassName(h) == "OpusApp" and h not in opuses:
                    opuses.append(h)
            except Exception:
                pass

    try:
        win32gui.EnumWindows(_enum_top, None)  # in Z order, topmost first
    except Exception:
        pass
    opuses.sort(key=lambda h: bool(user32.IsIconic(h)))  # stable: keeps Z order within each group

    for op in opuses:
        found_wwgs: List[int] = []

        def _enum_child(ch: int, _extra) -> None:
            if user32.IsWindowVisible(ch):
                try:
                    if win32gui.GetClassName(ch) == "_WwG":
                        found_wwgs.append(ch)
                except Exception:
                    pass
        try:
            win32gui.EnumChildWindows(op, _enum_child, None)
        except Exception:
            pass
        if found_wwgs:
            # A split window has several panes; keep the one that last had focus
            wwg = _ft.LAST_WWG_HWND if _ft.LAST_WWG_HWND in found_wwgs else found_wwgs[0]
            _ft.LAST_OPUS_HWND, _ft.LAST_WWG_HWND = op, wwg
            return wwg

    last = _ft.LAST_WWG_HWND
    if last and user32.IsWindow(last) and user32.IsWindowVisible(last) and get_hwnd_class_name(last) == "_WwG":
        return last
    return 0


def _word_window_from_wwg(wwg_hwnd: int):
    """Obtain the exact `Word.Window` COM object directly from a `_WwG` HWND via
    `AccessibleObjectFromWindow(OBJID_NATIVEOM)`, bypassing Running Object Table (`ROT`) delays."""
    if not wwg_hwnd or not user32.IsWindow(wwg_hwnd):
        return None
    pythoncom.CoInitialize()
    ptr = ctypes.c_void_p()
    try:
        hr = oleacc.AccessibleObjectFromWindow(
            wintypes.HWND(wwg_hwnd),
            ctypes.c_uint(OBJID_NATIVEOM),
            ctypes.byref(_IID_IDISPATCH),
            ctypes.byref(ptr),
        )
        if hr == 0 and ptr.value:
            raw_addr = int(ptr.value)
            try:
                disp = pythoncom.ObjectFromAddress(raw_addr, pythoncom.IID_IDispatch)
            finally:
                _release_raw_com_ptr(raw_addr)
            return win32com.client.Dispatch(disp)
    except Exception:
        pass
    return None


def get_win32_caret_screen_pos() -> Optional[Tuple[int, int, int]]:
    """Fallback Win32 caret position `(x, y_bottom, height)` in physical screen pixels."""
    hwnd_fg = user32.GetForegroundWindow()
    if not hwnd_fg:
        return None
    tid = user32.GetWindowThreadProcessId(hwnd_fg, None)
    gti = GUITHREADINFO()
    gti.cbSize = ctypes.sizeof(GUITHREADINFO)
    if not user32.GetGUIThreadInfo(tid, ctypes.byref(gti)):
        return None

    target_hwnd = gti.hwndCaret or gti.hwndFocus
    if target_hwnd and (gti.rcCaret.right > 0 or gti.rcCaret.bottom > 0):
        pt = wintypes.POINT(gti.rcCaret.left, gti.rcCaret.bottom)
        user32.ClientToScreen(target_hwnd, ctypes.byref(pt))
        height = max(16, gti.rcCaret.bottom - gti.rcCaret.top)
        return (pt.x, pt.y, height)
    return None


@dataclass
class EditSessionContext:
    """Tracks an existing Word equation range being re-edited so pressing Enter
    replaces it cleanly in place without disturbing adjacent text, tabs, or SEQ cross-references."""
    doc_name: str
    range_start: int
    range_end: int
    original_latex: str
    was_display: bool = False
    bookmark_name: Optional[str] = None
    was_numbered: bool = False
    story_type: int = WD_MAIN_TEXT_STORY
    source_text: Optional[str] = None  # text of the range when inspected; checked again on insert
    number_label: str = ""
    # The equation holds content added in Word that could not be read: replacing it would lose that
    has_unread_content: bool = False
    doc_id: str = ""


class NumberedLine(NamedTuple):
    """A paragraph holding nothing but one equation and its right-hand number."""
    label: str
    is_managed: bool  # the number is a `SEQ` field
    xref_bookmark: str
    label_start: int
    label_end: int


class _BatchTarget(NamedTuple):
    """What a batch conversion would change, as confirmed by the user."""
    opus_hwnd: int
    doc_id: str
    has_selection: bool
    expires_at: float


def is_wps_application(app) -> bool:
    """Detect WPS Writer COM instance accurately (WPS reports `app.Name == 'Microsoft Word'`,
    so we inspect `app.Path` for Kingsoft/WPS Office install markers)."""
    if app is None:
        return False
    try:
        app_path = str(getattr(app, "Path", "") or "").lower().replace("/", "\\")
        if any(marker in app_path for marker in ("wpsoffice", "kingsoft", "\\wps office", "\\wps\\")):
            return True
    except Exception:
        pass
    try:
        win = getattr(app, "ActiveWindow", None)
        hwnd = int(getattr(win, "Hwnd", 0) or 0) if win is not None else 0
        if hwnd:
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
            return _get_pid_process_name(int(pid.value)) == "wps.exe"
    except Exception:
        pass
    return False


class WordBridge:
    """Helper for talking to an active Microsoft Word / WPS session from the UI thread."""

    def __init__(self, engine: OMMLEngine | None = None) -> None:
        self.engine = engine or OMMLEngine()
        # Target shown to the user by `describe_batch_target`, valid for one conversion
        self._announced_target: Optional[_BatchTarget] = None
        self._format_warning: Optional[str] = None
        self._format_warned_docs: set[str] = set()

    def _note_legacy_format(self, doc) -> None:
        """Remember to warn, once per document, that saving as `.doc` turns equations into pictures."""
        try:
            if int(doc.SaveFormat) not in _LEGACY_SAVE_FORMATS:
                return
            doc_id = self._document_id(doc)
        except Exception:
            _log.debug("Could not read the document format", exc_info=True)
            return
        if doc_id not in self._format_warned_docs:
            self._format_warned_docs.add(doc_id)
            self._format_warning = (
                "当前文档是旧的 .doc 格式，保存后公式会变成无法编辑的图片。"
                "请用“文件 → 另存为”改存为“Word 文档 (*.docx)”。"
            )

    def take_format_warning(self) -> Optional[str]:
        """Return the warning caused by the last insertion or conversion, if any, and clear it."""
        warning, self._format_warning = self._format_warning, None
        return warning

    @staticmethod
    def _get_active_word_and_window():
        """Return `(app, win)` attached directly to the active `_WwG` Word canvas
        (via `AccessibleObjectFromWindow` primary + `GetActiveObject` fallback)."""
        pythoncom.CoInitialize()
        fg = int(user32.GetForegroundWindow() or 0)
        pref_opus = fg if (fg and get_hwnd_class_name(fg) == "OpusApp") else 0
        wwg = _find_visible_wwg_hwnd(preferred_opus=pref_opus)
        if wwg:
            win = _word_window_from_wwg(wwg)
            if win is not None:
                try:
                    return win.Application, win
                except Exception:
                    pass
        for prog_id in ("Word.Application", "KWPS.Application"):
            try:
                app = win32com.client.GetActiveObject(prog_id)
                win = app.ActiveWindow if app.Documents.Count > 0 else None
                if wwg and not WordBridge._owns_window(app, win, wwg):
                    _log.warning("%s does not own the window in front; not using it", prog_id)
                    continue
                return app, win
            except Exception:
                continue
        return None, None

    @staticmethod
    def _owns_window(app, win, wwg: int) -> bool:
        """True if `app`, taken from the Running Object Table, is the host of the canvas `wwg`.
        Another Word / WPS instance may be registered there, with a document nobody looks at."""
        target = int(user32.GetAncestor(wintypes.HWND(wwg), GA_ROOT) or 0)
        try:
            hwnd = int(win.Hwnd or 0)
        except Exception:
            hwnd = 0
        root = int(user32.GetAncestor(wintypes.HWND(hwnd), GA_ROOT) or 0) if hwnd else 0
        if root and root == target:
            return True
        # WPS may report no usable window handle, so its process has to do unless another
        # document window is clearly the active one
        if not is_wps_application(app) or (root and get_hwnd_class_name(root) == "OpusApp"):
            return False
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(wintypes.HWND(target), ctypes.byref(pid))
        return _get_pid_process_name(int(pid.value)) != "winword.exe"

    @classmethod
    def _get_active_word(cls):
        """Attach to an already running Word.Application instance without launching a new one."""
        app, _win = cls._get_active_word_and_window()
        return app

    def _open_document(self, target_doc=None):
        """Return `(app, doc)` to work on, or raise `BridgeError` with a message for the user."""
        try:
            app = target_doc.Application if target_doc is not None else self._get_active_word()
            if app is not None and app.Documents.Count > 0:
                return app, target_doc if target_doc is not None else app.ActiveDocument
        except Exception as exc:
            _log.warning("Could not reach the active document", exc_info=True)
            raise BridgeError(WORD_BUSY_TEXT) from exc
        raise BridgeError(NO_DOCUMENT_TEXT)

    def get_caret_screen_rect(self) -> Tuple[int, int, int]:
        """Return `(screen_x, screen_y_bottom, line_height)` in physical screen pixels
        for positioning the floating popup right at the active Word cursor."""
        app, win = self._get_active_word_and_window()
        if app is not None and win is not None:
            try:
                if app.Documents.Count > 0:
                    sel = win.Selection
                    rng = sel.Range

                    # 1a. Direct Window.GetPoint on current Selection.Range
                    probe_candidates = [(rng, False)]
                    if sel.Start > 0:
                        probe_candidates.append((_sub_range(rng, sel.Start - 1, sel.Start), True))
                    if sel.End < _story_range(rng).End:
                        probe_candidates.append((_sub_range(rng, sel.End, sel.End + 1), False))

                    for cand_rng, use_right_edge in probe_candidates:
                        try:
                            res = win.GetPoint(0, 0, 0, 0, cand_rng)
                            if isinstance(res, tuple) and len(res) >= 4:
                                left, top, width, height = res[:4]
                                if left > -10000 and top > -10000 and (left != 0 or top != 0):
                                    h = max(20, int(height))
                                    x = int(left + max(0, int(width))) if use_right_edge else int(left)
                                    return (x, int(top + h), h)
                        except Exception:
                            continue
            except Exception:
                pass

        # 2. Try Win32 GetGUIThreadInfo caret rect inside `_WwG`
        caret = get_win32_caret_screen_pos()
        if caret is not None:
            return caret

        # 3. Last-resort fallback: mouse cursor or active `_WwG` center
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        wwg = _find_visible_wwg_hwnd()
        if wwg:
            rect = win32gui.GetWindowRect(wwg)
            if rect[0] <= pt.x <= rect[2] and rect[1] <= pt.y <= rect[3]:
                return (pt.x, pt.y + 16, 24)
            cx = (rect[0] + rect[2]) // 2 - 180
            cy = (rect[1] + rect[3]) // 2 - 40
            return (cx, cy, 24)

        return (pt.x, pt.y + 16, 24)

    @staticmethod
    def _batch_scope(sel) -> bool:
        """Return True when batch conversion would use the selection instead of the whole document."""
        return int(sel.End) > int(sel.Start) + 1

    @staticmethod
    def _document_id(doc) -> str:
        """Full path if available: two open documents may share the same file name."""
        try:
            return str(doc.FullName)
        except Exception:
            return str(doc.Name)

    def describe_batch_target(self) -> Optional[Tuple[str, bool]]:
        """Return `(document name, has selection)` for the document that the next
        `convert_latex_in_selection_or_doc()` will change, or None if Word cannot be read.

        That call compares window, document and selection state with this record and refuses to run
        if any of them changed while the user was confirming. The record is used once and expires."""
        self._announced_target = None
        try:
            app, _win = self._get_active_word_and_window()
            if app is None or app.Documents.Count == 0:
                return None
            doc = app.ActiveDocument
            name, has_selection = str(doc.Name), self._batch_scope(app.Selection)
            self._announced_target = _BatchTarget(
                int(_ft.LAST_OPUS_HWND),
                self._document_id(doc),
                has_selection,
                time.monotonic() + BATCH_CONFIRM_TTL_S,
            )
        except Exception:
            _log.warning("Could not describe the batch target", exc_info=True)
            return None
        return name, has_selection

    def _check_announced_target(self, announced: Optional[_BatchTarget], doc, has_selection: bool) -> None:
        """Raise unless the document about to be changed is the one the user confirmed."""
        if announced is None:
            if has_selection:
                return
            raise BridgeError("整篇转换前需要先确认目标文档，未执行转换，请重试")
        if time.monotonic() >= announced.expires_at:
            raise BridgeError("确认已过期，未执行转换，请重试")
        current = (int(_ft.LAST_OPUS_HWND), self._document_id(doc), has_selection)
        if current != announced[:3]:
            raise BridgeError("当前窗口、文档或选区已改变，未执行转换，请重试")

    @staticmethod
    def _attach_equation_metadata(
        edit: _DocEdit,
        doc,
        omath_rng,
        raw_latex: str,
        reuse_name: Optional[str] = None,
    ) -> Optional[str]:
        """Attach 100% lossless LaTeX source to `omath_rng` using a hidden Word bookmark
        (`_WTX_<12hex>`) + `doc.Variables(bm_name)` — zero `<w:sdt>` Content Controls, so
        multi-line selection + `Backspace` works natively and Word never injects `\\x0b` breaks.

        A second variable keeps the fingerprint of the inserted equation, so later manual edits in
        Word can be told apart from the stored source."""
        raw_clean = OMMLEngine.strip_delimiters(raw_latex)
        if not raw_clean:
            return None

        if reuse_name and reuse_name.startswith(WTX_BOOKMARK_PREFIX):
            bm_name = reuse_name
        else:
            bm_name = f"{WTX_BOOKMARK_PREFIX}{uuid.uuid4().hex[:12].upper()}"

        # Attach the hidden bookmark and raw LaTeX inside the undo record, and defer reading
        # `WordOpenXML` until after `EndCustomRecord()`: in Microsoft Word, `WordOpenXML`
        # followed by `Bookmarks.Add` (even across separate equations in one batch) breaks `Undo`.
        try:
            with _hidden_bookmarks(doc):
                if doc.Bookmarks.Exists(bm_name):
                    doc.Bookmarks(bm_name).Delete()
                doc.Bookmarks.Add(bm_name, omath_rng)
            edit.set_variable(bm_name, raw_clean)
            # Clear any stale fingerprint immediately so a failed deferred read cannot leave an old one
            edit.set_variable(bm_name + WTX_FINGERPRINT_SUFFIX, "none")
        except Exception:
            _log.warning("Could not store the LaTeX source of an equation", exc_info=True)
            try:
                with _hidden_bookmarks(doc):
                    if doc.Bookmarks.Exists(bm_name):
                        doc.Bookmarks(bm_name).Delete()
            except Exception:
                pass
            return None

        try:
            snap_rng = omath_rng.Duplicate
        except Exception:
            snap_rng = omath_rng

        def _write_fingerprint() -> None:
            xml = ""
            try:
                xml = snap_rng.WordOpenXML
            except Exception:
                _log.debug("Snapshot range invalidated before reading equation XML", exc_info=True)
            fp = omml_fingerprint(xml) if xml else None
            if not fp:
                try:
                    with _hidden_bookmarks(doc):
                        if doc.Bookmarks.Exists(bm_name):
                            xml = doc.Bookmarks(bm_name).Range.WordOpenXML
                    fp = omml_fingerprint(xml) if xml else None
                except Exception:
                    _log.info("Host cannot export equation XML; manual edits will not be detected")
                    return
            if not fp:
                return
            fp_name = bm_name + WTX_FINGERPRINT_SUFFIX
            try:
                doc.Variables(fp_name).Value = fp
            except Exception:
                doc.Variables.Add(fp_name, fp)

        edit.defer_after_close(_write_fingerprint)
        return bm_name

    @staticmethod
    def _stored_latex(doc, bm_name: str) -> str:
        try:
            return str(doc.Variables(bm_name).Value or "").strip()
        except Exception:
            return ""

    @staticmethod
    def _has_text_outside_bookmark(bm_rng, om_rng) -> bool:
        """True if the equation holds text beyond its bookmark, i.e. added in Word later on."""
        try:
            bm_s, bm_e = int(bm_rng.Start), int(bm_rng.End)
            om_s, om_e = int(om_rng.Start), int(om_rng.End)
            extra = ""
            if om_s < bm_s:
                extra += _sub_range(om_rng, om_s, min(bm_s, om_e)).Text or ""
            if om_e > bm_e:
                extra += _sub_range(om_rng, max(bm_e, om_s), om_e).Text or ""
            return bool(extra.strip(_BLANK_CHARS + "\u2061"))
        except Exception:
            _log.debug("Could not compare an equation with its bookmark", exc_info=True)
            return True

    def _latex_from_bookmark(self, doc, bm, om_rng) -> Tuple[str, bool]:
        """Return `(source, complete)` for the equation `om_rng` marked by the bookmark `bm`.

        The source is the stored one, or the decompiled current content if the equation was edited
        in Word since. Without a fingerprint only text outside the bookmark shows such an edit.
        `complete` is False if the edit could not be read: the source then lacks part of it."""
        bm_name = str(bm.Name)
        latex = self._stored_latex(doc, bm_name)
        if not latex:
            return "", True
        saved = self._stored_latex(doc, bm_name + WTX_FINGERPRINT_SUFFIX)
        xml, current = "", None
        try:
            xml = om_rng.WordOpenXML
            current = omml_fingerprint(xml)
        except Exception:
            _log.warning("Could not compare an equation with its stored source", exc_info=True)
        if saved.startswith("v1:") and current:
            edited = current != saved
        else:
            edited = self._has_text_outside_bookmark(bm.Range, om_rng)
        if not edited:
            return latex, True
        try:
            decompiled = (self.engine.omml_to_latex_fallback(xml) or "").strip()
        except Exception:
            _log.warning("Could not decompile an edited equation", exc_info=True)
            decompiled = ""
        return (decompiled, True) if decompiled else (latex, False)

    @staticmethod
    def _numbered_line(para) -> Optional[NumberedLine]:
        """Recognize a right-numbered equation line (`\\t <OMath> \\t (1-1)`).

        The paragraph may contain nothing else, so prose that merely ends in `(J)` never matches.
        A typed label needs a digit or an existing reference bookmark. Only a SEQ field
        makes it managed. Hidden bookmarks have to be visible (`_hidden_bookmarks`)."""
        try:
            p_rng = para.Range
            if "\t" not in (p_rng.Text or "") or p_rng.OMaths.Count != 1:
                return None
            om_rng = p_rng.OMaths.Item(1).Range
            p_start = int(p_rng.Start)
            p_body_end = _para_body_end(para)
            invisible = re.compile("[\u2060\u2061\u200b\x13\x14\x15]")
            before = invisible.sub("", _sub_range(p_rng, p_start, int(om_rng.Start)).Text or "")
            tail_rng = _sub_range(p_rng, int(om_rng.End), max(int(om_rng.End), p_body_end))
            after = invisible.sub("", tail_rng.Text or "")
            m_num = re.fullmatch(r"\s*\t\s*(\([0-9A-Za-z.\-]+\)|\[[0-9A-Za-z.\-]+\])\s*", after)
            if before.strip() or m_num is None:
                return None
            label = m_num.group(1)

            xref_bm = ""
            label_start, label_end = 0, 0
            bms = tail_rng.Bookmarks
            for i in range(1, bms.Count + 1):
                bm = bms.Item(i)
                if str(bm.Name or "").startswith(WTX_XREF_BOOKMARK_PREFIX):
                    xref_bm = str(bm.Name)
                    label_start, label_end = int(bm.Range.Start), int(bm.Range.End)
                    break
            has_seq = False
            fields = tail_rng.Fields
            for i in range(1, fields.Count + 1):
                if re.match(r"\s*SEQ\b", str(fields.Item(i).Code.Text or ""), re.IGNORECASE):
                    has_seq = True
                    break
            # Referencing a typed label also creates a bookmark. It remains user text.
            if not (xref_bm or has_seq) and not re.search(r"\d", label):
                return None
            if not xref_bm:
                # The number runs from its opening bracket to the paragraph mark, fields included
                opening = _sub_range(tail_rng, int(tail_rng.Start), int(tail_rng.End))
                if not WordBridge._exec_word_find(opening, label[0]):
                    return None
                label_start, label_end = int(opening.Start), int(tail_rng.End)
            return NumberedLine(label, has_seq, xref_bm, label_start, label_end)
        except Exception:
            _log.debug("Could not inspect a paragraph for an equation number", exc_info=True)
            return None

    def _extract_omath_latex(self, doc, omath) -> Tuple[str, bool]:
        """Return (LaTeX, complete), including the bookmark's manual-edit status."""
        om_rng = omath.Range
        try:
            bms = om_rng.Bookmarks
            for b_i in range(1, bms.Count + 1):
                bm = bms.Item(b_i)
                if str(bm.Name or "").startswith(WTX_BOOKMARK_PREFIX):
                    val, complete = self._latex_from_bookmark(doc, bm, om_rng)
                    if val:
                        return val, complete
        except Exception:
            pass
        try:
            xml = om_rng.WordOpenXML
            latex = (
                OMMLEngine.extract_latex_from_openxml(xml)
                or self.engine.omml_to_latex_fallback(xml)
                or ""
            ).strip()
            return latex, bool(latex)
        except Exception:
            return "", False

    def inspect_equation_for_reedit(self, target_doc=None) -> Optional[EditSessionContext]:
        """Check if the Word cursor is inside or adjacent to an equation.
        If so, extract its LaTeX source:
          1. Hidden `_WTX_*` bookmark + `doc.Variables` (100% lossless original LaTeX)
          2. Legacy `<w:sdt>` ContentControls (for equations inserted by earlier versions)
          3. Structural OMML -> LaTeX fallback decompiler for any native Word equation."""
        try:
            app, doc = self._open_document(target_doc)
        except BridgeError:
            return None

        try:
            sel = app.Selection
            anchor = sel.Range
            story_type = _story_type(sel)
            story_end = int(_story_range(anchor).End)
            probe_ranges = [anchor]

            # If cursor is collapsed right before or after an equation, also probe 1 char left/right
            if sel.Start == sel.End and sel.Start > 0:
                probe_ranges.append(_sub_range(anchor, sel.Start - 1, sel.Start))
            if sel.Start == sel.End and sel.End < story_end:
                probe_ranges.append(_sub_range(anchor, sel.End, sel.End + 1))

            def _context(rng, latex: str, was_display: bool, bookmark: Optional[str] = None) -> EditSessionContext:
                number = self._numbered_line(rng.Paragraphs.Item(1)) if rng.OMaths.Count > 0 else None
                managed = number is not None and number.is_managed
                return EditSessionContext(
                    doc_name=doc.Name,
                    range_start=int(rng.Start),
                    range_end=int(rng.End),
                    original_latex=latex,
                    was_display=was_display or number is not None,
                    bookmark_name=bookmark,
                    was_numbered=managed,
                    story_type=story_type,
                    source_text=rng.Text or "",
                    number_label=number.label if number is not None else "",
                    doc_id=self._document_id(doc),
                )

            with _hidden_bookmarks(doc):
                # 1. Check hidden _WTX_* Bookmark + doc.Variables first (100% lossless, zero <w:sdt>!)
                for rng in probe_ranges:
                    bm_collections = []
                    try:
                        bm_collections.append(rng.Bookmarks)
                    except Exception:
                        pass
                    try:
                        if rng.OMaths.Count > 0:
                            bm_collections.append(rng.OMaths.Item(1).Range.Bookmarks)
                    except Exception:
                        pass

                    for bms in bm_collections:
                        try:
                            cnt = bms.Count
                        except Exception:
                            continue
                        for i in range(1, cnt + 1):
                            try:
                                bm = bms.Item(i)
                                bm_name = str(bm.Name or "")
                                if not bm_name.startswith(WTX_BOOKMARK_PREFIX):
                                    continue
                                if not self._stored_latex(doc, bm_name):
                                    continue
                                bm_rng = bm.Range
                                omath = None
                                if bm_rng.OMaths.Count > 0:
                                    # Word clips `bm.Range.OMaths.Item(1)` to the bookmark bounds; resolve
                                    # the enclosing equation from the paragraph so appended edits are seen.
                                    bm_s, bm_e = int(bm_rng.Start), int(bm_rng.End)
                                    try:
                                        p_omaths = bm_rng.Paragraphs.Item(1).Range.OMaths
                                        for j in range(1, p_omaths.Count + 1):
                                            cand = p_omaths.Item(j)
                                            cs, ce = int(cand.Range.Start), int(cand.Range.End)
                                            if cs < bm_e and ce > bm_s:
                                                omath = cand
                                                break
                                    except Exception:
                                        omath = None
                                    if omath is None:
                                        omath = bm_rng.OMaths.Item(1)
                                elif rng.OMaths.Count > 0:
                                    omath = rng.OMaths.Item(1)
                                else:
                                    continue  # the equation itself is gone; only prose is left here
                                om_rng = omath.Range
                                latex, complete = self._latex_from_bookmark(doc, bm, om_rng)
                                ctx = _context(om_rng, latex, omath.Type == WD_OMATH_DISPLAY, bm_name)
                                ctx.has_unread_content = not complete
                                return ctx
                            except Exception:
                                _log.debug("Skipped an unreadable equation bookmark", exc_info=True)
                                continue

                # 2. Legacy WordTeX hidden ContentControl (<w:sdt>) support for older documents
                for rng in probe_ranges:
                    candidates = []
                    try:
                        ccs = rng.ContentControls
                        candidates.extend(ccs.Item(i) for i in range(1, ccs.Count + 1))
                    except Exception:
                        pass
                    try:
                        if rng.ParentContentControl is not None:
                            candidates.append(rng.ParentContentControl)
                    except Exception:
                        pass
                    for cc in candidates:
                        try:
                            tag = str(cc.Tag or "")
                            latex = OMMLEngine.decode_latex_tag(tag) if tag.startswith(WORDTEX_TAG_PREFIX) else None
                            if not latex:
                                continue
                            cc_rng = cc.Range
                            was_disp = cc_rng.OMaths.Count > 0 and cc_rng.OMaths.Item(1).Type == WD_OMATH_DISPLAY
                            full = _sub_range(
                                anchor, max(0, int(cc_rng.Start) - 1), min(story_end, int(cc_rng.End) + 1)
                            )
                            return _context(full, latex, was_disp)
                        except Exception:
                            _log.debug("Skipped an unreadable content control", exc_info=True)

                # 3. Fallback: Native Word OMath equation not inserted by WordTeX
                for rng in probe_ranges:
                    try:
                        if rng.OMaths.Count > 0:
                            omath = rng.OMaths.Item(1)
                            om_rng = omath.Range
                            xml = om_rng.WordOpenXML
                            latex = (
                                OMMLEngine.extract_latex_from_openxml(xml)
                                or OMMLEngine.omml_to_latex_fallback(xml)
                            )
                            if latex:
                                return _context(om_rng, latex, omath.Type == WD_OMATH_DISPLAY)
                    except Exception:
                        _log.debug("Could not decompile a native equation", exc_info=True)
        except Exception:
            _log.exception("Could not inspect the equation at the cursor")
            return None

        return None

    def _build_display_carrier_openxml(
        self,
        latex: str,
        math_font: str,
        macros: Dict[str, str] | None,
        font_size_pt: float | None,
    ) -> str:
        """Build an inline-paragraph `<w:p><m:oMath>...</m:oMath></w:p>` package whose inner
        `<m:oMath>` is compiled with native `display=True` metrics (so setting `om.Type = WD_OMATH_DISPLAY`
        neither splits extra paragraphs on `InsertXML` nor double-scales fractions)."""
        raw_clean = self.engine.strip_delimiters(latex)
        omml_node = self.engine.latex_to_omml_element(
            raw_clean,
            math_font=math_font,
            display=True,
            macros=macros,
            font_size_pt=font_size_pt,
            display_math_style=True,
        )
        inner_omath = (
            omml_node.find(f"{{{M_NS}}}oMath")
            if ET.QName(omml_node).localname == "oMathPara"
            else omml_node
        )
        omml_xml = ET.tostring(inner_omath if inner_omath is not None else omml_node, encoding="unicode")
        tag_val = self.engine.encode_latex_tag(raw_clean)
        return f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<pkg:package xmlns:pkg="{PKG_NS}">
  <pkg:part pkg:name="/_rels/.rels" pkg:contentType="application/vnd.openxmlformats-package.relationships+xml">
    <pkg:xmlData>
      <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
        <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
      </Relationships>
    </pkg:xmlData>
  </pkg:part>
  <pkg:part pkg:name="/word/document.xml" pkg:contentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml">
    <pkg:xmlData>
      <w:document xmlns:w="{W_NS}" xmlns:m="{M_NS}" xmlns:w15="{W15_NS}">
        <w:body><!--{tag_val}--><w:p>{omml_xml}</w:p></w:body>
      </w:document>
    </pkg:xmlData>
  </pkg:part>
</pkg:package>"""

    def insert_equation(
        self,
        latex: str,
        mode: str = "inline",  # "inline" | "display" | "numbered"
        math_font: str = "Latin Modern Math",
        numbering_style: str = "paren",
        macros: Dict[str, str] | None = None,
        edit_ctx: EditSessionContext | None = None,
        target_doc=None,
        font_size_pt: float = 12.0,
        display_math_style: bool = False,
        axmath_display_style: Optional[bool] = None,
    ) -> Tuple[bool, str]:
        """Compile `latex` and insert it into the active Word document.

        Modes:
          - `inline`: Inline equation at cursor (`Enter`)
          - `display`: Standalone centered display equation (`Ctrl+Enter`)
          - `numbered`: Centered display equation + right-aligned auto-updating SEQ field (`Ctrl+Shift+Enter`)
        """
        if axmath_display_style is not None:
            display_math_style = bool(axmath_display_style)

        try:
            app, doc = self._open_document(target_doc)
        except BridgeError as exc:
            return False, str(exc)
        raw_clean = self.engine.strip_delimiters(latex)
        is_wps = is_wps_application(app)

        try:
            if mode == "display":
                pkg_xml = self._build_display_carrier_openxml(
                    latex,
                    math_font=math_font,
                    macros=macros,
                    font_size_pt=font_size_pt,
                )
            elif mode == "numbered":
                pkg_xml = self.engine.build_word_openxml(
                    latex,
                    math_font=math_font,
                    display=False,
                    macros=macros,
                    embed_metadata=True,
                    font_size_pt=font_size_pt,
                    display_math_style=True,
                    strip_nary_height_strut=is_wps,
                )
            else:
                pkg_xml = self.engine.build_word_openxml(
                    latex,
                    math_font=math_font,
                    display=False,
                    macros=macros,
                    embed_metadata=True,
                    font_size_pt=font_size_pt,
                    display_math_style=display_math_style,
                    strip_nary_height_strut=is_wps,
                )
        except LatexSyntaxError as exc:
            return False, str(exc)
        except Exception as exc:
            return False, f"LaTeX 解析失败: {exc}"

        try:
            sel = app.Selection
            _require_editable_story(sel, numbered=mode == "numbered")
            replace_rng = self._reedit_range(doc, sel, edit_ctx) if edit_ctx is not None else None
            edit = _DocEdit(app, doc, sel.Range, "WordTeX 公式插入").open()
        except BridgeError as exc:
            return False, str(exc)
        except Exception as exc:
            _log.exception("Could not read the cursor position")
            return False, f"无法读取光标位置，文档未作改动: {exc}"

        static_prefix: Optional[str] = None
        with edit:
            try:
                in_place = False
                managed_number = False
                reuse_bm: Optional[str] = None
                if replace_rng is None:
                    edit.protect(int(sel.Start), int(sel.End))
                else:
                    reuse_bm = edit_ctx.bookmark_name
                    start = int(replace_rng.Start)
                    para = replace_rng.Paragraphs.Item(1)
                    with _hidden_bookmarks(doc):
                        number = self._numbered_line(para)
                    managed_number = number is not None and number.is_managed
                    # A typed number is the user's text: swap the equation and leave the rest alone
                    in_place = number is not None and (mode == "numbered" or not managed_number)
                    if in_place or not managed_number:
                        edit.protect(start, int(replace_rng.End))
                        self._delete_equation(edit, replace_rng)
                    else:
                        # Numbered -> unnumbered display/inline: the line holds only equation and number
                        start = int(para.Range.Start)
                        body = _sub_range(replace_rng, start, _para_body_end(para))
                        if _text_with_hidden(body) != (body.Text or ""):
                            raise BridgeError("该行含有隐藏文字，未作替换；请先显示并移走隐藏文字")
                        edit.protect(start, int(body.End))
                        edit.delete(body)
                        para.Format.TabStops.ClearAll()
                    sel.SetRange(start, start)

                if in_place:
                    self._insert_inline_xml(edit, doc, sel, pkg_xml, raw_latex=raw_clean, reuse_bm=reuse_bm)
                    if managed_number:
                        eq_para_upd = sel.Paragraphs.Item(1)
                        self._strip_soft_breaks_in_range(eq_para_upd.Range)
                        self._apply_numbered_layout(eq_para_upd, self._compute_active_column_width(eq_para_upd))
                        end_p = _para_body_end(eq_para_upd)
                        sel.SetRange(end_p, end_p)
                elif mode == "display":
                    self._insert_display_xml(edit, doc, sel, pkg_xml, raw_latex=raw_clean, reuse_bm=reuse_bm)
                elif mode == "numbered":
                    static_prefix = self._insert_numbered_equation(
                        edit,
                        doc,
                        sel,
                        pkg_xml,
                        numbering_style,
                        raw_latex=raw_clean,
                        reuse_bm=reuse_bm,
                    )
                else:
                    self._insert_inline_xml(edit, doc, sel, pkg_xml, raw_latex=raw_clean, reuse_bm=reuse_bm)
                self._set_document_math_font(doc, math_font)
            except Exception as exc:
                _log.exception("Word equation insertion failed (mode=%s)", mode)
                return False, edit.failure_text("Word 写入失败", exc)

        self._note_legacy_format(doc)
        # Focus only after repainting is back on, so Word paints the final equation in one frame
        if target_doc is None:
            self.focus_word_window()
        if static_prefix:
            return (
                True,
                f"OK（未检测到标题1自动编号，章号前缀“{static_prefix}”为静态文本，后续修改章节标题不会自动更新）",
            )
        return True, "OK"

    @staticmethod
    def _set_document_math_font(doc, math_font: str) -> None:
        """Make the document's default math font match if the user hasn't configured it."""
        try:
            if math_font and doc.OMathFontName != math_font:
                doc.OMathFontName = math_font
        except Exception:
            pass

    @staticmethod
    def _reedit_range(doc, sel, ctx: EditSessionContext):
        """Return the range of the equation being re-edited, or raise if it is no longer there."""
        moved = BridgeError("原公式的位置或内容已改变，未作替换；请把光标放回公式后重新编辑")
        if ctx.doc_name != doc.Name or (ctx.doc_id and ctx.doc_id != WordBridge._document_id(doc)):
            raise BridgeError("当前文档已不是打开公式时的文档，未作替换；请回到原文档重试")
        if ctx.has_unread_content:
            raise BridgeError("该公式含有在 Word 中添加、无法读取的内容，替换会丢失它们，未作替换；请直接在 Word 中修改")
        anchor = sel.Range
        if _story_type(sel) != ctx.story_type or int(ctx.range_end) > int(_story_range(anchor).End):
            raise moved
        rng = _sub_range(anchor, ctx.range_start, ctx.range_end)
        if ctx.source_text is not None and (rng.Text or "") != ctx.source_text:
            raise moved
        if rng.OMaths.Count == 0:
            raise moved
        return rng

    @staticmethod
    def _delete_equation(edit: _DocEdit, rng) -> None:
        """Delete an equation, including the hidden content control of older WordTeX versions."""
        try:
            ccs = rng.ContentControls
            legacy = [ccs.Item(i) for i in range(1, ccs.Count + 1)]
            legacy = [cc for cc in legacy if str(cc.Tag or "").startswith(WORDTEX_TAG_PREFIX)]
        except Exception:
            legacy = []
        if not legacy:
            edit.delete(rng)
            return
        for cc in reversed(legacy):
            cc.LockContentControl = False
            cc.LockContents = False
            cc.Delete(True)
            edit.mark_changed()

    @staticmethod
    def _ensure_equation_line_clearance(para, is_display_line: bool = False) -> None:
        """Prevent tall `\\displaystyle` equations from being vertically clipped or overlapping
        adjacent lines when the document template uses fixed line height (`固定值 20 磅`,
        `wdLineSpaceExactly = 4`) or strict CJK document line grids (`对齐到网格`). Switching
        `Exactly N pt` -> `AtLeast N pt` keeps normal text lines at exact `N pt` spacing while
        allowing tall equation lines to expand cleanly."""
        try:
            pf = para.Format
            was_exact = (pf.LineSpacingRule == WD_LINE_SPACE_EXACTLY)
            if was_exact:
                cur_spacing = float(pf.LineSpacing)
                pf.LineSpacingRule = WD_LINE_SPACE_AT_LEAST
                pf.LineSpacing = cur_spacing
            if is_display_line or was_exact:
                pf.DisableLineHeightGrid = True
        except Exception:
            pass

    @staticmethod
    def _zero_paragraph_indents(pf) -> None:
        """Zero out both character-unit (`首行缩进 2 字符`) and point-based paragraph indents
        so Display and Numbered equations never shift off-center."""
        for attr in (
            "CharacterUnitFirstLineIndent",
            "CharacterUnitLeftIndent",
            "CharacterUnitRightIndent",
            "FirstLineIndent",
            "LeftIndent",
            "RightIndent",
        ):
            try:
                setattr(pf, attr, 0)
            except Exception:
                pass

    @staticmethod
    def _apply_numbered_layout(para, col_width: float) -> None:
        """Center tab for the equation, right tab for its number, and no indents."""
        pf = para.Format
        WordBridge._zero_paragraph_indents(pf)
        pf.Alignment = WD_ALIGN_PARAGRAPH_LEFT  # Left align so Center & Right tab stops govern layout
        pf.TabStops.ClearAll()
        pf.TabStops.Add(col_width / 2.0, WD_ALIGN_TAB_CENTER, WD_TAB_LEADER_SPACES)
        pf.TabStops.Add(col_width, WD_ALIGN_TAB_RIGHT, WD_TAB_LEADER_SPACES)
        WordBridge._ensure_equation_line_clearance(para, is_display_line=True)

    @staticmethod
    def _prepare_standalone_equation_paragraph(edit: _DocEdit, sel) -> None:
        """Ensure the cursor sits on a clean empty paragraph for a Display or Numbered equation
        with ZERO extra blank lines above and ZERO extra blank lines below."""
        if sel.Range.End > sel.Range.Start:
            edit.delete(sel.Range)

        anchor = sel.Range
        para = sel.Paragraphs.Item(1)
        p_start = para.Range.Start
        p_body_end = _para_body_end(para)
        prefix_raw = _text_with_hidden(_sub_range(anchor, p_start, sel.Range.Start), field_codes=True)
        suffix_raw = _text_with_hidden(_sub_range(anchor, sel.Range.End, p_body_end), field_codes=True)
        # Page, column and section breaks, hidden text and index entries are content, so only real
        # blanks may be cleared
        has_prefix = bool(prefix_raw.strip(_BLANK_CHARS))
        has_suffix = bool(suffix_raw.strip(_BLANK_CHARS))

        if not has_prefix and not has_suffix:
            # Cursor is already on an empty/whitespace-only paragraph: clear stray spaces and reuse it!
            edit.delete(_sub_range(anchor, p_start, p_body_end))
            sel.SetRange(p_start, p_start)
            return

        if has_prefix and not has_suffix:
            # At end of non-empty text line: move onto a single fresh line below
            edit.delete(_sub_range(anchor, sel.Range.End, p_body_end))
            sel.TypeParagraph()
            return

        if not has_prefix and has_suffix:
            # At start of non-empty text line: split an empty line above suffix and step back onto it
            if sel.Range.Start > p_start:
                edit.delete(_sub_range(anchor, p_start, sel.Range.Start))
                sel.SetRange(p_start, p_start)
            sel.TypeParagraph()
            sel.SetRange(p_start, p_start)
            return

        # Mid-sentence (both prefix and suffix non-empty): split cleanly into [prefix, empty_eq_line, suffix]
        sel.TypeParagraph()
        eq_pos = sel.Range.Start
        sel.TypeParagraph()
        sel.SetRange(eq_pos, eq_pos)

    @staticmethod
    def _strip_soft_breaks_in_range(rng) -> None:
        """Strip any manual line breaks (`\\x0b` / `↓`) inside `rng` without touching `OMath`."""
        txt = rng.Text or ""
        if "\x0b" not in txt:
            return
        start = rng.Start
        end = rng.End
        pos = end - 1
        while pos >= start:
            ch_rng = _sub_range(rng, pos, pos + 1)
            if ch_rng.Text == "\x0b":
                ch_rng.Delete()
            pos -= 1

    @staticmethod
    def _insert_xml_at(edit: _DocEdit, anchor, start_pos: int, pkg_xml: str):
        """Insert `pkg_xml` and return `(omath, merged)` for the equation that really arrived.

        `merged` means Word joined it with an equation that was already touching the cursor."""
        story = _story_range(anchor)
        before_end = int(story.End)
        paras_before = int(story.Paragraphs.Count)
        omaths_before = int(story.OMaths.Count)
        _sub_range(anchor, start_pos, start_pos).InsertXML(pkg_xml)
        story = _story_range(anchor)
        story_end = int(story.End)
        delta = story_end - before_end
        om = None
        merged = False
        if delta > 0:
            edit.mark_changed()
            omaths = _sub_range(anchor, start_pos, min(story_end, start_pos + delta + 2)).OMaths
            for i in range(1, omaths.Count + 1):
                cand = omaths.Item(i)
                om_start, om_end = int(cand.Range.Start), int(cand.Range.End)
                if om_end <= start_pos:
                    continue
                if om_start < start_pos + delta:
                    # No additional equation in the story: Word joined ours with a neighbour
                    om, merged = cand, int(story.OMaths.Count) <= omaths_before
                    break
        if om is None:
            raise BridgeError("插入后没有找到公式，宿主程序可能不支持该内容")

        # Only trim a trailing break that InsertXML injected, never one the user already had there
        after_om = int(om.Range.End)
        if after_om < start_pos + delta:
            trail_rng = _sub_range(anchor, after_om, min(story_end, after_om + 1))
            extra_para = int(story.Paragraphs.Count) > paras_before
            if (extra_para and trail_rng.Text == "\r" and after_om < story_end - 1) or trail_rng.Text == "\x0b":
                trail_rng.Delete()
        return om, merged

    @staticmethod
    def _insert_inline_xml(
        edit: _DocEdit,
        doc,
        sel,
        pkg_xml: str,
        raw_latex: str = "",
        reuse_bm: Optional[str] = None,
    ) -> None:
        """Insert native `<m:oMath>...</m:oMath>` strictly inline without `<w:sdt>`,
        without intermediate `Display -> Inline` layout jumps on empty paragraphs,
        and without leaving any visible space dot (`·`), paragraph break (`\\r`), or soft break (`\\x0b`)."""
        start_pos = sel.Range.Start
        if sel.Range.End > start_pos:
            edit.delete(sel.Range)

        anchor = sel.Range
        ins_rng = _sub_range(anchor, start_pos, start_pos)
        # On a completely empty paragraph, bare `<w:p><m:oMath>...</m:oMath></w:p>` is treated by Word's
        # OpenXML importer as `wdOMathDisplay` (centered). Placing a zero-width Word Joiner (`U+2060`) run
        # BEFORE `<m:oMath>` inside `<w:p>` makes Word import `<m:oMath>` directly as `wdOMathInline` (`1`)
        # on frame 0 (zero center->left jump, zero gray `·` space dot), AND keeps `U+2060` safely to the
        # left of `<m:oMath>` so pressing Backspace after the equation immediately edits/deletes the equation
        # itself instead of deleting the run and flipping the equation into Display mode!
        try:
            cur_p_txt = (ins_rng.Paragraphs.Item(1).Range.Text or "").rstrip("\r\x07")
            if not cur_p_txt:
                # Match `<w:p><m:oMath>` AND `<w:p><m:oMath xmlns:...>` emitted by lxml (but NOT `<m:oMathPara>`!)
                pkg_xml = re.sub(
                    r"<w:p><m:oMath(?=[>\s])",
                    "<w:p><w:r><w:t>\u2060</w:t></w:r><m:oMath",
                    pkg_xml,
                    count=1,
                )
        except Exception:
            pass

        om, merged = WordBridge._insert_xml_at(edit, anchor, start_pos, pkg_xml)
        if om.Type != WD_OMATH_INLINE:
            om.Type = WD_OMATH_INLINE
        # The source of one part must not be stored as the source of a merged equation
        if raw_latex and not merged:
            WordBridge._attach_equation_metadata(edit, doc, om.Range, raw_latex, reuse_name=reuse_bm)
        end_cursor = om.Range.End

        sel.SetRange(end_cursor, end_cursor)
        WordBridge._ensure_equation_line_clearance(sel.Paragraphs.Item(1), is_display_line=False)
        # Step across Word's zero-width End-of-OMath boundary (keeps sel.Start == end_cursor while
        # exiting OMath so subsequent typing / tab-numbering lands outside the equation box!)
        try:
            if sel.OMaths.Count > 0:
                sel.MoveRight(1, 1)
                if sel.Range.Start > end_cursor:
                    sel.SetRange(end_cursor, end_cursor)
            if sel.Font.Italic == -1:
                sel.Font.Italic = False
        except Exception:
            pass

    @staticmethod
    def _insert_display_xml(
        edit: _DocEdit,
        doc,
        sel,
        pkg_xml: str,
        raw_latex: str = "",
        reuse_bm: Optional[str] = None,
    ) -> None:
        """Insert a standalone centered Display equation (`Ctrl+Enter`) with ZERO blank lines
        above, ZERO `\\x0b` soft line breaks, and ZERO extra blank lines below."""
        WordBridge._prepare_standalone_equation_paragraph(edit, sel)

        om, merged = WordBridge._insert_xml_at(edit, sel.Range, int(sel.Range.Start), pkg_xml)
        om.Type = WD_OMATH_DISPLAY
        eq_para = om.Range.Paragraphs.Item(1)
        WordBridge._strip_soft_breaks_in_range(eq_para.Range)

        pf = eq_para.Format
        WordBridge._zero_paragraph_indents(pf)
        pf.Alignment = WD_ALIGN_PARAGRAPH_CENTER
        WordBridge._ensure_equation_line_clearance(eq_para, is_display_line=True)

        if raw_latex and not merged:
            WordBridge._attach_equation_metadata(edit, doc, om.Range, raw_latex, reuse_name=reuse_bm)

        # Leave cursor cleanly at the end of the equation paragraph (outside OMath end sentinel,
        # with zero trailing TypeParagraph so no blank line is added below!)
        end_pos = _para_body_end(eq_para)
        sel.SetRange(end_pos, end_pos)
        try:
            sel.EndKey(WD_LINE)
        except Exception:
            pass

    @staticmethod
    def _parse_chinese_numeral(cn: str) -> Optional[int]:
        """Parse Chinese chapter numerals (`一` -> 1, `十` -> 10, `十二` -> 12, `二十三` -> 23)."""
        digits = {
            "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
            "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
        }
        units = {"十": 10, "百": 100}
        total = 0
        cur = 0
        has_any = False
        for ch in cn:
            if ch in digits:
                cur = digits[ch]
                has_any = True
            elif ch in units:
                u = units[ch]
                total += (cur if cur > 0 else 1) * u
                cur = 0
                has_any = True
            else:
                return None
        total += cur
        return total if (has_any and total > 0) else None

    @classmethod
    def _extract_chapter_num_from_heading_text(cls, text: str) -> Optional[str]:
        s = (text or "").strip()
        if not s:
            return None
        # 1. "第1章" / "第 12 章" / "Chapter 2"
        m_ar = re.search(r"(?:第\s*([0-9]+)\s*[章节篇部分]|(?:chapter|chap\.?)\s*([0-9]+))", s, re.IGNORECASE)
        if m_ar:
            val = int(m_ar.group(1) or m_ar.group(2))
            if val > 0:
                return str(val)
        # 2. "第一章" / "第十二章"
        m_cn = re.search(r"第\s*([零〇一二两三四五六七八九十百]+)\s*[章节篇部分]", s)
        if m_cn:
            parsed = cls._parse_chinese_numeral(m_cn.group(1))
            if parsed:
                return str(parsed)
        # 3. Leading digits "1 绪论" / "1.1 ..." / "2、方法"
        m_lead_num = re.match(r"^([0-9]+)(?=$|[\s.、．:：\-])", s)
        if m_lead_num and int(m_lead_num.group(1)) > 0:
            return str(int(m_lead_num.group(1)))
        # 4. Leading Chinese numeral "一、绪论" / "二 方法"
        m_lead_cn = re.match(r"^([一二三四五六七八九十百]+)(?=$|[\s.、．:：])", s)
        if m_lead_cn:
            parsed = cls._parse_chinese_numeral(m_lead_cn.group(1))
            if parsed:
                return str(parsed)
        return None

    @staticmethod
    def _body_position(rng) -> Optional[int]:
        """Return the main-text position of `rng`, or that of its note mark / text box anchor."""
        story = _story_type(rng)
        try:
            if story == WD_MAIN_TEXT_STORY:
                return int(rng.Start)
            if story == 2:
                return int(rng.Footnotes.Item(1).Reference.Start)
            if story == 3:
                return int(rng.Endnotes.Item(1).Reference.Start)
            if story == WD_TEXT_FRAME_STORY:
                return int(rng.ShapeRange.Item(1).Anchor.Start)
        except Exception:
            _log.debug("Could not map a range to the main text", exc_info=True)
        return None

    @staticmethod
    def _is_heading_1(para) -> bool:
        try:
            if int(para.OutlineLevel) == WD_OUTLINE_LEVEL_1:
                return True
        except Exception:
            pass
        try:
            sname = str(para.Style.NameLocal or "").strip()
            return sname.startswith(("标题 1", "标题1", "Heading1")) or sname.lower().startswith("heading 1")
        except Exception:
            return False

    @classmethod
    def _find_preceding_heading_1(cls, doc, eq_start: int):
        """Return the last level-1 heading before `eq_start`, letting Word search instead of
        reading every paragraph through COM."""
        found = None
        errors = 0
        for by_style in (True, False):
            try:
                rng = doc.Range(0, eq_start)
                f = rng.Find
                f.ClearFormatting()
                f.Text = ""
                if by_style:
                    f.Style = doc.Styles(WD_STYLE_HEADING_1)
                else:
                    f.ParagraphFormat.OutlineLevel = WD_OUTLINE_LEVEL_1
                f.Forward = False
                f.Wrap = WD_FIND_STOP
                f.Format = True
                f.MatchWildcards = False
                if not f.Execute():
                    continue
                paras = rng.Paragraphs
                para = paras.Item(paras.Count)
                start = int(para.Range.Start)
                if start < eq_start and cls._is_heading_1(para) and (found is None or start > int(found.Range.Start)):
                    found = para
            except Exception:
                errors += 1
        if found is None and errors:
            # Host without formatted search: read the paragraphs one by one
            paras = doc.Range(0, eq_start).Paragraphs
            for idx in range(paras.Count, 0, -1):
                para = paras.Item(idx)
                if int(para.Range.Start) < eq_start and cls._is_heading_1(para):
                    return para
        return found

    @classmethod
    def _resolve_chapter_number_fallback(cls, doc, eq_para) -> str:
        """Find the closest Heading 1 (`标题 1` / `Heading 1` or `OutlineLevel == 1`) before `eq_para`
        and parse its chapter number, defaulting cleanly to `'1'`."""
        try:
            eq_start = cls._body_position(eq_para.Range)
            if not eq_start:
                return "1"
            heading = cls._find_preceding_heading_1(doc, eq_start)
            if heading is None:
                return "1"
            list_str = ""
            try:
                list_str = str(heading.Range.ListFormat.ListString or "").strip()
            except Exception:
                pass
            raw_txt = (heading.Range.Text or "").strip()
            for candidate in (f"{list_str} {raw_txt}".strip(), raw_txt, list_str):
                chap = cls._extract_chapter_num_from_heading_text(candidate)
                if chap:
                    return chap
        except Exception:
            _log.warning("Could not determine the chapter number", exc_info=True)
        return "1"

    @staticmethod
    def _compute_active_column_width(eq_para) -> float:
        """Compute exact available line width in points for right-numbered equations across:
          1. Table cells (`cell.Width - LeftPadding - RightPadding`, estimating when `wdUndefined`)
          2. Equal or unequal multi-column journal layouts (`PageSetup.TextColumns`)
          3. Standard single-column pages (`PageWidth - LeftMargin - RightMargin`)."""
        printable = 415.0
        ps = None
        try:
            sec = eq_para.Range.Sections.Item(1)
            ps = sec.PageSetup
            raw_print = float(ps.PageWidth) - float(ps.LeftMargin) - float(ps.RightMargin)
            if 100.0 <= raw_print < 5000.0:
                printable = raw_print
        except Exception:
            pass

        try:
            rng = eq_para.Range
            if rng.Cells.Count > 0:
                cell = rng.Cells.Item(1)
                try:
                    lp = float(cell.LeftPadding)
                    lp = lp if 0.0 <= lp < 200.0 else 5.4
                except Exception:
                    lp = 5.4
                try:
                    rp = float(cell.RightPadding)
                    rp = rp if 0.0 <= rp < 200.0 else 5.4
                except Exception:
                    rp = 5.4
                raw_cw = float(cell.Width)
                if 0.0 < raw_cw < 5000.0:
                    cw = raw_cw - lp - rp
                    if 80.0 <= cw < 5000.0:
                        return cw
                else:
                    # Merged/autofit tables report `wdUndefined` (9999999): estimate column share
                    try:
                        tbl = rng.Tables.Item(1)
                        t_cols = max(1, int(tbl.Columns.Count))
                        est = printable / t_cols - lp - rp
                        return max(80.0, min(printable, est))
                    except Exception:
                        return max(80.0, printable / 2.0 - lp - rp)
        except Exception:
            pass

        try:
            if ps is None:
                return 415.0
            cols = ps.TextColumns
            col_cnt = int(cols.Count)
            if col_cnt > 1:
                raw_w = float(cols.Width)
                if 60.0 <= raw_w < 5000.0:
                    return raw_w
                # Unequal column widths (`EvenlySpaced == False` -> `cols.Width == wdUndefined 9999999`)
                spacing = 18.0
                try:
                    sp = float(cols.Spacing)
                    if 0.0 <= sp < 500.0:
                        spacing = sp
                except Exception:
                    pass
                col_widths: List[Tuple[float, float]] = []
                for c_idx in range(1, col_cnt + 1):
                    try:
                        item = cols.Item(c_idx)
                        iw = float(item.Width)
                        if not (60.0 <= iw < 5000.0):
                            col_widths = []
                            break
                        try:
                            sa = float(item.SpaceAfter)
                            sa = sa if 0.0 <= sa < 500.0 else spacing
                        except Exception:
                            sa = spacing if c_idx < col_cnt else 0.0
                        col_widths.append((iw, sa))
                    except Exception:
                        col_widths = []
                        break
                if col_widths:
                    try:
                        # wdHorizontalPositionRelativeToPage == 5
                        rel_x = float(eq_para.Range.Information(5)) - float(ps.LeftMargin)
                        if rel_x >= -20.0:
                            cursor_x = 0.0
                            for iw, sa in col_widths:
                                if rel_x < cursor_x + iw + sa * 0.5:
                                    return iw
                                cursor_x += iw + sa
                            return col_widths[-1][0]
                    except Exception:
                        pass
                    return col_widths[0][0]
                return max(120.0, (printable - spacing * (col_cnt - 1)) / col_cnt)
            return max(160.0, printable)
        except Exception:
            return 415.0

    @staticmethod
    def _insert_numbered_equation(
        edit: _DocEdit,
        doc,
        sel,
        inline_pkg_xml: str,
        numbering_style: str,
        raw_latex: str = "",
        reuse_bm: Optional[str] = None,
    ) -> Optional[str]:
        """Insert a publication-style centered equation with right-aligned auto-updating
        numbering (`(1)`, `(1-1)`, `(1.1)`, or `[1]`), adaptive two-column/table tab stops,
        and a hidden `_WTXREF_*` cross-reference bookmark around the number label.

        Returns the static chapter prefix (e.g. `'2-'`) when `STYLEREF` failed and fell back."""
        WordBridge._prepare_standalone_equation_paragraph(edit, sel)

        eq_para = sel.Paragraphs.Item(1)
        in_table = False
        try:
            in_table = eq_para.Range.Cells.Count > 0
        except Exception:
            in_table = False

        col_width = WordBridge._compute_active_column_width(eq_para)

        def _insert_tab_char() -> None:
            # Inside a Word table cell, Selection.TypeText("\t") jumps to the next cell;
            # Range.InsertAfter("\t") always inserts a literal tab stop character!
            if in_table:
                p_now = sel.Range.Start
                r_tab = _sub_range(sel.Range, p_now, p_now)
                r_tab.InsertAfter("\t")
                sel.SetRange(p_now + 1, p_now + 1)
            else:
                sel.TypeText("\t")

        # 1. Leading tab -> center stop
        _insert_tab_char()
        edit.mark_changed()
        WordBridge._apply_numbered_layout(eq_para, col_width)

        # 2. Insert formula inline inside tab line (with full display-size math style)
        WordBridge._insert_inline_xml(
            edit,
            doc,
            sel,
            inline_pkg_xml,
            raw_latex=raw_latex,
            reuse_bm=reuse_bm,
        )

        # Re-apply tab stops & zero indents on eq_para because InsertXML's <w:p> merge can reset paragraph format
        eq_para = sel.Paragraphs.Item(1)
        WordBridge._strip_soft_breaks_in_range(eq_para.Range)
        WordBridge._apply_numbered_layout(eq_para, col_width)

        # Position cursor right before eq_para's paragraph mark `\r` (or `\r\x07`) AND outside OMath end sentinel
        pos = _para_body_end(eq_para)
        sel.SetRange(pos, pos)
        try:
            if sel.OMaths.Count > 0:
                sel.MoveRight(1, 1)
                if sel.Range.Start > pos:
                    sel.SetRange(pos, pos)
        except Exception:
            pass

        # 3. Second tab -> right margin stop + auto-numbering SEQ field
        style_norm = (numbering_style or "paren").strip().lower()
        l_br, r_br = ("[", "]") if style_norm == "bracket" else ("(", ")")
        _insert_tab_char()
        num_label_start = sel.Range.Start
        sel.TypeText(l_br)

        static_prefix: Optional[str] = None
        if style_norm in ("chapter_hyphen", "chapter_dot", "chapter"):
            sep = "-" if style_norm == "chapter_hyphen" else "."
            f1 = doc.Fields.Add(sel.Range, WD_FIELD_EMPTY, r"STYLEREF 1 \s", True)
            res_txt = ""
            try:
                res_txt = (f1.Result.Text or "").strip()
            except Exception:
                res_txt = ""

            bad_styleref = not res_txt or res_txt == "0" or _is_field_error_text(res_txt)
            if bad_styleref:
                try:
                    f1.Delete()
                except Exception:
                    pass
                chap_num = WordBridge._resolve_chapter_number_fallback(doc, eq_para)
                static_prefix = f"{chap_num}{sep}"
                pos = _para_body_end(eq_para)
                sel.SetRange(pos, pos)
                sel.TypeText(static_prefix)
            else:
                pos = _para_body_end(eq_para)
                sel.SetRange(pos, pos)
                sel.TypeText(sep)

            doc.Fields.Add(sel.Range, WD_FIELD_EMPTY, r"SEQ Equation \* ARABIC \s 1", True)
            pos = _para_body_end(eq_para)
            sel.SetRange(pos, pos)
        else:
            doc.Fields.Add(sel.Range, WD_FIELD_EMPTY, r"SEQ Equation \* ARABIC", True)
            pos = _para_body_end(eq_para)
            sel.SetRange(pos, pos)

        sel.TypeText(r_br)
        end_pos = _para_body_end(eq_para)
        sel.SetRange(end_pos, end_pos)

        # Attach hidden `_WTXREF_<id>` bookmark strictly around `(1-1)` for `\ref` cross-references
        if end_pos > num_label_start:
            try:
                WordBridge._add_xref_bookmark(doc, _sub_range(sel.Range, num_label_start, end_pos))
            except Exception:
                _log.warning("Could not bookmark an equation number", exc_info=True)
        return static_prefix

    @staticmethod
    def _add_xref_bookmark(doc, label_rng) -> str:
        name = f"{WTX_XREF_BOOKMARK_PREFIX}{uuid.uuid4().hex[:10].upper()}"
        with _hidden_bookmarks(doc):
            doc.Bookmarks.Add(name, label_rng)
        return name

    @staticmethod
    def _pending_xref_id(doc, para, story_type: int = WD_MAIN_TEXT_STORY, story_ord: int = 0) -> str:
        """Identify a numbered line that has no bookmark yet. Covers the document, its story, its
        length and the whole line, so after any edit the id stops resolving instead of hitting
        another line."""
        start = int(para.Range.Start)
        if story_type == WD_MAIN_TEXT_STORY:
            story_end = str(int(doc.Content.End))
            seed = "\x00".join((WordBridge._document_id(doc), story_end, str(start), para.Range.Text or ""))
            return f"{XREF_PENDING_PREFIX}{start}:{hashlib.sha256(seed.encode('utf-8', 'replace')).hexdigest()[:32]}"
        story_end = str(int(_story_range(para.Range).End))
        seed = "\x00".join(
            (WordBridge._document_id(doc), str(story_type), str(story_ord), story_end, str(start), para.Range.Text or "")
        )
        return (
            f"{XREF_PENDING_PREFIX}{story_type}:{story_ord}:{start}:"
            f"{hashlib.sha256(seed.encode('utf-8', 'replace')).hexdigest()[:32]}"
        )

    def _iter_numbering_stories(self, doc) -> Iterator[Tuple[int, int, object]]:
        """Yield `(story_type, ordinal_within_type, story_range)` for `_NUMBERING_STORIES`."""
        ordinals: Dict[int, int] = {}
        for story in self._iter_story_ranges(doc):
            st = _story_type(story)
            if st not in _NUMBERING_STORIES:
                continue
            ord_idx = ordinals.get(st, 0)
            ordinals[st] = ord_idx + 1
            yield st, ord_idx, story

    def list_numbered_equations(self, target_doc=None) -> List[Tuple[str, str, str]]:
        """Return `[(number_label, reference_id, latex_summary), ...]` in document order for all
        right-numbered equations in body, footnotes, endnotes, and text frames. Never changes the
        document.

        `reference_id` is opaque; pass it to `insert_equation_cross_reference()`, which adds the
        bookmark for equations that have none yet."""
        try:
            _app, doc = self._open_document(target_doc)
        except BridgeError:
            return []

        results: List[Tuple[str, str, str]] = []
        seen_ranges: set[Tuple[int, int, int, int]] = set()
        seen_bms: set[str] = set()
        failed = 0
        try:
            with _hidden_bookmarks(doc):
                for story_type, story_ord, story in self._iter_numbering_stories(doc):
                    try:
                        omaths = story.OMaths
                        cnt = int(omaths.Count)
                    except Exception:
                        failed += 1
                        _log.debug("Skipped an unreadable story while listing numbers", exc_info=True)
                        continue
                    for idx in range(1, cnt + 1):
                        try:
                            om = omaths.Item(idx)
                            para = om.Range.Paragraphs.Item(1)
                            range_key = (story_type, story_ord, int(para.Range.Start), int(para.Range.End))
                            if range_key in seen_ranges:
                                continue
                            number = self._numbered_line(para)
                            if number is None:
                                continue
                            if number.xref_bookmark and number.xref_bookmark in seen_bms:
                                continue
                            seen_ranges.add(range_key)
                            if number.xref_bookmark:
                                seen_bms.add(number.xref_bookmark)
                            # Summary for the picker: the stored source is enough, no XML comparison
                            latex_summary = ""
                            bms = om.Range.Bookmarks
                            for b_i in range(1, bms.Count + 1):
                                bn = str(bms.Item(b_i).Name or "")
                                if bn.startswith(WTX_BOOKMARK_PREFIX):
                                    latex_summary = self._stored_latex(doc, bn)
                                    if latex_summary:
                                        break
                            if not latex_summary:
                                latex_summary = self.engine.omml_to_latex_fallback(om.Range.WordOpenXML) or ""
                            ref_id = number.xref_bookmark or self._pending_xref_id(
                                doc, para, story_type=story_type, story_ord=story_ord
                            )
                            results.append((number.label, ref_id, latex_summary))
                        except Exception:
                            failed += 1
                            _log.debug("Skipped an equation while listing numbers", exc_info=True)
        except Exception:
            _log.exception("Could not list the numbered equations")
        if failed:
            _log.warning("Skipped %d unreadable equations while listing numbers", failed)
        return results

    def _resolve_xref_target(self, doc, ref_id: str) -> Tuple[str, object]:
        """Return `(bookmark name or '', label_range)`, or raise if the target is gone."""
        gone = BridgeError("文档已改变或该编号已不存在，未插入引用；请重新输入 \\ref 选择公式")
        if not ref_id.startswith(XREF_PENDING_PREFIX):
            if not doc.Bookmarks.Exists(ref_id):
                raise gone
            return ref_id, doc.Bookmarks(ref_id).Range
        parts = ref_id[len(XREF_PENDING_PREFIX):].split(":")
        try:
            if len(parts) == 2:
                target_story_type, target_story_ord, start = WD_MAIN_TEXT_STORY, 0, int(parts[0])
            elif len(parts) == 4:
                target_story_type, target_story_ord, start = int(parts[0]), int(parts[1]), int(parts[2])
            else:
                raise ValueError("bad pending id")
        except ValueError:
            raise gone from None
        if target_story_type == WD_MAIN_TEXT_STORY:
            if start >= int(doc.Content.End):
                raise gone
            story = doc.Content
        else:
            story = None
            for st, st_ord, cand in self._iter_numbering_stories(doc):
                if st == target_story_type and st_ord == target_story_ord:
                    story = cand
                    break
            if story is None or start >= int(_story_range(story).End):
                raise gone
        para = _sub_range(story, start, start).Paragraphs.Item(1)
        number = self._numbered_line(para)
        if number is None or self._pending_xref_id(doc, para, target_story_type, target_story_ord) != ref_id:
            raise gone
        return number.xref_bookmark, _sub_range(story, number.label_start, number.label_end)

    def insert_equation_cross_reference(
        self,
        xref_bookmark_name: object,
        target_doc=None,
    ) -> Tuple[bool, str]:
        """Insert a live clickable Word `REF` cross-reference field (`(1-1)`) at the cursor.
        Takes a reference id from `list_numbered_equations()`."""
        if not xref_bookmark_name:
            return False, "未找到对应的公式编号书签"

        try:
            app, doc = self._open_document(target_doc)
            sel = app.Selection
            story = _require_editable_story(sel)
            with _hidden_bookmarks(doc):
                bookmark, label_rng = self._resolve_xref_target(doc, str(xref_bookmark_name))
            label_start, label_end = int(label_rng.Start), int(label_rng.End)
            if (
                story == _story_type(label_rng)
                and int(sel.Start) < label_end
                and int(sel.End) > label_start
                # Unlinked text frames have independent offsets even within one document.
                and (story != WD_TEXT_FRAME_STORY or sel.Range.InStory(label_rng))
            ):
                raise BridgeError("光标或选区位于被引用的编号上，请移到别处后再插入引用")
            edit = _DocEdit(app, doc, sel.Range, "WordTeX 插入公式交叉引用").open()
        except BridgeError as exc:
            return False, str(exc)
        except Exception as exc:
            _log.exception("Could not prepare a cross-reference")
            return False, f"插入公式引用失败，文档未作改动: {exc}"

        with edit:
            new_bookmark = ""
            try:
                edit.protect(int(sel.Start), int(sel.End))
                if not bookmark:
                    # Not `mark_changed()`: a lone bookmark is removed below, never through `Undo`
                    bookmark = new_bookmark = self._add_xref_bookmark(doc, label_rng)
                edit.delete(sel.Range)
                fld = doc.Fields.Add(sel.Range, WD_FIELD_EMPTY, f"REF {bookmark} \\h", True)
                edit.mark_changed()
                shown = fld.Result.Text or ""
                if _is_field_error_text(shown):
                    raise BridgeError("Word 未能解析该引用")
                end_pos = int(fld.Result.End)
                # In Word's character stream (`\x13 code \x14 result \x15`), `fld.Result.End`
                # stops before the closing `\x15`; move past it so typing isn't wiped on F9.
                moved = False
                try:
                    story_end = int(_story_range(sel.Range).End)
                    if end_pos < story_end:
                        next_ch = _text_with_hidden(
                            _sub_range(sel.Range, end_pos, end_pos + 1), field_codes=True
                        )
                        if next_ch == "\x15":
                            end_pos += 1
                            sel.SetRange(end_pos, end_pos)
                            moved = True
                except Exception:
                    pass
                if not moved:
                    try:
                        fld.Select()
                        sel.Collapse(WD_COLLAPSE_END)
                        moved = True
                    except Exception:
                        pass
                if not moved:
                    sel.SetRange(end_pos, end_pos)
            except Exception as exc:
                _log.exception("Cross-reference insertion failed")
                text = edit.failure_text("插入公式引用失败", exc)
                if new_bookmark:
                    with _hidden_bookmarks(doc):
                        try:
                            if doc.Bookmarks.Exists(new_bookmark):
                                doc.Bookmarks(new_bookmark).Delete()
                        except Exception:
                            _log.warning("Could not remove an unused reference bookmark")
                return False, text

        if target_doc is None:
            self.focus_word_window()
        return True, "已插入公式交叉引用"

    @staticmethod
    def _escape_for_word_find(raw: str) -> str:
        """Escape literal `^` (`^^`), paragraph breaks (`^p`), manual line breaks (`^l`),
        and tabs (`^t`) for Microsoft Word's `Range.Find` engine (`MatchWildcards = False`)."""
        return (
            raw.replace("^", "^^")
            .replace("\r\n", "^p")
            .replace("\r", "^p")
            .replace("\n", "^p")
            .replace("\x0b", "^l")
            .replace("\t", "^t")
        )

    @classmethod
    def _exec_word_find(cls, rng, literal_needle: str) -> bool:
        f = rng.Find
        f.ClearFormatting()
        f.Text = cls._escape_for_word_find(literal_needle)
        f.Replacement.Text = ""
        f.Forward = True
        f.Wrap = WD_FIND_STOP
        f.Format = False
        f.MatchCase = True
        f.MatchWholeWord = False
        f.MatchWildcards = False
        f.MatchSoundsLike = False
        f.MatchAllWordForms = False
        return bool(f.Execute())

    @classmethod
    def _find_exact_span_range(cls, anchor, start_pos: int, limit_end: int, needle: str, skip: int = 0):
        """Locate the exact range of `needle` inside `[start_pos, limit_end]` of the story of
        `anchor`, passing over the first `skip` places that hold the same text."""
        while True:
            found = cls._find_span_candidate(anchor, start_pos, limit_end, needle)
            if found is None:
                return None
            # Word also matches look-alikes, which do not count
            if (found.Text or "") == needle:
                if skip <= 0:
                    # The range is about to be deleted, so nothing hidden may be inside it either
                    return found if _text_with_hidden(found, field_codes=True) == needle else None
                skip -= 1
            start_pos = int(found.Start) + 1

    @classmethod
    def _find_span_candidate(cls, anchor, start_pos: int, limit_end: int, needle: str):
        """Return the next match of Word's search, safely escaping `^` (`x^2` -> `x^^2`) and
        supporting formulas > 250 characters by their ends."""
        safe_end = min(int(_story_range(anchor).End), max(start_pos, limit_end))
        if len(cls._escape_for_word_find(needle)) <= 240:
            found = _sub_range(anchor, start_pos, safe_end)
            if not cls._exec_word_find(found, needle):
                return None
        else:
            head_raw = needle[:85].rstrip("\r")
            tail_raw = needle[-85:].lstrip("\r\n")
            r_head = _sub_range(anchor, start_pos, safe_end)
            if not cls._exec_word_find(r_head, head_raw):
                return None
            r_tail = _sub_range(anchor, int(r_head.End), safe_end)
            if not cls._exec_word_find(r_tail, tail_raw):
                return None
            found = _sub_range(anchor, int(r_head.Start), int(r_tail.End))
        if int(found.Start) < start_pos or int(found.End) > safe_end:
            return None
        return found

    def convert_latex_in_selection_or_doc(
        self,
        math_font: str = "Latin Modern Math",
        macros: Dict[str, str] | None = None,
        font_size_pt: float = 12.0,
        display_math_style: bool = False,
        target_doc=None,
    ) -> Tuple[bool, str, int]:
        """Batch-convert `$...$`, `$$...$$`, `\\(...\\)`, and `\\[...\\]` LaTeX text spans
        inside the current Word selection (or entire document if nothing is selected) into
        native Word OMML equations with lossless `_WTX_*` metadata and single-step `Ctrl+Z` undo."""
        announced, self._announced_target = self._announced_target, None
        try:
            app, doc = self._open_document(target_doc)
            is_wps = is_wps_application(app)
            sel = app.Selection
            has_selection = self._batch_scope(sel)
            if target_doc is None:
                self._check_announced_target(announced, doc, has_selection)
            if has_selection:
                _require_editable_story(sel)
                anchor = sel.Range
                scan_start, scan_end = int(anchor.Start), int(anchor.End)
            else:
                anchor = doc.Content
                scan_start, scan_end = 0, int(anchor.End)
            raw_text = _sub_range(anchor, scan_start, scan_end).Text or ""
        except BridgeError as exc:
            return False, str(exc), 0
        except Exception as exc:
            _log.exception("Could not read the text to convert")
            return False, f"无法读取文档内容，文档未作改动: {exc}", 0

        scope_label = "选区" if has_selection else "全文"
        spans = _locate_latex_math_spans(raw_text)
        if not spans:
            return True, f"当前{scope_label}内未检测到待转换的 $...$ 或 $$...$$ 公式文本", 0

        try:
            edit = _DocEdit(app, doc, anchor, "WordTeX 批量转换文本公式").open()
        except BridgeError as exc:
            return False, str(exc), 0
        except Exception:
            _log.exception("Could not start the batch conversion")
            return False, WORD_BUSY_TEXT, 0

        converted = 0
        skipped = 0
        with edit:
            try:
                cursor = scan_start
                cur_limit = scan_end
                raw_cursor = 0  # the place in `raw_text` that `cursor` stands for

                for raw_start, full_match, inner_latex, span_mode in spans:
                    clean_tex = self.engine.strip_delimiters(inner_latex)
                    # The same text may stand earlier without being a formula, e.g. in `\$x$`
                    same_before = sum(
                        raw_text.startswith(full_match, i) for i in range(raw_cursor, raw_start)
                    )
                    match_rng = (
                        self._find_exact_span_range(anchor, cursor, cur_limit, full_match, same_before)
                        if clean_tex
                        else None
                    )
                    if match_rng is None:
                        skipped += 1
                        continue

                    m_start = int(match_rng.Start)
                    m_end = int(match_rng.End)
                    raw_cursor = raw_start + len(full_match)

                    # A display formula gets its own line if nothing else shares its paragraphs, or if
                    # it was written across several (`$$`, formula and `$$` on separate lines)
                    paras = match_rng.Paragraphs
                    p_start = int(paras.Item(1).Range.Start)
                    p_body_end = max(m_end, _para_body_end(paras.Item(paras.Count)))
                    before_in_p = _text_with_hidden(
                        _sub_range(anchor, p_start, m_start), field_codes=True
                    ).strip(_BLANK_CHARS)
                    after_in_p = _text_with_hidden(
                        _sub_range(anchor, m_end, p_body_end), field_codes=True
                    ).strip(_BLANK_CHARS)
                    as_display = span_mode == "display" and (
                        "\r" in full_match or (not before_in_p and not after_in_p)
                    )

                    try:
                        if as_display:
                            pkg_xml = self._build_display_carrier_openxml(
                                clean_tex,
                                math_font=math_font,
                                macros=macros,
                                font_size_pt=font_size_pt,
                            )
                        else:
                            pkg_xml = self.engine.build_word_openxml(
                                clean_tex,
                                math_font=math_font,
                                display=False,
                                macros=macros,
                                embed_metadata=True,
                                font_size_pt=font_size_pt,
                                display_math_style=(True if span_mode == "display" else display_math_style),
                                strip_nary_height_strut=is_wps,
                            )
                    except Exception as exc:
                        _log.info("Left one formula as text: %s", exc)
                        skipped += 1
                        cursor = m_end
                        continue

                    story_end_before = int(_story_range(anchor).End)
                    edit.protect(m_start, m_end)
                    edit.delete(match_rng)
                    # `Select` instead of `Selection.SetRange`: the cursor may be in another story
                    _sub_range(anchor, m_start, m_start).Select()
                    if as_display:
                        self._insert_display_xml(edit, doc, sel, pkg_xml, raw_latex=clean_tex)
                    else:
                        self._insert_inline_xml(edit, doc, sel, pkg_xml, raw_latex=clean_tex)

                    story_delta = int(_story_range(anchor).End) - story_end_before
                    cur_limit = max(0, cur_limit + story_delta)
                    # Stays correct with tracked changes, where the replaced text is still there
                    cursor = max(m_start, m_end + story_delta)
                    converted += 1

                if converted:
                    self._set_document_math_font(doc, math_font)
            except Exception as exc:
                _log.exception("Batch LaTeX conversion failed (converted=%d)", converted)
                kept = 0 if edit.reverts_everything else converted
                text = edit.failure_text("批量转换公式失败", exc)
                if kept:
                    text += f"；此前已转换的 {kept} 处保留"
                return False, text, kept

        if converted:
            self._note_legacy_format(doc)
        if target_doc is None:
            self.focus_word_window()
        suffix = f"（{skipped} 处未能转换，保留原文）" if skipped else ""
        return True, f"已在{scope_label}内将 {converted} 处 LaTeX 文本转换为原生公式{suffix}", converted

    @staticmethod
    def _clean_word_plain_text(raw: str) -> str:
        """Strip Word internal control bytes (footers/fields/table markers/word joiners) from plain prose segments."""
        if not raw:
            return ""
        cleaned = raw.replace("\x0b", "\n").replace("\x07", "").replace("\u2060", "").replace("\u2061", "")
        return re.sub(r"[\x01\x02\x13\x14\x15]", "", cleaned)

    def export_selection_to_latex_markdown(
        self,
        target_doc=None,
        copy_to_clipboard: bool = True,
    ) -> Tuple[bool, str, str, int]:
        """Export the active Word selection (or the equation / paragraph under cursor if nothing
        is selected) into clean Markdown + LaTeX (`$...$` inline, `$$...$$` display, and
        `$$... \\tag{1-1}$$` for right-numbered equations).

        Returns `(ok, message, exported_markdown, equation_count)`."""
        try:
            app, doc = self._open_document(target_doc)
        except BridgeError as exc:
            return False, str(exc), "", 0
        try:
            with _hidden_bookmarks(doc):
                return self._export_to_markdown(doc, app.Selection, copy_to_clipboard)
        except Exception as exc:
            _log.exception("Exporting LaTeX text failed")
            return False, f"导出 LaTeX 文本失败: {exc}", "", 0

    def _export_to_markdown(self, doc, sel, copy_to_clipboard: bool) -> Tuple[bool, str, str, int]:
        def _deliver(message: str, text: str, count: int) -> Tuple[bool, str, str, int]:
            if copy_to_clipboard and not self._copy_text_to_clipboard(text):
                return False, "无法写入剪贴板（可能被其他程序占用），请重试", text, count
            return True, message, text, count

        anchor = sel.Range
        has_selection = int(anchor.End) > int(anchor.Start)
        if not has_selection:
            # If cursor is collapsed right inside/next to an equation, export that equation directly
            ctx = self.inspect_equation_for_reedit(target_doc=doc)
            if ctx is not None and ctx.original_latex:
                tag_body = ctx.number_label.strip("()[]")
                tag_str = f" \\tag{{{tag_body}}}" if tag_body else ""
                if ctx.was_display:
                    out_single = f"$$\n{ctx.original_latex}{tag_str}\n$$"
                else:
                    out_single = f"${ctx.original_latex}$"
                if ctx.has_unread_content:
                    return _deliver(
                        "已将当前光标处的公式复制为 LaTeX 源码（警告：该公式含 Word 中新增的无法读取内容，请核对）",
                        out_single,
                        1,
                    )
                return _deliver("已将当前光标处的公式复制为 LaTeX 源码", out_single, 1)

            cur_para = sel.Paragraphs.Item(1)
            if cur_para.Range.OMaths.Count > 0 or (cur_para.Range.Text or "").strip():
                scan_rng = cur_para.Range
                scope_label = "当前段落"
            else:
                scan_rng = anchor = doc.Content
                scope_label = "全文"
        else:
            scan_rng = anchor
            scope_label = "选区"

        scan_start, scan_end = int(scan_rng.Start), int(scan_rng.End)
        paras = scan_rng.Paragraphs
        para_lines: List[str] = []
        eq_total = 0
        skipped_eq = 0
        incomplete_eq = 0
        placeholder = "[公式导出失败]"

        def _extract(omath) -> str:
            nonlocal incomplete_eq
            latex, complete = self._extract_omath_latex(doc, omath)
            if latex and not complete:
                incomplete_eq += 1
            return latex

        for p_idx in range(1, paras.Count + 1):
            para = paras.Item(p_idx)
            full_ps = int(para.Range.Start)
            full_pe = _para_body_end(para)
            p_s = max(scan_start, full_ps)
            p_e = min(scan_end, full_pe)
            if p_e < p_s:
                continue

            number = self._numbered_line(para)
            if number is not None:
                om = para.Range.OMaths.Item(1)
                if p_s <= int(om.Range.Start) and p_e >= int(om.Range.End):
                    eq_tex = _extract(om)
                    if eq_tex:
                        tag_val = number.label.strip("()[]")
                        tag_part = f" \\tag{{{tag_val}}}" if tag_val else ""
                        para_lines.append(f"$$\n{eq_tex}{tag_part}\n$$")
                        eq_total += 1
                    else:
                        para_lines.append(placeholder)
                        skipped_eq += 1
                    continue

            sub_rng = _sub_range(anchor, p_s, p_e)
            om_count = sub_rng.OMaths.Count
            if om_count == 0:
                para_lines.append(self._clean_word_plain_text(sub_rng.Text or ""))
                continue

            oms = [sub_rng.OMaths.Item(i) for i in range(1, om_count + 1)]
            oms.sort(key=lambda o: int(o.Range.Start))

            if om_count == 1:
                om0 = oms[0]
                om0_s = max(p_s, int(om0.Range.Start))
                om0_e = min(p_e, int(om0.Range.End))
                lead_txt = self._clean_word_plain_text(_sub_range(anchor, p_s, om0_s).Text or "").strip() if om0_s > p_s else ""
                tail_txt = self._clean_word_plain_text(_sub_range(anchor, om0_e, p_e).Text or "").strip() if p_e > om0_e else ""
                if not lead_txt and not tail_txt and om0.Type == WD_OMATH_DISPLAY:
                    eq_tex = _extract(om0)
                    if eq_tex:
                        para_lines.append(f"$$\n{eq_tex}\n$$")
                        eq_total += 1
                    else:
                        para_lines.append(placeholder)
                        skipped_eq += 1
                    continue

            seg_parts: List[str] = []
            cur = p_s
            for om in oms:
                om_s = max(cur, int(om.Range.Start))
                om_e = min(p_e, int(om.Range.End))
                if om_s > cur:
                    seg_parts.append(self._clean_word_plain_text(_sub_range(anchor, cur, om_s).Text or ""))
                eq_tex = _extract(om)
                if eq_tex:
                    seg_parts.append(f"${eq_tex}$")
                    eq_total += 1
                else:
                    seg_parts.append(placeholder)
                    skipped_eq += 1
                cur = max(cur, om_e)
            if cur < p_e:
                seg_parts.append(self._clean_word_plain_text(_sub_range(anchor, cur, p_e).Text or ""))
            para_lines.append("".join(seg_parts))

        exported = "\n".join(para_lines).strip()
        if not exported:
            return False, f"当前{scope_label}内没有可导出的文本或公式内容", "", 0
        skip_note = f"（另有 {skipped_eq} 个公式未能导出，已用占位符标记）" if skipped_eq else ""
        if incomplete_eq:
            skip_note += f"（警告：{incomplete_eq} 个公式含有在 Word 中新增的无法读取内容，请核对）"
        return _deliver(f"已将{scope_label}内容（含 {eq_total} 个公式）复制为 LaTeX / Markdown 文本{skip_note}", exported, eq_total)

    @staticmethod
    def _copy_text_to_clipboard(text: str) -> bool:
        """Return True only if the text really reached the clipboard."""
        try:
            from PyQt5.QtGui import QGuiApplication

            if QGuiApplication.instance() is not None:
                clip = QGuiApplication.clipboard()
                clip.setText(text)
                # `setText` reports nothing when another program holds the clipboard open
                if clip.text().replace("\r\n", "\n") == text.replace("\r\n", "\n"):
                    return True
        except Exception:
            _log.warning("Qt clipboard is not available", exc_info=True)
        try:
            import win32clipboard

            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardText(text, win32clipboard.CF_UNICODETEXT)
            finally:
                win32clipboard.CloseClipboard()
            return True
        except Exception:
            _log.warning("Could not write to the clipboard", exc_info=True)
            return False

    @staticmethod
    def _iter_story_ranges(doc) -> Iterator[object]:
        """Yield every story of the document: body, notes, text boxes, and all sections' headers
        and footers. `StoryRanges(n)` takes a story type, not a position, so it cannot be counted
        through; further text boxes and sections hang off `NextStoryRange`."""
        try:
            first_ranges = [story for story in doc.StoryRanges if story is not None]
        except Exception:
            first_ranges = []
            for story_type in range(1, 12):
                try:
                    first_ranges.append(doc.StoryRanges.Item(story_type))
                except Exception:
                    continue  # this document has no such story
        if not first_ranges:
            first_ranges = [doc.Content]
        for story in first_ranges:
            hops = 0
            while story is not None and hops < 5000:
                yield story
                hops += 1
                try:
                    story = story.NextStoryRange
                except Exception:
                    break

    def unify_document_math_font(self, math_font: str, target_doc=None) -> Tuple[bool, str, int]:
        """Batch-convert every equation in the active Word document to `math_font`."""
        try:
            app, doc = self._open_document(target_doc)
        except BridgeError as exc:
            return False, str(exc), 0

        count = 0
        failed = 0

        def _apply_font_to_omaths(omaths_coll) -> None:
            nonlocal count, failed
            # Iterate backwards so range lengths shifting don't invalidate earlier indices
            for idx in range(int(omaths_coll.Count), 0, -1):
                try:
                    # Direct Font.Name assignment on OMath.Range updates all runs cleanly without
                    # disturbing surrounding paragraphs or bookmarks
                    font = omaths_coll.Item(idx).Range.Font
                    font.Name = math_font
                    font.NameAscii = math_font
                    font.NameOther = math_font
                    try:
                        font.NameBi = math_font
                    except Exception:
                        pass
                    count += 1
                except Exception:
                    failed += 1
                    _log.debug("Could not change the font of an equation", exc_info=True)

        try:
            with _DocEdit(app, doc, doc.Content, f"WordTeX 批量切换字体 ({math_font})"):
                self._set_document_math_font(doc, math_font)
                saw_text_frames = False
                for story in self._iter_story_ranges(doc):
                    saw_text_frames = saw_text_frames or _story_type(story) == WD_TEXT_FRAME_STORY
                    try:
                        _apply_font_to_omaths(story.OMaths)
                    except Exception:
                        failed += 1
                        _log.warning("Could not read the equations of one document area", exc_info=True)

                if not saw_text_frames:
                    # Hosts that do not list text boxes as stories still expose them as shapes
                    try:
                        shapes = [doc.Shapes.Item(i) for i in range(1, int(doc.Shapes.Count) + 1)]
                    except Exception:
                        shapes = []
                    for shape in shapes:
                        try:
                            if shape.TextFrame.HasText:
                                _apply_font_to_omaths(shape.TextFrame.TextRange.OMaths)
                        except Exception:
                            continue  # pictures and lines have no text frame
        except Exception as exc:
            _log.exception("Batch math font unification failed (font=%s, count=%d)", math_font, count)
            partial = f"（此前已处理 {count} 个公式）" if count > 0 else ""
            return False, f"批量切换字体失败: {exc}{partial}", count

        if failed:
            _log.warning("Font unification skipped %d equations or areas", failed)
            return count > 0, f"已将 {count} 个公式设置为 {math_font}，另有 {failed} 处未能处理", count
        return True, f"已将文档中全部 {count} 个公式统一设置为 {math_font}", count

    def update_all_fields(self, target_doc=None) -> Tuple[bool, str, int]:
        """Refresh all Word/WPS fields (equation SEQ numbers, STYLEREF chapters, and REF
        cross-references) across body, headers, footers, footnotes, and text frames."""
        try:
            app, doc = self._open_document(target_doc)
        except BridgeError as exc:
            return False, str(exc), 0

        updated_count = 0
        failed = 0
        ref_stories: List[Tuple[int, object]] = []
        first_ref_idx: Optional[int] = None
        last_seq_idx = -1
        try:
            with _DocEdit(app, doc, doc.Content, "WordTeX 刷新全文编号与引用"):
                try:
                    tocs = doc.TablesOfContents
                    toc_cnt = int(tocs.Count)
                except Exception:
                    tocs, toc_cnt = None, 0
                if tocs is not None and toc_cnt > 0:
                    for ti in range(1, toc_cnt + 1):
                        try:
                            tocs.Item(ti).Update()
                            updated_count += 1
                        except Exception:
                            failed += 1
                            _log.warning("Could not refresh a table of contents", exc_info=True)

                for story_idx, story in enumerate(self._iter_story_ranges(doc)):
                    try:
                        fields = story.Fields
                        f_cnt = int(fields.Count)
                        if f_cnt <= 0:
                            continue
                        has_toc = False
                        has_ref = False
                        for fi in range(1, f_cnt + 1):
                            try:
                                code = str(fields.Item(fi).Code.Text or "")
                            except Exception:
                                continue
                            if re.match(r"\s*TOC\b", code, re.IGNORECASE):
                                has_toc = True
                            elif re.match(r"\s*REF\b", code, re.IGNORECASE):
                                has_ref = True
                            elif re.match(r"\s*SEQ\b", code, re.IGNORECASE):
                                last_seq_idx = story_idx
                        if has_ref:
                            ref_stories.append((story_idx, story))
                            if first_ref_idx is None:
                                first_ref_idx = story_idx
                        if has_toc:
                            # Update non-TOC fields individually so Word skips the modal TOC prompt
                            for fi in range(1, f_cnt + 1):
                                try:
                                    fld = fields.Item(fi)
                                    code = str(fld.Code.Text or "")
                                    if re.match(r"\s*TOC\b", code, re.IGNORECASE):
                                        continue
                                    fld.Update()
                                    updated_count += 1
                                except Exception:
                                    failed += 1
                                    _log.warning("Could not refresh one field", exc_info=True)
                        else:
                            fields.Update()
                            updated_count += f_cnt
                    except Exception:
                        failed += 1
                        _log.warning("Could not refresh the fields of one document area", exc_info=True)

                # Second pass so REF fields in earlier stories reflect updated SEQ numbers in later ones
                if first_ref_idx is not None and last_seq_idx > first_ref_idx:
                    for story_idx, story in ref_stories:
                        if story_idx >= last_seq_idx:
                            continue
                        try:
                            fields = story.Fields
                            for fi in range(1, int(fields.Count) + 1):
                                try:
                                    fld = fields.Item(fi)
                                    if re.match(r"\s*REF\b", str(fld.Code.Text or ""), re.IGNORECASE):
                                        fld.Update()
                                except Exception:
                                    failed += 1
                                    _log.warning("Could not refresh a cross-story REF field", exc_info=True)
                        except Exception:
                            failed += 1
                            _log.warning("Could not complete second-pass REF refresh", exc_info=True)
        except Exception as exc:
            _log.exception("Failed to refresh document fields")
            return False, f"刷新全文域失败: {exc}", updated_count

        if failed:
            return updated_count > 0, f"已刷新 {updated_count} 个域，另有 {failed} 个区域未能刷新", updated_count
        if updated_count == 0:
            return True, "当前文档中没有需要刷新的域或编号", 0
        return True, f"已刷新全文 {updated_count} 个域（编号与交叉引用）", updated_count

    @staticmethod
    def focus_word_window() -> None:
        """Restore foreground focus to the exact Microsoft Word / WPS window after popup closes."""
        target = (
            _ft.LAST_OPUS_HWND
            if (_ft.LAST_OPUS_HWND and user32.IsWindow(_ft.LAST_OPUS_HWND))
            else win32gui.FindWindow("OpusApp", None)
        )
        if not target:
            return
        try:
            user32.SetForegroundWindow(target)
            wwg = _ft.LAST_WWG_HWND
            if wwg and user32.IsWindow(wwg):
                kernel32 = ctypes.windll.kernel32
                cur_tid = int(kernel32.GetCurrentThreadId())
                dst_tid = int(user32.GetWindowThreadProcessId(wintypes.HWND(wwg), None))
                attached = False
                try:
                    if dst_tid and dst_tid != cur_tid:
                        attached = bool(user32.AttachThreadInput(cur_tid, dst_tid, True))
                    user32.SetFocus(wintypes.HWND(wwg))
                finally:
                    if attached:
                        user32.AttachThreadInput(cur_tid, dst_tid, False)
        except Exception:
            pass
