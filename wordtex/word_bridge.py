"""Microsoft Word COM & Win32 bridge for caret location, equation insertion,
academic auto-numbering, lossless re-editing, and batch font unification."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
import re
import uuid
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import lxml.etree as ET
import pythoncom
import win32com.client
import win32gui

import wordtex._focus_tracker as _ft
from wordtex.logger import get_logger
from wordtex.omml_engine import M_NS, OMMLEngine, PKG_NS, W15_NS, W_NS, WORDTEX_TAG_PREFIX

_log = get_logger("word_bridge")

GUITHREADINFO = _ft.GUITHREADINFO
get_hwnd_class_name = _ft.get_hwnd_class_name

# Leading underscore makes Word bookmarks hidden by default in Word's Bookmark dialog UI
WTX_BOOKMARK_PREFIX = "_WTX_"
WTX_XREF_BOOKMARK_PREFIX = "_WTXREF_"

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
WD_LINE = 5
WD_FIND_STOP = 0


_CURRENCY_ONLY_RE = re.compile(r"^\d[\d,.]*(?:\s+[A-Za-z]{2,})[\sA-Za-z0-9,.'-]*$")


def extract_latex_math_spans(text: str) -> List[Tuple[str, str, str]]:
    """Parse prose containing `$$...$$`, `\\[...\\]`, `\\(...\\)`, and `$...$` into
    ordered `(full_match_str, inner_latex, mode)` tuples while filtering out `$100` currency text."""
    if not text:
        return []

    spans: List[Tuple[int, int, str, str, str]] = []
    occupied: List[Tuple[int, int]] = []

    def _overlaps(a: int, b: int) -> bool:
        return any(not (b <= s or a >= e) for s, e in occupied)

    # 1. Display math: `$$ ... $$` and `\[ ... \]`
    for pat in (
        re.compile(r"(?<!\\)\$\$(.+?)(?<!\\)\$\$", re.DOTALL),
        re.compile(r"\\\[(.+?)\\\]", re.DOTALL),
    ):
        for m in pat.finditer(text):
            inner = m.group(1).strip()
            if not inner or _overlaps(m.start(), m.end()):
                continue
            occupied.append((m.start(), m.end()))
            spans.append((m.start(), m.end(), m.group(0), inner, "display"))

    # 2. Explicit inline math: `\( ... \)`
    for m in re.finditer(r"\\\((.+?)\\\)", text, re.DOTALL):
        inner = m.group(1).strip()
        if not inner or "\r\r" in inner or "\n\n" in inner or _overlaps(m.start(), m.end()):
            continue
        occupied.append((m.start(), m.end()))
        spans.append((m.start(), m.end(), m.group(0), inner, "inline"))

    # 3. Pandoc-safe `$...$` inline math:
    #    - Opening `$` not preceded by `\` or `$`, not followed by whitespace or `$`
    #    - Closing `$` not preceded by whitespace or `\`, not followed by `$` or ASCII digit
    #    - Cannot cross paragraph breaks (`\r` / `\n`)
    inline_dollar_re = re.compile(
        r"(?<![\\$])\$(?!\$|\s)([^\r\n$]*?(?<![\\$\s]))\$(?![\d$])"
    )
    for m in inline_dollar_re.finditer(text):
        if _overlaps(m.start(), m.end()):
            continue
        inner = m.group(1).strip()
        if not inner:
            continue
        # Reject obvious currency false-positives like `$100 per user and $` if no math operators
        if _CURRENCY_ONLY_RE.match(inner) and not any(op in inner for op in ("\\", "=", "+", "^", "_", "{", "}")):
            continue
        occupied.append((m.start(), m.end()))
        spans.append((m.start(), m.end(), m.group(0), inner, "inline"))

    spans.sort(key=lambda item: item[0])
    return [(full, inner, mode) for _s, _e, full, inner, mode in spans]


user32 = ctypes.windll.user32
oleacc = ctypes.windll.oleacc

OBJID_NATIVEOM = 0xFFFFFFF0
OBJID_CARET = 0xFFFFFFF8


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
    """Locate the active or topmost visible `_WwG` Word document canvas HWND."""
    if _ft.LAST_WWG_HWND and user32.IsWindow(_ft.LAST_WWG_HWND) and user32.IsWindowVisible(_ft.LAST_WWG_HWND):
        if get_hwnd_class_name(_ft.LAST_WWG_HWND) == "_WwG":
            return _ft.LAST_WWG_HWND

    opuses = []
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
        win32gui.EnumWindows(_enum_top, None)
    except Exception:
        pass

    found_wwgs = []
    for op in opuses:
        def _enum_child(ch: int, _extra) -> None:
            if user32.IsWindowVisible(ch):
                try:
                    if win32gui.GetClassName(ch) == "_WwG":
                        found_wwgs.append((op, ch))
                except Exception:
                    pass
        try:
            win32gui.EnumChildWindows(op, _enum_child, None)
        except Exception:
            pass
        if found_wwgs:
            _ft.LAST_OPUS_HWND, _ft.LAST_WWG_HWND = found_wwgs[0]
            return _ft.LAST_WWG_HWND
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


def _is_pid_elevated(pid: int) -> Optional[bool]:
    """Query Windows `TokenElevation` (class 20) via `PROCESS_QUERY_LIMITED_INFORMATION`
    (works across elevation boundaries without requiring admin rights)."""
    if not pid:
        return None
    kernel32 = ctypes.windll.kernel32
    advapi32 = ctypes.windll.advapi32
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    TOKEN_QUERY = 0x0008
    TokenElevation = 20

    h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, wintypes.DWORD(pid))
    if not h_proc:
        return None
    try:
        h_tok = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(h_proc, TOKEN_QUERY, ctypes.byref(h_tok)):
            return None
        try:
            elev = wintypes.DWORD(0)
            ret_len = wintypes.DWORD(0)
            ok = advapi32.GetTokenInformation(
                h_tok,
                TokenElevation,
                ctypes.byref(elev),
                ctypes.sizeof(elev),
                ctypes.byref(ret_len),
            )
            if not ok:
                return None
            return bool(elev.value)
        finally:
            kernel32.CloseHandle(h_tok)
    finally:
        kernel32.CloseHandle(h_proc)


def _get_pid_process_name(pid: int) -> str:
    """Return lowercase executable basename (e.g. `'winword.exe'` or `'wps.exe'`) for `pid`."""
    if not pid:
        return ""
    kernel32 = ctypes.windll.kernel32
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, wintypes.DWORD(pid))
    if not h_proc:
        return ""
    try:
        size = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
    except Exception:
        pass
    finally:
        kernel32.CloseHandle(h_proc)
    return ""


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


def detect_host_app_name(opus_hwnd: int) -> str:
    """Return human-friendly host label (`'WPS 文字'`, `'Microsoft Word'`, or `''`)."""
    if not (opus_hwnd and user32.IsWindow(opus_hwnd)):
        return ""
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(wintypes.HWND(opus_hwnd), ctypes.byref(pid))
    exe = _get_pid_process_name(int(pid.value))
    if exe == "wps.exe":
        return "WPS 文字"
    if exe == "winword.exe":
        return "Microsoft Word"
    return "Word / WPS"


def check_word_uipi_and_health(
    math_font: str = "Latin Modern Math",
    hook_active: bool = True,
) -> Dict[str, object]:
    """Run lightweight runtime diagnostics checking keyboard hook state, Office `MML2OMML.XSL`,
    Word / WPS process detection, Windows UIPI elevation parity, and OpenType Math font installation."""
    from wordtex.config import bundled_font_path, detect_installed_math_fonts
    from wordtex.omml_engine import find_mml2omml_xsl

    xsl_path = find_mml2omml_xsl()
    installed_fonts = detect_installed_math_fonts()
    font_installed = math_font in installed_fonts
    has_bundled_font = bundled_font_path(math_font) is not None

    opus_candidates: List[int] = []
    if _ft.LAST_OPUS_HWND and user32.IsWindow(_ft.LAST_OPUS_HWND):
        opus_candidates.append(int(_ft.LAST_OPUS_HWND))

    def _enum_opus(hwnd: int, _extra) -> None:
        try:
            if user32.IsWindowVisible(hwnd) and win32gui.GetClassName(hwnd) == "OpusApp":
                if int(hwnd) not in opus_candidates:
                    opus_candidates.append(int(hwnd))
        except Exception:
            pass

    try:
        win32gui.EnumWindows(_enum_opus, None)
    except Exception:
        pass
    if not opus_candidates:
        first_opus = int(win32gui.FindWindow("OpusApp", None) or 0)
        if first_opus:
            opus_candidates.append(first_opus)

    self_elev = _is_pid_elevated(os.getpid())
    opus_hwnd = 0
    word_pid = wintypes.DWORD(0)
    word_elev: Optional[bool] = None
    for cand_hwnd in opus_candidates:
        cand_pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(wintypes.HWND(cand_hwnd), ctypes.byref(cand_pid))
        cand_elev = _is_pid_elevated(int(cand_pid.value)) if cand_pid.value else None
        if not opus_hwnd:
            opus_hwnd, word_pid, word_elev = cand_hwnd, cand_pid, cand_elev
        # Prefer surfacing any elevated Word/WPS window so UIPI mismatches are never masked
        if cand_elev is True and self_elev is False:
            opus_hwnd, word_pid, word_elev = cand_hwnd, cand_pid, cand_elev
            break

    word_running = bool(opus_hwnd and user32.IsWindow(opus_hwnd))
    host_name = detect_host_app_name(opus_hwnd) if word_running else ""
    is_wps = host_name == "WPS 文字"
    uipi_mismatch = bool(word_elev is True and self_elev is False)
    host_label = host_name or "Word / WPS"

    rows: List[Tuple[str, str, bool]] = [
        (
            "全局键盘监听钩子 (WH_KEYBOARD_LL)",
            "运行正常（自动保活已开启）" if hook_active else "未激活或已暂停",
            bool(hook_active),
        ),
        (
            "公式转换引擎 (Word / WPS 通用)",
            f"Office 原生 XSLT 已就绪 ({xsl_path.parent.name})"
            if xsl_path is not None
            else "内置纯 Python 引擎已就绪（无需安装 Office）",
            True,
        ),
        (
            "Windows 权限隔离匹配 (UIPI)",
            f"警告：{host_label} 以管理员运行，快捷键将被系统拦截"
            if uipi_mismatch
            else (f"权限一致（{host_label} 通信正常）" if word_running else "正常（待打开 Word / WPS 文档）"),
            not uipi_mismatch,
        ),
        (
            f"当前数学字体 ({math_font})",
            "已安装，可直接排版"
            if font_installed
            else ("未安装（可在“字体与排版”页一键免权限安装）" if has_bundled_font else "未安装，建议切换或安装该字体"),
            font_installed,
        ),
    ]

    return {
        "hook_ok": bool(hook_active),
        "xsl_ok": xsl_path is not None,
        "word_running": word_running,
        "host_name": host_name,
        "is_wps": is_wps,
        "self_elevated": self_elev,
        "word_elevated": word_elev,
        "uipi_mismatch": uipi_mismatch,
        "uipi_ok": not uipi_mismatch,
        "math_font": math_font,
        "math_font_installed": font_installed,
        "rows": rows,
    }


class WordBridge:
    """Thread-safe STA helper for talking to an active Microsoft Word session."""

    def __init__(self, engine: OMMLEngine | None = None) -> None:
        self.engine = engine or OMMLEngine()

    @staticmethod
    def _get_active_word_and_window():
        """Return `(app, win)` attached directly to the active `_WwG` Word canvas
        (via `AccessibleObjectFromWindow` primary + `GetActiveObject` fallback)."""
        pythoncom.CoInitialize()
        fg = int(user32.GetForegroundWindow() or 0)
        pref_opus = fg if (fg and get_hwnd_class_name(fg) == "OpusApp") else _ft.LAST_OPUS_HWND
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
                return app, win
            except Exception:
                continue
        return None, None

    @classmethod
    def _get_active_word(cls):
        """Attach to an already running Word.Application instance without launching a new one."""
        app, _win = cls._get_active_word_and_window()
        return app

    def get_caret_screen_rect(self) -> Tuple[int, int, int]:
        """Return `(screen_x, screen_y_bottom, line_height)` in physical screen pixels
        for positioning the floating popup right at the active Word cursor."""
        app, win = self._get_active_word_and_window()
        if app is not None and win is not None:
            try:
                if app.Documents.Count > 0:
                    doc = app.ActiveDocument
                    sel = win.Selection
                    rng = sel.Range

                    # 1a. Direct Window.GetPoint on current Selection.Range
                    probe_candidates = [(rng, False)]
                    if sel.Start > 0:
                        probe_candidates.append((doc.Range(sel.Start - 1, sel.Start), True))
                    if sel.End < doc.Content.End:
                        probe_candidates.append((doc.Range(sel.End, sel.End + 1), False))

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

    def send_literal_text(self, text: str) -> bool:
        """Insert plain literal text (e.g. `\\` escape hatch) directly at Word's cursor."""
        app = self._get_active_word()
        if app is None or app.Documents.Count == 0:
            return False
        try:
            app.Selection.TypeText(text)
            return True
        except Exception:
            return False

    @staticmethod
    def _attach_equation_metadata(
        doc,
        omath_rng,
        raw_latex: str,
        reuse_name: Optional[str] = None,
    ) -> Optional[str]:
        """Attach 100% lossless LaTeX source to `omath_rng` using a hidden Word bookmark
        (`_WTX_<12hex>`) + `doc.Variables(bm_name)` — zero `<w:sdt>` Content Controls, so
        multi-line selection + `Backspace` works natively and Word never injects `\\x0b` breaks."""
        raw_clean = OMMLEngine.strip_delimiters(raw_latex)
        if not raw_clean:
            return None

        if reuse_name and reuse_name.startswith(WTX_BOOKMARK_PREFIX):
            bm_name = reuse_name
        else:
            bm_name = f"{WTX_BOOKMARK_PREFIX}{uuid.uuid4().hex[:12].upper()}"

        try:
            doc.Variables(bm_name).Value = raw_clean
        except Exception:
            try:
                doc.Variables.Add(bm_name, raw_clean)
            except Exception:
                return None

        prev_show = False
        try:
            prev_show = bool(doc.Bookmarks.ShowHidden)
            doc.Bookmarks.ShowHidden = True
            if doc.Bookmarks.Exists(bm_name):
                doc.Bookmarks(bm_name).Delete()
            doc.Bookmarks.Add(bm_name, omath_rng)
        except Exception:
            return None
        finally:
            try:
                doc.Bookmarks.ShowHidden = prev_show
            except Exception:
                pass
        return bm_name

    @staticmethod
    def _detect_numbered_paragraph_info(para) -> Tuple[bool, str]:
        """Return `(True, '(1-1)')` if `para` is a right-numbered equation line (`\\t <OMath> \\t (1-1)`)."""
        try:
            p_txt = (para.Range.Text or "").rstrip("\r\x07")
            if "\t" not in p_txt:
                return False, ""
            tail_after_tab = p_txt.rsplit("\t", 1)[-1].strip()
            m_num = re.search(r"(\([0-9A-Za-z.\-]+\)|\[[0-9A-Za-z.\-]+\])\s*$", tail_after_tab)
            if m_num:
                return True, m_num.group(1)
        except Exception:
            pass
        return False, ""

    def _extract_omath_latex(self, doc, omath) -> str:
        """Recover 100% lossless LaTeX for a Word `OMath` object (checking `_WTX_*` bookmark
        variables first, then `<w:sdt>` / OpenXML metadata, then `omml_to_latex_fallback`)."""
        om_rng = omath.Range
        try:
            bms = om_rng.Bookmarks
            for b_i in range(1, bms.Count + 1):
                bn = str(bms.Item(b_i).Name or "")
                if bn.startswith(WTX_BOOKMARK_PREFIX) and not bn.startswith(WTX_XREF_BOOKMARK_PREFIX):
                    val = str(doc.Variables(bn).Value or "").strip()
                    if val:
                        return val
        except Exception:
            pass
        try:
            xml = om_rng.WordOpenXML
            return (
                OMMLEngine.extract_latex_from_openxml(xml)
                or self.engine.omml_to_latex_fallback(xml)
                or ""
            ).strip()
        except Exception:
            return ""

    def inspect_equation_for_reedit(self, target_doc=None) -> Optional[EditSessionContext]:
        """Check if the Word cursor is inside or adjacent to an equation.
        If so, extract its LaTeX source:
          1. Hidden `_WTX_*` bookmark + `doc.Variables` (100% lossless original LaTeX)
          2. Legacy `<w:sdt>` ContentControls (for equations inserted by earlier versions)
          3. Structural OMML -> LaTeX fallback decompiler for any native Word equation."""
        app = target_doc.Application if target_doc is not None else self._get_active_word()
        if app is None or app.Documents.Count == 0:
            return None

        try:
            doc = target_doc if target_doc is not None else app.ActiveDocument
            sel = app.Selection
            probe_ranges = [sel.Range]

            # If cursor is collapsed right before or after an equation, also probe 1 char left/right
            if sel.Start == sel.End and sel.Start > 0:
                probe_ranges.append(doc.Range(sel.Start - 1, sel.Start))
            if sel.Start == sel.End and sel.End < doc.Content.End:
                probe_ranges.append(doc.Range(sel.End, sel.End + 1))

            # 1. Check hidden _WTX_* Bookmark + doc.Variables first (100% lossless, zero <w:sdt>!)
            prev_show = False
            try:
                prev_show = bool(doc.Bookmarks.ShowHidden)
                doc.Bookmarks.ShowHidden = True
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
                                latex = str(doc.Variables(bm_name).Value or "").strip()
                                if not latex:
                                    continue
                                bm_rng = bm.Range
                                if bm_rng.OMaths.Count > 0:
                                    omath = bm_rng.OMaths.Item(1)
                                    om_rng = omath.Range
                                    was_disp = omath.Type == WD_OMATH_DISPLAY
                                elif rng.OMaths.Count > 0:
                                    omath = rng.OMaths.Item(1)
                                    om_rng = omath.Range
                                    was_disp = omath.Type == WD_OMATH_DISPLAY
                                else:
                                    om_rng = bm_rng
                                    was_disp = False
                                was_num = False
                                try:
                                    was_num, _ = self._detect_numbered_paragraph_info(om_rng.Paragraphs.Item(1))
                                except Exception:
                                    was_num = False
                                return EditSessionContext(
                                    doc_name=doc.Name,
                                    range_start=om_rng.Start,
                                    range_end=om_rng.End,
                                    original_latex=latex,
                                    was_display=(was_disp or was_num),
                                    bookmark_name=bm_name,
                                    was_numbered=was_num,
                                )
                            except Exception:
                                continue
            finally:
                try:
                    doc.Bookmarks.ShowHidden = prev_show
                except Exception:
                    pass

            # 2. Legacy WordTeX hidden ContentControl (<w:sdt>) support for older documents
            for rng in probe_ranges:
                try:
                    ccs = rng.ContentControls
                    if ccs.Count > 0:
                        for i in range(1, ccs.Count + 1):
                            cc = ccs.Item(i)
                            tag = str(cc.Tag or "")
                            if tag.startswith(WORDTEX_TAG_PREFIX):
                                latex = OMMLEngine.decode_latex_tag(tag)
                                if latex:
                                    was_disp = False
                                    if cc.Range.OMaths.Count > 0:
                                        was_disp = cc.Range.OMaths.Item(1).Type == WD_OMATH_DISPLAY
                                    return EditSessionContext(
                                        doc_name=doc.Name,
                                        range_start=max(0, cc.Range.Start - 1),
                                        range_end=min(doc.Content.End, cc.Range.End + 1),
                                        original_latex=latex,
                                        was_display=was_disp,
                                    )
                except Exception:
                    pass

                try:
                    parent_cc = rng.ParentContentControl
                    if parent_cc is not None:
                        tag = str(parent_cc.Tag or "")
                        if tag.startswith(WORDTEX_TAG_PREFIX):
                            latex = OMMLEngine.decode_latex_tag(tag)
                            if latex:
                                was_disp = False
                                if parent_cc.Range.OMaths.Count > 0:
                                    was_disp = parent_cc.Range.OMaths.Item(1).Type == WD_OMATH_DISPLAY
                                return EditSessionContext(
                                    doc_name=doc.Name,
                                    range_start=max(0, parent_cc.Range.Start - 1),
                                    range_end=min(doc.Content.End, parent_cc.Range.End + 1),
                                    original_latex=latex,
                                    was_display=was_disp,
                                )
                except Exception:
                    pass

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
                            was_num = False
                            try:
                                was_num, _ = self._detect_numbered_paragraph_info(om_rng.Paragraphs.Item(1))
                            except Exception:
                                was_num = False
                            return EditSessionContext(
                                doc_name=doc.Name,
                                range_start=om_rng.Start,
                                range_end=om_rng.End,
                                original_latex=latex,
                                was_display=(omath.Type == WD_OMATH_DISPLAY or was_num),
                                was_numbered=was_num,
                            )
                except Exception:
                    pass
        except Exception:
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

        app = target_doc.Application if target_doc is not None else self._get_active_word()
        if app is None or app.Documents.Count == 0:
            return False, "未检测到正在运行并打开文档的 Microsoft Word / WPS 文字"

        doc = target_doc if target_doc is not None else app.ActiveDocument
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
                    use_sdt_wrapper=False,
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
                    use_sdt_wrapper=False,
                    strip_nary_height_strut=is_wps,
                )
        except Exception as exc:
            return False, f"LaTeX 解析失败: {exc}"

        undo = None
        try:
            undo = app.UndoRecord
            undo.StartCustomRecord("WordTeX 公式插入")
        except Exception:
            undo = None

        prev_screen_updating = True
        try:
            prev_screen_updating = bool(app.ScreenUpdating)
            app.ScreenUpdating = False
        except Exception:
            prev_screen_updating = True

        try:
            # Ensure document default math font also matches if user hasn't configured it
            try:
                if math_font and doc.OMathFontName != math_font:
                    doc.OMathFontName = math_font
            except Exception:
                pass

            sel = app.Selection
            reuse_bm: Optional[str] = None
            preserve_existing_number = False

            # Handle in-place replacement when re-editing an existing equation
            if edit_ctx is not None and edit_ctx.doc_name == doc.Name:
                reuse_bm = edit_ctx.bookmark_name
                was_num_ctx = bool(getattr(edit_ctx, "was_numbered", False))
                try:
                    rep_rng = doc.Range(edit_ctx.range_start, min(edit_ctx.range_end, doc.Content.End))
                    if was_num_ctx and mode == "numbered":
                        # Cross-reference-safe in-place update: delete ONLY the inner `<m:oMath>` range,
                        # preserving the surrounding `\t ... \t (1-1)` SEQ field and `_WTXREF_*` bookmark!
                        rep_rng.Delete()
                        sel.SetRange(edit_ctx.range_start, edit_ctx.range_start)
                        preserve_existing_number = True
                    elif was_num_ctx and mode in ("display", "inline"):
                        # Mode conversion from numbered -> unnumbered display/inline: clear full numbered line
                        eq_para_old = rep_rng.Paragraphs.Item(1)
                        p_s = int(eq_para_old.Range.Start)
                        p_e = max(p_s, int(eq_para_old.Range.End) - 1)
                        try:
                            eq_para_old.Format.TabStops.ClearAll()
                        except Exception:
                            pass
                        if p_e > p_s:
                            doc.Range(p_s, p_e).Delete()
                        sel.SetRange(p_s, p_s)
                    else:
                        if rep_rng.ContentControls.Count > 0:
                            for i in range(rep_rng.ContentControls.Count, 0, -1):
                                cc = rep_rng.ContentControls.Item(i)
                                cc.LockContentControl = False
                                cc.LockContents = False
                                cc.Delete(True)
                        else:
                            rep_rng.Delete()
                        sel.SetRange(edit_ctx.range_start, edit_ctx.range_start)
                except Exception:
                    pass

            if preserve_existing_number:
                self._insert_inline_xml(doc, sel, pkg_xml, raw_latex=raw_clean, reuse_bm=reuse_bm)
                eq_para_upd = sel.Paragraphs.Item(1)
                self._strip_soft_breaks_in_range(doc, eq_para_upd.Range)
                col_w = self._compute_active_column_width(eq_para_upd)
                pf_upd = eq_para_upd.Format
                self._zero_paragraph_indents(pf_upd)
                pf_upd.Alignment = WD_ALIGN_PARAGRAPH_LEFT
                pf_upd.TabStops.ClearAll()
                pf_upd.TabStops.Add(col_w / 2.0, WD_ALIGN_TAB_CENTER, WD_TAB_LEADER_SPACES)
                pf_upd.TabStops.Add(col_w, WD_ALIGN_TAB_RIGHT, WD_TAB_LEADER_SPACES)
                self._ensure_equation_line_clearance(eq_para_upd, is_display_line=True)
                end_p = max(int(eq_para_upd.Range.Start), int(eq_para_upd.Range.End) - 1)
                sel.SetRange(end_p, end_p)
            elif mode == "inline":
                self._insert_inline_xml(doc, sel, pkg_xml, raw_latex=raw_clean, reuse_bm=reuse_bm)
            elif mode == "display":
                self._insert_display_xml(doc, sel, pkg_xml, raw_latex=raw_clean, reuse_bm=reuse_bm)
            elif mode == "numbered":
                self._insert_numbered_equation(
                    doc,
                    sel,
                    pkg_xml,
                    numbering_style,
                    raw_latex=raw_clean,
                    reuse_bm=reuse_bm,
                )
            else:
                self._insert_inline_xml(doc, sel, pkg_xml, raw_latex=raw_clean, reuse_bm=reuse_bm)

            # Restore screen updating BEFORE focusing so Word paints the final equation in a single atomic frame
            try:
                app.ScreenUpdating = prev_screen_updating
            except Exception:
                pass
            if target_doc is None:
                self.focus_word_window()
            return True, "OK"
        except Exception as exc:
            _log.exception("Word equation insertion failed (mode=%s)", mode)
            return False, f"Word 写入失败: {exc}"
        finally:
            try:
                app.ScreenUpdating = prev_screen_updating
            except Exception:
                pass
            if undo is not None:
                try:
                    undo.EndCustomRecord()
                except Exception:
                    pass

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
    def _prepare_standalone_equation_paragraph(doc, sel) -> None:
        """Ensure the cursor sits on a clean empty paragraph for a Display or Numbered equation
        with ZERO extra blank lines above and ZERO extra blank lines below."""
        if sel.Range.End > sel.Range.Start:
            sel.Range.Delete()

        para = sel.Paragraphs.Item(1)
        p_start = para.Range.Start
        p_body_end = max(sel.Range.End, para.Range.End - 1)
        prefix_raw = doc.Range(p_start, sel.Range.Start).Text or ""
        suffix_raw = doc.Range(sel.Range.End, p_body_end).Text or ""
        has_prefix = bool(prefix_raw.strip())
        has_suffix = bool(suffix_raw.strip())

        if not has_prefix and not has_suffix:
            # Cursor is already on an empty/whitespace-only paragraph: clear stray spaces and reuse it!
            if p_body_end > p_start:
                doc.Range(p_start, p_body_end).Delete()
            sel.SetRange(p_start, p_start)
            return

        if has_prefix and not has_suffix:
            # At end of non-empty text line: move onto a single fresh line below
            if p_body_end > sel.Range.End:
                doc.Range(sel.Range.End, p_body_end).Delete()
            sel.TypeParagraph()
            return

        if not has_prefix and has_suffix:
            # At start of non-empty text line: split an empty line above suffix and step back onto it
            if sel.Range.Start > p_start:
                doc.Range(p_start, sel.Range.Start).Delete()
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
    def _strip_soft_breaks_in_range(doc, rng) -> None:
        """Strip any manual line breaks (`\\x0b` / `↓`) inside `rng` without touching `OMath`."""
        txt = rng.Text or ""
        if "\x0b" not in txt:
            return
        start = rng.Start
        end = rng.End
        pos = end - 1
        while pos >= start:
            ch_rng = doc.Range(pos, pos + 1)
            if ch_rng.Text == "\x0b":
                ch_rng.Delete()
            pos -= 1

    @staticmethod
    def _insert_inline_xml(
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
            sel.Range.Delete()

        ins_rng = doc.Range(start_pos, start_pos)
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

        before_end = doc.Content.End
        paras_before = doc.Paragraphs.Count
        ins_rng.InsertXML(pkg_xml)
        after_end = doc.Content.End
        delta = max(0, after_end - before_end)
        inserted_span = doc.Range(start_pos, min(doc.Content.End, start_pos + delta + 2))

        end_cursor = inserted_span.End
        if inserted_span.ContentControls.Count > 0:
            cc = inserted_span.ContentControls.Item(inserted_span.ContentControls.Count)
            if cc.Range.OMaths.Count > 0:
                cc.Range.OMaths.Item(1).Type = WD_OMATH_INLINE
            after_cc = min(doc.Content.End, cc.Range.End + 1)
            trail_rng = doc.Range(after_cc, min(doc.Content.End, after_cc + 1))
            if (
                doc.Paragraphs.Count > paras_before
                and trail_rng.Text in ("\r", "\x0b")
                and after_cc < doc.Content.End - 1
            ):
                trail_rng.Delete()
            end_cursor = min(doc.Content.End, cc.Range.End + 1)
        elif inserted_span.OMaths.Count > 0:
            om = inserted_span.OMaths.Item(inserted_span.OMaths.Count)
            # Only trim trailing `\r` when InsertXML actually injected an extra paragraph break!
            after_tail = om.Range.End
            trail_rng = doc.Range(after_tail, min(doc.Content.End, after_tail + 1))
            if (
                (doc.Paragraphs.Count > paras_before and trail_rng.Text == "\r" and after_tail < doc.Content.End - 1)
                or trail_rng.Text == "\x0b"
            ):
                trail_rng.Delete()
            if om.Type != WD_OMATH_INLINE:
                om.Type = WD_OMATH_INLINE
            if raw_latex:
                WordBridge._attach_equation_metadata(doc, om.Range, raw_latex, reuse_name=reuse_bm)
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
        doc,
        sel,
        pkg_xml: str,
        raw_latex: str = "",
        reuse_bm: Optional[str] = None,
    ) -> None:
        """Insert a standalone centered Display equation (`Ctrl+Enter`) with ZERO blank lines
        above, ZERO `\\x0b` soft line breaks, and ZERO extra blank lines below."""
        WordBridge._prepare_standalone_equation_paragraph(doc, sel)

        start_pos = sel.Range.Start
        ins_rng = doc.Range(start_pos, start_pos)
        before_end = doc.Content.End
        paras_before = doc.Paragraphs.Count
        ins_rng.InsertXML(pkg_xml)
        delta = max(0, doc.Content.End - before_end)
        span = doc.Range(start_pos, min(doc.Content.End, start_pos + delta + 2))

        if span.OMaths.Count > 0:
            om = span.OMaths.Item(1)
            # Only trim trailing `\r` when InsertXML actually added an extra synthetic paragraph!
            after_om = om.Range.End
            trail_rng = doc.Range(after_om, min(doc.Content.End, after_om + 1))
            if (
                (doc.Paragraphs.Count > paras_before and trail_rng.Text == "\r" and after_om < doc.Content.End - 1)
                or trail_rng.Text == "\x0b"
            ):
                trail_rng.Delete()

            om.Type = WD_OMATH_DISPLAY
            eq_para = om.Range.Paragraphs.Item(1)
            WordBridge._strip_soft_breaks_in_range(doc, eq_para.Range)

            pf = eq_para.Format
            WordBridge._zero_paragraph_indents(pf)
            pf.Alignment = WD_ALIGN_PARAGRAPH_CENTER
            WordBridge._ensure_equation_line_clearance(eq_para, is_display_line=True)

            if raw_latex:
                WordBridge._attach_equation_metadata(doc, om.Range, raw_latex, reuse_name=reuse_bm)

            # Leave cursor cleanly at the end of the equation paragraph (outside OMath end sentinel,
            # with zero trailing TypeParagraph so no blank line is added below!)
            end_pos = max(eq_para.Range.Start, eq_para.Range.End - 1)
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

    @classmethod
    def _resolve_chapter_number_fallback(cls, doc, eq_para) -> str:
        """Scan backwards through paragraphs preceding `eq_para` for Heading 1 (`标题 1` / `Heading 1`
        or `OutlineLevel == 1`) and parse its chapter number, defaulting cleanly to `'1'`."""
        try:
            eq_start = eq_para.Range.Start
            if eq_start <= 0:
                return "1"
            prefix_paras = doc.Range(0, eq_start).Paragraphs
            for idx in range(prefix_paras.Count, 0, -1):
                p = prefix_paras.Item(idx)
                if p.Range.Start >= eq_start:
                    continue
                is_h1 = False
                try:
                    if int(p.OutlineLevel) == WD_OUTLINE_LEVEL_1:
                        is_h1 = True
                except Exception:
                    pass
                if not is_h1:
                    try:
                        sname = str(p.Style.NameLocal or "").strip()
                        slow = sname.lower()
                        if sname in ("标题 1", "标题1", "Heading 1", "Heading1") or slow.startswith("heading 1") or sname.startswith("标题 1"):
                            is_h1 = True
                    except Exception:
                        pass
                if not is_h1:
                    continue

                list_str = ""
                try:
                    list_str = str(p.Range.ListFormat.ListString or "").strip()
                except Exception:
                    pass
                raw_txt = (p.Range.Text or "").strip()
                for candidate in (f"{list_str} {raw_txt}".strip(), raw_txt, list_str):
                    chap = cls._extract_chapter_num_from_heading_text(candidate)
                    if chap:
                        return chap
                return "1"
        except Exception:
            pass
        return "1"

    @staticmethod
    def _compute_active_column_width(eq_para) -> float:
        """Compute exact available line width in points for right-numbered equations across:
          1. Table cells (`cell.Width - LeftPadding - RightPadding`)
          2. Equal or unequal multi-column journal layouts (`PageSetup.TextColumns`)
          3. Standard single-column pages (`PageWidth - LeftMargin - RightMargin`)."""
        try:
            rng = eq_para.Range
            if rng.Cells.Count > 0:
                cell = rng.Cells.Item(1)
                cw = float(cell.Width) - float(cell.LeftPadding) - float(cell.RightPadding)
                if 80.0 <= cw < 5000.0:
                    return cw
        except Exception:
            pass

        try:
            sec = eq_para.Range.Sections.Item(1)
            ps = sec.PageSetup
            printable = float(ps.PageWidth) - float(ps.LeftMargin) - float(ps.RightMargin)
            cols = ps.TextColumns
            col_cnt = int(cols.Count)
            if col_cnt > 1:
                raw_w = float(cols.Width)
                if 60.0 <= raw_w < 5000.0:
                    return raw_w
                # Unequal column widths (`EvenlySpaced == False` -> `cols.Width == wdUndefined 9999999`)
                try:
                    c1_w = float(cols.Item(1).Width)
                    if 60.0 <= c1_w < 5000.0:
                        return c1_w
                except Exception:
                    pass
                spacing = 18.0
                try:
                    sp = float(cols.Spacing)
                    if 0.0 <= sp < 500.0:
                        spacing = sp
                except Exception:
                    pass
                return max(120.0, (printable - spacing * (col_cnt - 1)) / col_cnt)
            return max(160.0, printable)
        except Exception:
            return 415.0

    @staticmethod
    def _insert_numbered_equation(
        doc,
        sel,
        inline_pkg_xml: str,
        numbering_style: str,
        raw_latex: str = "",
        reuse_bm: Optional[str] = None,
    ) -> None:
        """Insert a publication-style centered equation with right-aligned auto-updating
        numbering (`(1)`, `(1-1)`, `(1.1)`, or `[1]`), adaptive two-column/table tab stops,
        and a hidden `_WTXREF_*` cross-reference bookmark around the number label."""
        WordBridge._prepare_standalone_equation_paragraph(doc, sel)

        eq_para = sel.Paragraphs.Item(1)
        in_table = False
        try:
            in_table = eq_para.Range.Cells.Count > 0
        except Exception:
            in_table = False

        col_width = WordBridge._compute_active_column_width(eq_para)

        def _apply_numbered_tabs(para) -> None:
            pf = para.Format
            WordBridge._zero_paragraph_indents(pf)
            pf.Alignment = WD_ALIGN_PARAGRAPH_LEFT  # Left align so Center & Right tab stops govern layout
            pf.TabStops.ClearAll()
            pf.TabStops.Add(col_width / 2.0, WD_ALIGN_TAB_CENTER, WD_TAB_LEADER_SPACES)
            pf.TabStops.Add(col_width, WD_ALIGN_TAB_RIGHT, WD_TAB_LEADER_SPACES)
            WordBridge._ensure_equation_line_clearance(para, is_display_line=True)

        def _insert_tab_char() -> None:
            # Inside a Word table cell, Selection.TypeText("\t") jumps to the next cell;
            # Range.InsertAfter("\t") always inserts a literal tab stop character!
            if in_table:
                p_now = sel.Range.Start
                r_tab = doc.Range(p_now, p_now)
                r_tab.InsertAfter("\t")
                sel.SetRange(p_now + 1, p_now + 1)
            else:
                sel.TypeText("\t")

        _apply_numbered_tabs(eq_para)

        # 1. Leading tab -> center stop
        _insert_tab_char()

        # 2. Insert formula inline inside tab line (with full display-size math style)
        WordBridge._insert_inline_xml(
            doc,
            sel,
            inline_pkg_xml,
            raw_latex=raw_latex,
            reuse_bm=reuse_bm,
        )

        # Re-apply tab stops & zero indents on eq_para because InsertXML's <w:p> merge can reset paragraph format
        eq_para = sel.Paragraphs.Item(1)
        WordBridge._strip_soft_breaks_in_range(doc, eq_para.Range)
        _apply_numbered_tabs(eq_para)

        # Position cursor right before eq_para's paragraph mark `\r` AND outside OMath end sentinel
        pos = max(eq_para.Range.Start, eq_para.Range.End - 1)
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

        if style_norm in ("chapter_hyphen", "chapter_dot", "chapter"):
            sep = "-" if style_norm == "chapter_hyphen" else "."
            f1 = doc.Fields.Add(sel.Range, WD_FIELD_EMPTY, r"STYLEREF 1 \s", True)
            res_txt = ""
            try:
                res_txt = (f1.Result.Text or "").strip()
            except Exception:
                res_txt = ""

            bad_styleref = (
                not res_txt
                or "错误" in res_txt
                or "Error" in res_txt
                or "error" in res_txt
                or res_txt == "0"
            )
            if bad_styleref:
                try:
                    f1.Delete()
                except Exception:
                    pass
                chap_num = WordBridge._resolve_chapter_number_fallback(doc, eq_para)
                pos = max(eq_para.Range.Start, eq_para.Range.End - 1)
                sel.SetRange(pos, pos)
                sel.TypeText(f"{chap_num}{sep}")
            else:
                pos = max(eq_para.Range.Start, eq_para.Range.End - 1)
                sel.SetRange(pos, pos)
                sel.TypeText(sep)

            doc.Fields.Add(sel.Range, WD_FIELD_EMPTY, r"SEQ Equation \* ARABIC \s 1", True)
            pos = max(eq_para.Range.Start, eq_para.Range.End - 1)
            sel.SetRange(pos, pos)
        else:
            doc.Fields.Add(sel.Range, WD_FIELD_EMPTY, r"SEQ Equation \* ARABIC", True)
            pos = max(eq_para.Range.Start, eq_para.Range.End - 1)
            sel.SetRange(pos, pos)

        sel.TypeText(r_br)
        end_pos = max(eq_para.Range.Start, eq_para.Range.End - 1)
        sel.SetRange(end_pos, end_pos)

        # Attach hidden `_WTXREF_<id>` bookmark strictly around `(1-1)` for `\ref` cross-references
        if end_pos > num_label_start:
            xref_bm = f"{WTX_XREF_BOOKMARK_PREFIX}{uuid.uuid4().hex[:10].upper()}"
            prev_show = False
            try:
                prev_show = bool(doc.Bookmarks.ShowHidden)
                doc.Bookmarks.ShowHidden = True
                doc.Bookmarks.Add(xref_bm, doc.Range(num_label_start, end_pos))
            except Exception:
                pass
            finally:
                try:
                    doc.Bookmarks.ShowHidden = prev_show
                except Exception:
                    pass

    def list_numbered_equations(self, target_doc=None) -> List[Tuple[str, str, str]]:
        """Return `[(number_label, xref_bookmark_name, latex_summary), ...]` in document order
        for all right-numbered equations in the active Word document, creating `_WTXREF_*`
        bookmarks lazily on legacy numbered equations if needed."""
        app = target_doc.Application if target_doc is not None else self._get_active_word()
        if app is None or app.Documents.Count == 0:
            return []

        doc = target_doc if target_doc is not None else app.ActiveDocument
        results: List[Tuple[str, str, str]] = []
        seen_paras = set()
        prev_show = False
        try:
            prev_show = bool(doc.Bookmarks.ShowHidden)
            doc.Bookmarks.ShowHidden = True

            total_om = doc.OMaths.Count
            for idx in range(1, total_om + 1):
                try:
                    om = doc.OMaths.Item(idx)
                    para = om.Range.Paragraphs.Item(1)
                    p_start = int(para.Range.Start)
                    if p_start in seen_paras:
                        continue
                    p_txt = (para.Range.Text or "").rstrip("\r\x07")
                    if "\t" not in p_txt:
                        continue

                    # Check trailing bracketed number label after the last tab stop (e.g. `\t(1-1)` or `\t[2]`)
                    tail_after_tab = p_txt.rsplit("\t", 1)[-1].strip()
                    m_num = re.search(r"(\([0-9A-Za-z.\-]+\)|\[[0-9A-Za-z.\-]+\])\s*$", tail_after_tab)
                    if not m_num:
                        continue
                    seen_paras.add(p_start)
                    num_label = m_num.group(1)

                    # Extract original LaTeX summary for the picker
                    latex_summary = ""
                    try:
                        bms = om.Range.Bookmarks
                        for b_i in range(1, bms.Count + 1):
                            bn = str(bms.Item(b_i).Name or "")
                            if bn.startswith(WTX_BOOKMARK_PREFIX) and not bn.startswith(WTX_XREF_BOOKMARK_PREFIX):
                                latex_summary = str(doc.Variables(bn).Value or "").strip()
                                if latex_summary:
                                    break
                    except Exception:
                        pass
                    if not latex_summary:
                        try:
                            latex_summary = self.engine.omml_to_latex_fallback(om.Range.WordOpenXML) or ""
                        except Exception:
                            latex_summary = ""

                    # Find existing `_WTXREF_*` bookmark on this paragraph, or create one around `num_label`
                    xref_bm = ""
                    p_bms = para.Range.Bookmarks
                    for b_i in range(1, p_bms.Count + 1):
                        bn = str(p_bms.Item(b_i).Name or "")
                        if bn.startswith(WTX_XREF_BOOKMARK_PREFIX):
                            xref_bm = bn
                            break

                    if not xref_bm:
                        p_body_end = max(p_start, int(para.Range.End) - 1)
                        search_rng = doc.Range(int(om.Range.End), p_body_end)
                        if self._exec_word_find(search_rng, num_label):
                            lbl_rng = doc.Range(int(search_rng.Start), min(p_body_end, int(search_rng.End)))
                            xref_bm = f"{WTX_XREF_BOOKMARK_PREFIX}{uuid.uuid4().hex[:10].upper()}"
                            doc.Bookmarks.Add(xref_bm, lbl_rng)

                    if xref_bm:
                        results.append((num_label, xref_bm, latex_summary))
                except Exception:
                    continue
        except Exception:
            pass
        finally:
            try:
                doc.Bookmarks.ShowHidden = prev_show
            except Exception:
                pass
        return results

    def insert_equation_cross_reference(
        self,
        xref_bookmark_name: str,
        target_doc=None,
    ) -> Tuple[bool, str]:
        """Insert a live clickable Word `REF` cross-reference field (`(1-1)`) at the cursor."""
        app = target_doc.Application if target_doc is not None else self._get_active_word()
        if app is None or app.Documents.Count == 0:
            return False, "未检测到已打开的 Word 文档"
        if not xref_bookmark_name:
            return False, "未找到对应的公式编号书签"

        doc = target_doc if target_doc is not None else app.ActiveDocument
        undo = None
        try:
            undo = app.UndoRecord
            undo.StartCustomRecord("WordTeX 插入公式交叉引用")
        except Exception:
            undo = None

        try:
            sel = app.Selection
            if sel.Range.End > sel.Range.Start:
                sel.Range.Delete()
            fld = doc.Fields.Add(sel.Range, WD_FIELD_EMPTY, f"REF {xref_bookmark_name} \\h", True)
            end_pos = int(fld.Result.End)
            sel.SetRange(end_pos, end_pos)
            if target_doc is None:
                self.focus_word_window()
            return True, "已插入公式交叉引用"
        except Exception as exc:
            return False, f"插入公式引用失败: {exc}"
        finally:
            if undo is not None:
                try:
                    undo.EndCustomRecord()
                except Exception:
                    pass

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
    def _find_exact_span_range(cls, doc, start_pos: int, limit_end: int, needle: str):
        """Locate exact `doc.Range` of `needle` inside `[start_pos, limit_end]`, safely escaping
        `^` (`x^2` -> `x^^2`) and supporting formulas > 250 characters."""
        safe_end = min(int(doc.Content.End), max(start_pos, limit_end))
        escaped_full = cls._escape_for_word_find(needle)
        if len(escaped_full) <= 240:
            r = doc.Range(start_pos, safe_end)
            if cls._exec_word_find(r, needle) and int(r.Start) >= start_pos and int(r.End) <= safe_end:
                return doc.Range(int(r.Start), int(r.End))
            return None

        head_raw = needle[:85].rstrip("\r")
        tail_raw = needle[-85:].lstrip("\n")
        r_head = doc.Range(start_pos, safe_end)
        if not cls._exec_word_find(r_head, head_raw):
            return None
        m_start = int(r_head.Start)
        r_tail = doc.Range(int(r_head.End), safe_end)
        if not cls._exec_word_find(r_tail, tail_raw):
            return None
        m_end = int(r_tail.End)
        if m_start >= start_pos and m_end <= safe_end and m_end > m_start:
            return doc.Range(m_start, m_end)
        return None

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
        app = target_doc.Application if target_doc is not None else self._get_active_word()
        if app is None or app.Documents.Count == 0:
            return False, "未检测到已打开的 Word / WPS 文档", 0

        doc = target_doc if target_doc is not None else app.ActiveDocument
        is_wps = is_wps_application(app)
        sel = app.Selection
        has_selection = int(sel.Range.End) > int(sel.Range.Start) + 1
        scan_start = int(sel.Range.Start) if has_selection else 0
        scan_end = int(sel.Range.End) if has_selection else int(doc.Content.End)
        scope_label = "选区" if has_selection else "全文"

        raw_text = doc.Range(scan_start, scan_end).Text or ""
        spans = extract_latex_math_spans(raw_text)
        if not spans:
            return True, f"当前{scope_label}内未检测到待转换的 $...$ 或 $$...$$ 公式文本", 0

        undo = None
        try:
            undo = app.UndoRecord
            undo.StartCustomRecord("WordTeX 批量转换文本公式")
        except Exception:
            undo = None

        prev_su = True
        try:
            prev_su = bool(app.ScreenUpdating)
            app.ScreenUpdating = False
        except Exception:
            prev_su = True

        converted = 0
        skipped = 0
        try:
            try:
                if math_font and doc.OMathFontName != math_font:
                    doc.OMathFontName = math_font
            except Exception:
                pass

            cursor = scan_start
            cur_limit = scan_end

            for full_match, inner_latex, span_mode in spans:
                clean_tex = self.engine.strip_delimiters(inner_latex)
                if not clean_tex:
                    continue

                match_rng = self._find_exact_span_range(doc, cursor, cur_limit, full_match)
                if match_rng is None:
                    continue

                m_start = int(match_rng.Start)
                m_end = int(match_rng.End)

                # Determine whether a display span occupies its entire paragraph alone
                para = match_rng.Paragraphs.Item(1)
                p_start = int(para.Range.Start)
                p_body_end = max(p_start, int(para.Range.End) - 1)
                before_in_p = (doc.Range(p_start, m_start).Text or "").strip() if m_start > p_start else ""
                after_in_p = (doc.Range(m_end, p_body_end).Text or "").strip() if p_body_end > m_end else ""
                use_standalone_display = (span_mode == "display") and (not before_in_p) and (not after_in_p)

                try:
                    if use_standalone_display:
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
                            use_sdt_wrapper=False,
                            strip_nary_height_strut=is_wps,
                        )
                except Exception:
                    skipped += 1
                    cursor = m_end
                    continue

                doc_end_before = int(doc.Content.End)
                if use_standalone_display:
                    doc.Range(p_start, p_body_end).Delete()
                    sel.SetRange(p_start, p_start)
                    self._insert_display_xml(doc, sel, pkg_xml, raw_latex=clean_tex)
                else:
                    match_rng.Delete()
                    sel.SetRange(m_start, m_start)
                    self._insert_inline_xml(doc, sel, pkg_xml, raw_latex=clean_tex)

                doc_delta = int(doc.Content.End) - doc_end_before
                cur_limit = max(0, min(int(doc.Content.End), cur_limit + doc_delta))
                cursor = int(sel.Range.End)
                converted += 1

            if target_doc is None:
                self.focus_word_window()
            suffix = f"（跳过 {skipped} 处非标准片段）" if skipped else ""
            return True, f"已在{scope_label}内将 {converted} 处 LaTeX 文本转换为原生公式{suffix}", converted
        except Exception as exc:
            _log.exception("Batch LaTeX conversion failed (converted=%d)", converted)
            return False, f"批量转换公式失败: {exc}", converted
        finally:
            try:
                app.ScreenUpdating = prev_su
            except Exception:
                pass
            if undo is not None:
                try:
                    undo.EndCustomRecord()
                except Exception:
                    pass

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
        app = target_doc.Application if target_doc is not None else self._get_active_word()
        if app is None or app.Documents.Count == 0:
            return False, "未检测到已打开的 Word 文档", "", 0

        doc = target_doc if target_doc is not None else app.ActiveDocument
        sel = app.Selection
        sel_s = int(sel.Range.Start)
        sel_e = int(sel.Range.End)
        has_selection = sel_e > sel_s

        prev_show = False
        try:
            prev_show = bool(doc.Bookmarks.ShowHidden)
            doc.Bookmarks.ShowHidden = True

            # If cursor is collapsed right inside/next to an equation, export that equation directly
            if not has_selection:
                ctx = self.inspect_equation_for_reedit(target_doc=doc)
                if ctx is not None and ctx.original_latex:
                    if ctx.was_numbered:
                        try:
                            para_c = doc.Range(ctx.range_start, ctx.range_end).Paragraphs.Item(1)
                            _, num_lbl = self._detect_numbered_paragraph_info(para_c)
                        except Exception:
                            num_lbl = ""
                        tag_body = num_lbl.strip("()[]")
                        tag_str = f" \\tag{{{tag_body}}}" if tag_body else ""
                        out_single = f"$$\n{ctx.original_latex}{tag_str}\n$$"
                    elif ctx.was_display:
                        out_single = f"$$\n{ctx.original_latex}\n$$"
                    else:
                        out_single = f"${ctx.original_latex}$"
                    if copy_to_clipboard:
                        self._copy_text_to_clipboard(out_single)
                    return True, "已将当前光标处的公式复制为 LaTeX 源码", out_single, 1

                cur_para = sel.Paragraphs.Item(1)
                if cur_para.Range.OMaths.Count > 0 or (cur_para.Range.Text or "").strip():
                    scan_start = int(cur_para.Range.Start)
                    scan_end = int(cur_para.Range.End)
                    scope_label = "当前段落"
                else:
                    scan_start = 0
                    scan_end = int(doc.Content.End)
                    scope_label = "全文"
            else:
                scan_start = sel_s
                scan_end = sel_e
                scope_label = "选区"

            scan_rng = doc.Range(scan_start, scan_end)
            paras = scan_rng.Paragraphs
            para_lines: List[str] = []
            eq_total = 0

            for p_idx in range(1, paras.Count + 1):
                para = paras.Item(p_idx)
                full_ps = int(para.Range.Start)
                full_pe = max(full_ps, int(para.Range.End) - 1)
                p_s = max(scan_start, full_ps)
                p_e = min(scan_end, full_pe)
                if p_e < p_s:
                    continue

                was_num, num_label = self._detect_numbered_paragraph_info(para)
                if was_num and para.Range.OMaths.Count == 1:
                    om = para.Range.OMaths.Item(1)
                    if p_s <= int(om.Range.Start) and p_e >= int(om.Range.End):
                        eq_tex = self._extract_omath_latex(doc, om)
                        if eq_tex:
                            tag_val = num_label.strip("()[]")
                            tag_part = f" \\tag{{{tag_val}}}" if tag_val else ""
                            para_lines.append(f"$$\n{eq_tex}{tag_part}\n$$")
                            eq_total += 1
                            continue

                sub_rng = doc.Range(p_s, p_e)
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
                    lead_txt = self._clean_word_plain_text(doc.Range(p_s, om0_s).Text or "").strip() if om0_s > p_s else ""
                    tail_txt = self._clean_word_plain_text(doc.Range(om0_e, p_e).Text or "").strip() if p_e > om0_e else ""
                    if not lead_txt and not tail_txt and (om0.Type == WD_OMATH_DISPLAY or (p_s == full_ps and p_e == full_pe and om0.Type == WD_OMATH_DISPLAY)):
                        eq_tex = self._extract_omath_latex(doc, om0)
                        if eq_tex:
                            para_lines.append(f"$$\n{eq_tex}\n$$")
                            eq_total += 1
                            continue

                seg_parts: List[str] = []
                cur = p_s
                for om in oms:
                    om_s = max(cur, int(om.Range.Start))
                    om_e = min(p_e, int(om.Range.End))
                    if om_s > cur:
                        seg_parts.append(self._clean_word_plain_text(doc.Range(cur, om_s).Text or ""))
                    eq_tex = self._extract_omath_latex(doc, om)
                    if eq_tex:
                        seg_parts.append(f"${eq_tex}$")
                        eq_total += 1
                    cur = max(cur, om_e)
                if cur < p_e:
                    seg_parts.append(self._clean_word_plain_text(doc.Range(cur, p_e).Text or ""))
                para_lines.append("".join(seg_parts))

            exported = "\n".join(para_lines).strip()
            if not exported:
                return False, f"当前{scope_label}内没有可导出的文本或公式内容", "", 0

            if copy_to_clipboard:
                self._copy_text_to_clipboard(exported)
            return True, f"已将{scope_label}内容（含 {eq_total} 个公式）复制为 LaTeX / Markdown 文本", exported, eq_total
        except Exception as exc:
            return False, f"导出 LaTeX 文本失败: {exc}", "", 0
        finally:
            try:
                doc.Bookmarks.ShowHidden = prev_show
            except Exception:
                pass

    @staticmethod
    def _copy_text_to_clipboard(text: str) -> None:
        try:
            from PyQt5.QtGui import QGuiApplication

            clip = QGuiApplication.clipboard()
            if clip is not None:
                clip.setText(text)
                return
        except Exception:
            pass
        try:
            import win32clipboard

            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardUNICODEText(text)
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            pass

    def unify_document_math_font(self, math_font: str, target_doc=None) -> Tuple[bool, str, int]:
        """Batch-convert every equation in the active Word document to `math_font`."""
        app = target_doc.Application if target_doc is not None else self._get_active_word()
        if app is None or app.Documents.Count == 0:
            return False, "未检测到已打开的 Word / WPS 文档", 0

        doc = target_doc if target_doc is not None else app.ActiveDocument
        undo = None
        try:
            undo = app.UndoRecord
            undo.StartCustomRecord(f"WordTeX 批量切换字体 ({math_font})")
        except Exception:
            undo = None

        prev_su = True
        try:
            prev_su = bool(app.ScreenUpdating)
            app.ScreenUpdating = False
        except Exception:
            prev_su = True

        count = 0
        seen_ranges: set[Tuple[int, int, int]] = set()

        def _apply_font_to_omaths(omaths_coll, story_type: int) -> None:
            nonlocal count
            total = int(omaths_coll.Count)
            # Iterate backwards so range lengths shifting don't invalidate earlier indices
            for idx in range(total, 0, -1):
                om = omaths_coll.Item(idx)
                rng = om.Range
                key = (story_type, int(rng.Start), int(rng.End))
                if key in seen_ranges:
                    continue
                seen_ranges.add(key)
                # Direct Font.Name assignment on OMath.Range updates all runs cleanly without
                # disturbing surrounding paragraphs or bookmarks
                rng.Font.Name = math_font
                rng.Font.NameAscii = math_font
                rng.Font.NameOther = math_font
                try:
                    rng.Font.NameBi = math_font
                except Exception:
                    pass
                count += 1

        try:
            try:
                doc.OMathFontName = math_font
            except Exception:
                pass

            # Cover main body, headers, footers, footnotes, endnotes, and text frames via StoryRanges
            visited_stories = False
            try:
                stories = doc.StoryRanges
                for s_idx in range(1, int(stories.Count) + 1):
                    story = stories.Item(s_idx)
                    hops = 0
                    while story is not None and hops < 128:
                        hops += 1
                        try:
                            s_type = int(story.StoryType)
                            _apply_font_to_omaths(story.OMaths, s_type)
                        except Exception:
                            pass
                        try:
                            story = story.NextStoryRange
                        except Exception:
                            break
                visited_stories = True
            except Exception:
                visited_stories = False

            if not visited_stories:
                _apply_font_to_omaths(doc.OMaths, 1)

            # Also unify equations inside floating text-box Shapes (when accessible)
            try:
                shapes = doc.Shapes
                for sh_idx in range(1, int(shapes.Count) + 1):
                    try:
                        sh = shapes.Item(sh_idx)
                        if sh.TextFrame.HasText:
                            _apply_font_to_omaths(sh.TextFrame.TextRange.OMaths, 1000 + sh_idx)
                    except Exception:
                        continue
            except Exception:
                pass

            return True, f"已将文档中全部 {count} 个公式统一设置为 {math_font}", count
        except Exception as exc:
            _log.exception("Batch math font unification failed (font=%s, count=%d)", math_font, count)
            return False, f"批量转换失败: {exc}", count
        finally:
            try:
                app.ScreenUpdating = prev_su
            except Exception:
                pass
            if undo is not None:
                try:
                    undo.EndCustomRecord()
                except Exception:
                    pass

    def update_all_fields(self, target_doc=None) -> Tuple[bool, str, int]:
        """Refresh all Word/WPS fields (equation SEQ numbers, STYLEREF chapters, and REF
        cross-references) across body, headers, footers, footnotes, and text frames."""
        app = target_doc.Application if target_doc is not None else self._get_active_word()
        if app is None or app.Documents.Count == 0:
            return False, "未检测到已打开的 Word / WPS 文档", 0

        doc = target_doc if target_doc is not None else app.ActiveDocument
        undo = None
        try:
            undo = app.UndoRecord
            undo.StartCustomRecord("WordTeX 刷新全文编号与引用")
        except Exception:
            undo = None

        prev_su = True
        try:
            prev_su = bool(app.ScreenUpdating)
            app.ScreenUpdating = False
        except Exception:
            prev_su = True

        updated_count = 0
        try:
            visited_stories = False
            try:
                stories = doc.StoryRanges
                for s_idx in range(1, int(stories.Count) + 1):
                    story = stories.Item(s_idx)
                    hops = 0
                    while story is not None and hops < 128:
                        hops += 1
                        try:
                            f_cnt = int(story.Fields.Count)
                            if f_cnt > 0:
                                story.Fields.Update()
                                updated_count += f_cnt
                        except Exception:
                            pass
                        try:
                            story = story.NextStoryRange
                        except Exception:
                            break
                visited_stories = True
            except Exception:
                visited_stories = False

            if not visited_stories:
                f_cnt = int(doc.Fields.Count)
                if f_cnt > 0:
                    doc.Fields.Update()
                    updated_count = f_cnt

            if updated_count == 0:
                return True, "当前文档中没有需要刷新的域或编号", 0
            return True, f"已刷新全文 {updated_count} 个域（编号与交叉引用）", updated_count
        except Exception as exc:
            _log.exception("Failed to refresh document fields")
            return False, f"刷新全文域失败: {exc}", updated_count
        finally:
            try:
                app.ScreenUpdating = prev_su
            except Exception:
                pass
            if undo is not None:
                try:
                    undo.EndCustomRecord()
                except Exception:
                    pass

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
