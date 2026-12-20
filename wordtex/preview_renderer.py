"""Zero-matplotlib, zero-numpy HiDPI OpenType Math preview renderer.

Parses LaTeX via `latex2mathml` + `OMMLEngine` normalization into MathML and typesets
directly onto a 1:1 physical-DPI `QImage` using `QPainter` and installed OpenType Math
fonts (`Latin Modern Math`, `STIX Two Math`, `Cambria Math`, with `Microsoft YaHei UI`
fallback for CJK `\\text{中文}`). Saves ~60+ MB of idle/active RAM compared to matplotlib."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from PyQt5.QtCore import QObject, QPointF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

from wordtex.latex_catalog import build_catalog, suggest_closest_command

# Valid delimiter tokens after \left or \right
_DELIM_TOKEN = (
    r"(?:\\\{|\\\}|\\\||\\langle(?![A-Za-z])|\\rangle(?![A-Za-z])"
    r"|\\lfloor(?![A-Za-z])|\\rfloor(?![A-Za-z])|\\lceil(?![A-Za-z])|\\rceil(?![A-Za-z])"
    r"|\\vert(?![A-Za-z])|\\Vert(?![A-Za-z])|\\backslash(?![A-Za-z])"
    r"|\\uparrow(?![A-Za-z])|\\Uparrow(?![A-Za-z])|\\downarrow(?![A-Za-z])"
    r"|\\Downarrow(?![A-Za-z])|\\updownarrow(?![A-Za-z])|\\Updownarrow(?![A-Za-z])"
    r"|[\(\)\[\]\|\./])"
)
_VALID_DELIM_PREFIX_RE = re.compile(rf"^\s*{_DELIM_TOKEN}")
_STRUCTURAL_STOP_CMDS = frozenset({r"\end", r"\right", r"\begin", r"\left", r"\hline", r"\cline"})

_NARY_GLYPHS = frozenset({
    "∫", "∬", "∭", "⨌", "∮", "∯", "∰",
    "∑", "∏", "∐", "⋂", "⋃", "⊔", "⨆", "⋁", "⋀", "⨀", "⨂", "⨁", "⨄",
})
_INTEGRAL_GLYPHS = frozenset({"∫", "∬", "∭", "⨌", "∮", "∯", "∰"})

_REL_OPS = frozenset({
    "=", "<", ">", "≤", "≥", "⩽", "⩾", "≦", "≧", "≠", "≡", "≈", "≅", "∼", "≃", "∝",
    "∈", "∉", "∋", "⊂", "⊃", "⊆", "⊇", "⊊", "⊋", "⊑", "⊒", "≺", "≻", "⪯", "⪰", "≼", "≽",
    "≪", "≫", "⋘", "⋙", "⊢", "⊣", "⊨", "⊩", "⊪", "⊥", "∥", "∣", "∤", "∦", "≜", "≐",
    "≲", "≳", "≶", "≷", "≮", "≯", "≰", "≱", "⊈", "⊉", "→", "←", "↔", "⇒", "⇐", "⇔",
    "⟶", "⟵", "⟷", "⟹", "⟸", "⟺", "↦", "⟼", "↪", "↩", "⇀", "↽", "⇌", "↝", "⇢", "⇠",
    ":", "∶",
})
_BIN_OPS = frozenset({
    "+", "-", "−", "±", "∓", "×", "÷", "⋅", "∗", "⋆", "∘", "•", "⊕", "⊖", "⊗", "⊘", "⊙",
    "∩", "∪", "⊎", "⊓", "⊔", "∧", "∨", "∖", "⋉", "⋊", "⋈", "⊞", "⊟", "⊠", "⊡",
})
_OPEN_DELIMS = frozenset({"(", "[", "{", "⟨", "⌊", "⌈", "⌜", "⌞"})
_CLOSE_DELIMS = frozenset({")", "]", "}", "⟩", "⌋", "⌉", "⌝", "⌟"})
_ARROW_DELIMS = frozenset({"↑", "↓", "↕", "⇑", "⇓", "⇕"})
_STRETCHY_ACCENTS = frozenset({
    "\u00af", "\u0304", "\u0305", "\u2015", "_", "\u0332",
    "^", "\u02c6", "\u0302", "~", "\u02dc", "\u0303",
    "→", "⟶", "\u20d7", "←", "⟵", "\u20d6", "↔", "⟷",
    "⏞", "\ufe37", "⏟", "\ufe38",
})
_CJK_CHAR_RE = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")


def _strip_outer_math_delims(latex: str) -> str:
    s = (latex or "").strip()
    for left, right in (("$$", "$$"), (r"\[", r"\]"), (r"\(", r"\)"), ("$", "$")):
        if len(s) >= len(left) + len(right) and s.startswith(left) and s.endswith(right):
            return s[len(left) : len(s) - len(right)].strip()
    return s


def _extract_braced_arg(s: str, pos: int) -> Optional[Tuple[str, int]]:
    n = len(s)
    i = pos
    while i < n and s[i].isspace():
        i += 1
    if i >= n or s[i] != "{":
        return None
    depth = 1
    start = i + 1
    j = start
    while j < n and depth > 0:
        if s[j] == "\\" and j + 1 < n:
            j += 2
            continue
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return s[start:j], j + 1
        j += 1
    return s[start:], n


def _extract_bracket_arg(s: str, pos: int) -> Optional[Tuple[str, int]]:
    n = len(s)
    i = pos
    while i < n and s[i].isspace():
        i += 1
    if i >= n or s[i] != "[":
        return None
    depth = 1
    start = i + 1
    j = start
    while j < n and depth > 0:
        if s[j] == "\\" and j + 1 < n:
            j += 2
            continue
        if s[j] == "[":
            depth += 1
        elif s[j] == "]":
            depth -= 1
            if depth == 0:
                return s[start:j], j + 1
        j += 1
    return s[start:], n


def _read_single_tex_arg(s: str, pos: int, require_space_before_letter: bool = False) -> Tuple[str, int]:
    n = len(s)
    i = pos
    while i < n and s[i].isspace():
        i += 1
    had_space = i > pos
    if i >= n:
        return "□", n

    if s[i] == "{":
        res = _extract_braced_arg(s, i)
        if res is not None:
            inner, nxt = res
            return (inner if inner.strip() else "□"), nxt

    if s[i] == "\\" and i + 1 < n:
        if s[i + 1].isalpha():
            j = i + 1
            while j < n and s[j].isalpha():
                j += 1
            cmd = s[i:j]
            if cmd in _STRUCTURAL_STOP_CMDS:
                return "□", pos
            if cmd in (
                r"\mathrm", r"\mathbf", r"\mathit", r"\mathsf", r"\mathtt",
                r"\mathcal", r"\mathbb", r"\mathfrak", r"\mathscr",
                r"\boldsymbol", r"\bm", r"\text", r"\mbox", r"\hbox",
            ):
                sub = _extract_braced_arg(s, j)
                if sub is not None:
                    return f"{cmd}{{{sub[0]}}}", sub[1]
            return cmd, j
        if s[i + 1] == "\\":
            return "□", pos
        return s[i : i + 2], i + 2

    ch = s[i]
    if ch.isdigit() or ch == "□" or (ch.isalpha() and (had_space or not require_space_before_letter)):
        return ch, i + 1
    return "□", pos


def _auto_close_environments(s: str) -> str:
    token_re = re.compile(r"\\(begin|end)\{([A-Za-z*□]+)\}")
    stack: List[str] = []
    for m in token_re.finditer(s):
        kind, name = m.group(1), m.group(2)
        if kind == "begin":
            stack.append(name)
        else:
            if stack and stack[-1] == name:
                stack.pop()
            elif name in stack:
                while stack and stack[-1] != name:
                    stack.pop()
                if stack:
                    stack.pop()
    if stack:
        s = s + "".join(rf" \end{{{name}}}" for name in reversed(stack))
    return s


def _sanitize_and_balance_delimiters(s: str) -> str:
    lr_re = re.compile(r"\\(left|right)(?![A-Za-z])")
    out: List[str] = []
    i = 0
    n = len(s)
    while i < n:
        m = lr_re.search(s, i)
        if not m:
            out.append(s[i:])
            break
        out.append(s[i : m.end()])
        rest = s[m.end() :]
        if not _VALID_DELIM_PREFIX_RE.match(rest):
            out.append(".")
        i = m.end()
    s = "".join(out)

    left_count = len(re.findall(r"\\left(?![A-Za-z])", s))
    right_count = len(re.findall(r"\\right(?![A-Za-z])", s))
    if left_count > right_count:
        s = s + (r" \right." * (left_count - right_count))
    elif right_count > left_count:
        s = (r"\left. " * (right_count - left_count)) + s
    return s


def _normalize_incomplete_constructs(s: str) -> str:
    cmd_re = re.compile(r"\\(dfrac|tfrac|cfrac|frac|dbinom|tbinom|binom|sqrt|SI|qty)(?![A-Za-z])")
    out: List[str] = []
    i = 0
    n = len(s)
    while i < n:
        m = cmd_re.search(s, i)
        if not m:
            out.append(s[i:])
            break
        out.append(s[i : m.start()])
        cmd_word = m.group(1)
        full_cmd = "\\" + cmd_word
        cur = m.end()

        if cmd_word == "sqrt":
            opt = _extract_bracket_arg(s, cur)
            opt_str = ""
            if opt is not None:
                opt_inner = _normalize_incomplete_constructs(opt[0]) or "□"
                opt_str = f"[{opt_inner}]"
                cur = opt[1]
            arg1, cur = _read_single_tex_arg(s, cur, require_space_before_letter=(opt is None))
            arg1_norm = _normalize_incomplete_constructs(arg1) or "□"
            out.append(f"{full_cmd}{opt_str}{{{arg1_norm}}}")
            i = cur
        else:
            arg1, cur1 = _read_single_tex_arg(s, cur, require_space_before_letter=True)
            arg2, cur2 = _read_single_tex_arg(s, cur1, require_space_before_letter=False)
            arg1_norm = _normalize_incomplete_constructs(arg1) or "□"
            arg2_norm = _normalize_incomplete_constructs(arg2) or "□"
            out.append(f"{full_cmd}{{{arg1_norm}}}{{{arg2_norm}}}")
            i = cur2
    return "".join(out)


def heal_incomplete_latex(latex: str) -> str:
    """Auto-heal partially typed LaTeX (like `\\frac{}{}` or `\\frac{a+1}{`) so live
    preview renders smooth visual placeholders (`□`) instead of flashing syntax errors."""
    s = _strip_outer_math_delims(latex).strip()
    if not s or s == "\\":
        return ""

    s = re.sub(r"\$\{\d+:([^{}]*)\}", r"\1", s)
    s = re.sub(r"\$0(?![0-9])", "", s)
    s = re.sub(r"\$[1-9]\d*", "□", s)

    if s.endswith("\\") and not s.endswith(r"\\"):
        s = s[:-1].strip()
    if not s:
        return ""

    s = re.sub(r"\{\s*\}", "{□}", s)

    if s.endswith("^") or s.endswith("_"):
        s = s + "{□}"

    balanced_chars: List[str] = []
    depth = 0
    i = 0
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            balanced_chars.append(s[i : i + 2])
            i += 2
            continue
        if s[i] == "{":
            depth += 1
            balanced_chars.append("{")
        elif s[i] == "}":
            if depth > 0:
                depth -= 1
                balanced_chars.append("}")
        else:
            balanced_chars.append(s[i])
        i += 1
    s = "".join(balanced_chars)
    if depth > 0:
        if s.endswith("{"):
            s += "□" + ("}" * depth)
        else:
            s += "}" * depth

    s = _auto_close_environments(s)
    s = _normalize_incomplete_constructs(s)
    s = re.sub(
        r"\\(overrightarrow|overleftarrow|widehat|widetilde|overline|underline|overbrace|underbrace|hat|bar|vec|tilde|dot|ddot|acute|grave|breve|check|text|mbox|mathrm|mathbf|mathcal|mathbb|mathfrak|mathscr|operatorname|unit|num|ce)(?![A-Za-z])\s*$",
        r"\\\1{□}",
        s,
    )
    s = _sanitize_and_balance_delimiters(s)
    return s


def format_friendly_preview_error(
    raw_latex: str,
    exc_text: str,
    macros: Dict[str, str] | None = None,
) -> str:
    """Translate unknown commands or syntax issues into concise Chinese diagnostics
    with `difflib` typo suggestions (e.g. `未知命令 \\frax，是否指 \\frac？`)."""
    msg = (exc_text or "").strip()
    catalog = build_catalog(macros)

    m_unk = re.search(r"Unknown\s+(?:symbol|accent|function|command)?\s*:?\s*(\\[A-Za-z]+)", msg, re.IGNORECASE)
    if m_unk:
        bad_cmd = m_unk.group(1)
        suggestion = suggest_closest_command(bad_cmd, catalog)
        if suggestion and suggestion != bad_cmd:
            return f"未知命令 {bad_cmd}，是否指 {suggestion}？"
        return f"未知 LaTeX 命令：{bad_cmd}"

    known_triggers = {it.trigger for it in catalog}
    known_extras = {
        r"\left", r"\right", r"\begin", r"\end", r"\hline", r"\cline",
        r"\limits", r"\nolimits", r"\displaystyle", r"\textstyle",
        r"\scriptstyle", r"\scriptscriptstyle", r"\not", r"\cfrac",
        r"\dfrac", r"\tfrac", r"\dbinom", r"\tbinom", r"\hbox", r"\textrm",
        r"\big", r"\Big", r"\bigg", r"\Bigg", r"\bigl", r"\bigr", r"\Bigl", r"\Bigr",
        r"\biggl", r"\biggr", r"\Biggl", r"\Biggr", r"\lvert", r"\rvert", r"\lVert", r"\rVert",
    }
    for cmd in re.findall(r"\\[A-Za-z]+", raw_latex or ""):
        if cmd not in known_triggers and cmd not in known_extras and not (macros and cmd in macros):
            suggestion = suggest_closest_command(cmd, catalog)
            if suggestion and suggestion != cmd:
                return f"未知命令 {cmd}，是否指 {suggestion}？"
            return f"未知 LaTeX 命令：{cmd}"

    low = msg.lower()
    if "double superscript" in low or "double subscript" in low or re.search(r"[\^_]\s*[A-Za-z0-9]\s*[\^_]", raw_latex or ""):
        return "上下标连续重叠，请加花括号如 x^{a^b}"
    if "brace" in low or "expected '}'" in low or "expected '{'" in low:
        return "花括号未闭合或缺少参数"
    if "environment" in low:
        return "矩阵或公式环境结构待完善"
    return "公式结构待完善，请检查参数或括号"


# =============================================================================
# Pure-Qt OpenType MathML Box Layout & QPainter Renderer (Zero matplotlib/numpy)
# =============================================================================

_PREVIEW_MATH_CHAIN_BOX: List[Optional[List[str]]] = [None]


def _get_preview_font_chain() -> List[str]:
    cached = _PREVIEW_MATH_CHAIN_BOX[0]
    if cached is not None:
        return cached
    try:
        installed = set(QFontDatabase().families())
    except Exception:
        installed = set()
    chain: List[str] = []
    for cand in (
        "Latin Modern Math",
        "New Computer Modern Math",
        "STIX Two Math",
        "Cambria Math",
        "Segoe UI Symbol",
        "Microsoft YaHei UI",
    ):
        if cand in installed or cand in ("Cambria Math", "Microsoft YaHei UI"):
            if cand not in chain:
                chain.append(cand)
    _PREVIEW_MATH_CHAIN_BOX[0] = chain
    return chain


def _make_math_qfont(px_size: float, bold: bool = False, cjk_prefer: bool = False) -> QFont:
    chain = _get_preview_font_chain()
    if cjk_prefer:
        fams = ["Microsoft YaHei UI", *chain]
    else:
        fams = chain
    f = QFont(fams[0])
    if hasattr(f, "setFamilies"):
        f.setFamilies(fams)
    f.setPixelSize(max(8, int(round(px_size))))
    f.setWeight(QFont.DemiBold if bold else QFont.Normal)
    f.setHintingPreference(QFont.PreferNoHinting)
    f.setStyleStrategy(QFont.PreferAntialias | QFont.PreferQuality)
    return f


def _to_math_italic(text: str) -> str:
    """Map single-character ASCII variable identifiers to Unicode Mathematical Italic
    codepoints (`U+1D434..U+1D467`, `h -> U+210E`) so OpenType Math fonts render
    genuine TeX italic curves without synthetic GDI shear."""
    if len(text) != 1:
        return text
    c = text[0]
    o = ord(c)
    if 0x41 <= o <= 0x5A:
        return chr(0x1D434 + (o - 0x41))
    if 0x61 <= o <= 0x7A:
        return "\u210e" if c == "h" else chr(0x1D44E + (o - 0x61))
    return text


_DOUBLE_STRUCK_EXCEPTIONS: Dict[str, str] = {
    "C": "ℂ", "H": "ℍ", "N": "ℕ", "P": "ℙ", "Q": "ℚ", "R": "ℝ", "Z": "ℤ",
}
_SCRIPT_EXCEPTIONS: Dict[str, str] = {
    "B": "ℬ", "E": "ℰ", "F": "ℱ", "H": "ℋ", "I": "ℐ", "L": "ℒ", "M": "ℳ", "R": "ℛ",
    "e": "ℯ", "g": "ℊ", "o": "ℴ",
}
_FRAKTUR_EXCEPTIONS: Dict[str, str] = {
    "C": "ℭ", "H": "ℌ", "I": "ℑ", "R": "ℜ", "Z": "ℨ",
}


def _apply_mathvariant(text: str, variant: str) -> Tuple[str, bool]:
    """Apply MathML `mathvariant` (`bold`, `italic`, `double-struck`, `script`,
    `fraktur`, `monospace`, `sans-serif`) using Unicode Mathematical Alphanumeric Symbols."""
    v = (variant or "").strip().lower()
    if not v or v == "normal":
        return text, False
    if v == "italic":
        return "".join(_to_math_italic(ch) for ch in text), False

    if v == "double-struck":
        out = []
        for ch in text:
            o = ord(ch)
            if ch in _DOUBLE_STRUCK_EXCEPTIONS:
                out.append(_DOUBLE_STRUCK_EXCEPTIONS[ch])
            elif 0x41 <= o <= 0x5A:
                out.append(chr(0x1D538 + (o - 0x41)))
            elif 0x61 <= o <= 0x7A:
                out.append(chr(0x1D552 + (o - 0x61)))
            elif 0x30 <= o <= 0x39:
                out.append(chr(0x1D7D8 + (o - 0x30)))
            else:
                out.append(ch)
        return "".join(out), False

    if v in ("script", "bold-script"):
        is_bold = v == "bold-script"
        out = []
        for ch in text:
            o = ord(ch)
            if not is_bold and ch in _SCRIPT_EXCEPTIONS:
                out.append(_SCRIPT_EXCEPTIONS[ch])
            elif 0x41 <= o <= 0x5A:
                out.append(chr((0x1D4D0 if is_bold else 0x1D49C) + (o - 0x41)))
            elif 0x61 <= o <= 0x7A:
                out.append(chr((0x1D4EA if is_bold else 0x1D4B6) + (o - 0x61)))
            else:
                out.append(ch)
        return "".join(out), is_bold

    if v in ("fraktur", "bold-fraktur"):
        is_bold = v == "bold-fraktur"
        out = []
        for ch in text:
            o = ord(ch)
            if not is_bold and ch in _FRAKTUR_EXCEPTIONS:
                out.append(_FRAKTUR_EXCEPTIONS[ch])
            elif 0x41 <= o <= 0x5A:
                out.append(chr((0x1D56C if is_bold else 0x1D504) + (o - 0x41)))
            elif 0x61 <= o <= 0x7A:
                out.append(chr((0x1D586 if is_bold else 0x1D51E) + (o - 0x61)))
            else:
                out.append(ch)
        return "".join(out), is_bold

    if v == "monospace":
        out = []
        for ch in text:
            o = ord(ch)
            if 0x41 <= o <= 0x5A:
                out.append(chr(0x1D670 + (o - 0x41)))
            elif 0x61 <= o <= 0x7A:
                out.append(chr(0x1D68A + (o - 0x61)))
            elif 0x30 <= o <= 0x39:
                out.append(chr(0x1D7F6 + (o - 0x30)))
            else:
                out.append(ch)
        return "".join(out), False

    if v.startswith("sans-serif"):
        is_bold = "bold" in v
        is_iter = "italic" in v
        out = []
        for ch in text:
            o = ord(ch)
            if 0x41 <= o <= 0x5A:
                base = 0x1D63C if (is_bold and is_iter) else (0x1D608 if is_iter else (0x1D5D4 if is_bold else 0x1D5A0))
                out.append(chr(base + (o - 0x41)))
            elif 0x61 <= o <= 0x7A:
                base = 0x1D656 if (is_bold and is_iter) else (0x1D622 if is_iter else (0x1D5EE if is_bold else 0x1D5BA))
                out.append(chr(base + (o - 0x61)))
            elif 0x30 <= o <= 0x39:
                out.append(chr((0x1D7EC if is_bold else 0x1D7E2) + (o - 0x30)))
            else:
                out.append(ch)
        return "".join(out), is_bold

    if "bold" in v:
        out = []
        for ch in text:
            o = ord(ch)
            if "italic" in v and 0x41 <= o <= 0x5A:
                out.append(chr(0x1D468 + (o - 0x41)))
            elif "italic" in v and 0x61 <= o <= 0x7A:
                out.append(chr(0x1D482 + (o - 0x61)))
            elif 0x41 <= o <= 0x5A:
                out.append(chr(0x1D400 + (o - 0x41)))
            elif 0x61 <= o <= 0x7A:
                out.append(chr(0x1D41A + (o - 0x61)))
            elif 0x30 <= o <= 0x39:
                out.append(chr(0x1D7CE + (o - 0x30)))
            else:
                out.append(ch)
        return "".join(out), True
    return text, False


@dataclass
class _MathBox:
    width: float
    ascent: float    # distance above baseline (y = 0)
    descent: float   # distance below baseline (y = 0)
    draw: Callable[[QPainter, float, float], None]  # (painter, x_left, y_baseline)
    is_nary: bool = False
    is_integral: bool = False
    kind: str = "ord"  # "ord" | "bin" | "rel" | "open" | "close" | "punct"

    @property
    def height(self) -> float:
        return self.ascent + self.descent


def _empty_box(w: float = 0.0) -> _MathBox:
    return _MathBox(width=w, ascent=0.0, descent=0.0, draw=lambda _p, _x, _y: None)


def _measure_glyph_box(text: str, px_size: float, color: QColor, bold: bool = False, kind: str = "ord") -> _MathBox:
    if not text:
        return _empty_box(0.0)
    has_cjk = bool(_CJK_CHAR_RE.search(text))
    font = _make_math_qfont(px_size, bold=bold, cjk_prefer=has_cjk)
    fm = QFontMetricsF(font)
    adv = max(1.0, fm.horizontalAdvance(text))
    tbr = fm.tightBoundingRect(text)
    if tbr.width() > 0 and tbr.height() > 0:
        left_overhang = max(0.0, -tbr.left())
        right_overhang = max(0.0, tbr.right() - adv)
        asc = max(px_size * 0.42, -tbr.top() + 0.8)
        desc = max(px_size * 0.10, tbr.bottom() + 0.8)
        w = adv + left_overhang + right_overhang
    else:
        left_overhang = 0.0
        asc = px_size * 0.72
        desc = px_size * 0.20
        w = adv

    def _paint(p: QPainter, x: float, y: float) -> None:
        p.setFont(font)
        p.setPen(color)
        p.drawText(QPointF(x + left_overhang, y), text)

    return _MathBox(width=w, ascent=asc, descent=desc, draw=_paint, kind=kind)


def _normalize_delim_token(token: Optional[str]) -> Optional[str]:
    if not token:
        return None
    t = token.strip()
    if not t or t == ".":
        return None
    if t in ("‖", "\u2016", r"\|", r"\Vert"):
        return "‖"
    if t in ("|", r"\vert"):
        return "|"
    if t in ("{", r"\{"):
        return "{"
    if t in ("}", r"\}"):
        return "}"
    return t


def _draw_stretchy_delimiter(
    painter: QPainter,
    delim: str,
    x: float,
    y_top: float,
    height: float,
    stroke: float,
    color: QColor,
    w: float,
) -> None:
    pen = QPen(color, stroke)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)

    y_bot = y_top + height
    mid = y_top + height * 0.5
    pad = stroke * 0.8

    if delim == "[":
        painter.drawLine(QPointF(x + w - pad, y_top), QPointF(x + pad, y_top))
        painter.drawLine(QPointF(x + pad, y_top), QPointF(x + pad, y_bot))
        painter.drawLine(QPointF(x + pad, y_bot), QPointF(x + w - pad, y_bot))
    elif delim == "]":
        painter.drawLine(QPointF(x + pad, y_top), QPointF(x + w - pad, y_top))
        painter.drawLine(QPointF(x + w - pad, y_top), QPointF(x + w - pad, y_bot))
        painter.drawLine(QPointF(x + w - pad, y_bot), QPointF(x + pad, y_bot))
    elif delim in ("⌊", r"\lfloor"):
        painter.drawLine(QPointF(x + pad, y_top), QPointF(x + pad, y_bot))
        painter.drawLine(QPointF(x + pad, y_bot), QPointF(x + w - pad, y_bot))
    elif delim in ("⌋", r"\rfloor"):
        painter.drawLine(QPointF(x + w - pad, y_top), QPointF(x + w - pad, y_bot))
        painter.drawLine(QPointF(x + w - pad, y_bot), QPointF(x + pad, y_bot))
    elif delim in ("⌈", r"\lceil"):
        painter.drawLine(QPointF(x + w - pad, y_top), QPointF(x + pad, y_top))
        painter.drawLine(QPointF(x + pad, y_top), QPointF(x + pad, y_bot))
    elif delim in ("⌉", r"\rceil"):
        painter.drawLine(QPointF(x + pad, y_top), QPointF(x + w - pad, y_top))
        painter.drawLine(QPointF(x + w - pad, y_top), QPointF(x + w - pad, y_bot))
    elif delim == "(":
        path = QPainterPath()
        path.moveTo(x + w - pad, y_top)
        path.cubicTo(x - pad * 0.4, y_top + height * 0.24, x - pad * 0.4, y_top + height * 0.76, x + w - pad, y_bot)
        painter.drawPath(path)
    elif delim == ")":
        path = QPainterPath()
        path.moveTo(x + pad, y_top)
        path.cubicTo(x + w + pad * 0.4, y_top + height * 0.24, x + w + pad * 0.4, y_top + height * 0.76, x + pad, y_bot)
        painter.drawPath(path)
    elif delim == "|":
        cx = x + w * 0.5
        painter.drawLine(QPointF(cx, y_top), QPointF(cx, y_bot))
    elif delim == "‖":
        c1, c2 = x + w * 0.28, x + w * 0.72
        painter.drawLine(QPointF(c1, y_top), QPointF(c1, y_bot))
        painter.drawLine(QPointF(c2, y_top), QPointF(c2, y_bot))
    elif delim == "{":
        path = QPainterPath()
        cr = min(w * 0.55, height * 0.17)
        sx = x + w * 0.48
        path.moveTo(x + w - pad * 0.5, y_top)
        path.quadTo(sx, y_top, sx, y_top + cr)
        path.lineTo(sx, mid - cr)
        path.quadTo(sx, mid, x + pad * 0.3, mid)
        path.quadTo(sx, mid, sx, mid + cr)
        path.lineTo(sx, y_bot - cr)
        path.quadTo(sx, y_bot, x + w - pad * 0.5, y_bot)
        painter.drawPath(path)
    elif delim == "}":
        path = QPainterPath()
        cr = min(w * 0.55, height * 0.17)
        sx = x + w * 0.52
        path.moveTo(x + pad * 0.5, y_top)
        path.quadTo(sx, y_top, sx, y_top + cr)
        path.lineTo(sx, mid - cr)
        path.quadTo(sx, mid, x + w - pad * 0.3, mid)
        path.quadTo(sx, mid, sx, mid + cr)
        path.lineTo(sx, y_bot - cr)
        path.quadTo(sx, y_bot, x + pad * 0.5, y_bot)
        painter.drawPath(path)
    elif delim in ("⟨", r"\langle"):
        painter.drawLine(QPointF(x + w - pad, y_top), QPointF(x + pad, mid))
        painter.drawLine(QPointF(x + pad, mid), QPointF(x + w - pad, y_bot))
    elif delim in ("⟩", r"\rangle"):
        painter.drawLine(QPointF(x + pad, y_top), QPointF(x + w - pad, mid))
        painter.drawLine(QPointF(x + w - pad, mid), QPointF(x + pad, y_bot))
    elif delim == "/":
        painter.drawLine(QPointF(x + pad, y_bot), QPointF(x + w - pad, y_top))
    elif delim in ("\\", r"\backslash"):
        painter.drawLine(QPointF(x + pad, y_top), QPointF(x + w - pad, y_bot))
    elif delim in _ARROW_DELIMS:
        cx = x + w * 0.5
        is_dbl = delim in ("⇑", "⇓", "⇕")
        off = stroke * 1.15
        if is_dbl:
            painter.drawLine(QPointF(cx - off, y_top + stroke * 2), QPointF(cx - off, y_bot - stroke * 2))
            painter.drawLine(QPointF(cx + off, y_top + stroke * 2), QPointF(cx + off, y_bot - stroke * 2))
        else:
            painter.drawLine(QPointF(cx, y_top + stroke), QPointF(cx, y_bot - stroke))
        ah = w * 0.42
        if delim in ("↑", "↕", "⇑", "⇕"):
            painter.drawLine(QPointF(cx - ah, y_top + ah * 1.3), QPointF(cx, y_top + pad * 0.5))
            painter.drawLine(QPointF(cx + ah, y_top + ah * 1.3), QPointF(cx, y_top + pad * 0.5))
        if delim in ("↓", "↕", "⇓", "⇕"):
            painter.drawLine(QPointF(cx - ah, y_bot - ah * 1.3), QPointF(cx, y_bot - pad * 0.5))
            painter.drawLine(QPointF(cx + ah, y_bot - ah * 1.3), QPointF(cx, y_bot - pad * 0.5))


def _make_stretchy_delim_box(
    delim: Optional[str],
    target_asc: float,
    target_desc: float,
    base_px: float,
    color: QColor,
    kind: str,
) -> _MathBox:
    norm = _normalize_delim_token(delim)
    if norm is None:
        return _empty_box(0.0)
    tot_h = target_asc + target_desc
    if tot_h <= base_px * 1.24 and norm not in _ARROW_DELIMS:
        return _measure_glyph_box(norm, base_px, color, kind=kind)

    w = max(6.0, base_px * (0.46 if norm in ("|", "‖") else 0.52))
    stroke = max(1.2, base_px * 0.078)
    asc = target_asc + base_px * 0.06
    desc = target_desc + base_px * 0.06

    def _paint(p: QPainter, x: float, y: float) -> None:
        _draw_stretchy_delimiter(p, norm, x, y - asc, asc + desc, stroke, color, w)

    return _MathBox(width=w, ascent=asc, descent=desc, draw=_paint, kind=kind)


def _draw_horizontal_accent(
    painter: QPainter,
    op_txt: str,
    x: float,
    y_top: float,
    width: float,
    height: float,
    stroke: float,
    color: QColor,
) -> None:
    pen = QPen(color, stroke)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.NoBrush)

    mid_y = y_top + height * 0.55
    mid_x = x + width * 0.5

    if op_txt in ("\u00af", "\u0304", "\u0305", "\u2015", "_", "\u0332"):
        painter.drawLine(QPointF(x + 0.5, mid_y), QPointF(x + width - 0.5, mid_y))
    elif op_txt in ("^", "\u02c6", "\u0302"):
        path = QPainterPath()
        path.moveTo(x + 1.0, y_top + height - 0.8)
        path.lineTo(mid_x, y_top + 0.8)
        path.lineTo(x + width - 1.0, y_top + height - 0.8)
        painter.drawPath(path)
    elif op_txt in ("~", "\u02dc", "\u0303"):
        path = QPainterPath()
        amp = max(1.4, height * 0.36)
        path.moveTo(x + 1.0, mid_y + amp * 0.4)
        path.cubicTo(
            x + width * 0.30, mid_y - amp * 1.1,
            x + width * 0.70, mid_y + amp * 1.1,
            x + width - 1.0, mid_y - amp * 0.4,
        )
        painter.drawPath(path)
    elif op_txt in ("→", "⟶", "\u20d7"):
        x0, x1 = x + 0.8, x + width - 0.8
        painter.drawLine(QPointF(x0, mid_y), QPointF(x1, mid_y))
        ah = min(height * 0.55, max(2.6, width * 0.22))
        painter.drawLine(QPointF(x1 - ah, mid_y - ah * 0.72), QPointF(x1, mid_y))
        painter.drawLine(QPointF(x1 - ah, mid_y + ah * 0.72), QPointF(x1, mid_y))
    elif op_txt in ("←", "⟵", "\u20d6"):
        x0, x1 = x + 0.8, x + width - 0.8
        painter.drawLine(QPointF(x0, mid_y), QPointF(x1, mid_y))
        ah = min(height * 0.55, max(2.6, width * 0.22))
        painter.drawLine(QPointF(x0 + ah, mid_y - ah * 0.72), QPointF(x0, mid_y))
        painter.drawLine(QPointF(x0 + ah, mid_y + ah * 0.72), QPointF(x0, mid_y))
    elif op_txt in ("⏞", "\ufe37"):
        path = QPainterPath()
        cr = min(height * 0.45, width * 0.16)
        sy = y_top + height * 0.52
        path.moveTo(x + 0.8, y_top + height - 0.5)
        path.quadTo(x + 0.8, sy, x + 0.8 + cr, sy)
        path.lineTo(mid_x - cr, sy)
        path.quadTo(mid_x, sy, mid_x, y_top + 0.5)
        path.quadTo(mid_x, sy, mid_x + cr, sy)
        path.lineTo(x + width - 0.8 - cr, sy)
        path.quadTo(x + width - 0.8, sy, x + width - 0.8, y_top + height - 0.5)
        painter.drawPath(path)
    elif op_txt in ("⏟", "\ufe38"):
        path = QPainterPath()
        cr = min(height * 0.45, width * 0.16)
        sy = y_top + height * 0.48
        path.moveTo(x + 0.8, y_top + 0.5)
        path.quadTo(x + 0.8, sy, x + 0.8 + cr, sy)
        path.lineTo(mid_x - cr, sy)
        path.quadTo(mid_x, sy, mid_x, y_top + height - 0.5)
        path.quadTo(mid_x, sy, mid_x + cr, sy)
        path.lineTo(x + width - 0.8 - cr, sy)
        path.quadTo(x + width - 0.8, sy, x + width - 0.8, y_top + 0.5)
        painter.drawPath(path)


class _MathMLTypesetter:
    """Recursive MathML box typesetter targeting high-DPI `QImage` output."""

    def __init__(self, base_px: float, color: QColor) -> None:
        self.base_px = base_px
        self.color = color

    @staticmethod
    def _local(el) -> str:
        tag = el.tag
        return tag.split("}", 1)[1] if "}" in tag else tag

    def _px(self, scale: float) -> float:
        return max(9.0, self.base_px * scale)

    def _axis(self, scale: float) -> float:
        return self._px(scale) * 0.27

    def layout(self, el, scale: float = 1.0) -> _MathBox:
        ln = self._local(el)
        if ln in ("math", "mrow", "mstyle", "mpadded", "menclose"):
            return self._layout_row(list(el), scale)
        if ln == "semantics":
            kids = list(el)
            return self.layout(kids[0], scale) if kids else _empty_box(0.0)
        if ln in ("none", "annotation", "annotation-xml"):
            return _empty_box(0.0)
        if ln == "mspace":
            w_attr = (el.get("width") or "").strip().lower()
            m_em = re.match(r"^([+-]?[0-9]*\.?[0-9]+)em$", w_attr)
            em = float(m_em.group(1)) if m_em else 0.25
            return _empty_box(max(0.0, em * self._px(scale)))
        if ln == "mi":
            raw = (el.text or "")
            variant = el.get("mathvariant") or ("normal" if len(raw.strip()) > 1 else "italic")
            mapped, is_bold = _apply_mathvariant(raw, variant)
            return _measure_glyph_box(mapped, self._px(scale), self.color, bold=is_bold, kind="ord")
        if ln == "mn":
            raw = el.text or ""
            mapped, is_bold = _apply_mathvariant(raw, el.get("mathvariant") or "")
            return _measure_glyph_box(mapped, self._px(scale), self.color, bold=is_bold, kind="ord")
        if ln == "mtext":
            raw = el.text or ""
            if not raw:
                return _empty_box(0.0)
            if raw.strip() == "":
                return _empty_box(len(raw) * self._px(scale) * 0.30)
            return _measure_glyph_box(raw, self._px(scale), self.color, bold=False, kind="ord")
        if ln == "mo":
            return self._layout_mo(el, scale)
        if ln == "mfrac":
            return self._layout_mfrac(el, scale)
        if ln == "msqrt":
            return self._layout_radical(self._layout_row(list(el), scale), None, scale)
        if ln == "mroot":
            ch = list(el)
            inner = self.layout(ch[0], scale) if len(ch) >= 1 else _empty_box(6.0)
            deg = self.layout(ch[1], max(0.54, scale * 0.62)) if len(ch) >= 2 else None
            return self._layout_radical(inner, deg, scale)
        if ln == "msub":
            ch = list(el)
            return self._layout_scripts(
                ch[0] if len(ch) > 0 else None,
                ch[1] if len(ch) > 1 else None,
                None,
                scale,
            )
        if ln == "msup":
            ch = list(el)
            return self._layout_scripts(
                ch[0] if len(ch) > 0 else None,
                None,
                ch[1] if len(ch) > 1 else None,
                scale,
            )
        if ln == "msubsup":
            ch = list(el)
            return self._layout_scripts(
                ch[0] if len(ch) > 0 else None,
                ch[1] if len(ch) > 1 else None,
                ch[2] if len(ch) > 2 else None,
                scale,
            )
        if ln == "mover":
            ch = list(el)
            return self._layout_under_over(ch[0] if ch else None, None, ch[1] if len(ch) > 1 else None, scale)
        if ln == "munder":
            ch = list(el)
            return self._layout_under_over(ch[0] if ch else None, ch[1] if len(ch) > 1 else None, None, scale)
        if ln == "munderover":
            ch = list(el)
            return self._layout_under_over(
                ch[0] if ch else None,
                ch[1] if len(ch) > 1 else None,
                ch[2] if len(ch) > 2 else None,
                scale,
            )
        if ln == "mfenced":
            open_d = el.get("open", "(")
            close_d = el.get("close", ")")
            inner = self._layout_row(list(el), scale)
            return self._wrap_fences(open_d, inner, close_d, scale)
        if ln == "mtable":
            return self._layout_mtable(el, scale)
        if len(el) > 0:
            return self._layout_row(list(el), scale)
        return _measure_glyph_box(el.text or "", self._px(scale), self.color)

    def _layout_mo(self, el, scale: float) -> _MathBox:
        txt = (el.text or "").strip()
        if not txt:
            return _empty_box(0.0)
        if txt == "-":
            txt = "−"
        px = self._px(scale)
        if txt in _NARY_GLYPHS:
            mult = (1.72 if txt in _INTEGRAL_GLYPHS else 1.48) if scale >= 0.9 else 1.18
            raw_box = _measure_glyph_box(txt, px * mult, self.color, kind="op")
            # Optically center big operator around math axis
            axis = self._axis(scale)
            tot = raw_box.height
            new_asc = tot * 0.5 + axis
            new_desc = max(0.0, tot - new_asc)
            dy = raw_box.ascent - new_asc

            def _paint(p: QPainter, x: float, y: float) -> None:
                raw_box.draw(p, x, y + dy)

            return _MathBox(
                width=raw_box.width,
                ascent=new_asc,
                descent=new_desc,
                draw=_paint,
                is_nary=True,
                is_integral=(txt in _INTEGRAL_GLYPHS),
                kind="op",
            )

        if txt in _REL_OPS:
            kind = "rel"
        elif txt in _BIN_OPS:
            kind = "bin"
        elif txt in _OPEN_DELIMS:
            kind = "open"
        elif txt in _CLOSE_DELIMS:
            kind = "close"
        elif txt in (",", ";"):
            kind = "punct"
        else:
            kind = "ord"
        return _measure_glyph_box(txt, px, self.color, kind=kind)

    def _wrap_fences(self, open_d: Optional[str], inner: _MathBox, close_d: Optional[str], scale: float) -> _MathBox:
        px = self._px(scale)
        axis = self._axis(scale)
        half_span = max(inner.ascent - axis, inner.descent + axis, px * 0.42)
        t_asc = axis + half_span
        t_desc = max(0.0, half_span - axis)

        l_box = _make_stretchy_delim_box(open_d, t_asc, t_desc, px, self.color, "open")
        r_box = _make_stretchy_delim_box(close_d, t_asc, t_desc, px, self.color, "close")
        pad_l = px * 0.08 if l_box.width > 0 else 0.0
        pad_r = px * 0.08 if r_box.width > 0 else 0.0
        tot_w = l_box.width + pad_l + inner.width + pad_r + r_box.width
        asc = max(l_box.ascent, inner.ascent, r_box.ascent)
        desc = max(l_box.descent, inner.descent, r_box.descent)

        def _paint(p: QPainter, x: float, y: float) -> None:
            cx = x
            if l_box.width > 0:
                l_box.draw(p, cx, y)
                cx += l_box.width + pad_l
            inner.draw(p, cx, y)
            cx += inner.width + pad_r
            if r_box.width > 0:
                r_box.draw(p, cx, y)

        return _MathBox(width=tot_w, ascent=asc, descent=desc, draw=_paint, kind="ord")

    def _is_stretchy_mo(self, el) -> bool:
        if self._local(el) != "mo":
            return False
        if el.get("stretchy") == "true" or el.get("fence") == "true" or el.get("form") in ("prefix", "postfix"):
            return True
        return False

    def _layout_row(self, children: list, scale: float) -> _MathBox:
        if not children:
            return _empty_box(0.0)

        # Detect `<mo stretchy="true">...</mo> ... <mo stretchy="true">...</mo>` fenced group
        if len(children) >= 2 and self._is_stretchy_mo(children[0]) and self._is_stretchy_mo(children[-1]):
            open_txt = (children[0].text or "").strip()
            close_txt = (children[-1].text or "").strip()
            mid_box = self._layout_row(children[1:-1], scale) if len(children) > 2 else _empty_box(self._px(scale) * 0.3)
            return self._wrap_fences(open_txt, mid_box, close_txt, scale)

        px = self._px(scale)
        boxes: List[_MathBox] = [self.layout(ch, scale) for ch in children]
        boxes = [b for b in boxes if b.width > 0 or b.height > 0]
        if not boxes:
            return _empty_box(0.0)

        offsets: List[float] = []
        cx = 0.0
        prev_kind = "start"
        for idx, b in enumerate(boxes):
            eff_kind = b.kind
            # Unary +/- after start, open bracket, relation, or binary operator gets zero leading binary gap
            if eff_kind == "bin" and prev_kind in ("start", "open", "rel", "bin", "punct", "op"):
                eff_kind = "ord"

            gap = 0.0
            if idx > 0 and scale >= 0.85:
                if prev_kind == "rel" or eff_kind == "rel":
                    gap = px * 0.24
                elif prev_kind == "bin" or eff_kind == "bin":
                    gap = px * 0.19
                elif prev_kind == "punct":
                    gap = px * 0.17
                elif prev_kind == "op" and eff_kind not in ("close", "punct"):
                    gap = px * 0.13
                elif eff_kind == "op" and prev_kind not in ("open",):
                    gap = px * 0.13
            elif idx > 0:
                # Tight spacing in scripts
                if prev_kind in ("rel", "bin") or eff_kind in ("rel", "bin"):
                    gap = px * 0.08
                elif prev_kind == "punct":
                    gap = px * 0.10

            cx += gap
            offsets.append(cx)
            cx += b.width
            prev_kind = eff_kind

        asc = max(b.ascent for b in boxes)
        desc = max(b.descent for b in boxes)

        def _paint(p: QPainter, x: float, y: float) -> None:
            for b, dx in zip(boxes, offsets):
                b.draw(p, x + dx, y)

        first = boxes[0]
        return _MathBox(
            width=cx,
            ascent=asc,
            descent=desc,
            draw=_paint,
            is_nary=(len(boxes) == 1 and first.is_nary),
            is_integral=(len(boxes) == 1 and first.is_integral),
            kind=(first.kind if len(boxes) == 1 else "ord"),
        )

    def _layout_mfrac(self, el, scale: float) -> _MathBox:
        ch = list(el)
        sub_scale = max(0.58, scale * (0.86 if scale >= 0.95 else 0.78))
        num = self.layout(ch[0], sub_scale) if len(ch) >= 1 else _empty_box(6.0)
        den = self.layout(ch[1], sub_scale) if len(ch) >= 2 else _empty_box(6.0)

        px = self._px(scale)
        axis = self._axis(scale)
        no_bar = (el.get("linethickness") or "").strip() == "0"
        rule_t = 0.0 if no_bar else max(1.15, px * 0.068)
        gap = px * (0.13 if no_bar else 0.16)
        side_pad = px * (0.08 if no_bar else 0.16)

        w = max(num.width, den.width) + 2.0 * side_pad
        num_base_above_axis = gap + rule_t * 0.5 + num.descent
        asc = axis + num_base_above_axis + num.ascent

        den_top_below_axis = gap + rule_t * 0.5
        den_base_below_axis = den_top_below_axis + den.ascent
        desc = max(0.0, den_base_below_axis + den.descent - axis)

        def _paint(p: QPainter, x: float, y: float) -> None:
            y_axis = y - axis
            nx = x + (w - num.width) * 0.5
            ny = y_axis - gap - rule_t * 0.5 - num.descent
            num.draw(p, nx, ny)

            dx = x + (w - den.width) * 0.5
            dy = y_axis + gap + rule_t * 0.5 + den.ascent
            den.draw(p, dx, dy)

            if not no_bar:
                pen = QPen(self.color, rule_t)
                pen.setCapStyle(Qt.FlatCap)
                p.setPen(pen)
                p.drawLine(QPointF(x + side_pad * 0.35, y_axis), QPointF(x + w - side_pad * 0.35, y_axis))

        return _MathBox(width=w, ascent=asc, descent=desc, draw=_paint, kind="ord")

    def _layout_radical(self, inner: _MathBox, degree: Optional[_MathBox], scale: float) -> _MathBox:
        px = self._px(scale)
        stroke = max(1.15, px * 0.068)
        top_gap = max(2.2, px * 0.14)
        surd_w = max(8.5, px * 0.54)
        right_pad = px * 0.12

        bar_y_above_base = inner.ascent + top_gap
        asc = bar_y_above_base + stroke + 1.0
        desc = max(inner.descent + 1.0, px * 0.14)

        deg_shift_x = 0.0
        deg_draw_x = 0.0
        deg_base_above = 0.0
        if degree is not None and degree.width > 0:
            pocket_w = surd_w * 0.36
            deg_shift_x = max(2.0, degree.width - pocket_w + 2.0)
            deg_draw_x = max(0.0, (deg_shift_x + pocket_w - degree.width) * 0.45)
            deg_base_above = (asc - desc) * 0.46 + degree.descent
            asc = max(asc, deg_base_above + degree.ascent)

        tot_w = deg_shift_x + surd_w + inner.width + right_pad

        def _paint(p: QPainter, x: float, y: float) -> None:
            if degree is not None and degree.width > 0:
                degree.draw(p, x + deg_draw_x, y - deg_base_above)

            sx = x + deg_shift_x
            y_top = y - bar_y_above_base
            y_bot = y + desc - 0.5
            y_hook = y_top + (y_bot - y_top) * 0.56

            pen = QPen(self.color, stroke)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)

            path = QPainterPath()
            path.moveTo(sx + 0.6, y_hook + px * 0.08)
            path.lineTo(sx + surd_w * 0.24, y_hook - px * 0.05)
            path.lineTo(sx + surd_w * 0.54, y_bot)
            path.lineTo(sx + surd_w, y_top)
            path.lineTo(sx + surd_w + inner.width + right_pad - 0.5, y_top)
            p.drawPath(path)

            inner.draw(p, sx + surd_w + right_pad * 0.35, y)

        return _MathBox(width=tot_w, ascent=asc, descent=desc, draw=_paint, kind="ord")

    def _layout_scripts(self, base_el, sub_el, sup_el, scale: float) -> _MathBox:
        base = self.layout(base_el, scale) if base_el is not None else _empty_box(4.0)
        sc_scale = max(0.54, scale * 0.70)
        sub_b = self.layout(sub_el, sc_scale) if (sub_el is not None and self._local(sub_el) != "none") else None
        sup_b = self.layout(sup_el, sc_scale) if (sup_el is not None and self._local(sup_el) != "none") else None
        if (sub_b is None or sub_b.width == 0) and (sup_b is None or sup_b.width == 0):
            return base

        px = self._px(scale)
        sup_x = base.width + (px * 0.04 if base.is_integral else px * 0.03)
        sub_x = max(2.0, base.width - px * 0.20) if base.is_integral else (base.width + px * 0.03)

        sup_shift = 0.0
        sub_shift = 0.0
        if sup_b is not None and sup_b.width > 0:
            if base.is_nary:
                sup_shift = max(px * 0.36, base.ascent - sup_b.ascent * 0.35)
            else:
                sup_shift = max(px * 0.38, base.ascent - px * 0.26)
        if sub_b is not None and sub_b.width > 0:
            if base.is_nary:
                sub_shift = max(px * 0.28, base.descent - sub_b.descent * 0.20)
            else:
                sub_shift = max(px * 0.20, base.descent + sub_b.ascent * 0.35)

        if sup_b is not None and sub_b is not None and sup_b.width > 0 and sub_b.width > 0:
            sup_bottom = -sup_shift + sup_b.descent
            sub_top = sub_shift - sub_b.ascent
            min_clear = px * 0.12
            overlap = (sup_bottom + min_clear) - sub_top
            if overlap > 0:
                sup_shift += overlap * 0.55
                sub_shift += overlap * 0.45

        asc = base.ascent
        desc = base.descent
        right_edge = base.width
        if sup_b is not None and sup_b.width > 0:
            asc = max(asc, sup_shift + sup_b.ascent)
            right_edge = max(right_edge, sup_x + sup_b.width)
        if sub_b is not None and sub_b.width > 0:
            desc = max(desc, sub_shift + sub_b.descent)
            right_edge = max(right_edge, sub_x + sub_b.width)

        tot_w = right_edge + px * 0.04

        def _paint(p: QPainter, x: float, y: float) -> None:
            base.draw(p, x, y)
            if sup_b is not None and sup_b.width > 0:
                sup_b.draw(p, x + sup_x, y - sup_shift)
            if sub_b is not None and sub_b.width > 0:
                sub_b.draw(p, x + sub_x, y + sub_shift)

        return _MathBox(width=tot_w, ascent=asc, descent=desc, draw=_paint, kind="op" if base.is_nary else "ord")

    def _layout_under_over(self, base_el, under_el, over_el, scale: float) -> _MathBox:
        px = self._px(scale)
        lim_scale = max(0.54, scale * 0.70)
        stroke = max(1.15, px * 0.068)

        # Check extensible arrows (`\xrightarrow[a]{b}` / `\xleftarrow[a]{b}`)
        base_txt = (base_el.text or "").strip() if (base_el is not None and self._local(base_el) == "mo") else ""
        if base_txt in ("→", "⟶", "←", "⟵") and (under_el is not None or over_el is not None):
            over_b = self.layout(over_el, lim_scale) if over_el is not None else None
            under_b = self.layout(under_el, lim_scale) if under_el is not None else None
            arr_w = max(
                px * 1.35,
                (over_b.width if over_b else 0.0) + px * 0.65,
                (under_b.width if under_b else 0.0) + px * 0.65,
            )
            axis = self._axis(scale)
            asc = axis + px * 0.25 + ((over_b.height + px * 0.12) if over_b else 0.0)
            desc = max(0.0, px * 0.25 - axis) + ((under_b.height + px * 0.14) if under_b else 0.0)

            def _paint_xarrow(p: QPainter, x: float, y: float) -> None:
                y_arr = y - axis
                _draw_horizontal_accent(p, "→" if base_txt in ("→", "⟶") else "←", x, y_arr - px * 0.22, arr_w, px * 0.40, stroke, self.color)
                if over_b:
                    over_b.draw(p, x + (arr_w - over_b.width) * 0.5, y_arr - px * 0.20 - over_b.descent)
                if under_b:
                    under_b.draw(p, x + (arr_w - under_b.width) * 0.5, y_arr + px * 0.22 + under_b.ascent)

            return _MathBox(width=arr_w, ascent=asc, descent=desc, draw=_paint_xarrow, kind="rel")

        base = self.layout(base_el, scale) if base_el is not None else _empty_box(4.0)

        # Check stretchy top accent (`\overline`, `\widehat`, `\overrightarrow`, `\overbrace`, `\hat`, `\bar`, `\vec`, `\tilde`)
        over_mo = (over_el.text or "").strip() if (over_el is not None and self._local(over_el) == "mo") else ""
        under_mo = (under_el.text or "").strip() if (under_el is not None and self._local(under_el) == "mo") else ""

        over_is_stretchy = over_mo in _STRETCHY_ACCENTS and under_el is None
        under_is_stretchy = under_mo in _STRETCHY_ACCENTS and over_el is None

        if over_is_stretchy:
            is_brace = over_mo in ("⏞", "\ufe37")
            acc_h = px * (0.36 if is_brace else (0.16 if over_mo in ("\u00af", "\u0304", "\u0305", "\u2015") else 0.28))
            acc_w = base.width if base.width >= px * 0.65 or over_mo in ("\u00af", "\u0304", "\u0305", "\u2015") else max(base.width, px * 0.48)
            gap = px * 0.07
            asc = base.ascent + gap + acc_h
            tot_w = max(base.width, acc_w)

            def _paint_over_acc(p: QPainter, x: float, y: float) -> None:
                base.draw(p, x + (tot_w - base.width) * 0.5, y)
                ax = x + (tot_w - acc_w) * 0.5
                ay_top = y - base.ascent - gap - acc_h
                _draw_horizontal_accent(p, over_mo, ax, ay_top, acc_w, acc_h, stroke, self.color)

            return _MathBox(width=tot_w, ascent=asc, descent=base.descent, draw=_paint_over_acc, kind=base.kind)

        if under_is_stretchy:
            is_brace = under_mo in ("⏟", "\ufe38")
            acc_h = px * (0.36 if is_brace else 0.16)
            gap = px * 0.08
            desc = base.descent + gap + acc_h

            def _paint_under_acc(p: QPainter, x: float, y: float) -> None:
                base.draw(p, x, y)
                ay_top = y + base.descent + gap
                _draw_horizontal_accent(p, under_mo, x, ay_top, base.width, acc_h, stroke, self.color)

            return _MathBox(width=base.width, ascent=base.ascent, descent=desc, draw=_paint_under_acc, kind=base.kind)

        over_b = self.layout(over_el, lim_scale) if (over_el is not None and self._local(over_el) != "none") else None
        under_b = self.layout(under_el, lim_scale) if (under_el is not None and self._local(under_el) != "none") else None

        tot_w = max(
            base.width,
            over_b.width if over_b else 0.0,
            under_b.width if under_b else 0.0,
        )
        gap = px * 0.10
        asc = base.ascent + ((gap + over_b.height) if over_b else 0.0)
        desc = base.descent + ((gap + under_b.height) if under_b else 0.0)

        def _paint_stack(p: QPainter, x: float, y: float) -> None:
            base.draw(p, x + (tot_w - base.width) * 0.5, y)
            if over_b:
                oy = y - base.ascent - gap - over_b.descent
                over_b.draw(p, x + (tot_w - over_b.width) * 0.5, oy)
            if under_b:
                uy = y + base.descent + gap + under_b.ascent
                under_b.draw(p, x + (tot_w - under_b.width) * 0.5, uy)

        return _MathBox(width=tot_w, ascent=asc, descent=desc, draw=_paint_stack, kind="op" if base.is_nary else base.kind)

    def _layout_mtable(self, el, scale: float) -> _MathBox:
        px = self._px(scale)
        cell_scale = max(0.68, scale * 0.90)
        col_align_tokens = (el.get("columnalign") or "").split()
        col_line_tokens = (el.get("columnlines") or "").split()
        row_line_tokens = (el.get("rowlines") or "").split()

        rows: List[List[Tuple[_MathBox, str]]] = []
        max_cols = 1
        for tr in el:
            if self._local(tr) not in ("mtr", "mlabeledtr"):
                continue
            r_cells: List[Tuple[_MathBox, str]] = []
            for c_idx, td in enumerate(tr):
                if self._local(td) != "mtd":
                    continue
                al = (td.get("columnalign") or (col_align_tokens[c_idx] if c_idx < len(col_align_tokens) else "center")).strip().lower()
                r_cells.append((self._layout_row(list(td), cell_scale), al))
            if r_cells:
                max_cols = max(max_cols, len(r_cells))
                rows.append(r_cells)

        if not rows:
            return _empty_box(px * 0.5)

        col_w = [0.0] * max_cols
        row_asc = [0.0] * len(rows)
        row_desc = [0.0] * len(rows)
        for r_i, r in enumerate(rows):
            for c_i, (b, _al) in enumerate(r):
                col_w[c_i] = max(col_w[c_i], b.width)
                row_asc[r_i] = max(row_asc[r_i], b.ascent)
                row_desc[r_i] = max(row_desc[r_i], b.descent)
            if row_asc[r_i] + row_desc[r_i] < px * 0.7:
                row_asc[r_i] = max(row_asc[r_i], px * 0.55)

        col_gap = px * 0.62
        row_gap = px * 0.34
        pad_x = px * 0.16
        pad_y = px * 0.14

        col_x = [0.0] * max_cols
        cx = pad_x
        vlines_x: List[float] = []
        for c_i in range(max_cols):
            col_x[c_i] = cx
            cx += col_w[c_i]
            if c_i < max_cols - 1:
                if c_i < len(col_line_tokens) and col_line_tokens[c_i] == "solid":
                    vlines_x.append(cx + col_gap * 0.5)
                cx += col_gap
        tot_w = cx + pad_x

        row_heights = [a + d for a, d in zip(row_asc, row_desc)]
        tot_h = pad_y * 2 + sum(row_heights) + row_gap * max(0, len(rows) - 1)
        axis = self._axis(scale)
        asc = tot_h * 0.5 + axis
        desc = max(0.0, tot_h - asc)
        stroke = max(1.0, px * 0.055)

        def _paint_table(p: QPainter, x: float, y: float) -> None:
            y_top = y - asc
            cy = y_top + pad_y
            hlines_y: List[float] = []
            for r_i, r in enumerate(rows):
                y_base = cy + row_asc[r_i]
                for c_i, (b, al) in enumerate(r):
                    cw = col_w[c_i]
                    if al.startswith("left"):
                        dx = col_x[c_i]
                    elif al.startswith("right"):
                        dx = col_x[c_i] + cw - b.width
                    else:
                        dx = col_x[c_i] + (cw - b.width) * 0.5
                    b.draw(p, x + dx, y_base)
                cy += row_heights[r_i]
                if r_i < len(rows) - 1:
                    if r_i < len(row_line_tokens) and row_line_tokens[r_i] == "solid":
                        hlines_y.append(cy + row_gap * 0.5)
                    cy += row_gap

            if vlines_x or hlines_y:
                rpen = QPen(self.color, stroke)
                rpen.setCapStyle(Qt.FlatCap)
                p.setPen(rpen)
                for vx in vlines_x:
                    p.drawLine(QPointF(x + vx, y_top + 2.0), QPointF(x + vx, y_top + tot_h - 2.0))
                for hy in hlines_y:
                    p.drawLine(QPointF(x + 2.0, hy), QPointF(x + tot_w - 2.0, hy))

        return _MathBox(width=tot_w, ascent=asc, descent=desc, draw=_paint_table, kind="ord")


def _latex_to_normalized_mathml(healed_latex: str, macros: Dict[str, str] | None = None):
    """Convert healed LaTeX into a post-processed MathML element tree using `OMMLEngine`'s
    symbol & operator normalizer (without loading Office XSLT)."""
    import latex2mathml.converter as l2m
    import lxml.etree as ET
    from wordtex.omml_engine import OMMLEngine

    clean_tex, upright_tokens = OMMLEngine.normalize_latex(healed_latex, macros=macros)
    mml_str = l2m.convert(clean_tex, display="block")
    mml_root = ET.fromstring(mml_str.encode("utf-8"))
    OMMLEngine._postprocess_mathml(mml_root, upright_tokens, display_style=True)
    return mml_root


def render_latex_preview_image(
    latex: str,
    fg_hex: str = "#e6edf3",
    macros: Dict[str, str] | None = None,
    dpr: float = 1.5,
) -> Tuple[Optional[QImage], Optional[str]]:
    """Render arbitrary LaTeX (including matrices, cases, aligned equations, CJK `\\text{}`,
    and incomplete expressions) into a 1:1 physical-DPI `QImage` with zero matplotlib/numpy."""
    from wordtex.omml_engine import OMMLEngine

    expanded = OMMLEngine.expand_macros(latex, macros)
    healed = heal_incomplete_latex(expanded)
    if not healed:
        return None, None

    try:
        mml_root = _latex_to_normalized_mathml(healed, macros=None)
        # If latex2mathml left a raw `\unknown` command inside `<mi>` / `<mo>`, report friendly typo hint
        has_backslash_cmd = r"\backslash" in expanded
        for el in mml_root.iter():
            txt = (el.text or "").strip()
            if txt.startswith("\\") and len(txt) > 1 and txt[1].isalpha():
                if txt == r"\backslash" and has_backslash_cmd:
                    el.text = "\\"
                    continue
                return None, format_friendly_preview_error(latex, f"Unknown symbol: {txt}", macros=macros)

        eff_dpr = max(1.0, float(dpr))
        base_px = 19.5 * eff_dpr
        qcol = QColor(fg_hex)
        ts = _MathMLTypesetter(base_px=base_px, color=qcol)
        box = ts.layout(mml_root, scale=1.0)

        pad_x = max(6, int(round(7 * eff_dpr)))
        pad_y = max(5, int(round(6 * eff_dpr)))
        img_w = max(16, int(round(box.width)) + 2 * pad_x)
        img_h = max(16, int(round(box.height)) + 2 * pad_y)

        canvas = QImage(img_w, img_h, QImage.Format_ARGB32_Premultiplied)
        canvas.fill(Qt.transparent)
        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        box.draw(painter, float(pad_x), float(pad_y) + box.ascent)
        painter.end()
        return canvas, None
    except Exception as exc:
        return None, format_friendly_preview_error(latex, str(exc), macros=macros)


class LivePreviewController(QObject):
    """Lightweight debounced preview controller (zero background QThread stack overhead)."""

    preview_ready = pyqtSignal(object, object)  # (QPixmap|None, err_str|None)

    def __init__(self, parent: QObject | None = None, debounce_ms: int = 28) -> None:
        super().__init__(parent)
        self._pending_latex = ""
        self._fg_hex = "#111111"
        self._macros: Dict[str, str] = {}
        self._dpr: float = 1.5

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(debounce_ms)
        self._timer.timeout.connect(self._dispatch)

    def schedule(self, latex: str, fg_hex: str, macros: Dict[str, str], dpr: float = 1.5) -> None:
        self._pending_latex = latex
        self._fg_hex = fg_hex
        self._macros = dict(macros)
        self._dpr = max(1.0, float(dpr))
        if not latex.strip() or latex.strip() == "\\":
            self._timer.stop()
            self.preview_ready.emit(None, None)
            return
        self._timer.start()

    def _dispatch(self) -> None:
        img, err = render_latex_preview_image(
            self._pending_latex,
            fg_hex=self._fg_hex,
            macros=self._macros,
            dpr=self._dpr,
        )
        if img is not None:
            pix = QPixmap.fromImage(img)
            pix.setDevicePixelRatio(max(1.0, self._dpr))
            self.preview_ready.emit(pix, None)
        else:
            self.preview_ready.emit(None, err)

    def shutdown(self) -> None:
        self._timer.stop()
