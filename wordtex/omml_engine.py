"""Core LaTeX -> MathML -> Word OMML compiler with OpenType Math font injection
and lossless LaTeX round-trip metadata for re-editing."""

from __future__ import annotations

import base64
import difflib
import os
import re
import unicodedata
from bisect import bisect_left
from functools import lru_cache
from pathlib import Path
from typing import Callable, Dict, Optional, Set, Tuple

import latex2mathml.converter as l2m
import lxml.etree as ET

from wordtex.logger import get_logger

_log = get_logger("omml_engine")

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
W15_NS = "http://schemas.microsoft.com/office/word/2012/wordml"
PKG_NS = "http://schemas.microsoft.com/office/2006/xmlPackage"
MML_NS = "http://www.w3.org/1998/Math/MathML"

ET.register_namespace("w", W_NS)
ET.register_namespace("m", M_NS)
ET.register_namespace("w15", W15_NS)
ET.register_namespace("pkg", PKG_NS)

WORDTEX_TAG_PREFIX = "wordtex:v1:"

# Private sentinel prefix used to preserve \mathrm{...} and \operatorname{...} upright tokens across latex2mathml
_UPRIGHT_PREFIX = "WTXUPR"

# CJK character detector so \text{中文} keeps East Asian body font fallback while math symbols bind to math_font
_CJK_RE = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")

# Integral operators keep side limits (subSup) in \displaystyle while growing to tall cmex10 glyphs
_INTEGRAL_CHARS = {"∫", "∬", "∭", "⨌", "∮", "∯", "∰"}

# All variable-sized n-ary operators that MML2OMML.XSL should emit as <m:nary> even without _ / ^ limits
_NARY_CHARS = _INTEGRAL_CHARS | {
    "∑", "∏", "∐", "⋂", "⋃", "⊔", "⨆", "⋁", "⋀", "⨀", "⨂", "⨁", "⨄",
}

# Big operators whose limits latex2mathml leaves at the side in display style (it only moves those of ∑ and ∏)
_SIDE_LIMIT_NARY_CHARS = frozenset("∐⋂⋃⨆⋁⋀⨀⨂⨁⨄")

# Private stand-in for the `\\` row break while normalizing, so `a\\text` can never be misread as `\text`
ROW_BREAK = "\ue000"

# Delimiter commands accepted after \left/\right/\middle/\big..., shared by the engine and the live preview
# (latex2mathml also leaves them raw inside <mo> after \big/\Big/\bigg/\Bigg)
_DELIM_MO_ESCAPES = {
    r"\{": "{",
    r"\}": "}",
    r"\lbrace": "{",
    r"\rbrace": "}",
    r"\lbrack": "[",
    r"\rbrack": "]",
    r"\lparen": "(",
    r"\rparen": ")",
    r"\llbracket": "\u27e6",
    r"\rrbracket": "\u27e7",
    r"\lgroup": "\u27ee",
    r"\rgroup": "\u27ef",
    r"\ulcorner": "\u231c",
    r"\urcorner": "\u231d",
    r"\llcorner": "\u231e",
    r"\lrcorner": "\u231f",
    r"\|": "‖",
    r"\vert": "|",
    r"\lvert": "|",
    r"\rvert": "|",
    r"\Vert": "‖",
    r"\lVert": "‖",
    r"\rVert": "‖",
    r"\langle": "\u27e8",
    r"\rangle": "\u27e9",
    r"\lfloor": "\u230a",
    r"\rfloor": "\u230b",
    r"\lceil": "\u2308",
    r"\rceil": "\u2309",
    r"\backslash": "\\",
    r"\uparrow": "\u2191",
    r"\downarrow": "\u2193",
    r"\updownarrow": "\u2195",
    r"\Uparrow": "\u21d1",
    r"\Downarrow": "\u21d3",
    r"\Updownarrow": "\u21d5",
}

# Canonical Unicode math codepoint normalization so glyphs exist in Latin Modern Math, STIX Two Math, and Cambria Math
_CANONICAL_MATH_CODEPOINT_MAP = str.maketrans({
    "\u25fb": "\u25a1",  # \Box, \square -> WHITE SQUARE (U+25A1)
    "\u29f5": "\u2216",  # \setminus -> SET MINUS (U+2216)
    "\u25c7": "\u25ca",  # \Diamond -> LOZENGE (U+25CA)
    "\u2a1d": "\u22c8",  # \Join -> BOWTIE (U+22C8)
    "\u2933": "\u21dd",  # \leadsto -> RIGHTWARDS SQUIGGLE ARROW (U+21DD)
    "\u25bf": "\u25bd",  # \triangledown -> WHITE DOWN-POINTING TRIANGLE (U+25BD)
    "\u25b4": "\u25b2",  # \blacktriangle -> BLACK UP-POINTING TRIANGLE (U+25B2)
    "\u25be": "\u25bc",  # \blacktriangledown -> BLACK DOWN-POINTING TRIANGLE (U+25BC)
    "\u2b1d": "\u2219",  # \centerdot -> BULLET OPERATOR (U+2219)
    "\u03f6": "\u220d",  # \backepsilon -> SMALL CONTAINS AS MEMBER (U+220D)
})

# Extended AMS codepoints omitted from Latin Modern Math's 2045-glyph cmap; per-run fallback to Cambria Math
# avoids missing-glyph boxes while keeping all other math runs in Latin Modern Math.
_LMM_AMS_FALLBACK_CHARS = frozenset(
    "\u2004\u2005\u205f"  # \;, thick/medium spaces omitted from Latin Modern Math cmap
    "\u03dd"  # \digamma
    "\u2132"  # \Finv
    "\u2141"  # \Game
    "\u21e0"  # \dashleftarrow
    "\u21e2"  # \dashrightarrow
    "\u22d4"  # \pitchfork
    "\u24c8"  # \circledS
    "\u2571"  # \diagup
    "\u2572"  # \diagdown
    "\u2605"  # \bigstar
    "\u29eb"  # \blacklozenge
    "\u2ab5\u2ab6\u2ab7\u2ab8\u2ab9\u2aba"  # \precneqq, \succneqq, \precapprox, \succapprox, \precnapprox, \succnapprox
    "\u2ac5\u2ac6\u2acb\u2acc"  # \subseteqq, \supseteqq, \subsetneqq, \supsetneqq
    + "".join(chr(cp) for cp in range(0x1D4B6, 0x1D4D0))  # \mathcal{a}..\mathcal{z} lowercase script
)

# Commands from the 4-page LaTeX Mathematical Symbols reference not natively mapped by latex2mathml,
# shorthands it renders oddly, and the catalog's zero-hole shorthands (`\sumi`, `\limn`)
_LATEX_CMD_FALLBACKS: Dict[str, str] = {
    r"\sumi": r"\sum_{i=1}^{n}",
    r"\limn": r"\lim_{n \to \infty}",
    r"\nleqq": "\u2270",
    r"\ngeqq": "\u2271",
    r"\nsubseteqq": "\u2288",
    r"\nsupseteqq": "\u2289",
    r"\shortparallel": r"\parallel",
    r"\shortmid": r"\mid",
    r"\nshortmid": r"\nmid",
    r"\nshortparallel": r"\nparallel",
    r"\Box": "\u25a1",
    r"\Diamond": "\u25ca",
    r"\Join": r"\bowtie",
    r"\leadsto": r"\rightsquigarrow",
    # \mathop: latex2mathml rejects \limits after a bare character
    r"\bigodot": "\\mathop{\u2a00}",
    r"\bigoplus": "\\mathop{\u2a01}",
    r"\bigotimes": "\\mathop{\u2a02}",
    r"\biguplus": "\\mathop{\u2a04}",
    r"\bigsqcup": "\\mathop{\u2a06}",
    r"\arg": r"\operatorname{arg}",
    r"\injlim": r"\operatorname{inj\,lim}",
    r"\projlim": r"\operatorname{proj\,lim}",
    r"\o": "\u00f8",
    r"\O": "\u00d8",
    r"\bm": r"\boldsymbol",
    r"\mathrel": r"\mathbin",  # same output, but latex2mathml emits \mathrel exactly like \mathop
    r"\tfrac": r"\frac",
    r"\dbinom": r"\binom",
    r"\tbinom": r"\binom",
    r"\implies": r"\Longrightarrow",
    r"\iff": r"\Longleftrightarrow",
    r"\/": "",
    r"\-": "",
}

# Operators whose limits move directly underneath/above in \displaystyle
_MOVABLE_LIMIT_OPS = {
    "lim",
    "limsup",
    "lim sup",
    "liminf",
    "lim inf",
    "max",
    "min",
    "sup",
    "inf",
    "det",
    "gcd",
    "Pr",
    "hom",
    "ker",
    "dim",
    "deg",
    "arg",
    "argmax",
    "arg max",
    "argmin",
    "arg min",
    "inj lim",
    "proj lim",
}

# Standard named math operators that take a thin space (\u2009) before a bare non-delimiter argument (e.g. \sin x)
_NAMED_FUNC_OPS = _MOVABLE_LIMIT_OPS | {
    "sin", "cos", "tan", "cot", "sec", "csc",
    "arcsin", "arccos", "arctan",
    "sinh", "cosh", "tanh", "coth",
    "ln", "log", "lg", "exp",
    "rank", "tr", "diag", "Var", "Cov", "sgn", "span", "grad", "div", "curl",
}

# Accent characters inside <mover><base/><mo>...</mo></mover> that MML2OMML.XSL should convert to <m:acc>
_ACCENT_MO_MAP = {
    "^": "^",
    "\u02c6": "^",
    "\u0302": "^",
    "~": "~",
    "\u02dc": "~",
    "\u0303": "~",
    "\u2192": "\u2192",
    "\u27f6": "\u2192",
    "\u20d7": "\u2192",
    "\u2190": "\u2190",
    "\u20d6": "\u2190",
    ".": "\u02d9",
    "\u02d9": "\u02d9",
    "\u0307": "\u02d9",
    "\u00a8": "\u00a8",
    "\u0308": "\u00a8",
    "\u02d8": "\u02d8",
    "\u0306": "\u02d8",
    "\u02c7": "\u02c7",
    "\u030c": "\u02c7",
    "`": "`",
    "\u0300": "`",
    "\u00b4": "\u00b4",
    "\u0301": "\u00b4",
    "\u02dd": "\u02dd",
    "\u030b": "\u02dd",
    "\u02da": "\u02da",
    "\u030a": "\u02da",
    "\u20db": "\u20db",
    "\u20dc": "\u20dc",
}

# Positive-width spacing accent glyphs in CFF OpenType math fonts (Latin Modern Math, STIX Two Math, etc.)
# that avoid Word's single-char CFF zero-width combining accent clipping bug. Includes spacing variants
# emitted by `mml2omml_fallback` so `builtin_python` mode receives the same CFF fixes as `office_xsl`.
_POSITIVE_WIDTH_ACCENT_MAP = {
    "\u0302": "\u02c6", "^": "\u02c6", "\u02c6": "\u02c6",  # \hat
    "\u0303": "\u02dc", "~": "\u02dc", "\u02dc": "\u02dc",  # \tilde
    "\u0306": "\u02d8", "\u02d8": "\u02d8",                 # \breve
    "\u030c": "\u02c7", "\u02c7": "\u02c7",                 # \check
    "\u030a": "\u02da", "\u02da": "\u02da",                 # \mathring
}

# Combining marks best shaped via OpenType GPOS mark attachment on single-char runs in CFF math fonts
# (maps spacing variants emitted by `mml2omml_fallback` back to their combining marks).
_GPOS_SINGLE_CHAR_ACCENTS = {
    "\u20d7": "\u20d7", "\u2192": "\u20d7", "\u27f6": "\u20d7",  # \vec
    "\u20d6": "\u20d6", "\u2190": "\u20d6",                      # \overleftarrow
    "\u20d1": "\u20d1",                                          # \rightharpoonup
    "\u0307": "\u0307", ".": "\u0307", "\u02d9": "\u0307",       # \dot
    "\u0308": "\u0308", "\u00a8": "\u0308",                      # \ddot
    "\u20db": "\u20db",                                          # \dddot
    "\u20dc": "\u20dc",                                          # \ddddot
    "\u0300": "\u0300", "`": "\u0300",                           # \grave
    "\u0301": "\u0301", "\u00b4": "\u0301",                      # \acute
    "\u030b": "\u030b", "\u02dd": "\u030b",                      # \H / double acute
}

# OMML structural elements and their corresponding control-property child element (first child of parent;
# <m:ctrlPr> must be the LAST child of <m:*Pr> per ECMA-376 §22.1.2)
_OMML_STRUCT_PR_TAGS = (
    ("nary", "naryPr"),
    ("d", "dPr"),
    ("rad", "radPr"),
    ("acc", "accPr"),
    ("f", "fPr"),
    ("m", "mPr"),
    ("sSub", "sSubPr"),
    ("sSup", "sSupPr"),
    ("sSubSup", "sSubSupPr"),
    ("sPre", "sPrePr"),
    ("bar", "barPr"),
    ("groupChr", "groupChrPr"),
    ("limLow", "limLowPr"),
    ("limUpp", "limUppPr"),
    ("eqArr", "eqArrPr"),
    ("box", "boxPr"),
    ("borderBox", "borderBoxPr"),
    ("func", "funcPr"),
)

# OpenType MATH ScriptPercentScaleDown (~70% in Latin Modern Math & Cambria Math)
_INLINE_FRAC_SCALE_FACTOR = 0.70
_INLINE_INTEGRAL_OP_SCALE = 1.0
_INLINE_SUM_OP_SCALE = 1.0
# Compact 0.75x scale on 3-row zero-width U+2061 height strut (~1.55em > 1.11em inline threshold,
# < 2.22em Display integral.v1 height) so inline `<m:nary>` selects genuine OpenType `integral.v1` /
# `summation.v1` glyphs at 1.0x slender stroke weight without inflating line height or adding `<m:phant>`
_INLINE_DISPLAY_STRUT_SCALE = 0.75

_DELIM_AFTER_LR_RE = re.compile(
    r"^\s*(?:"
    + "|".join(re.escape(c) + ("(?![A-Za-z])" if c[-1].isalpha() else "") for c in _DELIM_MO_ESCAPES)
    + r"|[\(\)\[\]\|\./<>])"
)

_NOT_NEGATION_REWRITES: Tuple[Tuple[str, str], ...] = (
    (r"\\not\s*\\equiv(?![A-Za-z])", "\u2262"),
    (r"\\not\s*\\subseteq(?![A-Za-z])", r"\\nsubseteq"),
    (r"\\not\s*\\supseteq(?![A-Za-z])", r"\\nsupseteq"),
    (r"\\not\s*\\subset(?![A-Za-z])", "\u2284"),
    (r"\\not\s*\\supset(?![A-Za-z])", "\u2285"),
    (r"\\not\s*\\leq?(?![A-Za-z])", r"\\nleq"),
    (r"\\not\s*\\geq?(?![A-Za-z])", r"\\ngeq"),
    (r"\\not\s*\\approx(?![A-Za-z])", "\u2249"),
    (r"\\not\s*\\cong(?![A-Za-z])", r"\\ncong"),
    (r"\\not\s*\\sim(?![A-Za-z])", r"\\nsim"),
    (r"\\not\s*\\in(?![A-Za-z])", r"\\notin"),
    (r"\\not\s*\\mid(?![A-Za-z])", r"\\nmid"),
    (r"\\not\s*\\parallel(?![A-Za-z])", r"\\nparallel"),
    (r"\\not\s*=", r"\\neq"),
    (r"\\not\s*<", r"\\nless"),
    (r"\\not\s*>", r"\\ngtr"),
)

# LaTeX environment -> (opening, closing) TeX understood by latex2mathml
_ENVIRONMENTS: Dict[str, Tuple[str, str]] = {
    **{
        name: (rf"\begin{{{name}}}", rf"\end{{{name}}}")
        for name in (
            "matrix", "pmatrix", "bmatrix", "Bmatrix", "vmatrix", "Vmatrix",
            "matrix*", "smallmatrix", "array", "cases",
        )
    },
    # latex2mathml aligns the starred matrices but drops their brackets
    **{
        name: (rf"\left{beg}\begin{{matrix*}}", rf"\end{{matrix*}}\right{end}")
        for name, beg, end in (
            ("pmatrix*", "(", ")"), ("bmatrix*", "[", "]"), ("Bmatrix*", r"\{", r"\}"),
            ("vmatrix*", "|", "|"), ("Vmatrix*", r"\|", r"\|"),
        )
    },
    # Never map to numbered `align`: it would inject fake (1)/(2) numbers inside the matrix
    **{
        name: (r"\begin{align*}", r"\end{align*}")
        for name in (
            "align", "align*", "aligned", "split", "alignat", "alignat*", "alignedat", "flalign", "flalign*",
        )
    },
    **{
        name: (r"\begin{matrix}", r"\end{matrix}")
        for name in ("gather", "gather*", "gathered", "multline", "multline*", "multlined")
    },
    **{name: (r"\begin{array}{rcl}", r"\end{array}") for name in ("eqnarray", "eqnarray*")},
    **{name: (r"\begin{cases}", r"\end{cases}") for name in ("cases*", "dcases", "dcases*")},
    **{
        name: (r"\left.\begin{array}{ll}", r"\end{array}\right\}")
        for name in ("rcases", "rcases*", "drcases", "drcases*")
    },
    **{name: ("", "") for name in ("equation", "equation*", "displaymath", "math")},
}
_ENV_COLUMN_COUNT_ARG = frozenset({"alignat", "alignat*", "alignedat"})
_ENV_VERTICAL_POS_ARG = frozenset({"aligned", "alignedat", "gathered", "multlined", "split"})
# `array` column types that take arguments; the contents of `@{}`, `!{}`, `>{}`, `<{}` may only be spacing or style
_COLUMN_SPEC_ARGS = {"p": 1, "m": 1, "b": 1, "w": 2, "W": 2, "@": 1, "!": 1, ">": 1, "<": 1, "*": 2}
_COLUMN_SPACING_RE = re.compile(
    r"\\(?:[,:;!> ]|(?:(?:display|text|script|scriptscript)style|centering|ragged(?:right|left)|arraybackslash"
    r"|q?quad|enspace|thinspace|hfill?|fill)(?![A-Za-z])"
    r"|(?:hspace\*?|hskip|kern|extracolsep)(?![A-Za-z])\s*(?:\{[^{}]*\}|-?[0-9.]+\s*[a-z]{2}))|[\s~□]"
)
_COLUMN_LIMIT = 256

# Text-mode commands whose argument is literal text (not math)
_TEXT_CMDS = {
    "text": "text", "mbox": "text", "hbox": "text",
    **{c: c for c in (
        "textrm", "textnormal", "textup", "textmd", "textbf", "textit", "textsf", "texttt", "emph", "fbox",
    )},
}
_TEXT_CMD_RE = re.compile(rf"\\({'|'.join(sorted(_TEXT_CMDS, key=len, reverse=True))})(?![A-Za-z])\s*(?=\{{)")
_TEXT_SPACES = {
    " ": "\u00a0", "\n": "\u00a0", ",": "\u2009", ":": "\u2005", ";": "\u2005", "!": "", "@": "", "/": "", "-": "",
    "quad": "\u2003", "qquad": "\u2003\u2003",
}
_TEXT_SYMBOLS = {
    "textbackslash": "\\", "textasciitilde": "~", "textasciicircum": "^", "textless": "<", "textgreater": ">",
    "textbar": "|", "textdegree": "°", "textmu": "µ", "ldots": "…", "dots": "…", "textellipsis": "…",
    "textendash": "–", "textemdash": "—", "S": "§", "P": "¶", "copyright": "©", "pounds": "£", "ss": "ß",
    "ae": "æ", "AE": "Æ", "oe": "œ", "OE": "Œ", "o": "ø", "O": "Ø", "l": "ł", "L": "Ł", "i": "ı", "j": "ȷ",
}
_TEXT_ACCENTS = {
    '"': "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303", "=": "\u0304", ".": "\u0307",
    "u": "\u0306", "v": "\u030c", "H": "\u030b", "c": "\u0327", "r": "\u030a", "k": "\u0328",
}

# Commands consuming mandatory arguments, used when they appear as an unbraced argument (`\sqrt\frac12`)
_TWO_ARG_CMDS = frozenset({
    "frac", "dfrac", "tfrac", "cfrac", "binom", "dbinom", "tbinom", "overset", "underset", "stackrel", "SI", "qty",
})
_ONE_ARG_CMDS = frozenset({
    *_TEXT_CMDS, "sqrt", "mathrm", "mathbf", "mathit", "mathsf", "mathtt", "mathcal", "mathbb", "mathfrak",
    "mathscr", "mathnormal", "boldsymbol", "bm", "pmb", "operatorname", "hat", "widehat", "tilde", "widetilde",
    "bar", "overline", "underline", "vec", "overrightarrow", "overleftarrow", "overleftrightarrow", "dot", "ddot",
    "dddot", "ddddot", "acute", "grave", "breve", "check", "mathring", "overbrace", "underbrace", "boxed",
    "cancel", "bcancel", "xcancel", "phantom", "hphantom", "vphantom", "unit", "num", "ce", "substack",
    "xrightarrow", "xleftarrow",
})

_SI_PREFIXES = {
    "yocto": "y", "zepto": "z", "atto": "a", "femto": "f", "pico": "p", "nano": "n", "micro": r"\mu ",
    "milli": "m", "centi": "c", "deci": "d", "deca": "da", "deka": "da", "hecto": "h", "kilo": "k",
    "mega": "M", "giga": "G", "tera": "T", "peta": "P", "exa": "E", "zetta": "Z", "yotta": "Y",
}
_SI_UNITS = {
    "celsius": r"^{\circ}\mathrm{C}", "degreeCelsius": r"^{\circ}\mathrm{C}", "fahrenheit": r"^{\circ}\mathrm{F}",
    "degree": r"^{\circ}", "ohm": r"\Omega", "angstrom": r"\text{Å}", "percent": r"\%",
    "m": "m", "s": "s", "kg": "kg", "g": "g", "cm": "cm", "mm": "mm", "km": "km",
    "um": r"\mu\mathrm{m}", "nm": "nm",
    "Hz": "Hz", "kHz": "kHz", "MHz": "MHz", "GHz": "GHz",
    "N": "N", "Pa": "Pa", "kPa": "kPa", "MPa": "MPa",
    "J": "J", "kJ": "kJ", "W": "W", "kW": "kW",
    "V": "V", "mV": "mV", "A": "A", "mA": "mA",
    "K": "K", "mol": "mol", "rad": "rad",
    "kilogram": "kg", "gram": "g", "metre": "m", "meter": "m", "second": "s", "ampere": "A", "kelvin": "K",
    "mole": "mol", "candela": "cd", "newton": "N", "pascal": "Pa", "joule": "J", "watt": "W", "volt": "V",
    "hertz": "Hz", "tesla": "T", "weber": "Wb", "farad": "F", "henry": "H", "siemens": "S", "coulomb": "C",
    "litre": "L", "liter": "L", "minute": "min", "hour": "h", "day": "d", "tonne": "t", "hectare": "ha",
    "electronvolt": "eV", "radian": "rad", "steradian": "sr", "lumen": "lm", "lux": "lx",
    "becquerel": "Bq", "gray": "Gy", "sievert": "Sv", "katal": "kat", "bel": "B", "decibel": "dB",
}

_MSG_INCOMPLETE = "公式结构待完善，请检查参数或括号"
_MSG_TOO_DEEP = "公式嵌套过深，请拆分后再插入"
_MSG_STRAY_AMP = r"对齐符 & 只能用在矩阵或多行环境中，字符 & 请写成 \&"
# Rows longer than this are split before MML2OMML.XSL (its cost grows quadratically with row length)
_XSLT_ROW_LIMIT = 40
_L2M_ERROR_MESSAGES = {
    "DoubleSuperscriptsError": "上下标连续重叠，请加花括号如 x^{a^b}",
    "DoubleSubscriptsError": "上下标连续重叠，请加花括号如 x^{a^b}",
    "ExtraLeftOrMissingRightError": r"\left 与 \right 不匹配，请检查定界符",
    "MissingEndError": r"矩阵或公式环境结构待完善，请检查 \begin 与 \end",
    "InvalidAlignmentError": "数组列格式无效，只支持 l、c、r 和 |",
}


# Decompiler tables: upright names that are real LaTeX commands, and what counts as a function/operator atom
_LATEX_FUNC_NAMES = frozenset({
    "sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh", "coth",
    "ln", "log", "lg", "exp", "lim", "lim sup", "lim inf", "max", "min", "sup", "inf", "det", "gcd", "Pr",
    "hom", "ker", "dim", "deg", "arg", "inj lim", "proj lim",
})
_DECOMPILED_FUNC_RE = re.compile(
    r"\\(?:operatorname\*?\{[^{}]*\}|(?:"
    + "|".join(sorted((n.replace(" ", "") for n in _LATEX_FUNC_NAMES), key=len, reverse=True))
    + r")(?![A-Za-z]))(?:[_^]\{.*\})?"
)
_SCR_FONT_CMDS = {
    "double-struck": r"\mathbb", "script": r"\mathcal", "fraktur": r"\mathfrak",
    "sans-serif": r"\mathsf", "monospace": r"\mathtt",
}


@lru_cache(maxsize=1)
def _catalog_symbol_commands() -> Dict[str, str]:
    """`∅` -> `\\varnothing `: symbols of the completion catalog that latex2mathml maps to that very character."""
    from latex2mathml.symbols_parser import convert_symbol
    from wordtex.latex_catalog import BUILTIN_ITEMS

    table: Dict[str, str] = {}
    for item in BUILTIN_ITEMS:
        code = convert_symbol(item.trigger) if item.snippet == item.trigger else None
        if code and re.fullmatch(r"[0-9A-Fa-f]+", code):
            table.setdefault(chr(int(code, 16)), item.trigger + " ")
    return table


class LatexSyntaxError(ValueError):
    """LaTeX input that cannot be compiled; `str(exc)` is a Chinese message ready to show to the user."""


def extract_group(s: str, pos: int, brackets: str = "{}") -> Optional[Tuple[str, int]]:
    """Extract a balanced `{...}` (or `[...]`) argument starting at or after whitespace from `pos`.
    An unclosed group extends to the end of the string."""
    n = len(s)
    i = pos
    while i < n and s[i].isspace():
        i += 1
    if i >= n or s[i] != brackets[0]:
        return None
    depth = 1
    start = j = i + 1
    while j < n:
        if s[j] == "\\" and j + 1 < n:
            j += 2
            continue
        if s[j] == brackets[0]:
            depth += 1
        elif s[j] == brackets[1]:
            depth -= 1
            if depth == 0:
                return s[start:j], j + 1
        j += 1
    return s[start:], n


def _read_balanced(s: str, pos: int, token_re: re.Pattern, opening: str) -> int:
    """Return the end offset of the construct opened at `pos` (`\\left...\\right`, `\\begin...\\end`)."""
    depth = 0
    for m in token_re.finditer(s, pos):
        depth += 1 if m.group(1) == opening else -1
        if depth == 0:
            return m.end()
    return len(s)


_LEFT_RIGHT_SPAN_RE = re.compile(r"\\(left|right)(?![A-Za-z])\s*(?:\\[A-Za-z]+|\\.|.)?", re.DOTALL)
_BEGIN_END_SPAN_RE = re.compile(r"\\(begin|end)\s*\{[^{}]*\}")


def _read_tex_arg(s: str, pos: int, placeholder: Optional[str]) -> Optional[Tuple[str, int]]:
    """Read one TeX macro argument at `pos` the way TeX does: a `{group}`, a command together with its own
    arguments, or a single character. Returns `(argument without outer braces, end)` or None if it is missing."""
    n = len(s)
    i = pos
    while i < n and s[i].isspace():
        i += 1
    if i >= n:
        return None
    grp = extract_group(s, i)
    if grp is not None:
        return normalize_tex_args(grp[0], placeholder), grp[1]
    if s[i] != "\\":
        if s[i] in "}&^_" or s[i] == ROW_BREAK:
            return None
        # While typing (`(\frac)`), punctuation after an unfinished command is not its argument
        if placeholder is not None and not (s[i].isalnum() or s[i] == placeholder):
            return None
        return s[i], i + 1

    m = re.compile(r"\\([A-Za-z]+|.)", re.DOTALL).match(s, i)
    if m is None:
        return None
    name, end = m.group(1), m.end()
    if name in ("right", "end", "hline", "cline", "middle", "\\"):
        return None
    if name in ("left", "begin"):
        end = _read_balanced(s, i, _LEFT_RIGHT_SPAN_RE if name == "left" else _BEGIN_END_SPAN_RE, name)
        return normalize_tex_args(s[i:end], placeholder), end
    if name in _TEXT_CMDS:
        text_grp = extract_group(s, end)
        if text_grp is not None:
            return f"\\{name}{{{text_grp[0]}}}", text_grp[1]
    out = m.group(0)
    if name in ("sqrt", "xrightarrow", "xleftarrow"):
        opt = extract_group(s, end, "[]")
        if opt is not None:
            out += f"[{normalize_tex_args(opt[0], placeholder)}]"
            end = opt[1]
    for _ in range(2 if name in _TWO_ARG_CMDS else int(name in _ONE_ARG_CMDS)):
        arg = _read_tex_arg(s, end, placeholder)
        if arg is None:
            if placeholder is None:
                break
            arg = placeholder, end
        out += f"{{{arg[0] if arg[0].strip() else placeholder or arg[0]}}}"
        end = arg[1]
    return out, end


_ARG_CMD_RE = re.compile(rf"\\(?:{'|'.join(sorted(_TWO_ARG_CMDS, key=len, reverse=True))}|sqrt)(?![A-Za-z])")


def normalize_tex_args(s: str, placeholder: Optional[str] = None) -> str:
    """Rewrite unbraced arguments of fraction/root/stack commands into explicit groups
    (`\\frac\\pi8`, `\\sqrt\\frac12`, `\\frac\\mathrm{d}{x}`).

    With `placeholder` (live preview of unfinished input), missing arguments are filled with it."""
    out: list[str] = []
    i = 0
    while True:
        m = _ARG_CMD_RE.search(s, i)
        if m is None:
            out.append(s[i:])
            return "".join(out)
        out.append(s[i : m.start()])
        tex, i = _read_tex_arg(s, m.start(), placeholder) or (m.group(0), m.end())
        out.append(tex)


def _substitute_commands(s: str, table: Dict[str, str]) -> str:
    """Replace whole `\\command` tokens in one pass, so `\\\\o` (row break + letter) is never touched."""
    return re.sub(r"\\(?:[A-Za-z]+|.)", lambda m: table.get(m.group(0), m.group(0)), s, flags=re.DOTALL)


_MACRO_DEFINITION_RE = re.compile(
    r"\\(?:(?:re|provide)?newcommand|providecommand|DeclareRobustCommand|(?:re)?newenvironment"
    r"|DeclareMathOperator|DeclarePairedDelimiter|[egx]?def|let)(?![A-Za-z])"
)
_MACRO_NESTING_LIMIT = 8
# Far above any real formula (a 50x50 matrix with 10 characters per cell has 25000); Office's stylesheet
# already needs about 10 seconds for this much
_FORMULA_LENGTH_LIMIT = 50000


def _insert_macro_body(body: str, m: re.Match) -> str:
    """Keep `\\@ex` -> `\\epsilon x` apart instead of gluing it into `\\epsilonx`."""
    glued = re.search(r"\\[A-Za-z]+$", body) and re.match(r"[A-Za-z]", m.string[m.end() : m.end() + 1])
    return f"{body} " if glued else body


_SI_ARG_RE = re.compile(r"\\\\|\\(SI|qty|unit)(?![A-Za-z])")
_SI_TOKEN_RE = re.compile(r"\\([A-Za-z]+|.)")
_SI_COMMANDS = _SI_UNITS.keys() | _SI_PREFIXES.keys() | {"square", "cubic", "squared", "cubed", "per", "tothe"}
_SI_FORMAT_GROUPS = {"mathrm", "text", "mathbf"}
_STEM_EXPANSION_PASSES = 4


def si_unit_command_spans(s: str) -> set[tuple[int, int]]:
    """Protect exact SI commands, not longer macros sharing the same prefix."""
    spans: set[tuple[int, int]] = set()
    _collect_si_commands(s, 0, len(s), spans, _STEM_EXPANSION_PASSES)
    return spans


def _collect_si_commands(s: str, pos: int, end: int, spans: set[tuple[int, int]], passes: int) -> None:
    while m := _SI_ARG_RE.search(s, pos, end):
        pos = m.end()
        if not m.group(1):
            continue
        opt = extract_group(s, pos, "[]")
        if opt:
            pos = opt[1]
        if m.group(1) != "unit":
            value = extract_group(s, pos)
            if not value:
                continue
            pos = value[1]
        unit = extract_group(s, pos)
        if unit:
            while token := _SI_TOKEN_RE.search(s, pos, unit[1]):
                pos = token.end()
                name = token.group(1)
                if name in _SI_COMMANDS:
                    spans.add(token.span())
                elif name in _SI_FORMAT_GROUPS:
                    # Formatting restores ordinary macros. Only explicit SI calls inside it start a new unit.
                    group = extract_group(s, pos)
                    if group:
                        if passes > 1:
                            _collect_si_commands(s, pos, group[1], spans, passes - 1)
                        pos = group[1]
            pos = unit[1]


def _replace_macros(pattern: re.Pattern, s: str, body_of: Callable[[re.Match], Optional[str]]) -> str:
    """Replace the macros in `s` until the result passes the length limit. The rest is then left as written:
    the text is already too long, so `normalize_latex` rejects it with a clear message."""
    size = len(s)
    unit_commands = si_unit_command_spans(s)

    def _sub(m: re.Match) -> str:
        nonlocal size
        body = body_of(m) if size <= _FORMULA_LENGTH_LIMIT and m.span() not in unit_commands else None
        if body is None:
            return m.group(0)
        body = _insert_macro_body(body, m)
        size += len(body) - len(m.group(0))
        return body

    return pattern.sub(_sub, s)


@lru_cache(maxsize=8)
def _compile_macros(items: Tuple[Tuple[str, str], ...]) -> Tuple[re.Pattern, Dict[str, str]]:
    """Build a one-pass matcher and the fully expanded body of every macro."""
    macros = {k: v for k, v in items if len(k) > 1 and k.startswith("\\") and k != r"\\"}
    # Longest names first to avoid prefix shadowing; names ending with a letter need a non-letter boundary
    names = sorted(macros, key=len, reverse=True)
    pattern = re.compile(
        "|".join([r"\\\\", *(re.escape(k) + ("(?![A-Za-z])" if k[-1].isalpha() else "") for k in names)])
    )
    uses = {k: {m for m in pattern.findall(body) if m in macros} for k, body in macros.items()}
    reach: Dict[str, Set[str]] = {}
    for name in macros:
        seen: Set[str] = set()
        todo = [name]
        while todo:
            fresh = uses[todo.pop()] - seen
            seen |= fresh
            todo.extend(fresh)
        reach[name] = seen

    # A nested macro that leads back to a macro being expanded (`\vec` -> `\mathbf{\vec}`, swapped
    # `\phi`/`\varphi`) means the original LaTeX command: keep it as written, so expansion always ends.
    # A macro expanded inside `name` never leads back to the macros around `name`, so only the depth matters
    # and each (macro, depth) is expanded once instead of once per use (which grew exponentially).
    @lru_cache(maxsize=None)
    def _expand(name: str, depth: int) -> str:
        def _body(m: re.Match) -> Optional[str]:
            inner = m.group(0)
            if inner not in macros or inner == name or name in reach[inner] or depth > _MACRO_NESTING_LIMIT:
                return None
            return _expand(inner, depth + 1)

        return _replace_macros(pattern, macros[name], _body)

    return pattern, {name: _expand(name, 1) for name in macros}


_CACHED_MML2OMML_XSL_BOX: list[Optional[Path]] = [None]


def find_mml2omml_xsl() -> Optional[Path]:
    """Locate Microsoft Office's built-in MML2OMML.XSL stylesheet (cached after first lookup)."""
    cached = _CACHED_MML2OMML_XSL_BOX[0]
    if cached is not None and cached.exists():
        return cached

    candidates = [
        Path(r"C:\Program Files\Microsoft Office\root\Office16\MML2OMML.XSL"),
        Path(r"C:\Program Files (x86)\Microsoft Office\root\Office16\MML2OMML.XSL"),
        Path(r"C:\Program Files\Microsoft Office\Office16\MML2OMML.XSL"),
        Path(r"C:\Program Files (x86)\Microsoft Office\Office16\MML2OMML.XSL"),
        Path(r"C:\Program Files\Microsoft Office\Office15\MML2OMML.XSL"),
    ]
    for p in candidates:
        if p.exists():
            _CACHED_MML2OMML_XSL_BOX[0] = p
            return p

    # Fallback search in Program Files
    for root_env in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(root_env)
        if not base:
            continue
        office_dir = Path(base) / "Microsoft Office"
        if office_dir.exists():
            for match in office_dir.rglob("MML2OMML.XSL"):
                _CACHED_MML2OMML_XSL_BOX[0] = match
                return match
    return None


class OMMLEngine:
    """Compiles LaTeX math strings into Word OpenXML packages with font & round-trip tags."""

    def __init__(self, xsl_path: Path | None = None, *, use_fallback_only: bool = False) -> None:
        self.xsl_path: Optional[Path] = None
        self._xslt: Optional[ET.XSLT] = None
        if not use_fallback_only:
            resolved = xsl_path or find_mml2omml_xsl()
            if resolved is not None and resolved.exists():
                try:
                    self._xslt = ET.XSLT(ET.parse(str(resolved)))
                    self.xsl_path = resolved
                except (ET.LxmlError, OSError) as exc:
                    # A damaged or unreadable Office file must not keep the app from starting
                    _log.warning("MML2OMML.XSL 无法加载，改用内置转换器：%s", exc)

    @property
    def engine_mode(self) -> str:
        return "office_xsl" if self._xslt is not None else "builtin_python"

    @staticmethod
    def strip_delimiters(latex: str) -> str:
        s = latex.strip()
        if s.startswith("$$") and s.endswith("$$") and len(s) >= 4:
            return s[2:-2].strip()
        if s.startswith("$") and s.endswith("$") and len(s) >= 2:
            return s[1:-1].strip()
        if s.startswith(r"\[") and s.endswith(r"\]") and len(s) >= 4:
            return s[2:-2].strip()
        if s.startswith(r"\(") and s.endswith(r"\)") and len(s) >= 4:
            return s[2:-2].strip()
        return s

    @staticmethod
    def expand_macros(latex: str, macros: Dict[str, str] | None = None) -> str:
        if not macros:
            return latex
        pattern, bodies = _compile_macros(tuple(macros.items()))
        return _replace_macros(pattern, latex, lambda m: bodies.get(m.group(0)))

    @staticmethod
    def _heal_left_right_delimiters(s: str) -> str:
        """Heal dangling `\\left` / `\\right` tokens without a delimiter and auto-balance
        unmatched `\\left<d>` or `\\right<d>` so compilation never fails. Delimiter aliases
        (`<`, `\\lbrace`, `\\lbrack`) are rewritten to the spelling latex2mathml understands."""
        s = re.sub(
            r"(\\[bB]igg?[lmr]?)\s*([<>])",
            lambda m: m.group(1) + (r"\langle " if m.group(2) == "<" else r"\rangle "),
            s,
        )
        if r"\left" not in s and r"\right" not in s:
            return s

        aliases = {
            "<": r"\langle ", ">": r"\rangle ", r"\lbrace": r"\{", r"\rbrace": r"\}", r"\lbrack": "[",
            r"\rbrack": "]", r"\lparen": "(", r"\rparen": ")",
        }
        out: list[str] = []
        i = 0
        n = len(s)
        balance = 0
        lr_token_re = re.compile(r"\\(left|right|middle)(?![A-Za-z])")

        while i < n:
            m = lr_token_re.search(s, i)
            if not m:
                out.append(s[i:])
                break
            out.append(s[i : m.start()])
            kind = m.group(1)
            after = s[m.end() :]
            dm = _DELIM_AFTER_LR_RE.match(after)
            if not dm:
                i = m.end()
                continue
            if kind == "left":
                balance += 1
            elif kind == "right":
                if balance == 0:
                    out.insert(0, r"\left. ")
                else:
                    balance -= 1
            out.append(m.group(0))
            out.append(aliases.get(dm.group(0).strip(), dm.group(0)))
            i = m.end() + dm.end()

        joined = "".join(out).strip()
        if balance > 0:
            joined = joined + (r" \right." * balance)
        return joined or r"\,"

    @staticmethod
    def _format_si_number(num_str: str) -> str:
        raw = (num_str or "").strip()
        if not raw or raw == "□":
            return raw
        raw = raw.replace("+-", r"\pm ")
        m_sci = re.fullmatch(r"([+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+))\s*[eE]\s*([+-]?\d+)", raw)
        if m_sci:
            mantissa = m_sci.group(1)
            exp_val = m_sci.group(2).lstrip("+") or "0"
            return rf"{mantissa} \times 10^{{{exp_val}}}"
        return raw

    @staticmethod
    def _format_si_unit(unit_str: str) -> str:
        u = (unit_str or "").strip()
        if not u or u == "□":
            return u

        # Look up every original `\command` once: prefixes glue to the next unit, adjacent units get a thin space
        pieces: list[str] = []
        pending_power = ""
        after_unit = False
        cmd_re = re.compile(r"\\([A-Za-z]+)\s*")
        last = 0
        while True:
            m = cmd_re.search(u, last)
            if m is None:
                break
            literal = u[last : m.start()]
            last = m.end()
            if pending_power and literal.strip():
                lit_m = re.match(r"^(\s*[A-Za-z]+)", literal)
                if lit_m:
                    literal = lit_m.group(1) + pending_power + literal[lit_m.end() :]
                    pending_power = ""
            pieces.append(literal)
            after_unit = after_unit and not literal.strip()
            name = m.group(1)
            if name in _SI_PREFIXES or name in _SI_UNITS:
                if after_unit:
                    pieces.append(r"\,")
                after_unit = name in _SI_UNITS
                pieces.append(_SI_UNITS[name] if after_unit else _SI_PREFIXES[name])
                if after_unit and pending_power:
                    pieces.append(pending_power)
                    pending_power = ""
            elif name in ("square", "cubic"):
                pending_power = "^{2}" if name == "square" else "^{3}"
            elif name in ("squared", "cubed"):
                pieces.append("^{2}" if name == "squared" else "^{3}")
            elif name == "tothe":
                pieces.append("^")
            elif name == "per":
                if pending_power:
                    raise LatexSyntaxError(_MSG_INCOMPLETE)
                pieces.append("/")
                after_unit = False
            elif name in _SI_FORMAT_GROUPS:
                grp = extract_group(u, last)
                if grp is not None:
                    pieces.append(rf"\{name}{{{grp[0]}}}")
                    last = grp[1]
                    if pending_power:
                        pieces.append(pending_power)
                        pending_power = ""
                else:
                    pieces.append(m.group(0))
                after_unit = False
            else:
                pieces.append(m.group(0))
                after_unit = False
        # `\square m`: the power belongs to the literal unit that follows
        tail = u[last:]
        if pending_power:
            tail_m = re.match(r"^(\s*[A-Za-z]+)", tail)
            if tail_m:
                tail = tail_m.group(1) + pending_power + tail[tail_m.end() :]
        u = "".join([*pieces, tail])

        # Inter-unit dot separator (`N.m`, `kg.m.s^{-2}`, `Pa.s`) -> `\cdot`
        u = re.sub(r"(?<=[A-Za-z0-9\}])\.(?=[A-Za-z\\])", r" \\cdot ", u)
        u = u.replace("~", r"\,")

        out: list[str] = []
        i = 0
        n = len(u)
        while i < n:
            ch = u[i]
            if ch == "\\":
                if i + 1 < n and u[i + 1].isalpha():
                    j = i + 1
                    while j < n and u[j].isalpha():
                        j += 1
                    cmd = u[i:j]
                    if cmd[1:] in _SI_FORMAT_GROUPS:
                        grp = extract_group(u, j)
                        if grp is not None:
                            out.append(f"{cmd}{{{grp[0]}}}")
                            i = grp[1]
                            continue
                    out.append(cmd)
                    # Consume trailing space after a symbol command (e.g. `\mu m` -> `\mu\mathrm{m}`)
                    if j < n and u[j].isspace():
                        k = j
                        while k < n and u[k].isspace():
                            k += 1
                        if k < n and u[k].isalpha() and cmd in (r"\mu", r"\Omega"):
                            i = k
                            continue
                    i = j
                    continue
                elif i + 1 < n:
                    out.append(u[i : i + 2])
                    i += 2
                    continue
                else:
                    i += 1
                    continue

            if ch.isalpha() and ch.isascii():
                j = i
                while j < n and u[j].isalpha() and u[j].isascii():
                    j += 1
                out.append(rf"\mathrm{{{u[i:j]}}}")
                i = j
                continue

            if ch.isspace():
                j = i
                while j < n and u[j].isspace():
                    j += 1
                prev = out[-1] if out else ""
                if prev and (prev.endswith("}") or prev[-1].isdigit()) and j < n and (u[j].isalpha() or u[j : j + 3] in (r"\mu", r"\Om")):
                    out.append(r"\,")
                else:
                    out.append(" ")
                i = j
                continue

            out.append(ch)
            i += 1

        return "".join(out)

    @staticmethod
    def _format_ce_arrow_label(label: str) -> str:
        lbl = (label or "").strip()
        if not lbl:
            return ""
        # Wrap bare CJK segments in \text{...} if not already inside \text
        if r"\text" not in lbl and re.search(r"[\u4e00-\u9fff]", lbl):
            return re.sub(r"([\u4e00-\u9fff、，·/0-9℃°]+)", r"\\text{\1}", lbl)
        formatted = OMMLEngine._format_ce_chemistry(lbl)
        # Preserve space after punctuation before \text{...} (ordinary math spaces are dropped)
        return re.sub(r"([,;:])\s+(?=\\text\{)", r"\1\\,", formatted)

    @staticmethod
    def _format_ce_species(tok: str) -> str:
        s = tok.strip()
        if not s or s == "□":
            return s

        # Hydrate dot inside a single token: `CuSO4.5H2O` -> `CuSO4 \cdot 5H2O`. A digit before the dot must be
        # the subscript of an atom or group, so the coefficient in `0.5O2` stays a decimal number
        hydrate_parts = re.split(
            r"(?:(?<=[A-Za-z\)\]\}])|(?<=[A-Za-z\)\]]\d)|(?<=[A-Za-z\)\]]\d\d))[.*](?=\d*(?:[./]\d+)?[A-Z\[\(])", s
        )
        if len(hydrate_parts) > 1:
            return r" \cdot ".join(OMMLEngine._format_ce_species(p) for p in hydrate_parts)

        out: list[str] = []

        # 1. Leading stoichiometric coefficient (`2H2O`, `1/2O2`, `0.5O2`)
        m_coeff = re.match(r"^(\d+/\d+|\d+(?:\.\d+)?)(?=[A-Za-z\(\[\^\\])", s)
        if m_coeff:
            raw_c = m_coeff.group(1)
            if "/" in raw_c:
                num, den = raw_c.split("/", 1)
                out.append(rf"\frac{{{num}}}{{{den}}}")
            else:
                out.append(raw_c)
            s = s[m_coeff.end() :]

        if not s:
            return "".join(out)

        # 2. Normalize explicit unbraced ionic charges (`SO4^2-`, `Fe^3+`, `H^+`) -> `^{2-}`, `^{3+}`, `^{+}`
        s = re.sub(r"\^(\d+[+-]|[+-]\d+|[+-])(?![0-9A-Za-z\}])", r"^{\1}", s)

        # 3. Peel bare trailing ionic charge (`NH4+`, `OH-`, `Cl-`, `e-`, `[Al(OH)4]-`)
        trailing_charge = ""
        if len(s) >= 2 and s[-1] in "+-" and s[-2] not in "^\\{":
            if s[-2].isalnum() or s[-2] in ")]}":
                trailing_charge = f"^{{{s[-1]}}}"
                s = s[:-1]

        # 4. Leading isotope pre-scripts (`^{14}_6C` -> `{}^{14}_6C`)
        if s.startswith("^") or s.startswith("_"):
            out.append("{}")

        # 5. Scan species body
        i = 0
        n = len(s)
        prev_can_take_sub = False
        while i < n:
            ch = s[i]
            if ch == "\\":
                if i + 1 < n and s[i + 1].isalpha():
                    j = i + 1
                    while j < n and s[j].isalpha():
                        j += 1
                    cmd = s[i:j]
                    if cmd in (r"\mathrm", r"\text", r"\mathbf"):
                        grp = extract_group(s, j)
                        if grp is not None:
                            out.append(f"{cmd}{{{grp[0]}}}")
                            i = grp[1]
                            prev_can_take_sub = True
                            continue
                    out.append(cmd)
                    i = j
                    prev_can_take_sub = False
                    continue
                elif i + 1 < n:
                    out.append(s[i : i + 2])
                    i += 2
                    prev_can_take_sub = False
                    continue
                else:
                    i += 1
                    continue

            if ch in "^_":
                grp = extract_group(s, i + 1)
                if grp is not None:
                    out.append(f"{ch}{{{grp[0]}}}")
                    i = grp[1]
                elif i + 1 < n:
                    # Unlike plain TeX, mhchem takes the whole number: `^14C`, `^227_90Th`
                    j = i + 2
                    while s[i + 1].isdigit() and j < n and s[j].isdigit():
                        j += 1
                    out.append(f"{ch}{{{s[i + 1 : j]}}}")
                    i = j
                else:
                    i += 1
                prev_can_take_sub = False
                continue

            if ch.isalpha() and ch.isascii():
                j = i
                while j < n and s[j].isalpha() and s[j].isascii():
                    j += 1
                out.append(rf"\mathrm{{{s[i:j]}}}")
                i = j
                prev_can_take_sub = True
                continue

            if ch.isdigit():
                j = i
                while j < n and s[j].isdigit():
                    j += 1
                digits = s[i:j]
                if prev_can_take_sub:
                    out.append(f"_{{{digits}}}")
                else:
                    out.append(digits)
                i = j
                prev_can_take_sub = False
                continue

            if ch in ")]":
                out.append(ch)
                i += 1
                prev_can_take_sub = True
                continue

            if ch == "#":
                out.append(r"\equiv ")
                i += 1
                prev_can_take_sub = False
                continue

            if ch == "-":
                out.append(r"\text{-}")
                i += 1
                prev_can_take_sub = False
                continue

            out.append(ch)
            i += 1
            prev_can_take_sub = False

        if trailing_charge:
            out.append(trailing_charge)
        return "".join(out)

    @staticmethod
    def _format_ce_chemistry(chem_str: str) -> str:
        raw = (chem_str or "").strip()
        if not raw or raw == "□":
            return raw

        # Split into top-level whitespace-delimited tokens (preserving `{...}` and `[...]`); an arrow with its
        # `[above][below]` labels is a token of its own even without spaces around it (`A->B`)
        arrow_re = re.compile(r"(?:<-->|<=>|<->|-->|->|<--|<-)(?:\[[^\[\]]*\]){0,2}")
        tokens: list[str] = []
        buf: list[str] = []
        brace_depth = 0
        bracket_depth = 0
        i = 0
        n = len(raw)
        while i < n:
            ch = raw[i]
            if ch == "\\" and i + 1 < n:
                buf.append(raw[i : i + 2])
                i += 2
                continue
            m_arrow = arrow_re.match(raw, i) if brace_depth == 0 and bracket_depth == 0 else None
            # `OH-->X`: the first minus is the charge of the species it touches, as in mhchem
            if m_arrow and not (buf and m_arrow.group(0).startswith("-->")):
                if buf:
                    tokens.append("".join(buf))
                    buf.clear()
                tokens.append(m_arrow.group(0))
                i = m_arrow.end()
                continue
            if ch == "{":
                brace_depth += 1
                buf.append(ch)
            elif ch == "}":
                brace_depth = max(0, brace_depth - 1)
                buf.append(ch)
            elif ch == "[":
                bracket_depth += 1
                buf.append(ch)
            elif ch == "]":
                bracket_depth = max(0, bracket_depth - 1)
                buf.append(ch)
            elif ch.isspace() and brace_depth == 0 and bracket_depth == 0:
                if buf:
                    tokens.append("".join(buf))
                    buf.clear()
            else:
                buf.append(ch)
            i += 1
        if buf:
            tokens.append("".join(buf))

        arrow_map = {
            "<=>": r"\rightleftharpoons",
            "<-->": r"\rightleftharpoons",
            "<->": r"\leftrightarrow",
            "-->": r"\longrightarrow",
            "->": r"\longrightarrow",
            "<--": r"\longleftarrow",
            "<-": r"\longleftarrow",
        }
        arrow_tokens = ("<-->", "<=>", "<->", "-->", "->", "<--", "<-")
        label_pair_re = re.compile(r"^(?:\[([^\[\]]*)\])?(?:\[([^\[\]]*)\])?$")

        rendered: list[str] = []
        for tok in tokens:
            if tok in ("v", "(v)"):
                rendered.append(r"\downarrow")
            elif tok in ("^", "(^)"):
                rendered.append(r"\uparrow")
            elif tok in ("+", "-", "="):
                rendered.append(tok)
            elif tok in ("*", "."):
                rendered.append(r"\cdot")
            else:
                matched_arrow = None
                for arr_key in arrow_tokens:
                    if tok.startswith(arr_key):
                        m_lbl = label_pair_re.match(tok[len(arr_key) :])
                        if m_lbl:
                            matched_arrow = (arrow_map[arr_key], m_lbl.group(1) or "", m_lbl.group(2) or "")
                        break
                if matched_arrow is not None:
                    base_arr, above_raw, below_raw = matched_arrow
                    above = OMMLEngine._format_ce_arrow_label(above_raw)
                    below = OMMLEngine._format_ce_arrow_label(below_raw)
                    expr = base_arr
                    if above:
                        expr = rf"\overset{{{above}}}{{{expr}}}"
                    if below:
                        expr = rf"\underset{{{below}}}{{{expr}}}"
                    rendered.append(expr)
                else:
                    rendered.append(OMMLEngine._format_ce_species(tok))

        return " ".join(rendered)

    @staticmethod
    def _expand_stem_domain_macros(s: str) -> str:
        """Expand STEM domain macros (`\\unit{...}`, `\\SI{val}{unit}`, `\\qty{val}{unit}`,
        `\\num{val}`, and `\\ce{...}` chemistry) into standard LaTeX math constructs."""
        if not any(k in s for k in (r"\unit", r"\SI", r"\qty", r"\num", r"\ce")):
            return s

        cmd_re = re.compile(r"\\(SI|qty|unit|num|ce)(?![A-Za-z])")
        for _pass in range(_STEM_EXPANSION_PASSES):
            m = cmd_re.search(s)
            if not m:
                break
            out: list[str] = []
            i = 0
            n = len(s)
            changed = False
            while i < n:
                m = cmd_re.search(s, i)
                if not m:
                    out.append(s[i:])
                    break
                out.append(s[i : m.start()])
                kind = m.group(1)
                cur = m.end()
                if kind in ("SI", "qty", "unit", "num"):
                    opt = extract_group(s, cur, "[]")
                    if opt is not None:
                        cur = opt[1]
                if kind in ("SI", "qty"):
                    g1 = extract_group(s, cur)
                    if g1 is None:
                        out.append(m.group(0))
                        i = cur
                        continue
                    g2 = extract_group(s, g1[1])
                    val_tex = OMMLEngine._format_si_number(g1[0])
                    if g2 is None:
                        out.append(val_tex)
                        i = g1[1]
                    else:
                        unit_tex = OMMLEngine._format_si_unit(g2[0])
                        if val_tex and unit_tex:
                            out.append(rf"{val_tex}\,{unit_tex}")
                        else:
                            out.append(val_tex or unit_tex)
                        i = g2[1]
                    changed = True
                elif kind == "num":
                    g1 = extract_group(s, cur)
                    if g1 is None:
                        out.append(m.group(0))
                        i = cur
                        continue
                    out.append(OMMLEngine._format_si_number(g1[0]))
                    i = g1[1]
                    changed = True
                elif kind == "unit":
                    g1 = extract_group(s, cur)
                    if g1 is None:
                        out.append(m.group(0))
                        i = cur
                        continue
                    out.append(OMMLEngine._format_si_unit(g1[0]))
                    i = g1[1]
                    changed = True
                elif kind == "ce":
                    g1 = extract_group(s, cur)
                    if g1 is None:
                        out.append(m.group(0))
                        i = cur
                        continue
                    out.append(OMMLEngine._format_ce_chemistry(g1[0]))
                    i = g1[1]
                    changed = True
            s = "".join(out)
            if not changed:
                break
        return s

    @staticmethod
    def _compile_text(content: str, cmd: str, tokens: list[str]) -> str:
        """Turn the argument of `\\text{...}` into literal sentinel tokens (escapes and accents resolved,
        so `50\\%`, `R\\&D`, `a & b` never reach the math parser) plus the math parts it embeds (`$x_1$`)."""
        out: list[str] = []
        buf: list[str] = []

        def _flush() -> None:
            if buf:
                tokens.append("".join(buf))
                out.append(rf"\{cmd}{{{_UPRIGHT_PREFIX}{len(tokens) - 1}E}}")
                buf.clear()

        i = 0
        n = len(content)
        while i < n:
            ch = content[i]
            if ch == "$":
                m_math = re.compile(r"((?:\\.|[^\\$])*)\$", re.DOTALL).match(content, i + 1)
                if m_math is None:
                    buf.append(ch)
                    i += 1
                    continue
                _flush()
                out.append(f"{{{OMMLEngine._extract_text(m_math.group(1), tokens)}}}")
                i = m_math.end()
                continue
            if ch != "\\":
                if ch not in "{}":
                    buf.append("\u00a0" if ch == "~" or ch.isspace() else ch)
                i += 1
                continue

            m_cmd = re.compile(r"\\([A-Za-z]+|.)", re.DOTALL).match(content, i)
            if m_cmd is None:  # dangling backslash
                break
            name = m_cmd.group(1)
            end = m_cmd.end()
            if name.isalpha():
                while end < n and content[end].isspace():
                    end += 1
            if name in "%&#$_{}":
                buf.append(name)
            elif name == "\\":
                buf.append("\u00a0")
            elif name in _TEXT_SPACES:
                buf.append(_TEXT_SPACES[name])
            elif name in _TEXT_ACCENTS and (not name.isalpha() or end > m_cmd.end() or content[end : end + 1] == "{"):
                grp = extract_group(content, end) or (content[end : end + 1], end + 1)
                base = re.sub(r"\\([ij])(?![A-Za-z])", r"\1", grp[0])
                buf.append(unicodedata.normalize("NFC", base[:1] + _TEXT_ACCENTS[name] + base[1:]) if base else name)
                end = grp[1]
            elif name in _TEXT_SYMBOLS:
                buf.append(_TEXT_SYMBOLS[name])
            elif name in _TEXT_CMDS and content[end : end + 1] == "{":
                _flush()
                inner, end = extract_group(content, end)
                inner_cmd = _TEXT_CMDS[name]
                out.append(OMMLEngine._compile_text(inner, cmd if inner_cmd == "text" else inner_cmd, tokens))
            else:
                # Math symbols are tolerated inside text; unknown commands are reported by the math parser
                _flush()
                tex, end = _read_tex_arg(content, i, None) or (m_cmd.group(0), m_cmd.end())
                out.append(OMMLEngine._extract_text(tex, tokens))
            i = end
        _flush()
        if not out:
            return r"\text{}"
        return out[0] if len(out) == 1 else f"{{{''.join(out)}}}"

    @staticmethod
    def _extract_text(s: str, tokens: list[str]) -> str:
        out: list[str] = []
        i = 0
        for m in re.finditer(r"\\\\|" + _TEXT_CMD_RE.pattern, s):
            if m.start() < i or m.group(1) is None:
                continue
            content, end = extract_group(s, m.end())
            out.append(s[i : m.start()])
            i = end
            if re.fullmatch(rf"{_UPRIGHT_PREFIX}\d+E", content):
                out.append(s[m.start() : end])
            else:
                out.append(OMMLEngine._compile_text(content, _TEXT_CMDS[m.group(1)], tokens))
        out.append(s[i:])
        return "".join(out)

    @staticmethod
    def _strip_comments(s: str) -> str:
        """Drop `% ...` comments that end with a line break while keeping `%` inside closed
        `\\text{...}` groups; an unescaped `%` without a line break is reported instead."""
        token_re = re.compile(_TEXT_CMD_RE.pattern + r"|\\.|%")
        out: list[str] = []
        i = 0
        n = len(s)
        while i < n:
            m = token_re.search(s, i)
            if m is None:
                out.append(s[i:])
                break
            out.append(s[i : m.start()])
            tok = m.group(0)
            if tok == "%":
                nl = re.search(r"[\r\n\v]+", s[m.end() :])
                if nl is None:
                    raise LatexSyntaxError(r"百分号请写成 \%，单独的 % 会注释掉后面的内容")
                i = m.end() + nl.end()
            elif m.group(1) is not None:
                grp = extract_group(s, m.end())
                if grp is not None and grp[1] > 0 and s[grp[1] - 1] == "}":
                    out.append(s[m.start() : grp[1]])
                    i = grp[1]
                else:
                    out.append(tok)
                    i = m.end()
            else:
                out.append(tok)
                i = m.end()
        return "".join(out)

    @staticmethod
    def _parse_column_spec(spec: str, depth: int = 0) -> str:
        """Reduce an `array` column format to the `l`, `c`, `r` and `|` latex2mathml knows; it would write
        anything else into the first cell. Spacing and column widths have no counterpart in a Word matrix."""
        out: list[str] = []
        size = i = 0
        while i < len(spec):
            ch = spec[i]
            i += 1
            if ch.isspace() or ch == "□":  # the preview fills an empty `{}` with a placeholder
                continue
            args: list[str] = []
            for _ in range(_COLUMN_SPEC_ARGS.get(ch, 0)):
                rest = re.compile(r"\s*([^\s{}])").match(spec, i)  # `*3c` is as valid as `*{3}{c}`
                grp = (rest.group(1), rest.end()) if rest else extract_group(spec, i)
                if grp is None:
                    raise LatexSyntaxError(f"数组列格式无效，{ch} 后面缺少花括号参数")
                args.append(grp[0])
                i = grp[1]
            if ch in "lcr|":
                cols = ch
            elif ch in "pmb":
                cols = "l"
            elif ch in "wW" and args[0].strip() in ("l", "c", "r"):
                cols = args[0].strip()
            elif ch in "@!><" and not _COLUMN_SPACING_RE.sub("", args[0]):
                cols = ""
            elif ch in "@!><":
                raise LatexSyntaxError(f"数组列格式 {ch}{{...}} 中的内容无法插入 Word，请直接写在单元格里")
            elif ch == "*" and depth < _MACRO_NESTING_LIMIT and re.fullmatch(r"\s*[0-9]{1,4}\s*", args[0]):
                cols = OMMLEngine._parse_column_spec(args[1], depth + 1)
                size += len(cols) * int(args[0])
                cols = cols * int(args[0]) if size <= _COLUMN_LIMIT else cols
            else:
                raise LatexSyntaxError(f"数组列格式无效，不支持 {ch}，请使用 l、c、r 和 |")
            if ch != "*":
                size += len(cols)
            if size > _COLUMN_LIMIT:
                raise LatexSyntaxError(f"数组列数过多，最多 {_COLUMN_LIMIT} 列")
            out.append(cols)
        return "".join(out)

    @staticmethod
    def _map_environments(s: str) -> str:
        env_re = re.compile(
            r"\\(begin|end)\s*\{([^{}]*)\}(\s*(?:\[[^\[\]]*\])?\s*(?:\{\s*(?:[0-9]+\s*)?\})?)"
        )
        # Offsets of every `\end{name}` and of every row or column mark, so that no lookup rescans the formula
        ends: Dict[str, list[int]] = {}
        for m in env_re.finditer(s):
            if m.group(1) == "end":
                ends.setdefault(m.group(2).strip(), []).append(m.start())
        marks = [m.start() for m in re.finditer(rf"{ROW_BREAK}|(?<!\\)&", s)]

        def _next(offsets: list[int], pos: int) -> int:
            i = bisect_left(offsets, pos)
            return offsets[i] if i < len(offsets) else len(s)

        def _map(m: re.Match) -> str:
            kind, name = m.group(1), m.group(2).strip()
            pair = _ENVIRONMENTS.get(name)
            if pair is None:
                if not name or name == "□":
                    raise LatexSyntaxError(_L2M_ERROR_MESSAGES["MissingEndError"])
                mark = _next(marks, m.end())
                if kind == "end" or mark == len(s) or _next(ends.get(name, []), m.end()) < mark:
                    # Single-line content survives as is; only rows and columns need a known environment
                    return m.group(0)
                close = difflib.get_close_matches(name, _ENVIRONMENTS, n=1)
                raise LatexSyntaxError(f"未知环境 {name}" + (f"，是否指 {close[0]}？" if close else ""))
            args = m.group(3)
            if kind == "end":
                return pair[1] + args
            if name in _ENV_VERTICAL_POS_ARG:
                args = re.sub(r"^\s*\[[^\[\]]*\]", "", args)
            if name in _ENV_COLUMN_COUNT_ARG:
                args = re.sub(r"^\s*\{\s*\d*\s*\}", "", args)
            if pair[0] == rf"\begin{{{name}}}" and name.endswith("*"):
                return pair[0] + args
            # `{}` is an empty column spec: keeps latex2mathml from reading a leading `[a]` cell as one
            return pair[0] + ("{}" if pair[0].endswith(("matrix}", "align*}", "cases}")) else "") + args

        out: list[str] = []
        pos = 0
        for m in env_re.finditer(s):
            out.append(s[pos : m.start()])
            pos = m.end()
            if m.group(1) == "begin" and m.group(2).strip() == "array":
                # The column format may hold nested braces, which `env_re` cannot match
                pos = re.compile(r"\s*(?:\[[^\[\]]*\])?").match(s, m.start(3)).end()
                spec = extract_group(s, pos)
                out.append(r"\begin{array}")
                if spec is not None:
                    pos = spec[1]
                    if s[pos - 1] != "}":
                        raise LatexSyntaxError("数组列格式缺少右花括号")
                    out.append(f"{{{OMMLEngine._parse_column_spec(spec[0])}}}")
            else:
                out.append(_map(m))
        out.append(s[pos:])
        return "".join(out)

    @staticmethod
    def _extract_upright(s: str, tokens: list[str]) -> str:
        """Capture \\operatorname{...} and simple \\mathrm{...} blocks so upright operator names (arg max, rank,
        tr, Var) and single-letter \\mathrm{d}, \\mathrm{e}, \\mathrm{i} keep explicit upright styling in OMML."""
        out: list[str] = []
        i = 0
        for m in re.finditer(r"\\(operatorname\*?|mathrm)(?![A-Za-z])", s):
            grp = extract_group(s, m.end())
            if m.start() < i or grp is None:
                continue
            out.append(s[i : m.start()])
            i = grp[1]
            literal = grp[0].strip() if m.group(1) != "mathrm" else grp[0]
            if m.group(1) != "mathrm":
                literal = re.sub(r"\\[,:;!]\s*|\\\s+|~", "\u2009", literal)
            if literal.strip() and not re.search(rf"[\\_^{{}}&{ROW_BREAK}]", literal):
                tokens.append(literal if m.group(1) != "mathrm" else re.sub(r"[\s~]", "\u00a0", literal))
                upright = rf"\text{{{_UPRIGHT_PREFIX}{len(tokens) - 1}E}}"
            else:
                upright = rf"\mathrm{{{OMMLEngine._extract_upright(grp[0], tokens)}}}"
            # \mathop carries the starred form's "limits below in display style" to _postprocess_mathml
            out.append(rf"\mathop{{{upright}}}" if m.group(1).endswith("*") else upright)
        out.append(s[i:])
        return "".join(out)

    @staticmethod
    def normalize_latex(
        latex: str,
        macros: Dict[str, str] | None = None,
        tag_explicit_dfrac: bool = False,
    ) -> tuple[str, list[str]]:
        """Normalize LaTeX dialects before feeding into latex2mathml.
        Returns (normalized_latex, upright_tokens_table)."""
        cleaned_in = re.sub(rf"[\u200b\u200a\u2060-\u2064\ufeff{ROW_BREAK}]", "", latex)
        s = OMMLEngine.strip_delimiters(cleaned_in)
        s = OMMLEngine.expand_macros(s, macros)
        if len(s) > _FORMULA_LENGTH_LIMIT:
            raise LatexSyntaxError(f"公式过长（展开宏后超过 {_FORMULA_LENGTH_LIMIT} 个字符），请拆分后再插入")

        # Strip comments before extracting literal text so an unclosed `\text{` in a comment is discarded
        s = OMMLEngine._strip_comments(s)
        upright_tokens: list[str] = []
        s = OMMLEngine._extract_text(s, upright_tokens)

        # Hide `\\` (with its optional `[4pt]` spacing) so `a\\text` is never misread as `\text`
        s = _substitute_commands(s, {r"\\": ROW_BREAK})
        s = re.sub(
            rf"{ROW_BREAK}\*?\s*\[\s*[+-]?(?:\d+\.?\d*|\.\d+)\s*(?:pt|em|ex|mm|cm|in|pc|bp|mu|dd|cc|sp)\s*\]", ROW_BREAK, s
        )
        # latex2mathml would expand definitions itself, without any limit (`\def\a#1{\a{#1#1}}` eats all memory)
        definition = _MACRO_DEFINITION_RE.search(s)
        if definition:
            raise LatexSyntaxError(f"公式内不能定义宏（{definition.group(0)}），请在设置的宏页面中添加")
        s = re.sub(r"\\label(?![A-Za-z])\s*(?:\{[^{}]*\})?|\\(?:nonumber|notag)(?![A-Za-z])", "", s)

        s = OMMLEngine._expand_stem_domain_macros(s)
        s = OMMLEngine._extract_text(s, upright_tokens)  # \text emitted by \ce / \SI
        s = OMMLEngine._map_environments(s)

        # Rewrite \not=, \not\equiv, \not\in, etc. into single Unicode negated glyphs (zero <m:phant>!)
        for pat, rep in _NOT_NEGATION_REWRITES:
            s = re.sub(pat, rep, s)

        # Heal dangling or unmatched \left / \right modifiers
        s = OMMLEngine._heal_left_right_delimiters(s)

        # Strip math style switches (\displaystyle, \textstyle, \scriptstyle, \scriptscriptstyle)
        # so latex2mathml does not emit <mstyle scriptlevel="0"> (which breaks script scaling in MML2OMML)
        s = re.sub(r"\\(?:display|text|script|scriptscript)style(?![A-Za-z])\s*", "", s)

        # Normalize unbraced \frac5{12}, \frac\pi8, \sqrt\frac12, etc.
        s = normalize_tex_args(s)
        if tag_explicit_dfrac:
            s = re.sub(r"\\dfrac\s*\{", "\\\\frac{\u2064", s)
        s = re.sub(r"\\dfrac(?![A-Za-z])", r"\\frac", s)

        # latex2mathml forgets \nolimits; a \mathbin atom has its scripts at the side as well
        s = re.sub(r"(\\[A-Za-z]+)\s*\\nolimits(?![A-Za-z])", r"\\mathbin{\1}", s)

        # Normalize shorthands and AMS / LaTeX symbols not natively mapped by latex2mathml
        s = _substitute_commands(s, _LATEX_CMD_FALLBACKS)
        s = OMMLEngine._extract_upright(s, upright_tokens)
        # latex2mathml drops the whole last row when its last cell is empty
        s = re.sub(r"(?<!\\)&\s*(?=\\end\s*\{)", "&{}", s)
        return s.replace(ROW_BREAK, r"\\ ").strip(), upright_tokens

    @staticmethod
    def _check_unknown_commands(mml_root: ET._Element, macros: Dict[str, str] | None) -> None:
        """latex2mathml passes unknown commands through as text; report them instead of inserting `\\foo`."""
        for el in mml_root.iter():
            txt = (el.text or "").strip()
            m = re.search(r"\\[A-Za-z]+", txt)
            if m is None or txt in _DELIM_MO_ESCAPES:
                continue
            if m.group(0) in (r"\begin", r"\end"):
                raise LatexSyntaxError(_L2M_ERROR_MESSAGES["MissingEndError"])
            if m.group(0) in (r"\SI", r"\qty", r"\unit", r"\num", r"\ce"):
                raise LatexSyntaxError(f"{m.group(0)} 缺少花括号参数")
            from wordtex.latex_catalog import build_catalog, suggest_closest_command

            suggestion = suggest_closest_command(m.group(0), build_catalog(macros))
            hint = f"，是否指 {suggestion}？" if suggestion and suggestion != m.group(0) else ""
            raise LatexSyntaxError(f"未知命令 {m.group(0)}{hint}")

    @classmethod
    def latex_to_mathml(
        cls,
        latex: str,
        macros: Dict[str, str] | None = None,
        *,
        display: bool = True,
        display_style: bool = True,
        tag_explicit_dfrac: bool = False,
        known_macros: Dict[str, str] | None = None,
    ) -> ET._Element:
        """Parse LaTeX into post-processed MathML, shared by insertion and the live preview.

        `known_macros` are macros already expanded by the caller, used only for typo suggestions.
        Raises `LatexSyntaxError` for anything that cannot be compiled."""
        norm_latex = ""
        try:
            norm_latex, upright_tokens = cls.normalize_latex(latex, macros, tag_explicit_dfrac)
            if not norm_latex:
                raise LatexSyntaxError("LaTeX 公式内容为空")
            # Control symbols latex2mathml would split into a lone backslash plus the character
            bad = re.search(r"\\[^A-Za-z\s\\\[\]{}!,:>;|_%#$&]", re.sub(r"\\\\", "", norm_latex))
            if bad:
                raise LatexSyntaxError(f"未知命令 {bad.group(0)}")
            mml_str = l2m.convert(norm_latex, display="block" if display else "inline")
            mml_root = ET.fromstring(mml_str.encode("utf-8"))
            cls._check_unknown_commands(mml_root, macros or known_macros)
            cls._postprocess_mathml(mml_root, upright_tokens, display_style=display_style)
            return mml_root
        except LatexSyntaxError:
            raise
        except RecursionError as exc:
            raise LatexSyntaxError(_MSG_TOO_DEEP) from exc
        except ET.XMLSyntaxError as exc:
            if "depth" in str(exc):
                raise LatexSyntaxError(_MSG_TOO_DEEP) from exc
            stray_amp = re.search(r"(?<!\\)&", norm_latex)
            raise LatexSyntaxError(_MSG_STRAY_AMP if stray_amp else _MSG_INCOMPLETE) from exc
        except Exception as exc:
            raise LatexSyntaxError(_L2M_ERROR_MESSAGES.get(type(exc).__name__, _MSG_INCOMPLETE)) from exc

    @staticmethod
    def _fences_to_mfenced(mml_root: ET._Element) -> None:
        """Rewrite rows enclosed by stretchy delimiters (`\\left. ... \\right|`, `\\bigl\\langle ... \\bigr\\rangle`)
        into `<mfenced>`. MML2OMML.XSL only recognizes a few bracket characters on plain rows: it drops the
        content or the stretching when one side is empty, and treats inner operators as separators."""

        def _is_fence(el: ET._Element, form: str, chars: str) -> bool:
            return (
                ET.QName(el).localname == "mo"
                and el.get("fence") == "true"
                and el.get("stretchy") == "true"
                and (el.get("form") == form or (not el.get("form") and (el.text or "").strip() in chars.split()))
            )

        for row in list(mml_root.iter()):
            if ET.QName(row).localname not in ("mrow", "mtd", "mstyle", "msqrt", "menclose") or len(row) < 2:
                continue
            kids = list(row)
            if not (
                _is_fence(kids[0], "prefix", "( [ { | ‖ ⟨ ⌊ ⌈ ⟦ ⟮ ⌜ ⌞")
                and _is_fence(kids[-1], "postfix", ") ] } | ‖ ⟩ ⌋ ⌉ ⟧ ⟯ ⌝ ⌟")
            ):
                continue
            inner = kids[1:-1]
            middles = [
                k for k in inner
                if ET.QName(k).localname == "mo" and k.get("fence") == "true" and k.get("lspace") == "0.05em"
            ]
            seps = {(k.text or "").strip() for k in middles}
            fenced = ET.Element(f"{{{MML_NS}}}mfenced")
            fenced.set("open", (kids[0].text or "").strip())
            fenced.set("close", (kids[-1].text or "").strip())
            fenced.set("separators", seps.pop() if len(seps) == 1 else "")
            part = ET.SubElement(fenced, f"{{{MML_NS}}}mrow")
            for k in inner:
                if k in middles and fenced.get("separators"):
                    part = ET.SubElement(fenced, f"{{{MML_NS}}}mrow")
                else:
                    part.append(k)
            row.remove(kids[0])
            row.remove(kids[-1])
            for k in list(row):
                row.remove(k)
            row.append(fenced)

    @staticmethod
    def _shield_false_fences(mml_root: ET._Element) -> None:
        """Pad rows such as `|a||b|`, `|a|^2|b|^2`, `(a)+(b)` or `((a` with empty rows. MML2OMML.XSL takes their
        first and last characters for one pair of brackets and then drops or misplaces what lies between."""
        openers, closers = "([{<⌊⌈⟦]|‖", ")]}>⌋⌉⟧[|‖"
        scripts = {"msub", "msup", "msubsup", "munder", "mover", "munderover"}

        def _mo(el: ET._Element) -> str:
            if ET.QName(el).localname == "mrow" and len(el) == 1:
                el = el[0]
            return (el.text or "").strip() if ET.QName(el).localname == "mo" else ""

        def _fence(el: ET._Element) -> str:
            return _mo(el[0]) if ET.QName(el).localname in scripts and len(el) else _mo(el)

        for row in list(mml_root.iter(f"{{{MML_NS}}}mrow")):
            if len(row) < 2:
                continue
            first, last = _mo(row[0]), _fence(row[-1])
            opens = len(first) == 1 and first in openers
            closes = len(last) == 1 and last in closers
            if not opens and not closes:
                continue
            opening = first if opens else openers[closers.index(last)]
            closing = closers[openers.index(opening)]
            inner = [_fence(k) for k in row[1:-1]]
            if opens and last == closing:
                depth = 1
                for ch in inner:
                    if depth and ch in (opening, closing):
                        depth = 0 if opening == closing else depth + (1 if ch == opening else -1)
                genuine = depth == 1
            else:  # one-sided: the stylesheet would also swallow an operator on the other end as a bracket
                genuine = not (last if opens else first) and opening not in inner and closing not in inner
            if not genuine:
                row.insert(0, ET.Element(f"{{{MML_NS}}}mrow"))
                ET.SubElement(row, f"{{{MML_NS}}}mrow")

    @staticmethod
    def _stand_in_unknown_narys(mml_root: ET._Element) -> Dict[int, str]:
        """MML2OMML.XSL has no ⨁, ⨄ and ⨆ in its list of n-ary operators and writes them as plain letters with
        scripts. Swap them for listed operators the formula does not use; returns the table that swaps back."""
        text = "".join(mml_root.itertext())
        # Rare integral signs from the stylesheet's list
        spare = [ch for ch in "\u2a17\u2a18\u2a19\u2a1a\u2a1b\u2a1c" if ch not in text]
        table = {ord(ch): alt for ch, alt in zip("⨁⨄⨆", spare) if ch in text}
        for el in mml_root.iter(f"{{{MML_NS}}}mo") if table else ():
            el.text = (el.text or "").translate(table)
        return {ord(alt): chr(code) for code, alt in table.items()}

    @staticmethod
    def _chunk_long_rows(mml_root: ET._Element) -> None:
        """Split long rows into nested `<mrow>` chunks before MML2OMML.XSL, whose templates rescan all siblings
        for every token (1000 terms took ~9 s). Chunks are padded with empty rows so the stylesheet never
        mistakes one for a fenced group or fraction, and never separate an n-ary operator from its operand."""
        openers, closers = "([{<⌊⌈⟦]|‖", ")]}>⌋⌉⟧[|‖"
        scripts = {"msub", "msup", "msubsup", "munder", "mover", "munderover"}
        tokens = {"mi", "mn", "mo", "ms", "mtext"}

        def _mo(el: ET._Element) -> str:
            return (el.text or "").strip() if ET.QName(el).localname == "mo" else ""

        for row in list(mml_root.iter()):
            if ET.QName(row).localname not in ("mrow", "mtd", "msqrt", "menclose") or len(row) <= _XSLT_ROW_LIMIT:
                continue
            kids = list(row)
            # Same rule as the stylesheet's FFenced template: keep the outer fence visible to it
            first, last = _mo(kids[0]), _mo(kids[-1])
            first = first if first and first in openers else ""
            last = last if last and last in closers else ""
            direct = {_mo(k) for k in kids}
            if ET.QName(row).localname == "mrow" and (
                (first and last and closers[openers.index(first)] == last)
                or (first and not last and closers[openers.index(first)] not in direct)
                or (last and not first and openers[closers.index(last)] not in direct)
            ):
                kids = kids[1 if first else 0 : -1 if last else None]
            start = 0
            in_operand = False
            for pos in range(1, len(kids) + 1):
                prev = kids[pos - 1]
                prev_ln = ET.QName(prev).localname
                nxt_ln = ET.QName(kids[pos]).localname if pos < len(kids) else ""
                # The stylesheet pulls the whole token run after an n-ary operator into its <m:e>
                if prev_ln == "mstyle" or (prev_ln in scripts and len(prev) and _mo(prev[0])):
                    in_operand = True
                elif not (in_operand and prev_ln in tokens and nxt_ln in tokens):
                    in_operand = False
                size = pos - start
                if pos < len(kids) and (
                    size < _XSLT_ROW_LIMIT // 2 or (in_operand and size < _XSLT_ROW_LIMIT * 4)
                ):
                    continue
                chunk = ET.Element(f"{{{MML_NS}}}mrow")
                row.insert(row.index(kids[start]), chunk)
                ET.SubElement(chunk, f"{{{MML_NS}}}mrow")
                ET.SubElement(chunk, f"{{{MML_NS}}}mrow")
                for k in kids[start:pos]:
                    chunk.append(k)
                ET.SubElement(chunk, f"{{{MML_NS}}}mrow")
                start = pos

    @staticmethod
    def _postprocess_mathml(
        mml_root: ET._Element,
        upright_tokens: list[str],
        display_style: bool = True,
    ) -> None:
        """Fix MathML quirks so Office's MML2OMML.XSL produces textbook-grade OMML:
        1. Remove empty <mo/> placeholders emitted by latex2mathml for \\operatorname.
        2. Wrap matrix brackets (<mo>[</mo><mtable>...</mtable><mo>]</mo>) and binomial fences in <mrow>
           so brackets stretch vertically even when surrounded by siblings.
        3. Restore upright sentinel <mtext> tokens (\\mathrm, \\operatorname).
        4. Fix latex2mathml symbol tags (\\sim -> U+223C <mo>, \\leqslant/\\geqslant -> <mo>).
        5. Normalize <mover>/<munder> bars and accents so MML2OMML.XSL emits <m:bar> and <m:acc>
           instead of giant misplaced <m:limUpp> arrows/tildes/hats.
        6. Promote movable-limit operators (\\lim, \\max, \\min, \\sup, \\inf, \\argmax) to <munder>/<munderover>
           in display style, and ensure multi-letter operator names stay upright roman.
        """
        # `\mathrel{=}`, `\mathbin{+}`, `\mathop{\arg\max}`: latex2mathml nests the content inside a token element,
        # whose children every converter ignores. Innermost first, so nested wrappers collapse too
        for el in reversed(list(mml_root.iter(f"{{{MML_NS}}}mo", f"{{{MML_NS}}}mi"))):
            if len(el) == 0:
                continue
            # Only \mathop comes without spacing attributes; its limits move below in display style
            is_mathop = ET.QName(el).localname == "mo" and not el.attrib
            el.tag = f"{{{MML_NS}}}mrow"
            el.attrib.clear()
            core = el
            while ET.QName(core).localname == "mrow" and len(core) == 1:
                core = core[0]
            core.set("movablelimits", "true" if is_mathop else "false")
            if core is not el:
                core.tail = None
                el.getparent().replace(el, core)

        # Scripts on `\binom`, bracketed matrices and `\pmod`: latex2mathml spreads the brackets over the script
        # element as extra children, so the script lands on the bracket and the rest is lost
        arity = {"msub": 2, "msup": 2, "msubsup": 3, "munder": 2, "mover": 2, "munderover": 3, "mroot": 2}
        for el in list(mml_root.iter()):
            want = arity.get(ET.QName(el).localname, 0)
            if not want or len(el) <= want:
                continue
            i = 0
            while len(el) > want and i + 2 < len(el):
                if [ET.QName(k).localname for k in el[i : i + 3]] in (["mo", "mtable", "mo"], ["mo", "mfrac", "mo"]):
                    group = ET.Element(f"{{{MML_NS}}}mrow")
                    group.extend(el[i : i + 3])
                    el.insert(i, group)
                i += 1
            if len(el) > want:
                group = ET.Element(f"{{{MML_NS}}}mrow")
                group.extend(el[: len(el) - want + 1])
                el.insert(0, group)

        # 0. Remove non-fence empty <mo/> artifacts (NEVER remove <mo fence="true" form="postfix"/> from \right.!)
        #    and convert <mspace width="..."/> into preserved Unicode math spaces
        for parent in list(mml_root.iter()):
            for ch in list(parent):
                lname = ET.QName(ch).localname
                if lname == "mo":
                    raw_mo = (ch.text or "").strip()
                    if raw_mo in _DELIM_MO_ESCAPES:
                        ch.text = _DELIM_MO_ESCAPES[raw_mo]
                        raw_mo = ch.text
                    is_null_fence = (
                        ch.get("fence") == "true"
                        or ch.get("stretchy") == "true"
                        or ch.get("form") in ("prefix", "postfix")
                    )
                    if len(ch) == 0 and not raw_mo and not is_null_fence:
                        parent.remove(ch)
                elif lname == "mspace":
                    w_str = (ch.get("width") or "").strip().lower()
                    m_em = re.match(r"^([+-]?[0-9]*\.?[0-9]+)em$", w_str)
                    if m_em:
                        em_val = float(m_em.group(1))
                        if em_val <= 0:
                            parent.remove(ch)
                        else:
                            ch.attrib.clear()
                            ch.tag = f"{{{MML_NS}}}mtext"
                            ch.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                            if em_val >= 1.8:
                                ch.text = "\u2003\u2003"
                            elif em_val >= 0.8:
                                ch.text = "\u2003"
                            elif em_val >= 0.24:
                                ch.text = "\u2005"
                            else:
                                ch.text = "\u2009"

        # Remap variant codepoints to canonical OpenType Math codepoints present in Latin Modern Math
        for el in mml_root.iter():
            if el.text:
                el.text = el.text.translate(_CANONICAL_MATH_CODEPOINT_MAP)

        open_brackets = {"[", "(", "{", "|", "‖", "\u2016", "\u2308", "\u230a", "\u27e8"}
        close_brackets = {"]", ")", "}", "|", "‖", "\u2016", "\u2309", "\u230b", "\u27e9"}

        def _is_stretchy_core(el: ET._Element) -> bool:
            lname = ET.QName(el).localname
            if lname == "mtable":
                return True
            if lname == "mfrac" and el.get("linethickness") == "0":
                return True
            return False

        # 1. Group matrix & binomial delimiters into dedicated <mrow>
        for parent in list(mml_root.iter()):
            if ET.QName(parent).localname not in ("math", "mrow", "mtd", "mstyle", "msqrt", "mpadded", "menclose"):
                continue
            children = list(parent)
            if len(children) <= 3:
                if (
                    len(children) == 3
                    and ET.QName(children[0]).localname == "mo"
                    and _is_stretchy_core(children[1])
                    and ET.QName(children[2]).localname == "mo"
                ):
                    children[0].set("stretchy", "true")
                    children[0].set("fence", "true")
                    children[2].set("stretchy", "true")
                    children[2].set("fence", "true")
                continue

            i = 0
            while i <= len(children) - 3:
                c0, c1, c2 = children[i], children[i + 1], children[i + 2]
                if (
                    ET.QName(c0).localname == "mo"
                    and _is_stretchy_core(c1)
                    and ET.QName(c2).localname == "mo"
                    and (c0.text or "").strip() in open_brackets
                    and (c2.text or "").strip() in close_brackets
                ):
                    idx = parent.index(c0)
                    mrow = ET.Element(f"{{{MML_NS}}}mrow")
                    c0.set("stretchy", "true")
                    c0.set("fence", "true")
                    c2.set("stretchy", "true")
                    c2.set("fence", "true")
                    parent.remove(c0)
                    parent.remove(c1)
                    parent.remove(c2)
                    mrow.append(c0)
                    mrow.append(c1)
                    mrow.append(c2)
                    parent.insert(idx, mrow)
                    children = list(parent)
                i += 1

        # 1b. Group matched stretchy `\left ... \right` pairs into dedicated <mrow> when surrounded by siblings
        for parent in list(mml_root.iter()):
            if ET.QName(parent).localname not in ("math", "mrow", "mtd", "mstyle", "msqrt", "mpadded", "menclose"):
                continue
            changed = True
            while changed:
                changed = False
                children = list(parent)
                if len(children) <= 3:
                    break
                open_stack: list[int] = []
                for idx_c, ch in enumerate(children):
                    if ET.QName(ch).localname != "mo":
                        continue
                    txt_c = (ch.text or "").strip()
                    is_stretchy = ch.get("stretchy") == "true" or ch.get("fence") == "true"
                    form_c = ch.get("form") or ""
                    if (not is_stretchy and not form_c) or ch.get("lspace") == "0.05em":  # \middle stays inside
                        continue
                    is_open = form_c == "prefix" or (not form_c and txt_c in open_brackets and txt_c not in ("|", "‖", "\u2016"))
                    is_close = form_c == "postfix" or (not form_c and txt_c in close_brackets and txt_c not in ("|", "‖", "\u2016"))
                    if not form_c and txt_c in ("|", "‖", "\u2016") and is_stretchy:
                        if open_stack and (children[open_stack[-1]].text or "").strip() == txt_c:
                            is_close = True
                        else:
                            is_open = True

                    if is_open and not is_close:
                        open_stack.append(idx_c)
                    elif is_close and open_stack:
                        start_i = open_stack.pop()
                        if start_i == 0 and idx_c == len(children) - 1:
                            continue
                        slice_nodes = children[start_i : idx_c + 1]
                        mrow = ET.Element(f"{{{MML_NS}}}mrow")
                        slice_nodes[0].set("stretchy", "true")
                        slice_nodes[0].set("fence", "true")
                        slice_nodes[-1].set("stretchy", "true")
                        slice_nodes[-1].set("fence", "true")
                        for sn in slice_nodes:
                            parent.remove(sn)
                            mrow.append(sn)
                        parent.insert(start_i, mrow)
                        changed = True
                        break

        # 1c. Simplify <munderover> with empty <mpadded/> child (from \xrightarrow / \xleftarrow)
        #     and unwrap <mpadded> -> <mrow> so MML2OMML.XSL never emits <m:phant> anywhere!
        for el in list(mml_root.iter(f"{{{MML_NS}}}munderover")):
            if len(el) == 3:
                low_empty = ET.QName(el[1]).localname == "mpadded" and not "".join(el[1].itertext()).strip()
                upp_empty = ET.QName(el[2]).localname == "mpadded" and not "".join(el[2].itertext()).strip()
                if low_empty and not upp_empty:
                    el.remove(el[1])
                    el.tag = f"{{{MML_NS}}}mover"
                elif upp_empty and not low_empty:
                    el.remove(el[2])
                    el.tag = f"{{{MML_NS}}}munder"

        for mp in list(mml_root.iter(f"{{{MML_NS}}}mpadded")):
            mp.attrib.clear()
            mp.tag = f"{{{MML_NS}}}mrow"

        # 2. Restore \mathrm / \operatorname tokens inside <mtext>
        for el in mml_root.iter(f"{{{MML_NS}}}mtext"):
            txt = el.text or ""
            m = re.fullmatch(rf"{_UPRIGHT_PREFIX}(\d+)E", txt)
            if m:
                idx = int(m.group(1))
                if 0 <= idx < len(upright_tokens):
                    el.text = upright_tokens[idx]

        # 3. Fix latex2mathml symbol misclassifications (<mi>~</mi> for \sim, <mi>⩽/⩾</mi>)
        for parent in mml_root.iter():
            parent_local = ET.QName(parent).localname
            children = list(parent)
            for idx, ch in enumerate(children):
                if ET.QName(ch).localname != "mi":
                    continue
                t = (ch.text or "").strip()
                if t == "~" and not (parent_local == "mover" and idx == 1):
                    ch.tag = f"{{{MML_NS}}}mo"
                    ch.text = "\u223c"  # Unicode TILDE OPERATOR (∼)
                elif t in ("\u2a7d", "\u2a7e", "\u2a0c") or t in _SIDE_LIMIT_NARY_CHARS:
                    ch.tag = f"{{{MML_NS}}}mo"

        # 3b. Promote bare limit-less n-ary operators (\int f(x)\,dx, \sum x_i) into <msubsup><mo>...</mo><none/><none/></msubsup>
        #     so MML2OMML.XSL emits a genuine <m:nary> structure instead of a small inline text run.
        script_like_parents = {"msub", "msup", "msubsup", "munder", "mover", "munderover"}
        for parent in list(mml_root.iter()):
            p_local = ET.QName(parent).localname
            for idx, ch in enumerate(list(parent)):
                if ET.QName(ch).localname != "mo":
                    continue
                if p_local in script_like_parents and idx == 0:
                    continue
                op_ch = (ch.text or "").strip()
                if op_ch in _NARY_CHARS:
                    cur_pos = list(parent).index(ch)
                    parent.remove(ch)
                    msubsup = ET.Element(f"{{{MML_NS}}}msubsup")
                    msubsup.append(ch)
                    ET.SubElement(msubsup, f"{{{MML_NS}}}none")
                    ET.SubElement(msubsup, f"{{{MML_NS}}}none")
                    parent.insert(cur_pos, msubsup)
                    if p_local in script_like_parents:
                        # Alone in a row, or the stylesheet takes the superscript of `x_\sum^2` for its operand
                        row = ET.Element(f"{{{MML_NS}}}mrow")
                        parent.replace(msubsup, row)
                        row.append(msubsup)

        # 4. Normalize <mover> / <munder> bars and accents for MML2OMML.XSL
        for el in mml_root.iter():
            lname = ET.QName(el).localname
            if lname == "mover" and len(el) == 2 and ET.QName(el[1]).localname == "mo":
                op_txt = (el[1].text or "").strip()
                if op_txt in ("\u00af", "\u0304", "\u0305", "\u2015"):
                    # Force MML2OMML FIsBar=1 -> <m:bar><m:barPr><m:pos m:val="top"/></m:barPr>
                    el.attrib.pop("accent", None)
                    el[1].attrib.pop("accent", None)
                    el[1].text = "\u00af"
                elif op_txt in _ACCENT_MO_MAP:
                    # Force MML2OMML FIsAcc=1 -> <m:acc>
                    el[1].text = _ACCENT_MO_MAP[op_txt]
                    el.set("accent", "true")
                    el[1].set("accent", "true")
            elif lname == "munder" and len(el) == 2 and ET.QName(el[1]).localname == "mo":
                op_txt = (el[1].text or "").strip()
                if op_txt in ("_", "\u0332", "\u00af", "\u0305", "\u2015"):
                    # Force MML2OMML FIsBar=1 -> <m:bar><m:barPr><m:pos m:val="bot"/></m:barPr>
                    el.attrib.pop("accent", None)
                    el.attrib.pop("accentunder", None)
                    el[1].attrib.pop("accent", None)
                    el[1].text = "_"

        # 5. Promote movable-limit operators (<msub>lim -> <munder>lim) in display style
        if display_style:
            for el in mml_root.iter():
                lname = ET.QName(el).localname
                if lname in ("msub", "msup", "msubsup") and len(el) >= 2:
                    base_txt = "".join(el[0].itertext()).strip()
                    norm_base = re.sub(r"[\s\u2006\u2009]+", " ", base_txt)
                    movable = el[0].get("movablelimits")
                    if movable != "false" and (
                        (norm_base in _MOVABLE_LIMIT_OPS and lname != "msup")
                        or norm_base in _SIDE_LIMIT_NARY_CHARS
                        or norm_base in ("∑", "∏")
                        or movable == "true"
                    ):
                        stacked = {"msub": "munder", "msup": "mover", "msubsup": "munderover"}[lname]
                        el.tag = f"{{{MML_NS}}}{stacked}"

        # 6. Ensure multi-letter alphabetic operators (<mo>sin</mo>, <mo>lim</mo>) stay upright
        for el in mml_root.iter(f"{{{MML_NS}}}mo"):
            txt = (el.text or "").strip()
            if len(txt) >= 2 and re.fullmatch(r"[A-Za-z]+(?:[\u2006\u2009\s][A-Za-z]+)*", txt):
                el.tag = f"{{{MML_NS}}}mi"
                el.set("mathvariant", "normal")

        # 7. Insert Knuth thin operator space (\u2009) after named functions/operators (\sin x, \ln x, \argmax_\theta L)
        non_space_followers = {"(", "[", "{", "|", "‖", "\u2016", ")", "]", "}", ",", ";", ":", ".", "!", "?", "=", "+", "-", "<", ">", "\u2264", "\u2265", "\u2a7d", "\u2a7e"}

        def _is_named_func_node(node: ET._Element) -> bool:
            ln = ET.QName(node).localname
            target = node[0] if (ln in ("msub", "msup", "msubsup", "munder", "mover", "munderover") and len(node) >= 2) else node
            t_ln = ET.QName(target).localname
            if t_ln in ("mi", "mtext", "mo"):
                norm = re.sub(r"[\s\u2006\u2009]+", " ", "".join(target.itertext()).strip())
                return norm in _NAMED_FUNC_OPS
            return False

        for parent in list(mml_root.iter()):
            if ET.QName(parent).localname not in ("math", "mrow", "mtd", "mstyle", "msqrt", "mpadded", "menclose"):
                continue
            children = list(parent)
            if len(children) < 2:
                continue
            idx = 0
            while idx < len(children) - 1:
                cur_el = children[idx]
                nxt_el = children[idx + 1]
                if _is_named_func_node(cur_el):
                    nxt_ln = ET.QName(nxt_el).localname
                    nxt_txt = "".join(nxt_el.itertext()).strip()
                    first_ch = nxt_txt[0] if nxt_txt else ""
                    if (
                        nxt_ln != "mtext"
                        and first_ch
                        and first_ch not in non_space_followers
                        and not first_ch.isspace()
                    ):
                        sp = ET.Element(f"{{{MML_NS}}}mtext")
                        sp.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                        sp.text = "\u2009"
                        parent.insert(idx + 1, sp)
                        children = list(parent)
                        idx += 1
                idx += 1

    @staticmethod
    def _apply_wrpr_style(
        wrpr: ET._Element,
        math_font: str,
        half_pt_val: Optional[str],
        include_east_asia: bool = True,
        italic: bool = False,
    ) -> None:
        """Populate `<w:rPr>` with `<w:rFonts>`, optional `<w:i/>`, and `<w:sz>`/`<w:szCs>` in ECMA-376 order."""
        if math_font:
            rfonts = wrpr.find(f"{{{W_NS}}}rFonts")
            if rfonts is None:
                rfonts = ET.Element(f"{{{W_NS}}}rFonts", nsmap={"w": W_NS})
                wrpr.insert(0, rfonts)
            rfonts.set(f"{{{W_NS}}}ascii", math_font)
            rfonts.set(f"{{{W_NS}}}hAnsi", math_font)
            rfonts.set(f"{{{W_NS}}}cs", math_font)
            if include_east_asia:
                rfonts.set(f"{{{W_NS}}}eastAsia", math_font)

        if italic and wrpr.find(f"{{{W_NS}}}i") is None:
            rfonts_el = wrpr.find(f"{{{W_NS}}}rFonts")
            ins_idx = (list(wrpr).index(rfonts_el) + 1) if rfonts_el is not None else 0
            wrpr.insert(ins_idx, ET.Element(f"{{{W_NS}}}i", nsmap={"w": W_NS}))

        if half_pt_val is not None:
            sz = wrpr.find(f"{{{W_NS}}}sz")
            if sz is None:
                sz = ET.SubElement(wrpr, f"{{{W_NS}}}sz", nsmap={"w": W_NS})
            sz.set(f"{{{W_NS}}}val", half_pt_val)

            sz_cs = wrpr.find(f"{{{W_NS}}}szCs")
            if sz_cs is None:
                sz_cs = ET.SubElement(wrpr, f"{{{W_NS}}}szCs", nsmap={"w": W_NS})
            sz_cs.set(f"{{{W_NS}}}val", half_pt_val)

    @staticmethod
    def _is_invisible_height_strut_eqarr(node: Optional[ET._Element]) -> bool:
        """Return True iff `node` is a zero-width `<m:eqArr>` height strut containing only `U+2061` runs."""
        if node is None or ET.QName(node).localname != "eqArr":
            return False
        e_children = node.findall(f"{{{M_NS}}}e")
        if len(e_children) < 2:
            return False
        for e_ch in e_children:
            txt = "".join(e_ch.itertext())
            if not txt or txt.replace("\u2061", "") != "":
                return False
        return True

    @staticmethod
    def _make_invisible_display_height_strut(rows: int = 3) -> ET._Element:
        """Build a zero-width, zero-phantom `<m:eqArr>` of `U+2061` rows so inline `<m:nary>` with
        `<m:grow m:val="1"/>` exceeds Word's inline glyph threshold (`1112`) and activates the genuine
        OpenType MATH Display glyph (`integral.v1` / `summation.v1` / `product.v1`) at 1.0x stroke weight,
        while rendering ZERO marks, ZERO dotted underlines, and ZERO boxes even under `¶` ShowAll mode."""
        eq_arr = ET.Element(f"{{{M_NS}}}eqArr")
        for _ in range(max(2, rows)):
            e_row = ET.SubElement(eq_arr, f"{{{M_NS}}}e")
            e_row.append(OMMLEngine._make_invisible_operand_run())
        return eq_arr

    @staticmethod
    def inject_math_font(
        omml_root: ET._Element,
        math_font: str,
        font_size_pt: float | None = 12.0,
        scaled_nodes: Optional[Set[ET._Element]] = None,
        tall_integral_narys: Optional[Set[ET._Element]] = None,
        tall_sum_narys: Optional[Set[ET._Element]] = None,
    ) -> None:
        """Bind every OMML math run (`<m:r>`) AND every structural control property
        (`<m:*Pr>/<m:ctrlPr>`) to `math_font` and explicit `font_size_pt` (`w:sz` / `w:szCs`)."""
        if not math_font and font_size_pt is None and not tall_integral_narys and not tall_sum_narys:
            return

        base_half_pt: Optional[str] = None
        frac_half_pt: Optional[str] = None
        strut_half_pt: Optional[str] = None
        int_op_half_pt: Optional[str] = None
        sum_op_half_pt: Optional[str] = None
        if font_size_pt is not None and font_size_pt > 0:
            base_half_pt = str(max(2, int(round(font_size_pt * 2))))
            frac_half_pt = str(max(2, int(round(font_size_pt * 2 / _INLINE_FRAC_SCALE_FACTOR))))
            strut_half_pt = str(max(2, int(round(font_size_pt * 2 * _INLINE_DISPLAY_STRUT_SCALE))))
            if _INLINE_INTEGRAL_OP_SCALE != 1.0:
                int_op_half_pt = str(max(2, int(round(font_size_pt * 2 * _INLINE_INTEGRAL_OP_SCALE))))
            if _INLINE_SUM_OP_SCALE != 1.0:
                sum_op_half_pt = str(max(2, int(round(font_size_pt * 2 * _INLINE_SUM_OP_SCALE))))

        parent_map = {child: parent for parent in omml_root.iter() for child in parent}
        strut_eqarrs: Set[ET._Element] = {
            eq_el
            for eq_el in omml_root.iter(f"{{{M_NS}}}eqArr")
            if OMMLEngine._is_invisible_height_strut_eqarr(eq_el)
        }

        def _is_inside_strut(node: ET._Element) -> bool:
            if not strut_eqarrs:
                return False
            cur: Optional[ET._Element] = node
            while cur is not None:
                if cur in strut_eqarrs:
                    return True
                cur = parent_map.get(cur)
            return False

        def _half_pt_for(node: ET._Element, existing_wrpr: Optional[ET._Element] = None) -> Optional[str]:
            if _is_inside_strut(node):
                if strut_half_pt is not None:
                    return strut_half_pt
                if existing_wrpr is not None:
                    ex_sz = existing_wrpr.find(f"{{{W_NS}}}sz")
                    if ex_sz is not None and ex_sz.get(f"{{{W_NS}}}val"):
                        return ex_sz.get(f"{{{W_NS}}}val")
                return "18"
            if base_half_pt is None:
                return None
            if scaled_nodes:
                cur: Optional[ET._Element] = node
                while cur is not None:
                    if cur in scaled_nodes:
                        return frac_half_pt
                    cur = parent_map.get(cur)
            return base_half_pt

        # 1. Style every OMML run <m:r>
        for mr in omml_root.iter(f"{{{M_NS}}}r"):
            wrpr = mr.find(f"{{{W_NS}}}rPr")
            if wrpr is None:
                wrpr = ET.Element(f"{{{W_NS}}}rPr", nsmap={"w": W_NS})
                mrpr = mr.find(f"{{{M_NS}}}rPr")
                if mrpr is not None:
                    mr.insert(list(mr).index(mrpr) + 1, wrpr)
                else:
                    mr.insert(0, wrpr)

            mt = mr.find(f"{{{M_NS}}}t")
            txt = (mt.text or "") if mt is not None else ""
            has_cjk = bool(_CJK_RE.search(txt))
            run_font = math_font
            if (
                math_font
                and math_font.strip().lower() == "latin modern math"
                and any(ch in _LMM_AMS_FALLBACK_CHARS for ch in txt)
            ):
                run_font = "Cambria Math"
            # Word formats <m:nor> text by <w:b>/<w:i>, not by <m:sty>
            text_sty = mr.find(f"{{{M_NS}}}rPr[{{{M_NS}}}nor]/{{{M_NS}}}sty")
            text_style = text_sty.get(f"{{{M_NS}}}val", "") if text_sty is not None else ""
            OMMLEngine._apply_wrpr_style(
                wrpr,
                math_font=run_font,
                half_pt_val=_half_pt_for(mr, wrpr),
                include_east_asia=not has_cjk,
                italic="i" in text_style,
            )
            if "b" in text_style and wrpr.find(f"{{{W_NS}}}b") is None:
                wrpr.insert(int(wrpr.find(f"{{{W_NS}}}rFonts") is not None), ET.Element(f"{{{W_NS}}}b"))

        # 2. Style <m:ctrlPr> as the LAST child of every OMML structural <m:*Pr>
        for struct_name, pr_name in _OMML_STRUCT_PR_TAGS:
            struct_q = f"{{{M_NS}}}{struct_name}"
            pr_q = f"{{{M_NS}}}{pr_name}"
            ctrl_q = f"{{{M_NS}}}ctrlPr"
            for struct_el in omml_root.iter(struct_q):
                pr_el = struct_el.find(pr_q)
                if pr_el is None:
                    pr_el = ET.Element(pr_q)
                    struct_el.insert(0, pr_el)

                ctrl_el = pr_el.find(ctrl_q)
                if ctrl_el is not None:
                    if pr_el[-1] is not ctrl_el:
                        pr_el.remove(ctrl_el)
                        pr_el.append(ctrl_el)
                else:
                    ctrl_el = ET.SubElement(pr_el, ctrl_q)

                wrpr = ctrl_el.find(f"{{{W_NS}}}rPr")
                if wrpr is None:
                    wrpr = ET.SubElement(ctrl_el, f"{{{W_NS}}}rPr", nsmap={"w": W_NS})

                ctrl_half_pt = _half_pt_for(struct_el, wrpr)
                ctrl_inc_east_asia = True
                add_italic_ctrl = False
                if struct_name == "nary":
                    chr_el = pr_el.find(f"{{{M_NS}}}chr")
                    chr_val = chr_el.get(f"{{{M_NS}}}val", "∫") if chr_el is not None else "∫"
                    if chr_val in _INTEGRAL_CHARS:
                        ctrl_inc_east_asia = False
                        add_italic_ctrl = True
                    if tall_integral_narys and struct_el in tall_integral_narys and int_op_half_pt:
                        ctrl_half_pt = int_op_half_pt
                    elif tall_sum_narys and struct_el in tall_sum_narys and sum_op_half_pt:
                        ctrl_half_pt = sum_op_half_pt

                OMMLEngine._apply_wrpr_style(
                    wrpr,
                    math_font=math_font,
                    half_pt_val=ctrl_half_pt,
                    include_east_asia=ctrl_inc_east_asia,
                    italic=add_italic_ctrl,
                )

    @staticmethod
    def _make_invisible_operand_run() -> ET._Element:
        """Create a zero-width W3C MathML/Unicode mathematical invisible operator (`U+2061`
        FUNCTION APPLICATION) run for standalone empty `<m:e>`/`<m:lim>` slots.
        Unlike `<m:phant>` (which displays hidden digits under Word `¶` ShowAll mode) or
        `U+200B` (which renders `[200B]`), `U+2061` renders ZERO boxes, ZERO dots, ZERO width,
        and ZERO extra digits in both normal and `¶` ShowAll modes."""
        mr = ET.Element(f"{{{M_NS}}}r")
        mt = ET.SubElement(mr, f"{{{M_NS}}}t")
        mt.text = "\u2061"
        return mr

    @staticmethod
    def _is_omml_arg_empty(arg_el: Optional[ET._Element]) -> bool:
        if arg_el is None or len(arg_el) == 0:
            return True
        for ch in arg_el:
            lname = ET.QName(ch).localname
            if lname == "eqArr" and OMMLEngine._is_invisible_height_strut_eqarr(ch):
                continue
            if lname not in ("argPr", "ctrlPr", "r"):
                return False
            if lname == "r":
                mt = ch.find(f"{{{M_NS}}}t")
                if mt is not None and (mt.text or "") != "":
                    return False
        return True

    @classmethod
    def _fill_empty_omml_operands(cls, omml_root: ET._Element) -> None:
        """Prevent Word from rendering dotted placeholder squares (`⬚`) when an operator
        such as `\\sum_{1}^{2}`, `\\int_0^1`, or `\\lim_{x\\to 0}` stands alone without a trailing operand,
        or when a script such as `\\unit{\\celsius}` / `\\unit{\\degree}` has an empty base."""
        for tag_name in ("nary", "limLow", "limUpp", "sSup", "sSub", "sSubSup"):
            for node in omml_root.iter(f"{{{M_NS}}}{tag_name}"):
                if tag_name == "nary":
                    nary_pr = node.find(f"{{{M_NS}}}naryPr")
                    sub_el = node.find(f"{{{M_NS}}}sub")
                    sup_el = node.find(f"{{{M_NS}}}sup")
                    if cls._is_omml_arg_empty(sub_el):
                        if nary_pr is None:
                            nary_pr = ET.Element(f"{{{M_NS}}}naryPr")
                            node.insert(0, nary_pr)
                        sh = nary_pr.find(f"{{{M_NS}}}subHide")
                        if sh is None:
                            sh = ET.SubElement(nary_pr, f"{{{M_NS}}}subHide")
                        sh.set(f"{{{M_NS}}}val", "on")
                    if cls._is_omml_arg_empty(sup_el):
                        if nary_pr is None:
                            nary_pr = ET.Element(f"{{{M_NS}}}naryPr")
                            node.insert(0, nary_pr)
                        sph = nary_pr.find(f"{{{M_NS}}}supHide")
                        if sph is None:
                            sph = ET.SubElement(nary_pr, f"{{{M_NS}}}supHide")
                        sph.set(f"{{{M_NS}}}val", "on")

                e_el = node.find(f"{{{M_NS}}}e")
                if e_el is None:
                    e_el = ET.SubElement(node, f"{{{M_NS}}}e")
                if cls._is_omml_arg_empty(e_el):
                    e_el.insert(0, cls._make_invisible_operand_run())
                if tag_name in ("limLow", "limUpp"):
                    lim_el = node.find(f"{{{M_NS}}}lim")
                    if lim_el is not None and cls._is_omml_arg_empty(lim_el):
                        lim_el.append(cls._make_invisible_operand_run())

    @staticmethod
    def _keep_aligned_single_columns(mml_root: ET._Element) -> None:
        """MML2OMML.XSL writes a one-column table as `<m:eqArr>`, which cannot store the alignment of
        `\\begin{pmatrix*}[r]` or `\\begin{array}{l}`. It keeps `<m:m>`, as for tables with more columns, when
        the table has column lines, even if all of them are "none"."""
        for table in mml_root.iter(f"{{{MML_NS}}}mtable"):
            aligns = {td.get("columnalign", "center") for td in table.iterfind(f"*/{{{MML_NS}}}mtd")}
            if aligns != {"center"} and not table.get("columnlines"):
                table.set("columnlines", "none none")

    @staticmethod
    def _upgrade_omml_groupchr_and_arrays(mml_root: ET._Element, omml_root: ET._Element) -> None:
        """1. Convert `\\overbrace` / `\\underbrace` (`<m:limUpp>`/`<m:limLow>` with `⏞`/`⏟`) into native
              stretchy OMML `<m:groupChr>` elements.
           2. Propagate `<mtable>` `<mtd columnalign="left|center|right">` column alignments (e.g. from
              `\\begin{array}{cc|r}` or `\\begin{array}{rcl}`) into OMML `<m:mPr>/<m:mcs>`."""
        # 1. Upgrade \overbrace (U+23DE) and \underbrace (U+23DF) to <m:groupChr>
        parent_map = {child: parent for parent in omml_root.iter() for child in parent}
        for tag_name, brace_ch, pos_val, vjc_val in (
            ("limUpp", "\u23de", "top", "bot"),
            ("limLow", "\u23df", "bot", "top"),
        ):
            for lim_node in list(omml_root.iter(f"{{{M_NS}}}{tag_name}")):
                lim_el = lim_node.find(f"{{{M_NS}}}lim")
                e_el = lim_node.find(f"{{{M_NS}}}e")
                if lim_el is None or e_el is None:
                    continue
                lim_txt = "".join(lim_el.itertext()).strip()
                if lim_txt != brace_ch:
                    continue
                parent = parent_map.get(lim_node)
                if parent is None:
                    continue
                idx = list(parent).index(lim_node)
                grp = ET.Element(f"{{{M_NS}}}groupChr")
                gpr = ET.SubElement(grp, f"{{{M_NS}}}groupChrPr")
                c_el = ET.SubElement(gpr, f"{{{M_NS}}}chr")
                c_el.set(f"{{{M_NS}}}val", brace_ch)
                p_el = ET.SubElement(gpr, f"{{{M_NS}}}pos")
                p_el.set(f"{{{M_NS}}}val", pos_val)
                v_el = ET.SubElement(gpr, f"{{{M_NS}}}vertJc")
                v_el.set(f"{{{M_NS}}}val", vjc_val)
                lim_node.remove(e_el)
                grp.append(e_el)
                parent.remove(lim_node)
                parent.insert(idx, grp)
                parent_map[grp] = parent
                parent_map[e_el] = grp

        # 2. Propagate <mtable> column alignments (<mtd columnalign="...">) to <m:m>/<m:mPr>/<m:mcs>
        mtables = list(mml_root.iter(f"{{{MML_NS}}}mtable"))
        # MML2OMML.XSL writes a one-column table as <m:eqArr>: count it too, or every other table loses alignment
        omml_matrices = list(omml_root.iter(f"{{{M_NS}}}m", f"{{{M_NS}}}eqArr"))
        if len(mtables) == len(omml_matrices):
            for mtable, m_el in zip(mtables, omml_matrices):
                if ET.QName(m_el).localname == "eqArr":
                    continue
                col_aligns: list[str] = []
                for mtr in mtable.findall(f"{{{MML_NS}}}mtr"):
                    mtds = mtr.findall(f"{{{MML_NS}}}mtd")
                    if len(mtds) > len(col_aligns):
                        col_aligns = [
                            (mtd.get("columnalign") or "center").strip().lower()
                            for mtd in mtds
                        ]
                if not col_aligns:
                    continue
                norm_aligns = [a if a in ("left", "center", "right") else "center" for a in col_aligns]
                mpr = m_el.find(f"{{{M_NS}}}mPr")
                if mpr is None:
                    mpr = ET.Element(f"{{{M_NS}}}mPr")
                    m_el.insert(0, mpr)
                mcs = mpr.find(f"{{{M_NS}}}mcs")
                if mcs is None:
                    mcs = ET.SubElement(mpr, f"{{{M_NS}}}mcs")
                else:
                    for ch in list(mcs):
                        mcs.remove(ch)

                # Run-length encode adjacent columns sharing the same alignment per ECMA-376 <m:mc>
                runs: list[tuple[str, int]] = []
                for al in norm_aligns:
                    if runs and runs[-1][0] == al:
                        runs[-1] = (al, runs[-1][1] + 1)
                    else:
                        runs.append((al, 1))
                for al, cnt in runs:
                    mc = ET.SubElement(mcs, f"{{{M_NS}}}mc")
                    mcpr = ET.SubElement(mc, f"{{{M_NS}}}mcPr")
                    cnt_el = ET.SubElement(mcpr, f"{{{M_NS}}}count")
                    cnt_el.set(f"{{{M_NS}}}val", str(cnt))
                    jc_el = ET.SubElement(mcpr, f"{{{M_NS}}}mcJc")
                    jc_el.set(f"{{{M_NS}}}val", al)

    @staticmethod
    def _fix_omml_accents(omml_root: ET._Element, math_font: str) -> None:
        """Ensure single-character math accents (`\\hat{x}`, `\\tilde{x}`, `\\vec{v}`, `\\dot{x}`, `\\ddot{x}`)
        render crisply in CFF OpenType Math fonts (such as `Latin Modern Math`), where Word's `<m:acc>`
        otherwise clips zero-advance combining glyphs on 1-character bases."""
        if math_font and math_font.strip().lower() == "cambria math":
            return

        parent_map = {child: parent for parent in omml_root.iter() for child in parent}
        for acc in list(omml_root.iter(f"{{{M_NS}}}acc")):
            e_el = acc.find(f"{{{M_NS}}}e")
            if e_el is None:
                continue
            e_children = [ch for ch in e_el if ET.QName(ch).localname != "argPr"]
            if len(e_children) != 1 or ET.QName(e_children[0]).localname != "r":
                continue

            mr = e_children[0]
            mt = mr.find(f"{{{M_NS}}}t")
            base_txt = (mt.text or "") if mt is not None else ""
            if len(base_txt) != 1:
                continue

            acc_pr = acc.find(f"{{{M_NS}}}accPr")
            chr_el = acc_pr.find(f"{{{M_NS}}}chr") if acc_pr is not None else None
            chr_val = chr_el.get(f"{{{M_NS}}}val", "\u0302") if chr_el is not None else "\u0302"

            if chr_val in _POSITIVE_WIDTH_ACCENT_MAP:
                if acc_pr is None:
                    acc_pr = ET.Element(f"{{{M_NS}}}accPr")
                    acc.insert(0, acc_pr)
                if chr_el is None:
                    chr_el = ET.SubElement(acc_pr, f"{{{M_NS}}}chr")
                chr_el.set(f"{{{M_NS}}}val", _POSITIVE_WIDTH_ACCENT_MAP[chr_val])
            elif chr_val in _GPOS_SINGLE_CHAR_ACCENTS and mt is not None:
                parent = parent_map.get(acc)
                if parent is not None:
                    idx = list(parent).index(acc)
                    mt.text = base_txt + _GPOS_SINGLE_CHAR_ACCENTS[chr_val]
                    parent.remove(acc)
                    parent.insert(idx, mr)

    @staticmethod
    def _normalize_omml_nary_like_word_native(
        omml_root: ET._Element,
        grow_narys: Optional[Set[ET._Element]] = None,
    ) -> None:
        """Align `<m:naryPr>` with Word's native `Alt + =` (`BuildUp`) OpenXML structure:
        1. In Display `<m:oMathPara>` (or nested script integrals), omit `<m:grow>` so Word uses
           native `DisplayOperatorMinHeight` / compact script sizing. On promoted top-level inline
           `<m:nary>` operators (`grow_narys`), retain `<m:grow m:val="1"/>` in strict ECMA-376 XSD
           sequence order so Word activates the genuine Display glyph (`integral.v1` / `summation.v1`).
        2. On integrals (`∫`, `∬`, `∭`, `∮`, ...), omit `limLoc="subSup"` and redundant default
           tags (`chr="∫"`, `subHide="off"`, `supHide="off"`) so Word activates native OpenType
           MATH italic-correction kerning for lower/upper limits (tucking limits cleanly by hooks)."""
        for nary in omml_root.iter(f"{{{M_NS}}}nary"):
            npr = nary.find(f"{{{M_NS}}}naryPr")
            if npr is None:
                if grow_narys and nary in grow_narys:
                    npr = ET.Element(f"{{{M_NS}}}naryPr")
                    nary.insert(0, npr)
                else:
                    continue

            chr_el = npr.find(f"{{{M_NS}}}chr")
            chr_val = chr_el.get(f"{{{M_NS}}}val", "∫") if chr_el is not None else "∫"
            if chr_val in _INTEGRAL_CHARS:
                lim_loc = npr.find(f"{{{M_NS}}}limLoc")
                if lim_loc is not None and lim_loc.get(f"{{{M_NS}}}val") == "subSup":
                    npr.remove(lim_loc)
                if chr_el is not None and chr_val == "∫":
                    npr.remove(chr_el)
                for hide_tag in ("subHide", "supHide"):
                    sh = npr.find(f"{{{M_NS}}}{hide_tag}")
                    if sh is not None and sh.get(f"{{{M_NS}}}val") == "off":
                        npr.remove(sh)

            grow_el = npr.find(f"{{{M_NS}}}grow")
            if grow_narys and nary in grow_narys:
                if grow_el is not None:
                    npr.remove(grow_el)
                grow_el = ET.Element(f"{{{M_NS}}}grow")
                grow_el.set(f"{{{M_NS}}}val", "1")
                # ECMA-376 CT_NaryPr sequence: chr -> limLoc -> grow -> subHide -> supHide -> strikeH -> ctrlPr
                ins_pos = 0
                for idx_c, ch in enumerate(npr):
                    if ET.QName(ch).localname in ("chr", "limLoc"):
                        ins_pos = idx_c + 1
                npr.insert(ins_pos, grow_el)
            elif grow_el is not None:
                npr.remove(grow_el)

    @classmethod
    def _promote_inline_display_style(
        cls,
        omml_root: ET._Element,
        strip_nary_height_strut: bool = False,
    ) -> Tuple[Set[ET._Element], Set[ET._Element], Set[ET._Element]]:
        """Promote top-level inline `<m:oMath>` structures to LaTeX `\\displaystyle`
        with ZERO `<m:phant>` struts (so `¶` ShowAll mode never shows extra phantom digits!):
        - Big operators (`\\sum`, `\\prod`, `\\bigcup`, ...) scale `<m:naryPr>/<m:ctrlPr>`
          and center limits directly above/below via `<m:limLow>` / `<m:limUpp>`.
        - Integrals (`\\int`, `\\oint`, ...) scale `<m:naryPr>/<m:ctrlPr>` while keeping
          `subSup` side limits and leaving `<m:e>` (`xdx`) 100% untouched.
        - Top-level fractions (`\\frac`) scale `<m:num>`/`<m:den>` for `\\dfrac` proportions.
        - When `strip_nary_height_strut=True` (WPS Writer), omits the 3-row invisible
          `<m:eqArr>` (`U+2061`) strut that WPS expands as full blank vertical lines.
        """
        script_containers = {"sub", "sup", "lim", "deg", "num", "den"}

        def _is_top_display_level(node: ET._Element) -> bool:
            if node is omml_root:
                return True
            cur = node.getparent()
            while cur is not None:
                if ET.QName(cur).localname in script_containers:
                    return False
                if cur is omml_root:
                    break
                cur = cur.getparent()
            return True

        scaled_nodes: Set[ET._Element] = set()
        tall_integral_narys: Set[ET._Element] = set()
        tall_sum_narys: Set[ET._Element] = set()

        # 1. Promote top-level <m:nary> operators without injecting any <m:phant> digits
        for nary in list(omml_root.iter(f"{{{M_NS}}}nary")):
            if not _is_top_display_level(nary):
                continue

            nary_pr = nary.find(f"{{{M_NS}}}naryPr")
            chr_el = nary_pr.find(f"{{{M_NS}}}chr") if nary_pr is not None else None
            chr_val = chr_el.get(f"{{{M_NS}}}val", "∫") if chr_el is not None else "∫"
            lim_loc_el = nary_pr.find(f"{{{M_NS}}}limLoc") if nary_pr is not None else None
            is_sub_sup = lim_loc_el is not None and lim_loc_el.get(f"{{{M_NS}}}val") == "subSup"
            sub_hide_el = nary_pr.find(f"{{{M_NS}}}subHide") if nary_pr is not None else None
            sup_hide_el = nary_pr.find(f"{{{M_NS}}}supHide") if nary_pr is not None else None

            sub_el = nary.find(f"{{{M_NS}}}sub")
            sup_el = nary.find(f"{{{M_NS}}}sup")
            e_el = nary.find(f"{{{M_NS}}}e")
            if e_el is None:
                e_el = ET.SubElement(nary, f"{{{M_NS}}}e")

            if chr_val in _INTEGRAL_CHARS or is_sub_sup:
                if chr_val in _INTEGRAL_CHARS:
                    tall_integral_narys.add(nary)
                else:
                    tall_sum_narys.add(nary)
                if cls._is_omml_arg_empty(e_el):
                    e_el.append(cls._make_invisible_operand_run())
                if not strip_nary_height_strut:
                    e_el.append(cls._make_invisible_display_height_strut(rows=3))
                continue

            parent = nary.getparent()
            if parent is None:
                continue

            tall_sum_narys.add(nary)
            has_sub = (
                (sub_hide_el is None or sub_hide_el.get(f"{{{M_NS}}}val") != "on")
                and not cls._is_omml_arg_empty(sub_el)
            )
            has_sup = (
                (sup_hide_el is None or sup_hide_el.get(f"{{{M_NS}}}val") != "on")
                and not cls._is_omml_arg_empty(sup_el)
            )

            operand_children = [
                ch for ch in list(e_el) if ET.QName(ch).localname != "argPr"
            ]
            for ch in list(e_el):
                e_el.remove(ch)
            e_el.append(cls._make_invisible_operand_run())
            if not strip_nary_height_strut:
                e_el.append(cls._make_invisible_display_height_strut(rows=3))

            sub_children = list(sub_el) if (has_sub and sub_el is not None) else []
            sup_children = list(sup_el) if (has_sup and sup_el is not None) else []

            if nary_pr is None:
                nary_pr = ET.Element(f"{{{M_NS}}}naryPr")
                nary.insert(0, nary_pr)
            if sub_hide_el is None:
                sub_hide_el = ET.SubElement(nary_pr, f"{{{M_NS}}}subHide")
            sub_hide_el.set(f"{{{M_NS}}}val", "on")
            if sup_hide_el is None:
                sup_hide_el = ET.SubElement(nary_pr, f"{{{M_NS}}}supHide")
            sup_hide_el.set(f"{{{M_NS}}}val", "on")

            if sub_el is not None:
                for ch in list(sub_el):
                    sub_el.remove(ch)
            if sup_el is not None:
                for ch in list(sup_el):
                    sup_el.remove(ch)

            pos = list(parent).index(nary)
            parent.remove(nary)

            op_node: ET._Element = nary
            if has_sub:
                lim_low = ET.Element(f"{{{M_NS}}}limLow")
                lim_e = ET.SubElement(lim_low, f"{{{M_NS}}}e")
                lim_e.append(op_node)
                lim_node = ET.SubElement(lim_low, f"{{{M_NS}}}lim")
                for ch in sub_children:
                    lim_node.append(ch)
                op_node = lim_low

            if has_sup:
                lim_upp = ET.Element(f"{{{M_NS}}}limUpp")
                lim_e = ET.SubElement(lim_upp, f"{{{M_NS}}}e")
                lim_e.append(op_node)
                lim_node = ET.SubElement(lim_upp, f"{{{M_NS}}}lim")
                for ch in sup_children:
                    lim_node.append(ch)
                op_node = lim_upp

            parent.insert(pos, op_node)
            insert_idx = pos + 1
            if operand_children:
                if has_sub or has_sup:
                    thin_sp = ET.Element(f"{{{M_NS}}}r")
                    thin_t = ET.SubElement(thin_sp, f"{{{M_NS}}}t")
                    thin_t.text = "\u2009"
                    parent.insert(insert_idx, thin_sp)
                    insert_idx += 1
                for ch in operand_children:
                    parent.insert(insert_idx, ch)
                    insert_idx += 1

        for f_el in omml_root.iter(f"{{{M_NS}}}f"):
            if _is_top_display_level(f_el):
                num_el = f_el.find(f"{{{M_NS}}}num")
                den_el = f_el.find(f"{{{M_NS}}}den")
                if num_el is not None:
                    scaled_nodes.add(num_el)
                if den_el is not None:
                    scaled_nodes.add(den_el)

        return scaled_nodes, tall_integral_narys, tall_sum_narys

    def latex_to_omml_element(
        self,
        latex: str,
        math_font: str = "Latin Modern Math",
        display: bool = False,
        macros: Dict[str, str] | None = None,
        font_size_pt: float | None = 12.0,
        display_math_style: bool = False,
        axmath_display_style: Optional[bool] = None,
        strip_nary_height_strut: bool = False,
    ) -> ET._Element:
        """Compile a LaTeX expression into an `<m:oMath>` or `<m:oMathPara>` element."""
        if axmath_display_style is not None:
            display_math_style = bool(axmath_display_style)

        cleaned_in = re.sub(rf"[\u200b\u200a\u2060-\u2064\ufeff{ROW_BREAK}]", "", latex or "")
        expanded_latex = self.expand_macros(self.strip_delimiters(cleaned_in), macros)
        has_explicit_displaystyle = bool(re.search(r"\\displaystyle(?![A-Za-z])", expanded_latex))
        effective_display_style = bool(display_math_style or has_explicit_displaystyle)
        tag_dfrac = (not display) and (not effective_display_style) and bool(
            re.search(r"\\dfrac(?![A-Za-z])", expanded_latex)
        )

        use_display_style = display or effective_display_style
        mml_root = self.latex_to_mathml(
            expanded_latex,
            None,
            display=display,
            display_style=use_display_style,
            tag_explicit_dfrac=tag_dfrac,
            known_macros=macros,
        )
        self._fences_to_mfenced(mml_root)

        if self._xslt is not None:
            self._shield_false_fences(mml_root)
            self._chunk_long_rows(mml_root)
            self._keep_aligned_single_columns(mml_root)
            stand_ins = self._stand_in_unknown_narys(mml_root)
            # The stylesheet drops the style of \textit; U+2063 never survives normalization, so it can mark it
            for mtext in mml_root.iter(f"{{{MML_NS}}}mtext"):
                if mtext.get("mathvariant") == "italic" and mtext.text:
                    mtext.text = "\u2063" + mtext.text
            omml_doc = self._xslt(mml_root)
            omml_root = omml_doc.getroot()
            for mt in omml_root.iter(f"{{{M_NS}}}t"):
                if mt.text and "\u2063" in mt.text:
                    mt.text = mt.text.replace("\u2063", "")
                    mrpr = mt.getparent().find(f"{{{M_NS}}}rPr")
                    if mrpr is not None and mrpr.find(f"{{{M_NS}}}sty") is None:
                        ET.SubElement(mrpr, f"{{{M_NS}}}sty").set(f"{{{M_NS}}}val", "i")
            for el in omml_root.iter(f"{{{M_NS}}}chr", f"{{{M_NS}}}t") if stand_ins else ():
                if el.text:
                    el.text = el.text.translate(stand_ins)
                if el.get(f"{{{M_NS}}}val"):
                    el.set(f"{{{M_NS}}}val", el.get(f"{{{M_NS}}}val").translate(stand_ins))
        else:
            from wordtex.mml2omml_fallback import mathml_to_omml_fallback

            omml_root = mathml_to_omml_fallback(mml_root)
        if omml_root is None:
            raise RuntimeError("MathML → OMML 转换器未生成有效的 OMML 节点")

        # Every run keeps the style of its own <mi mathvariant="normal">. Never match runs by their text here:
        # `K^2+\mathrm{K_d}` would turn both K upright.
        self._upgrade_omml_groupchr_and_arrays(mml_root, omml_root)
        self._fix_omml_accents(omml_root, math_font)

        scaled_nodes: Optional[Set[ET._Element]] = None
        tall_int_narys: Optional[Set[ET._Element]] = None
        tall_sum_narys: Optional[Set[ET._Element]] = None
        grow_narys: Optional[Set[ET._Element]] = None
        if not display and effective_display_style:
            scaled_nodes, tall_int_narys, tall_sum_narys = self._promote_inline_display_style(
                omml_root,
                strip_nary_height_strut=strip_nary_height_strut,
            )
            grow_narys = (tall_int_narys or set()) | (tall_sum_narys or set())
        elif tag_dfrac:
            scaled_nodes = set()
            for mt in omml_root.iter(f"{{{M_NS}}}t"):
                if not mt.text or "\u2064" not in mt.text:
                    continue
                mt.text = mt.text.replace("\u2064", "")
                # The mark belongs to the innermost fraction only, not to a \frac around the \dfrac
                f_el = next(mt.iterancestors(f"{{{M_NS}}}f"), None)
                if f_el is not None:
                    scaled_nodes.update(f_el.iterchildren(f"{{{M_NS}}}num", f"{{{M_NS}}}den"))

        self._normalize_omml_nary_like_word_native(omml_root, grow_narys=grow_narys)
        self._fill_empty_omml_operands(omml_root)
        self.inject_math_font(
            omml_root,
            math_font,
            font_size_pt=font_size_pt,
            scaled_nodes=scaled_nodes,
            tall_integral_narys=tall_int_narys,
            tall_sum_narys=tall_sum_narys,
        )
        return omml_root

    @staticmethod
    def encode_latex_tag(raw_latex: str) -> str:
        # Replace '-' with '.' so embedding inside XML comments <!--wordtex:v1:...-->
        # can NEVER produce '--' or trailing '-' before '-->' (forbidden by XML 1.0 §2.5).
        b64 = (
            base64.urlsafe_b64encode(raw_latex.strip().encode("utf-8"))
            .decode("ascii")
            .replace("-", ".")
        )
        return f"{WORDTEX_TAG_PREFIX}{b64}"

    @staticmethod
    def decode_latex_tag(tag_value: str) -> Optional[str]:
        if not tag_value or not tag_value.startswith(WORDTEX_TAG_PREFIX):
            return None
        payload = tag_value[len(WORDTEX_TAG_PREFIX) :].replace(".", "-")
        try:
            return base64.urlsafe_b64decode(payload.encode("ascii")).decode("utf-8")
        except Exception:
            return None

    def build_word_openxml(
        self,
        latex: str,
        math_font: str = "Latin Modern Math",
        display: bool = False,
        macros: Dict[str, str] | None = None,
        embed_metadata: bool = True,
        font_size_pt: float | None = 12.0,
        display_math_style: bool = False,
        axmath_display_style: Optional[bool] = None,
        strip_nary_height_strut: bool = False,
    ) -> str:
        """Build a complete Word `pkg:package` XML string ready for `Range.InsertXML()`.

        Emits a 100% pure native `<w:p><m:oMath>...</m:oMath></w:p>`
        (or centered `<m:oMathPara>`) with ZERO `<w:sdt>` Content Control wrapper and ZERO stray whitespace
        inside `<w:p>`, embedding `<!--wordtex:v1:...-->` as an XML comment in `<w:body>` when
        `embed_metadata=True`.
        """
        if axmath_display_style is not None:
            display_math_style = bool(axmath_display_style)

        raw_clean = self.strip_delimiters(latex)
        omml_node = self.latex_to_omml_element(
            raw_clean,
            math_font=math_font,
            display=display,
            macros=macros,
            font_size_pt=font_size_pt,
            display_math_style=display_math_style,
            strip_nary_height_strut=strip_nary_height_strut,
        )
        if display:
            inner_omath = (
                omml_node.find(f"{{{M_NS}}}oMath")
                if ET.QName(omml_node).localname == "oMathPara"
                else omml_node
            )
            inner_xml = ET.tostring(inner_omath if inner_omath is not None else omml_node, encoding="unicode")
            omml_xml = f"<m:oMathPara>{inner_xml}</m:oMathPara>"
        else:
            omml_xml = ET.tostring(omml_node, encoding="unicode")

        if display:
            body_content = f'<w:p><w:pPr><w:jc w:val="center"/></w:pPr>{omml_xml}</w:p>'
        else:
            body_content = f"<w:p>{omml_xml}</w:p>"
        if embed_metadata:
            body_content = f"<!--{self.encode_latex_tag(raw_clean)}-->{body_content}"

        pkg = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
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
        <w:body>{body_content}</w:body>
      </w:document>
    </pkg:xmlData>
  </pkg:part>
</pkg:package>"""
        return pkg

    @classmethod
    def extract_latex_from_openxml(cls, word_open_xml: str) -> Optional[str]:
        """Recover embedded WordTeX LaTeX source from a Word OpenXML string
        (supports both `<!--wordtex:v1:...-->` XML comments and legacy `<w:tag w:val="wordtex:v1:..."/>`)."""
        if not word_open_xml:
            return None
        match_comment = re.search(r"<!--\s*(wordtex:v1:[A-Za-z0-9_.\-=]+)\s*-->", word_open_xml)
        if match_comment:
            return cls.decode_latex_tag(match_comment.group(1))
        match_attr = re.search(r'w:val="(wordtex:v1:[A-Za-z0-9_.\-=]+)"', word_open_xml)
        if match_attr:
            return cls.decode_latex_tag(match_attr.group(1))
        return None

    @classmethod
    def omml_to_latex_fallback(cls, word_open_xml: str) -> Optional[str]:
        """Best-effort structural OMML -> LaTeX decompiler for legacy Word equations
        that were not originally inserted by WordTeX."""
        try:
            root = ET.fromstring(word_open_xml.encode("utf-8"))
        except Exception:
            return None

        omath = root.find(f".//{{{M_NS}}}oMath")
        if omath is None:
            return None
        # Tracked deletions are still in the XML; same rule as `word_bridge.omml_fingerprint`
        for gone in list(omath.iter(f"{{{W_NS}}}del", f"{{{W_NS}}}moveFrom")):
            gone.getparent().remove(gone)
        result = cls._decompile_omml_node(omath)
        for invis in ("\u200b", "\u200a", "\u2060", "\u2061", "\u2062", "\u2063", "\ufeff"):
            result = result.replace(invis, "")
        result = result.strip()
        return result or None

    @classmethod
    def _decompile_omml_node(cls, node: ET._Element) -> str:
        tag = ET.QName(node).localname

        if tag == "phant":
            # Hidden phantoms only reserve space; Word's "smash" phantoms still show their content
            off = ("0", "off", "false")
            show = node.find(f"{{{M_NS}}}phantPr/{{{M_NS}}}show")
            body = cls._decompile_children(node)
            if show is None or show.get(f"{{{M_NS}}}val") not in off or not body.strip():
                return body
            zero = {
                ET.QName(el).localname for el in node.find(f"{{{M_NS}}}phantPr")
                if el.get(f"{{{M_NS}}}val", "on") not in off
            }
            kind = "v" if "zeroWid" in zero else "h" if {"zeroAsc", "zeroDesc"} <= zero else ""
            return rf"\{kind}phantom{{{body.strip()}}}"

        if tag.endswith("Pr"):
            return ""

        if tag == "eqArr":
            if cls._is_invisible_height_strut_eqarr(node):
                return ""
            return cls._decompile_table(node)

        if tag in ("oMath", "oMathPara", "e", "num", "den", "sub", "sup", "deg", "lim", "fName"):
            return cls._decompile_children(node)

        if tag == "r":
            return cls._decompile_run(node)

        if tag == "f":
            fpr = node.find(f"{{{M_NS}}}fPr")
            t_el = fpr.find(f"{{{M_NS}}}type") if fpr is not None else None
            ftype = t_el.get(f"{{{M_NS}}}val", "bar") if t_el is not None else "bar"
            num = node.find(f"{{{M_NS}}}num")
            den = node.find(f"{{{M_NS}}}den")
            n_s = cls._decompile_omml_node(num) if num is not None else ""
            d_s = cls._decompile_omml_node(den) if den is not None else ""
            if ftype == "noBar":
                if not n_s.strip() and not d_s.strip():
                    return ""
                return rf"{{{n_s} \atop {d_s}}}"  # the parentheses of \binom belong to an enclosing <m:d>
            if ftype == "lin":
                return f"{cls._wrap_atom(n_s)}/{cls._wrap_atom(d_s)}"
            return rf"\frac{{{n_s}}}{{{d_s}}}"

        if tag == "rad":
            deg = node.find(f"{{{M_NS}}}deg")
            e = node.find(f"{{{M_NS}}}e")
            deg_s = cls._decompile_omml_node(deg).strip() if deg is not None else ""
            e_s = cls._decompile_omml_node(e) if e is not None else ""
            if deg_s:
                return rf"\sqrt[{deg_s}]{{{e_s}}}"
            return rf"\sqrt{{{e_s}}}"

        if tag in ("sSup", "sSub", "sSubSup", "sPre"):
            return cls._decompile_scripts(node)

        if tag == "nary":
            npr = node.find(f"{{{M_NS}}}naryPr")
            chr_el = npr.find(f"{{{M_NS}}}chr") if npr is not None else None
            sym = chr_el.get(f"{{{M_NS}}}val", "∫") if chr_el is not None else "∫"
            cmd = cls._unicode_math_to_latex(sym).strip() or r"\int"
            sub = node.find(f"{{{M_NS}}}sub")
            sup = node.find(f"{{{M_NS}}}sup")
            e = node.find(f"{{{M_NS}}}e")
            sub_s = cls._decompile_omml_node(sub).strip() if sub is not None else ""
            sup_s = cls._decompile_omml_node(sup).strip() if sup is not None else ""
            e_s = cls._decompile_omml_node(e).strip() if e is not None else ""
            parts = [cmd]
            if sub_s:
                parts.append(f"_{{{sub_s}}}")
            if sup_s:
                parts.append(f"^{{{sup_s}}}")
            if e_s:
                parts.append(f" {e_s}")
            return "".join(parts)

        if tag == "d":
            dpr = node.find(f"{{{M_NS}}}dPr")
            beg = "("
            end = ")"
            if dpr is not None:
                b_el = dpr.find(f"{{{M_NS}}}begChr")
                e_el = dpr.find(f"{{{M_NS}}}endChr")
                if b_el is not None:
                    beg = b_el.get(f"{{{M_NS}}}val", "(")
                if e_el is not None:
                    end = e_el.get(f"{{{M_NS}}}val", ")")
            inner_e = [ch for ch in node if ET.QName(ch).localname == "e"]
            if len(inner_e) == 1 and len(inner_e[0]) == 1 and ET.QName(inner_e[0][0]).localname in ("m", "eqArr"):
                return cls._decompile_table(inner_e[0][0], beg, end)
            # Word stores \binom as a bar-less fraction inside parentheses
            if (beg, end) == ("(", ")") and len(inner_e) == 1 and len(inner_e[0]) == 1:
                frac = inner_e[0][0]
                ftype_el = frac.find(f"{{{M_NS}}}fPr/{{{M_NS}}}type")
                if ftype_el is not None and ftype_el.get(f"{{{M_NS}}}val") == "noBar":
                    n_s, d_s = (
                        cls._decompile_omml_node(el) if (el := frac.find(f"{{{M_NS}}}{name}")) is not None else ""
                        for name in ("num", "den")
                    )
                    if n_s.strip() or d_s.strip():
                        return rf"\binom{{{n_s}}}{{{d_s}}}"
            sep_el = dpr.find(f"{{{M_NS}}}sepChr") if dpr is not None else None
            sep = sep_el.get(f"{{{M_NS}}}val", "") if sep_el is not None else "|"
            joint = rf" \middle{cls._delim_to_latex(sep)} " if sep in ("|", "‖") else cls._unicode_math_to_latex(sep)
            body = joint.join(cls._decompile_omml_node(ch).strip() for ch in inner_e)
            return rf"\left{cls._delim_to_latex(beg)} {body} \right{cls._delim_to_latex(end)}"

        if tag == "m":
            return cls._decompile_table(node)

        if tag == "borderBox":
            pr = node.find(f"{{{M_NS}}}borderBoxPr")
            flags = {
                ET.QName(el).localname for el in (pr if pr is not None else ())
                if el.get(f"{{{M_NS}}}val", "on") not in ("0", "off", "false")
            }
            e = node.find(f"{{{M_NS}}}e")
            e_s = cls._decompile_omml_node(e).strip() if e is not None else ""
            if {"strikeBLTR", "strikeTLBR"} <= flags:
                e_s = rf"\xcancel{{{e_s}}}"
            elif "strikeBLTR" in flags:
                e_s = rf"\cancel{{{e_s}}}"
            elif "strikeTLBR" in flags:
                e_s = rf"\bcancel{{{e_s}}}"
            return e_s if {"hideTop", "hideBot", "hideLeft", "hideRight"} <= flags else rf"\boxed{{{e_s}}}"

        if tag == "acc":
            chr_el = node.find(f"{{{M_NS}}}accPr/{{{M_NS}}}chr")
            acc_char = chr_el.get(f"{{{M_NS}}}val", "\u0302") if chr_el is not None else "\u0302"
            e = node.find(f"{{{M_NS}}}e")
            e_s = cls._decompile_omml_node(e).strip() if e is not None else ""
            acc_map = {
                "\u0302": r"\hat", "\u02c6": r"\hat", "^": r"\hat",
                "\u0303": r"\tilde", "\u02dc": r"\tilde", "~": r"\tilde",
                "\u20d7": r"\vec", "\u2192": r"\vec",
                "\u20d6": r"\overleftarrow", "\u2190": r"\overleftarrow",
                "\u0304": r"\bar", "\u00af": r"\bar", "\u0305": r"\overline",
                "\u0307": r"\dot", "\u02d9": r"\dot", "\u0308": r"\ddot", "\u00a8": r"\ddot",
                "\u20db": r"\dddot", "\u20dc": r"\ddddot",
                "\u0306": r"\breve", "\u02d8": r"\breve", "\u030c": r"\check", "\u02c7": r"\check",
                "\u0300": r"\grave", "`": r"\grave", "\u0301": r"\acute", "\u00b4": r"\acute",
                "\u030a": r"\mathring", "\u02da": r"\mathring",
            }
            cmd = acc_map.get(acc_char)
            if cmd is None:
                return rf"\overset{{{cls._unicode_math_to_latex(acc_char).strip()}}}{{{e_s}}}"
            if cls._visible_length(e) > 1:
                cmd = {
                    r"\hat": r"\widehat", r"\tilde": r"\widetilde", r"\vec": r"\overrightarrow", r"\bar": r"\overline",
                }.get(cmd, cmd)
            return rf"{cmd}{{{e_s}}}"

        if tag == "groupChr":
            chr_el = node.find(f"{{{M_NS}}}groupChrPr/{{{M_NS}}}chr")
            pos_el = node.find(f"{{{M_NS}}}groupChrPr/{{{M_NS}}}pos")
            ch_val = chr_el.get(f"{{{M_NS}}}val", "") if chr_el is not None else "\u23df"
            pos_val = pos_el.get(f"{{{M_NS}}}val", "bot") if pos_el is not None else "bot"
            e = node.find(f"{{{M_NS}}}e")
            e_s = cls._decompile_omml_node(e) if e is not None else ""
            if ch_val in ("\u23de", "\u23df"):
                return rf"\{'overbrace' if ch_val == chr(0x23DE) else 'underbrace'}{{{e_s}}}"
            stack = "overset" if pos_val == "top" else "underset"
            return rf"\{stack}{{{cls._unicode_math_to_latex(ch_val).strip()}}}{{{e_s}}}"

        if tag == "bar":
            pos_el = node.find(f"{{{M_NS}}}barPr/{{{M_NS}}}pos")
            pos_val = pos_el.get(f"{{{M_NS}}}val", "bot") if pos_el is not None else "bot"
            e = node.find(f"{{{M_NS}}}e")
            e_s = cls._decompile_omml_node(e).strip() if e is not None else ""
            if pos_val == "bot":
                return rf"\underline{{{e_s}}}"
            return rf"\overline{{{e_s}}}" if cls._visible_length(e) > 1 else rf"\bar{{{e_s}}}"

        if tag in ("limLow", "limUpp"):
            e = node.find(f"{{{M_NS}}}e")
            lim = node.find(f"{{{M_NS}}}lim")
            e_s = cls._decompile_omml_node(e).strip() if e is not None else ""
            lim_s = cls._decompile_omml_node(lim).strip() if lim is not None else ""
            if e_s in _LATEX_FUNC_NAMES:  # Word may store the name without an upright style
                e_s = "\\" + e_s.replace(" ", "")
            if not lim_s:
                return e_s
            raw_lim = "".join(lim.itertext()).strip()
            if tag == "limUpp" and raw_lim in ("^", "\u02c6", "\u0302", "~", "\u02dc", "\u0303"):
                cmd = "hat" if raw_lim in ("^", "\u02c6", "\u0302") else "tilde"
                return rf"\{cmd if cls._visible_length(e) <= 1 else 'wide' + cmd}{{{e_s}}}"
            takes_limits = _DECOMPILED_FUNC_RE.fullmatch(e_s) or re.match(r"\\(?:over|under)brace\{", e_s)
            if takes_limits or (e is not None and next(e.iter(f"{{{M_NS}}}nary"), None) is not None):
                if e_s.startswith(r"\operatorname{"):
                    e_s = r"\operatorname*{" + e_s[len(r"\operatorname{") :]
                return f"{e_s}{'_' if tag == 'limLow' else '^'}{{{lim_s}}}"
            return rf"\{'underset' if tag == 'limLow' else 'overset'}{{{lim_s}}}{{{e_s}}}"

        if tag == "func":
            fn = node.find(f"{{{M_NS}}}fName")
            e = node.find(f"{{{M_NS}}}e")
            fn_s = cls._decompile_omml_node(fn).strip() if fn is not None else ""
            e_s = cls._decompile_omml_node(e) if e is not None else ""
            if fn_s in _LATEX_FUNC_NAMES:
                fn_s = "\\" + fn_s.replace(" ", "")
            return f"{fn_s} {e_s}"

        # Generic fallback: concatenate child nodes
        return cls._decompile_children(node)

    @classmethod
    def _decompile_children(cls, node: ET._Element, align_marks: bool = False) -> str:
        """Join the LaTeX of all children, keeping `\\int` and a following letter apart and dropping the
        thin space the compiler inserts after named functions."""
        out = ""
        after_func = False
        for ch in node:
            part = cls._decompile_run(ch, align_marks) if ET.QName(ch).localname == "r" else cls._decompile_omml_node(ch)
            if not part:
                continue
            if after_func and part.startswith(r"\,"):
                part = " " + part[2:]
            if re.search(r"\\[A-Za-z]+$", out) and part[0].isalpha():
                out += " "
            out += part
            after_func = _DECOMPILED_FUNC_RE.fullmatch(part.strip()) is not None
        return out

    @classmethod
    def _decompile_run(cls, run: ET._Element, align_marks: bool = False) -> str:
        txt = "".join(t.text or "" for t in run.findall(f"{{{M_NS}}}t"))
        txt = re.sub("[\u200b\u200a\u2060-\u2064\ufeff]", "", txt)
        if not txt:
            return ""
        pr = run.find(f"{{{M_NS}}}rPr")
        sty = scr = None
        is_text = False
        if pr is not None:
            nor = pr.find(f"{{{M_NS}}}nor")
            is_text = nor is not None and nor.get(f"{{{M_NS}}}val") not in ("0", "off", "false")
            sty, scr = (
                el.get(f"{{{M_NS}}}val") if (el := pr.find(f"{{{M_NS}}}{name}")) is not None else None
                for name in ("sty", "scr")
            )

        lead, core, trail = re.fullmatch("([\u2009\u2005\u2003]*)(.*?)([\u2009\u2005\u2003]*)", txt, re.DOTALL).groups()
        if is_text or (sty == "p" and scr in (None, "roman")):  # `\mathbb{1}` is upright and double-struck
            name = re.sub("[\u2006\u2009]", " ", core)
            if not is_text and name in _LATEX_FUNC_NAMES:
                body = "\\" + name.replace(" ", "") + " "
            elif is_text and name in _LATEX_FUNC_NAMES:
                body = rf"\text{{{core}}}"
            elif name in _NAMED_FUNC_OPS:
                body = rf"\operatorname{{{name.replace(' ', chr(92) + ',')}}}"
            elif re.fullmatch(r"[A-Za-z]+[A-Za-z0-9]*", core):
                body = rf"\mathrm{{{core}}}"
            elif is_text and core:
                escaped = re.sub(r"[%&#$_{}]", r"\\\g<0>", core.replace("\\", "\0"))
                for ch, tex in {
                    "\0": r"\textbackslash{}", "~": r"\textasciitilde{}", "\u00a0": " ",
                    "\u2009": r"\,", "\u2005": r"\;", "\u2003": r"\quad ",
                }.items():
                    escaped = escaped.replace(ch, tex)
                body = rf"\text{{{escaped}}}"
            else:
                body = cls._unicode_math_to_latex(core, align_marks)
            if trail and body.endswith(" ") or trail and body.startswith(r"\operatorname"):
                trail = trail.replace("\u2009", "", 1)
                body = body.rstrip() + " "
        else:
            body = cls._unicode_math_to_latex(core, align_marks)
            font = _SCR_FONT_CMDS.get(scr or "") or {"b": r"\mathbf", "bi": r"\boldsymbol"}.get(sty or "")
            if font and re.search(r"\w", core):
                body = f"{font}{{{body.strip()}}}"
        return cls._unicode_math_to_latex(lead) + body + cls._unicode_math_to_latex(trail)

    @staticmethod
    def _visible_length(node: Optional[ET._Element]) -> int:
        return 0 if node is None else len(re.sub("[\\s\u2061]", "", "".join(node.itertext())))

    @classmethod
    def _decompile_scripts(cls, node: ET._Element) -> str:
        base, sub, sup = (
            cls._decompile_omml_node(el).strip() if (el := node.find(f"{{{M_NS}}}{name}")) is not None else ""
            for name in ("e", "sub", "sup")
        )
        if not (base or sub or sup):
            return ""
        out = "{}" if ET.QName(node).localname == "sPre" else cls._wrap_atom(base)
        primes = re.fullmatch(r"(?:\\prime\s*)+", sup)
        if primes:
            out += "'" * sup.count(r"\prime")
        if sub:
            out += f"_{{{sub}}}"
        if sup and not primes:
            out += f"^{{{sup}}}"
        return out + base if ET.QName(node).localname == "sPre" else out

    @classmethod
    def _decompile_table(cls, node: ET._Element, beg: str = "", end: str = "") -> str:
        """Decompile `<m:m>` / `<m:eqArr>`, folding surrounding delimiters into the matching environment."""
        if ET.QName(node).localname == "eqArr":
            rows = [cls._decompile_children(e, align_marks=True).strip() for e in node.findall(f"{{{M_NS}}}e")]
            aligned = any(re.search(r"(?<!\\)&", r) for r in rows)
            aligns = ""
        else:
            rows = [
                " & ".join(cls._decompile_omml_node(e) for e in mr.findall(f"{{{M_NS}}}e"))
                for mr in node.findall(f"{{{M_NS}}}mr")
            ]
            aligned = False
            aligns = "".join(
                (mc.find(f".//{{{M_NS}}}mcJc").get(f"{{{M_NS}}}val", "center")[:1]
                 if mc.find(f".//{{{M_NS}}}mcJc") is not None else "c")
                * int(mc.find(f".//{{{M_NS}}}count").get(f"{{{M_NS}}}val", "1")
                      if mc.find(f".//{{{M_NS}}}count") is not None else 1)
                for mc in node.iterfind(f"{{{M_NS}}}mPr/{{{M_NS}}}mcs/{{{M_NS}}}mc")
            )
        body = r" \\ ".join(rows)
        env = {
            ("", ""): "matrix", ("[", "]"): "bmatrix", ("(", ")"): "pmatrix", ("|", "|"): "vmatrix",
            ("‖", "‖"): "Vmatrix", ("{", "}"): "Bmatrix",
        }.get((beg, end))
        if (beg, end) == ("{", "") and not aligned and not set(aligns) - {"l"}:
            return rf"\begin{{cases}} {body} \end{{cases}}"
        if aligned:
            env, table = None, rf"\begin{{aligned}} {body} \end{{aligned}}"
        elif set(aligns) - {"c"}:
            spec = "".join(a if a in "lcr" else "c" for a in aligns)
            env, table = None, rf"\begin{{array}}{{{spec}}} {body} \end{{array}}"
        else:
            table = rf"\begin{{matrix}} {body} \end{{matrix}}"
        if env:
            return rf"\begin{{{env}}} {body} \end{{{env}}}"
        if not beg and not end:
            return table
        return rf"\left{cls._delim_to_latex(beg)} {table} \right{cls._delim_to_latex(end)}"

    @staticmethod
    def _delim_to_latex(ch: str) -> str:
        if not ch:
            return "."
        if ch in "()[]|/<>":
            return ch
        return next((cmd for cmd, char in _DELIM_MO_ESCAPES.items() if char == ch), ch)

    @staticmethod
    def _wrap_atom(s: str) -> str:
        s = s.strip()
        if len(s) == 1 or re.fullmatch(r"\\(?:[A-Za-z]+(?:\{[^{}]*\})?|[^A-Za-z])", s):
            return s
        return f"{{{s}}}"

    @staticmethod
    def _styled_char_to_latex(ch: str) -> Optional[str]:
        """`𝑥` -> `x`, `𝐱` -> `\\mathbf{x}`, `ℝ` -> `\\mathbb{R}`, `𝛂` -> `\\boldsymbol{\\alpha}`."""
        if ch == "\u210e":  # ℎ fills the gap in the italic alphabet
            return "h"
        name = unicodedata.name(ch, "")
        plain = unicodedata.normalize("NFKC", ch)
        is_math = name.startswith("MATHEMATICAL ")
        if len(plain) != 1 or plain == ch or not (is_math or 0x2102 <= ord(ch) <= 0x2134) or ch == "\u2113":
            return None
        style = name.removeprefix("MATHEMATICAL ")
        for prefix, cmd in (
            ("DOUBLE-STRUCK", r"\mathbb"), ("BOLD SCRIPT", r"\mathcal"), ("SCRIPT", r"\mathcal"),
            ("BOLD FRAKTUR", r"\mathfrak"), ("FRAKTUR", r"\mathfrak"), ("BLACK-LETTER", r"\mathfrak"),
            ("SANS-SERIF", r"\mathsf"), ("MONOSPACE", r"\mathtt"), ("BOLD ITALIC", r"\boldsymbol"),
            ("BOLD", r"\mathbf" if plain.isascii() else r"\boldsymbol"), ("ITALIC", ""),
        ):
            if style.startswith(prefix):
                base = OMMLEngine._unicode_math_to_latex(plain)
                return f"{cmd}{{{base.strip()}}}" if cmd else base
        return None

    @staticmethod
    def _unicode_math_to_latex(text: str, align_marks: bool = False) -> str:
        symbol_map = {
            "%": r"\%", "&": "&" if align_marks else r"\&", "#": r"\#", "$": r"\$", "_": r"\_",
            "{": r"\{", "}": r"\}", "\\": r"\backslash ", "~": r"\sim ", "−": "-", "\u00a0": r"\ ",
            "′": r"\prime ", "″": r"\prime\prime ", "‴": r"\prime\prime\prime ",
            "⨌": r"\iiiint", "∐": r"\coprod", "⨆": r"\bigsqcup", "⋁": r"\bigvee", "⋀": r"\bigwedge",
            "⨀": r"\bigodot", "⨂": r"\bigotimes", "⨁": r"\bigoplus", "⨄": r"\biguplus",
            "α": r"\alpha ", "β": r"\beta ", "γ": r"\gamma ", "δ": r"\delta ",
            "ϵ": r"\epsilon ", "ε": r"\varepsilon ", "ζ": r"\zeta ", "η": r"\eta ",
            "θ": r"\theta ", "κ": r"\kappa ", "λ": r"\lambda ", "μ": r"\mu ",
            "ν": r"\nu ", "ξ": r"\xi ", "π": r"\pi ", "ρ": r"\rho ",
            "σ": r"\sigma ", "τ": r"\tau ", "φ": r"\varphi ", "ϕ": r"\phi ",
            "χ": r"\chi ", "ψ": r"\psi ", "ω": r"\omega ",
            "Γ": r"\Gamma ", "Δ": r"\Delta ", "Θ": r"\Theta ", "Λ": r"\Lambda ",
            "Ξ": r"\Xi ", "Π": r"\Pi ", "Σ": r"\Sigma ", "Φ": r"\Phi ",
            "Ψ": r"\Psi ", "Ω": r"\Omega ",
            "∫": r"\int", "∬": r"\iint", "∭": r"\iiint", "∮": r"\oint",
            "∑": r"\sum", "∏": r"\prod", "∂": r"\partial ", "∇": r"\nabla ",
            "∞": r"\infty ", "≤": r" \leq ", "⩽": r" \leqslant ", "≥": r" \geq ", "⩾": r" \geqslant ", "≠": r" \neq ",
            "≈": r" \approx ", "≡": r" \equiv ", "∼": r" \sim ", "∝": r" \propto ",
            "±": r" \pm ", "∓": r" \mp ", "×": r" \times ", "÷": r" \div ",
            "⋅": r" \cdot ", "·": r" \cdot ", "⋯": r"\cdots ", "…": r"\ldots ",
            "∈": r" \in ", "∉": r" \notin ", "⊂": r" \subset ", "⊆": r" \subseteq ",
            "∪": r" \cup ", "∩": r" \cap ", "⋃": r"\bigcup", "⋂": r"\bigcap", "∀": r"\forall ", "∃": r"\exists ",
            "→": r" \to ", "⇒": r" \Rightarrow ", "⇔": r" \Leftrightarrow ",
        }
        combining_acc_map = {
            "\u20d7": r"\vec",
            "\u20d6": r"\overleftarrow",
            "\u0307": r"\dot",
            "\u0308": r"\ddot",
            "\u20db": r"\dddot",
            "\u20dc": r"\ddddot",
            "\u0302": r"\hat",
            "\u0303": r"\tilde",
            "\u0300": r"\grave",
            "\u0301": r"\acute",
            "\u0306": r"\breve",
            "\u030c": r"\check",
            "\u030a": r"\mathring",
        }
        cleaned = text.replace("\u200b", "").replace("\u200a", "").replace("\u2060", "").replace("\ufeff", "")
        out: list[str] = []
        for ch in cleaned:
            if ch in combining_acc_map and out:
                prev = out.pop().strip()
                out.append(rf"{combining_acc_map[ch]}{{{prev}}}")
            elif ch == "\u2009":
                out.append(r"\,")
            elif ch == "\u2005":
                out.append(r"\;")
            elif ch == "\u2003":
                out.append(r" \quad ")
            elif ch in symbol_map:
                out.append(symbol_map[ch])
            elif ch.isascii():
                out.append(ch)
            else:
                out.append(OMMLEngine._styled_char_to_latex(ch) or _catalog_symbol_commands().get(ch, ch))
        return "".join(out)
