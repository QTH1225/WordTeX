"""Core LaTeX -> MathML -> Word OMML compiler with OpenType Math font injection
and lossless LaTeX round-trip metadata for re-editing."""

from __future__ import annotations

import base64
import os
import re
from pathlib import Path
from typing import Dict, Optional, Set, Tuple

import latex2mathml.converter as l2m
import lxml.etree as ET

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

# Delimiter token escapes left inside <mo> by latex2mathml after \big/\Big/\bigg/\Bigg
_DELIM_MO_ESCAPES = {
    r"\{": "{",
    r"\}": "}",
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

# Commands from the 4-page LaTeX Mathematical Symbols reference not natively mapped by latex2mathml
_LATEX_CMD_FALLBACKS: Tuple[Tuple[str, str], ...] = (
    (r"\nleqq", "\u2270"),
    (r"\ngeqq", "\u2271"),
    (r"\nsubseteqq", "\u2288"),
    (r"\nsupseteqq", "\u2289"),
    (r"\shortparallel", r"\parallel"),
    (r"\shortmid", r"\mid"),
    (r"\nshortmid", r"\nmid"),
    (r"\nshortparallel", r"\nparallel"),
    (r"\Box", "\u25a1"),
    (r"\Diamond", "\u25ca"),
    (r"\Join", r"\bowtie"),
    (r"\leadsto", r"\rightsquigarrow"),
    (r"\bigodot", "\u2a00"),
    (r"\bigoplus", "\u2a01"),
    (r"\bigotimes", "\u2a02"),
    (r"\biguplus", "\u2a04"),
    (r"\bigsqcup", "\u2a06"),
    (r"\arg", r"\operatorname{arg}"),
    (r"\injlim", r"\operatorname{inj\,lim}"),
    (r"\projlim", r"\operatorname{proj\,lim}"),
    (r"\o", "\u00f8"),
    (r"\O", "\u00d8"),
)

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
# that avoid Word's single-char CFF zero-width combining accent clipping bug
_POSITIVE_WIDTH_ACCENT_MAP = {
    "\u0302": "\u02c6",  # \hat
    "\u0303": "\u02dc",  # \tilde
    "\u0306": "\u02d8",  # \breve
    "\u030c": "\u02c7",  # \check
    "\u030a": "\u02da",  # \mathring
}

# Combining marks best shaped via OpenType GPOS mark attachment on single-char runs in CFF math fonts
_GPOS_SINGLE_CHAR_ACCENTS = {
    "\u20d7",  # \vec
    "\u20d6",  # \overleftarrow
    "\u20d1",  # \rightharpoonup
    "\u0307",  # \dot
    "\u0308",  # \ddot
    "\u20db",  # \dddot
    "\u20dc",  # \ddddot
    "\u0300",  # \grave
    "\u0301",  # \acute
    "\u030b",  # \H / double acute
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
    r"^\s*(?:\\\{|\\\}|\\\||\\langle(?![A-Za-z])|\\rangle(?![A-Za-z])"
    r"|\\lfloor(?![A-Za-z])|\\rfloor(?![A-Za-z])|\\lceil(?![A-Za-z])|\\rceil(?![A-Za-z])"
    r"|\\lvert(?![A-Za-z])|\\rvert(?![A-Za-z])|\\lVert(?![A-Za-z])|\\rVert(?![A-Za-z])"
    r"|\\vert(?![A-Za-z])|\\Vert(?![A-Za-z])|\\backslash(?![A-Za-z])"
    r"|\\uparrow(?![A-Za-z])|\\Uparrow(?![A-Za-z])|\\downarrow(?![A-Za-z])"
    r"|\\Downarrow(?![A-Za-z])|\\updownarrow(?![A-Za-z])|\\Updownarrow(?![A-Za-z])"
    r"|[\(\)\[\]\|\./])"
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
                self.xsl_path = resolved
                self._xslt = ET.XSLT(ET.parse(str(self.xsl_path)))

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
        out = latex
        # Sort longest macro names first to avoid prefix shadowing
        for cmd in sorted(macros.keys(), key=len, reverse=True):
            if not cmd.startswith("\\"):
                continue
            expansion = macros[cmd]
            # If macro ends with ASCII letters, require non-letter boundary
            if cmd[-1].isalpha():
                pattern = re.escape(cmd) + r"(?![A-Za-z])"
            else:
                pattern = re.escape(cmd)
            out = re.sub(pattern, lambda _m, rep=expansion: rep, out)
        return out

    @staticmethod
    def _normalize_unbraced_frac_and_sqrt(s: str) -> str:
        """Normalize TeX shorthand unbraced arguments such as `\\frac5{12}`, `\\frac{\\pi}8`,
        `\\frac12`, `\\sqrt2`, and `\\sqrt\\pi` into explicit braced groups."""
        # 1. \sqrt followed by digit, whitespace+letter, or single \command (excluding [optional])
        s = re.sub(r"\\sqrt(?![A-Za-z])\s*([0-9])", r"\\sqrt{\1}", s)
        s = re.sub(r"\\sqrt(?![A-Za-z])\s+([A-Za-z])", r"\\sqrt{\1}", s)
        s = re.sub(r"\\sqrt(?![A-Za-z])\s*(\\[A-Za-z]+)(?![A-Za-z])", r"\\sqrt{\1}", s)

        # 2. \frac first argument if unbraced: digit, whitespace+letter, or \command
        s = re.sub(r"\\frac(?![A-Za-z])\s*([0-9])", r"\\frac{\1}", s)
        s = re.sub(r"\\frac(?![A-Za-z])\s+([A-Za-z])", r"\\frac{\1}", s)
        s = re.sub(r"\\frac(?![A-Za-z])\s*(\\[A-Za-z]+)(?![A-Za-z])", r"\\frac{\1}", s)

        # 3. \frac{num} second argument if unbraced: digit, single letter, or \command
        s = re.sub(r"(\\frac\{[^{}]*\})\s*([0-9A-Za-z])", r"\1{\2}", s)
        s = re.sub(r"(\\frac\{[^{}]*\})\s*(\\[A-Za-z]+)(?![A-Za-z])", r"\1{\2}", s)
        return s

    @staticmethod
    def _heal_left_right_delimiters(s: str) -> str:
        """Heal dangling `\\left` / `\\right` tokens without a delimiter and auto-balance
        unmatched `\\left<d>` or `\\right<d>` so compilation never fails."""
        if r"\left" not in s and r"\right" not in s:
            return s

        out: list[str] = []
        i = 0
        n = len(s)
        balance = 0
        lr_token_re = re.compile(r"\\(left|right)(?![A-Za-z])")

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
                out.append(m.group(0))
                out.append(dm.group(0))
            else:
                if balance == 0:
                    out.insert(0, r"\left. ")
                else:
                    balance -= 1
                out.append(m.group(0))
                out.append(dm.group(0))
            i = m.end() + dm.end()

        joined = "".join(out).strip()
        if balance > 0:
            joined = joined + (r" \right." * balance)
        return joined or r"\,"

    @staticmethod
    def _extract_braced_group(s: str, pos: int) -> Optional[Tuple[str, int]]:
        """Extract a balanced `{...}` argument starting at or after whitespace from `pos`."""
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

    @staticmethod
    def _format_si_number(num_str: str) -> str:
        raw = (num_str or "").strip()
        if not raw or raw == "□":
            return raw
        raw = raw.replace("+-", r"\pm ")
        m_sci = re.fullmatch(r"([+-]?\d+(?:[.,]\d+)?)\s*[eE]\s*([+-]?\d+)", raw)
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

        si_macros = (
            (r"\celsius", r"^{\circ}\mathrm{C}"),
            (r"\fahrenheit", r"^{\circ}\mathrm{F}"),
            (r"\ohm", r"\Omega"),
            (r"\micro", r"\mu "),
            (r"\angstrom", r"\text{Å}"),
            (r"\degree", r"^{\circ}"),
            (r"\percent", r"\%"),
            (r"\per", "/"),
            (r"\squared", "^{2}"),
            (r"\cubed", "^{3}"),
            (r"\kilogram", "kg"),
            (r"\gram", "g"),
            (r"\metre", "m"),
            (r"\meter", "m"),
            (r"\second", "s"),
            (r"\ampere", "A"),
            (r"\kelvin", "K"),
            (r"\mole", "mol"),
            (r"\candela", "cd"),
            (r"\newton", "N"),
            (r"\pascal", "Pa"),
            (r"\joule", "J"),
            (r"\watt", "W"),
            (r"\volt", "V"),
            (r"\hertz", "Hz"),
            (r"\tesla", "T"),
            (r"\weber", "Wb"),
            (r"\farad", "F"),
            (r"\henry", "H"),
            (r"\siemens", "S"),
            (r"\coulomb", "C"),
            (r"\litre", "L"),
            (r"\liter", "L"),
            (r"\nano", "n"),
            (r"\milli", "m"),
            (r"\centi", "c"),
            (r"\kilo", "k"),
            (r"\mega", "M"),
            (r"\giga", "G"),
            (r"\tera", "T"),
        )
        for mac, rep in si_macros:
            u = re.sub(re.escape(mac) + r"(?![A-Za-z])", lambda _m, r=rep: r, u)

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
                    if cmd in (r"\mathrm", r"\text", r"\mathbf"):
                        grp = OMMLEngine._extract_braced_group(u, j)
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
        return OMMLEngine._format_ce_chemistry(lbl)

    @staticmethod
    def _format_ce_species(tok: str) -> str:
        s = tok.strip()
        if not s or s == "□":
            return s

        # Hydrate dot inside a single token: `CuSO4.5H2O` -> `CuSO4 \cdot 5H2O`
        hydrate_parts = re.split(r"(?<=[A-Za-z\)\}])\.(?=\d*[A-Z\[])", s)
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
                        grp = OMMLEngine._extract_braced_group(s, j)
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
                grp = OMMLEngine._extract_braced_group(s, i + 1)
                if grp is not None:
                    out.append(f"{ch}{{{grp[0]}}}")
                    i = grp[1]
                elif i + 1 < n:
                    out.append(f"{ch}{{{s[i + 1]}}}")
                    i += 2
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

        # Split into top-level whitespace-delimited tokens (preserving `{...}` and `[...]`)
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
        for _pass in range(4):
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
                if kind in ("SI", "qty"):
                    g1 = OMMLEngine._extract_braced_group(s, cur)
                    if g1 is None:
                        out.append(m.group(0))
                        i = cur
                        continue
                    g2 = OMMLEngine._extract_braced_group(s, g1[1])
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
                    g1 = OMMLEngine._extract_braced_group(s, cur)
                    if g1 is None:
                        out.append(m.group(0))
                        i = cur
                        continue
                    out.append(OMMLEngine._format_si_number(g1[0]))
                    i = g1[1]
                    changed = True
                elif kind == "unit":
                    g1 = OMMLEngine._extract_braced_group(s, cur)
                    if g1 is None:
                        out.append(m.group(0))
                        i = cur
                        continue
                    out.append(OMMLEngine._format_si_unit(g1[0]))
                    i = g1[1]
                    changed = True
                elif kind == "ce":
                    g1 = OMMLEngine._extract_braced_group(s, cur)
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
    def normalize_latex(
        latex: str,
        macros: Dict[str, str] | None = None,
        tag_explicit_dfrac: bool = False,
    ) -> tuple[str, list[str]]:
        """Normalize LaTeX dialects before feeding into latex2mathml.
        Returns (normalized_latex, upright_tokens_table)."""
        cleaned_in = (
            latex.replace("\u200b", "")
            .replace("\u200a", "")
            .replace("\u2060", "")
            .replace("\u2061", "")
            .replace("\u2062", "")
            .replace("\u2063", "")
            .replace("\u2064", "")
            .replace("\ufeff", "")
        )
        s = OMMLEngine.strip_delimiters(cleaned_in)
        s = OMMLEngine.expand_macros(s, macros)
        # Expand built-in catalog zero-hole shorthands (`\sumi`, `\limn`) so direct Ctrl+Enter / preview always works
        s = re.sub(r"\\sumi(?![A-Za-z])", r"\\sum_{i=1}^{n}", s)
        s = re.sub(r"\\limn(?![A-Za-z])", r"\\lim_{n \\to \\infty}", s)
        s = OMMLEngine._expand_stem_domain_macros(s)

        # Map \begin{align} / \begin{aligned} / \begin{split} -> \begin{align*} (never inject fake (1)/(2) numbers inside matrix!)
        s = re.sub(r"\\(begin|end)\{(?:align|aligned|split)\}", r"\\\1{align*}", s)

        # Rewrite \not=, \not\equiv, \not\in, etc. into single Unicode negated glyphs (zero <m:phant>!)
        for pat, rep in _NOT_NEGATION_REWRITES:
            s = re.sub(pat, rep, s)

        # Heal dangling or unmatched \left / \right modifiers
        s = OMMLEngine._heal_left_right_delimiters(s)

        # Strip math style switches (\displaystyle, \textstyle, \scriptstyle, \scriptscriptstyle)
        # so latex2mathml does not emit <mstyle scriptlevel="0"> (which breaks script scaling in MML2OMML)
        s = re.sub(r"\\(?:display|text|script|scriptscript)style(?![A-Za-z])\s*", "", s)

        # Normalize \mbox{...} and \hbox{...} to \text{...} with ~ converted to non-breaking space
        def _replace_textbox(match: re.Match) -> str:
            inner = match.group(1).replace("~", "\u00a0").replace(r"\ ", "\u00a0")
            return rf"\text{{{inner}}}"

        s = re.sub(r"\\(?:mbox|hbox|text)\{([^{}]*)\}", _replace_textbox, s)

        # Normalize common shorthands unsupported or quirky in strict parsers
        s = re.sub(r"\\bm(?![A-Za-z])", r"\\boldsymbol", s)
        if tag_explicit_dfrac:
            s = re.sub(r"\\dfrac\s*\{", "\\\\frac{\u2064", s)
        s = re.sub(r"\\dfrac(?![A-Za-z])", r"\\frac", s)
        s = re.sub(r"\\tfrac(?![A-Za-z])", r"\\frac", s)
        s = re.sub(r"\\dbinom(?![A-Za-z])", r"\\binom", s)
        s = re.sub(r"\\tbinom(?![A-Za-z])", r"\\binom", s)
        s = re.sub(r"\\implies(?![A-Za-z])", r"\\Longrightarrow", s)
        s = re.sub(r"\\iff(?![A-Za-z])", r"\\Longleftrightarrow", s)

        # Normalize AMS / LaTeX symbols not natively mapped by latex2mathml
        for cmd, rep in _LATEX_CMD_FALLBACKS:
            pattern = re.escape(cmd) + (r"(?![A-Za-z])" if cmd[-1].isalpha() else "")
            s = re.sub(pattern, lambda _m, r=rep: r, s)

        # Normalize unbraced \frac5{12}, \frac{\pi}8, \sqrt2, etc.
        s = OMMLEngine._normalize_unbraced_frac_and_sqrt(s)

        # Capture \operatorname{...} and simple \mathrm{...} blocks so upright operator names
        # (arg max, rank, tr, Var) and single-letter \mathrm{d}, \mathrm{e}, \mathrm{i}
        # preserve explicit upright styling in MathML/OMML
        upright_tokens: list[str] = []

        def _replace_operatorname(match: re.Match) -> str:
            raw_op = match.group(1).strip()
            cleaned = re.sub(r"\\[,:;!]\s*|\\\s+", "\u2009", raw_op)
            cleaned = cleaned.replace("~", "\u2009")
            if cleaned and not re.search(r"\\[A-Za-z]", cleaned):
                idx = len(upright_tokens)
                upright_tokens.append(cleaned)
                return rf"\text{{{_UPRIGHT_PREFIX}{idx}E}}"
            return rf"\mathrm{{{raw_op}}}"

        s = re.sub(r"\\operatorname\*?\{([^{}]*)\}", _replace_operatorname, s)

        def _replace_mathrm(match: re.Match) -> str:
            content = match.group(1)
            if content and re.fullmatch(r"[A-Za-z0-9]+", content):
                idx = len(upright_tokens)
                upright_tokens.append(content)
                return rf"\text{{{_UPRIGHT_PREFIX}{idx}E}}"
            return rf"\text{{{content}}}"

        s = re.sub(r"\\mathrm\{([^{}]*)\}", _replace_mathrm, s)
        return s, upright_tokens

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
                    if not is_stretchy and not form_c:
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
                elif t in ("\u2a7d", "\u2a7e", "\u2a0c"):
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
                if lname in ("msub", "msubsup") and len(el) >= 2:
                    base_txt = "".join(el[0].itertext()).strip()
                    norm_base = re.sub(r"[\s\u2006\u2009]+", " ", base_txt)
                    if norm_base in _MOVABLE_LIMIT_OPS or el[0].get("movablelimits") == "true":
                        el.tag = f"{{{MML_NS}}}{'munder' if lname == 'msub' else 'munderover'}"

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
            OMMLEngine._apply_wrpr_style(
                wrpr,
                math_font=run_font,
                half_pt_val=_half_pt_for(mr, wrpr),
                include_east_asia=not has_cjk,
            )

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
        such as `\\sum_{1}^{2}`, `\\int_0^1`, or `\\lim_{x\\to 0}` stands alone without a trailing operand."""
        for tag_name in ("nary", "limLow", "limUpp"):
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
        omml_matrices = list(omml_root.iter(f"{{{M_NS}}}m"))
        if len(mtables) == len(omml_matrices):
            for mtable, m_el in zip(mtables, omml_matrices):
                col_aligns: list[str] = []
                for mtr in mtable.findall(f"{{{MML_NS}}}mtr"):
                    mtds = mtr.findall(f"{{{MML_NS}}}mtd")
                    if mtds:
                        col_aligns = [
                            (mtd.get("columnalign") or "center").strip().lower()
                            for mtd in mtds
                        ]
                        break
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
                    mt.text = base_txt + chr_val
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
        parent_map = {child: parent for parent in omml_root.iter() for child in parent}

        def _is_top_display_level(node: ET._Element) -> bool:
            cur = parent_map.get(node)
            while cur is not None:
                if ET.QName(cur).localname in script_containers:
                    return False
                cur = parent_map.get(cur)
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
            sub_hide_el = nary_pr.find(f"{{{M_NS}}}subHide") if nary_pr is not None else None
            sup_hide_el = nary_pr.find(f"{{{M_NS}}}supHide") if nary_pr is not None else None

            sub_el = nary.find(f"{{{M_NS}}}sub")
            sup_el = nary.find(f"{{{M_NS}}}sup")
            e_el = nary.find(f"{{{M_NS}}}e")
            if e_el is None:
                e_el = ET.SubElement(nary, f"{{{M_NS}}}e")

            if chr_val in _INTEGRAL_CHARS:
                tall_integral_narys.add(nary)
                if cls._is_omml_arg_empty(e_el):
                    e_el.append(cls._make_invisible_operand_run())
                if not strip_nary_height_strut:
                    e_el.append(cls._make_invisible_display_height_strut(rows=3))
                continue

            parent = parent_map.get(nary)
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

        parent_map = {child: parent for parent in omml_root.iter() for child in parent}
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

        has_explicit_displaystyle = bool(re.search(r"\\displaystyle(?![A-Za-z])", latex or ""))
        effective_display_style = bool(display_math_style or has_explicit_displaystyle)
        tag_dfrac = (not display) and (not effective_display_style) and bool(
            re.search(r"\\dfrac(?![A-Za-z])", latex or "")
        )

        norm_latex, upright_tokens = self.normalize_latex(
            latex,
            macros,
            tag_explicit_dfrac=tag_dfrac,
        )
        if not norm_latex:
            raise ValueError("LaTeX 公式内容为空")

        use_display_style = display or effective_display_style
        mml_str = l2m.convert(norm_latex, display="block" if display else "inline")
        mml_root = ET.fromstring(mml_str.encode("utf-8"))
        self._postprocess_mathml(mml_root, upright_tokens, display_style=use_display_style)

        if self._xslt is not None:
            omml_doc = self._xslt(mml_root)
            omml_root = omml_doc.getroot()
        else:
            from wordtex.mml2omml_fallback import mathml_to_omml_fallback

            omml_root = mathml_to_omml_fallback(mml_root)
        if omml_root is None:
            raise RuntimeError("MathML → OMML 转换器未生成有效的 OMML 节点")

        # Post-fix: MML2OMML sometimes ignores mathvariant="normal" on <mi> of length > 1
        upright_words = {
            (mi.text or "").strip()
            for mi in mml_root.iter(f"{{{MML_NS}}}mi")
            if mi.get("mathvariant") == "normal" and (mi.text or "").strip()
        }
        if upright_words:
            for mr in omml_root.iter(f"{{{M_NS}}}r"):
                mt = mr.find(f"{{{M_NS}}}t")
                if mt is not None and (mt.text or "").strip() in upright_words:
                    mrpr = mr.find(f"{{{M_NS}}}rPr")
                    if mrpr is None:
                        mrpr = ET.Element(f"{{{M_NS}}}rPr")
                        mr.insert(0, mrpr)
                    if mrpr.find(f"{{{M_NS}}}sty") is None and mrpr.find(f"{{{M_NS}}}nor") is None:
                        sty = ET.SubElement(mrpr, f"{{{M_NS}}}sty")
                        sty.set(f"{{{M_NS}}}val", "p")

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
            for f_el in omml_root.iter(f"{{{M_NS}}}f"):
                num_el = f_el.find(f"{{{M_NS}}}num")
                den_el = f_el.find(f"{{{M_NS}}}den")
                if num_el is None:
                    continue
                found_tag = False
                for mr in list(num_el.iter(f"{{{M_NS}}}r")):
                    mt = mr.find(f"{{{M_NS}}}t")
                    if mt is not None and mt.text and "\u2064" in mt.text:
                        found_tag = True
                        mt.text = mt.text.replace("\u2064", "")
                if found_tag:
                    scaled_nodes.add(num_el)
                    if den_el is not None:
                        scaled_nodes.add(den_el)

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
        use_sdt_wrapper: bool = False,
        axmath_display_style: Optional[bool] = None,
        strip_nary_height_strut: bool = False,
    ) -> str:
        """Build a complete Word `pkg:package` XML string ready for `Range.InsertXML()`.

        By default (`use_sdt_wrapper=False`), emits a 100% pure native `<w:p><m:oMath>...</m:oMath></w:p>`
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

        if embed_metadata:
            tag_val = self.encode_latex_tag(raw_clean)
            if use_sdt_wrapper:
                sdt_xml = (
                    f'<w:sdt><w:sdtPr><w:alias w:val="WordTeX"/><w:tag w:val="{tag_val}"/>'
                    f'<w15:appearance w15:val="hidden"/></w:sdtPr>'
                    f"<w:sdtContent>{omml_xml}</w:sdtContent></w:sdt>"
                )
                if display:
                    body_content = f'<w:p><w:pPr><w:jc w:val="center"/></w:pPr>{sdt_xml}</w:p>'
                else:
                    body_content = f"<w:p>{sdt_xml}</w:p>"
            else:
                if display:
                    body_content = (
                        f'<!--{tag_val}--><w:p><w:pPr><w:jc w:val="center"/></w:pPr>{omml_xml}</w:p>'
                    )
                else:
                    body_content = f"<!--{tag_val}--><w:p>{omml_xml}</w:p>"
        else:
            if display:
                body_content = f'<w:p><w:pPr><w:jc w:val="center"/></w:pPr>{omml_xml}</w:p>'
            else:
                body_content = f"<w:p>{omml_xml}</w:p>"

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

    @staticmethod
    def restyle_word_openxml_font(
        word_open_xml: str,
        math_font: str,
        font_size_pt: float | None = None,
    ) -> str:
        """Rewrite all `<m:r>` math runs and `<m:ctrlPr>` properties in a `WordOpenXML`
        document package to `math_font` (and optional `font_size_pt`)."""
        root = ET.fromstring(word_open_xml.encode("utf-8"))
        OMMLEngine.inject_math_font(root, math_font, font_size_pt=font_size_pt)
        return ET.tostring(root, encoding="unicode")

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
        result = cls._decompile_omml_node(omath)
        for invis in ("\u200b", "\u200a", "\u2060", "\u2061", "\u2062", "\u2063", "\ufeff"):
            result = result.replace(invis, "")
        result = result.strip()
        return result or None

    @classmethod
    def _decompile_omml_node(cls, node: ET._Element) -> str:
        tag = ET.QName(node).localname

        if tag.endswith("Pr") or tag == "phant":
            return ""

        if tag == "eqArr" and cls._is_invisible_height_strut_eqarr(node):
            return ""

        if tag in ("oMath", "oMathPara", "e", "num", "den", "sub", "sup", "deg", "lim", "fName"):
            return "".join(cls._decompile_omml_node(ch) for ch in node)

        if tag == "r":
            t_el = node.find(f"{{{M_NS}}}t")
            txt = (t_el.text or "") if t_el is not None else ""
            return cls._unicode_math_to_latex(txt)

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
                return rf"\binom{{{n_s}}}{{{d_s}}}"
            return rf"\frac{{{n_s}}}{{{d_s}}}"

        if tag == "rad":
            deg = node.find(f"{{{M_NS}}}deg")
            e = node.find(f"{{{M_NS}}}e")
            deg_s = cls._decompile_omml_node(deg).strip() if deg is not None else ""
            e_s = cls._decompile_omml_node(e) if e is not None else ""
            if deg_s:
                return rf"\sqrt[{deg_s}]{{{e_s}}}"
            return rf"\sqrt{{{e_s}}}"

        if tag == "sSup":
            e = node.find(f"{{{M_NS}}}e")
            sup = node.find(f"{{{M_NS}}}sup")
            e_raw = cls._decompile_omml_node(e) if e is not None else ""
            sup_s = cls._decompile_omml_node(sup) if sup is not None else ""
            if not e_raw.strip() and not sup_s.strip():
                return ""
            return f"{cls._wrap_atom(e_raw)}^{{{sup_s}}}"

        if tag == "sSub":
            e = node.find(f"{{{M_NS}}}e")
            sub = node.find(f"{{{M_NS}}}sub")
            e_raw = cls._decompile_omml_node(e) if e is not None else ""
            sub_s = cls._decompile_omml_node(sub) if sub is not None else ""
            if not e_raw.strip() and not sub_s.strip():
                return ""
            return f"{cls._wrap_atom(e_raw)}_{{{sub_s}}}"

        if tag == "sSubSup":
            e = node.find(f"{{{M_NS}}}e")
            sub = node.find(f"{{{M_NS}}}sub")
            sup = node.find(f"{{{M_NS}}}sup")
            e_raw = cls._decompile_omml_node(e) if e is not None else ""
            sub_s = cls._decompile_omml_node(sub) if sub is not None else ""
            sup_s = cls._decompile_omml_node(sup) if sup is not None else ""
            if not e_raw.strip() and not sub_s.strip() and not sup_s.strip():
                return ""
            return f"{cls._wrap_atom(e_raw)}_{{{sub_s}}}^{{{sup_s}}}"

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
            # Check if single child is a matrix <m:m>
            if len(inner_e) == 1:
                m_child = inner_e[0].find(f"{{{M_NS}}}m")
                if m_child is not None and len(inner_e[0]) == 1:
                    rows_tex = cls._decompile_matrix_rows(m_child)
                    env_map = {
                        ("[", "]"): "bmatrix",
                        ("(", ")"): "pmatrix",
                        ("|", "|"): "vmatrix",
                        ("‖", "‖"): "Vmatrix",
                        ("{", "}"): "Bmatrix",
                        ("{", ""): "cases",
                    }
                    env = env_map.get((beg, end))
                    if env:
                        return rf"\begin{{{env}}} {rows_tex} \end{{{env}}}"
            body = ", ".join(cls._decompile_omml_node(ch) for ch in inner_e)
            l_delim = r"\{" if beg == "{" else (beg or ".")
            r_delim = r"\}" if end == "}" else (end or ".")
            return rf"\left{l_delim} {body} \right{r_delim}"

        if tag == "m":
            rows_tex = cls._decompile_matrix_rows(node)
            return rf"\begin{{matrix}} {rows_tex} \end{{matrix}}"

        if tag == "acc":
            chr_el = node.find(f".//{{{M_NS}}}chr")
            acc_char = chr_el.get(f"{{{M_NS}}}val", "\u0302") if chr_el is not None else "\u0302"
            e = node.find(f"{{{M_NS}}}e")
            e_s = cls._decompile_omml_node(e) if e is not None else ""
            acc_map = {
                "\u0302": r"\hat",
                "\u02c6": r"\hat",
                "^": r"\hat",
                "\u0304": r"\bar",
                "\u0305": r"\overline",
                "\u20d7": r"\vec",
                "\u20d6": r"\overleftarrow",
                "\u0303": r"\tilde",
                "\u02dc": r"\tilde",
                "~": r"\tilde",
                "\u0307": r"\dot",
                "\u0308": r"\ddot",
                "\u0306": r"\breve",
                "\u02d8": r"\breve",
                "\u030c": r"\check",
                "\u02c7": r"\check",
                "\u0300": r"\grave",
                "\u0301": r"\acute",
            }
            cmd = acc_map.get(acc_char, r"\hat")
            return rf"{cmd}{{{e_s}}}"

        if tag == "groupChr":
            chr_el = node.find(f".//{{{M_NS}}}chr")
            pos_el = node.find(f".//{{{M_NS}}}pos")
            ch_val = chr_el.get(f"{{{M_NS}}}val", "") if chr_el is not None else ""
            pos_val = pos_el.get(f"{{{M_NS}}}val", "bot") if pos_el is not None else "bot"
            e = node.find(f"{{{M_NS}}}e")
            e_s = cls._decompile_omml_node(e) if e is not None else ""
            if ch_val == "\u23de" or pos_val == "top":
                return rf"\overbrace{{{e_s}}}"
            return rf"\underbrace{{{e_s}}}"

        if tag == "bar":
            bar_pr = node.find(f"{{{M_NS}}}barPr")
            pos_el = bar_pr.find(f"{{{M_NS}}}pos") if bar_pr is not None else None
            pos_val = pos_el.get(f"{{{M_NS}}}val", "top") if pos_el is not None else "top"
            e = node.find(f"{{{M_NS}}}e")
            e_s = cls._decompile_omml_node(e) if e is not None else ""
            if pos_val == "bot":
                return rf"\underline{{{e_s}}}"
            return rf"\overline{{{e_s}}}" if len(e_s.strip()) > 1 else rf"\bar{{{e_s}}}"

        if tag == "limLow":
            e = node.find(f"{{{M_NS}}}e")
            lim = node.find(f"{{{M_NS}}}lim")
            e_s = cls._decompile_omml_node(e).strip() if e is not None else ""
            lim_s = cls._decompile_omml_node(lim).strip() if lim is not None else ""
            if e_s in ("lim", "max", "min", "sup", "inf", "det", "gcd", "Pr", "hom", "ker", "dim", "arg"):
                e_s = "\\" + e_s
            return rf"{e_s}_{{{lim_s}}}" if lim_s else e_s

        if tag == "limUpp":
            e = node.find(f"{{{M_NS}}}e")
            lim = node.find(f"{{{M_NS}}}lim")
            e_s = cls._decompile_omml_node(e).strip() if e is not None else ""
            lim_s = cls._decompile_omml_node(lim).strip() if lim is not None else ""
            if lim_s in ("^", "\u02c6", "\u0302"):
                return rf"\hat{{{e_s}}}" if len(e_s) <= 1 else rf"\widehat{{{e_s}}}"
            if lim_s in ("~", "\u02dc", "\u0303"):
                return rf"\tilde{{{e_s}}}" if len(e_s) <= 1 else rf"\widetilde{{{e_s}}}"
            return rf"{e_s}^{{{lim_s}}}" if lim_s else e_s

        if tag == "func":
            fn = node.find(f"{{{M_NS}}}fName")
            e = node.find(f"{{{M_NS}}}e")
            fn_s = cls._decompile_omml_node(fn).strip() if fn is not None else ""
            e_s = cls._decompile_omml_node(e) if e is not None else ""
            if fn_s in ("sin", "cos", "tan", "ln", "log", "exp", "lim", "max", "min", "sup", "inf", "det"):
                fn_s = "\\" + fn_s
            return f"{fn_s} {e_s}"

        # Generic fallback: concatenate child nodes
        return "".join(cls._decompile_omml_node(ch) for ch in node if not ET.QName(ch).localname.endswith("Pr"))

    @classmethod
    def _decompile_matrix_rows(cls, m_node: ET._Element) -> str:
        rows = []
        for mr in m_node.findall(f"{{{M_NS}}}mr"):
            cells = [cls._decompile_omml_node(e) for e in mr.findall(f"{{{M_NS}}}e")]
            rows.append(" & ".join(cells))
        return r" \\ ".join(rows)

    @staticmethod
    def _wrap_atom(s: str) -> str:
        s = s.strip()
        if len(s) <= 1 or re.fullmatch(r"\\[A-Za-z]+", s):
            return s
        return f"{{{s}}}"

    @staticmethod
    def _unicode_math_to_latex(text: str) -> str:
        symbol_map = {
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
            "ℝ": r"\mathbb{R}", "ℕ": r"\mathbb{N}", "ℤ": r"\mathbb{Z}",
            "ℚ": r"\mathbb{Q}", "ℂ": r"\mathbb{C}", "𝔼": r"\mathbb{E}", "ℒ": r"\mathcal{L}",
        }
        combining_acc_map = {
            "\u20d7": r"\vec",
            "\u20d6": r"\overleftarrow",
            "\u0307": r"\dot",
            "\u0308": r"\ddot",
            "\u0302": r"\hat",
            "\u0303": r"\tilde",
            "\u0300": r"\grave",
            "\u0301": r"\acute",
            "\u0306": r"\breve",
            "\u030c": r"\check",
        }
        cleaned = text.replace("\u200b", "").replace("\u200a", "").replace("\u2060", "").replace("\ufeff", "")
        out: list[str] = []
        for ch in cleaned:
            if ch in combining_acc_map and out:
                prev = out.pop().strip()
                out.append(rf"{combining_acc_map[ch]}{{{prev}}}")
            elif ch in ("\u2009", "\u2005"):
                out.append(" ")
            elif ch == "\u2003":
                out.append(r" \quad ")
            elif ch in symbol_map:
                out.append(symbol_map[ch])
            elif 0x1D400 <= ord(ch) <= 0x1D419:
                out.append(rf"\mathbf{{{chr(ord('A') + ord(ch) - 0x1D400)}}}")
            elif 0x1D41A <= ord(ch) <= 0x1D433:
                out.append(rf"\mathbf{{{chr(ord('a') + ord(ch) - 0x1D41A)}}}")
            else:
                out.append(ch)
        return "".join(out)
