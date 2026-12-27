"""Configuration management for WordTeX."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

if sys.platform == "win32":
    import winreg

from wordtex.i18n import DEFAULT_LANGUAGE, normalize_language
from wordtex.logger import get_logger

_log = get_logger("config")

CURRENT_CONFIG_VERSION = 8

# The only files WordTeX owns inside a configuration directory
CONFIG_DATA_FILES: Tuple[str, ...] = ("config.json", "usage.json")

# Short back-off (seconds) while antivirus / sync clients briefly hold a file; saves run on the UI
# thread, so the total stays below 0.2 s.
_IO_RETRY_DELAYS: Tuple[float, ...] = (0.02, 0.05, 0.1)


class ConfigWriteBlockedError(OSError):
    """Saving is refused for this session because it could overwrite user data that was not loaded."""


@dataclass(frozen=True)
class _DataDirState:
    key: Tuple[str, ...]
    path: Path
    source: str = "default"  # "default" | "pointer" | "env"
    block_reason: str = ""
    blocked_dir: Optional[Path] = None
    warning: str = ""


_DATA_DIR_STATE: Dict[str, Optional[_DataDirState]] = {"current": None}
_BLOCKED_FILES: Dict[str, str] = {}
_LOAD_WARNINGS: Dict[str, str] = {}
# Files missing from a custom folder when loaded; if one shows up later it is newer than our defaults
_ABSENT_FILES: Set[str] = set()


def reset_config_runtime_state() -> None:
    """Forget the resolved data directory, blocked files, and load warnings (used by tests)."""
    _DATA_DIR_STATE["current"] = None
    _BLOCKED_FILES.clear()
    _LOAD_WARNINGS.clear()
    _ABSENT_FILES.clear()


def _path_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _read_bytes_with_retry(target: Path) -> Optional[bytes]:
    """Return the file's bytes, or `None` when it does not exist. Raises `OSError` if it stays unreadable."""
    for delay in (*_IO_RETRY_DELAYS, None):
        try:
            return target.read_bytes()
        except FileNotFoundError:
            return None
        except OSError:
            if delay is None:
                raise
            time.sleep(delay)
    return None


def _backup_bytes(target: Path, raw: bytes) -> Optional[Path]:
    """Keep `raw` as `<name>.bak` (or `.bak.1`, `.bak.2`, ... when a different backup already exists)."""
    try:
        for idx in range(1000):
            bak = target.with_name(target.name + (".bak" if idx == 0 else f".bak.{idx}"))
            existing = _read_bytes_with_retry(bak)
            if existing == raw:
                return bak
            if existing is None:
                _atomic_write_bytes(bak, raw)
                return bak
    except OSError as exc:
        _log.warning("Failed to back up %s: %s", target, exc)
    return None


def _clear_load_warning(target: Path) -> None:
    key = _path_key(target)
    if key not in _BLOCKED_FILES:
        _LOAD_WARNINGS.pop(key, None)


def _note_absent(target: Path) -> None:
    state = _DATA_DIR_STATE["current"]
    if state is not None and state.source == "pointer" and _path_key(target.parent) == _path_key(state.path):
        _ABSENT_FILES.add(_path_key(target))


def _note_unreadable(target: Path, exc: OSError) -> None:
    key = _path_key(target)
    _BLOCKED_FILES[key] = f"{target.name} 本次启动时无法读取，为避免覆盖原有数据，本次不会写回。请重启 WordTeX 后再试。"
    _LOAD_WARNINGS[key] = (
        f"无法读取 {target}（可能正被其他程序占用）。本次使用默认数据运行，更改不会保存；"
        "请关闭占用该文件的程序后重启 WordTeX。"
    )
    _log.warning("Cannot read %s, writes are blocked for this session: %s", target, exc)


def _note_damaged(target: Path, raw: bytes, detail: str) -> None:
    """Back up a damaged file and record a user-facing warning. Without a backup, writes are blocked."""
    key = _path_key(target)
    if not raw.strip(b"\x00 \t\r\n"):
        _LOAD_WARNINGS[key] = f"{target} 内容为空，已改用默认数据。"
        _log.warning("%s is empty, using defaults", target)
        return
    bak = _backup_bytes(target, raw)
    if bak is None:
        _BLOCKED_FILES[key] = f"{target.name} 已损坏且无法创建备份，为保留原文件，本次不会写回。"
        _LOAD_WARNINGS[key] = f"{target} {detail}，但无法创建备份。为保留原文件，本次更改不会保存。"
    else:
        _LOAD_WARNINGS[key] = f"{target} {detail}。原文件已备份到：{bak}"
    _log.warning("%s: %s (backup: %s)", target, detail, bak)


def config_dir_has_data(path: Path) -> bool:
    """Whether `path` already holds WordTeX data (`config.json` or `usage.json`)."""
    try:
        return any((Path(path) / name).is_file() for name in CONFIG_DATA_FILES)
    except OSError:
        # Unknown content: report data so that callers ask before overwriting anything
        return True


EDIT_HOTKEY_PRESETS: List[Tuple[str, str]] = [
    ("Ctrl+\\", r"Ctrl + \ (推荐，与 Word 零冲突)"),
    ("Ctrl+Shift+L", "Ctrl + Shift + L"),
    ("Ctrl+;", "Ctrl + ;"),
    ("Alt+=", "Alt + = (接管 Word 原生公式键)"),
]

FONT_SIZE_PRESETS: List[Tuple[float, str]] = [
    (0.0, "跟随当前段落字号"),
    (10.5, "五号 (10.5 pt)"),
    (11.0, "11 pt"),
    (12.0, "小四 (12 pt，标准推荐)"),
    (14.0, "四号 (14 pt)"),
]

MACRO_EXPAND_MODES: List[Tuple[str, str]] = [
    ("auto", "自动展开为标准 LaTeX（推荐）"),
    ("on_tab", "仅按 Tab 补全时展开"),
    ("keep", "不展开（输入框直接显示简写）"),
]

_MOD_ALIASES: Dict[str, str] = {
    "ctrl": "Ctrl",
    "control": "Ctrl",
    "shift": "Shift",
    "alt": "Alt",
    "win": "Win",
    "meta": "Win",
}


def split_hotkey_tokens(hotkey: str) -> Tuple[List[str], str]:
    """Parse a shortcut string like `'Ctrl+\\\\'` or `'Alt+='` into `(['Ctrl'], '\\\\')`."""
    cleaned = (hotkey or "").split("(")[0].strip()
    if not cleaned:
        return ["Ctrl"], "\\"
    mods: List[str] = []
    rest = cleaned
    while "+" in rest:
        head, tail = rest.split("+", 1)
        h_norm = _MOD_ALIASES.get(head.strip().lower())
        if h_norm and tail.strip():
            if h_norm not in mods:
                mods.append(h_norm)
            rest = tail.strip()
        else:
            break
    key = rest.strip()
    if len(key) == 1 and key.isalpha():
        key = key.upper()
    return (mods, key) if key else (["Ctrl"], "\\")


def format_hotkey_display(hotkey: str, spaced: bool = True) -> str:
    """Format a config shortcut string for UI badges (`'Ctrl + \\\\'` or `'Ctrl+\\\\'`)."""
    mods, key = split_hotkey_tokens(hotkey)
    sep = " + " if spaced else "+"
    return sep.join([*mods, key]) if mods else key


MACRO_CATEGORIES: List[str] = [
    "希腊字母",
    "上下标",
    "数集与字体",
    "微积分与导数",
    "数学符号",
    "常用算子",
    "物理与化学",
    "自定义",
]

# Categorized default macro groups combining WordTeX academic defaults with
# zero-conflict high-speed shorthands adapted from QTH1225/Mynvim_config.
# Standard LaTeX primitives such as \gg (≫), \ll (≪), \: (medium space),
# and WordTeX's \dd/\ee/\ii are intentionally preserved without collision.
DEFAULT_MACRO_GROUPS: Dict[str, Dict[str, str]] = {
    "希腊字母": {
        r"\aa": r"\alpha",
        r"\bb": r"\beta",
        r"\cc": r"\chi",
        r"\gm": r"\gamma",
        r"\Gm": r"\Gamma",
        r"\DD": r"\Delta",
        r"\eps": r"\epsilon",
        r"\veps": r"\varepsilon",
        r"\zet": r"\zeta",
        r"\the": r"\theta",
        r"\The": r"\Theta",
        r"\kap": r"\kappa",
        r"\lam": r"\lambda",
        r"\Lam": r"\Lambda",
        r"\sig": r"\sigma",
        r"\Sig": r"\Sigma",
        r"\ome": r"\omega",
        r"\Ome": r"\Omega",
        # Aliases adapted from tianhao.blog/05tools/latex-snippets
        r"\@e": r"\epsilon",
        r"\:e": r"\varepsilon",
        r"\@z": r"\zeta",
        r"\@t": r"\theta",
        r"\@T": r"\Theta",
        r"\@k": r"\kappa",
        r"\@l": r"\lambda",
        r"\@L": r"\Lambda",
        r"\@m": r"\mu",
        r"\@r": r"\rho",
        r"\@s": r"\sigma",
        r"\@S": r"\Sigma",
        r"\@o": r"\omega",
        r"\@O": r"\Omega",
    },
    "上下标": {
        r"\sr": r"^{2}",
        r"\cb": r"^{3}",
        r"\invs": r"^{-1}",
        r"\conj": r"^{*}",
        r"\dag": r"^{\dagger}",
        r"\T": r"^{\mathrm{T}}",
        r"\jj": r"_{j}",
        r"\nn": r"_{n}",
        r"\ipp": r"_{i+1}",
        r"\jpp": r"_{j+1}",
        r"\npp": r"_{n+1}",
    },
    "数集与字体": {
        r"\R": r"\mathbb{R}",
        r"\RR": r"\mathbb{R}",
        r"\N": r"\mathbb{N}",
        r"\NN": r"\mathbb{N}",
        r"\Z": r"\mathbb{Z}",
        r"\ZZ": r"\mathbb{Z}",
        r"\Q": r"\mathbb{Q}",
        r"\C": r"\mathbb{C}",
        r"\CC": r"\mathbb{C}",
        r"\E": r"\mathbb{E}",
        r"\II": r"\mathbb{1}",
        r"\LL": r"\mathcal{L}",
        r"\HH": r"\mathcal{H}",
        r"\AA": r"\mathcal{A}",
        r"\BB": r"\mathbf{B}",
        r"\EE": r"\mathbf{E}",
        r"\dd": r"\mathrm{d}",
        r"\ee": r"\mathrm{e}",
        r"\ii": r"\mathrm{i}",
        # Unit vectors adapted from tianhao.blog/05tools/latex-snippets
        r"\:i": r"\mathbf{i}",
        r"\:j": r"\mathbf{j}",
        r"\:k": r"\mathbf{k}",
        r"\:x": r"\hat{\mathbf{x}}",
        r"\:y": r"\hat{\mathbf{y}}",
        r"\:z": r"\hat{\mathbf{z}}",
    },
    "微积分与导数": {
        r"\dtfrac": r"\frac{\mathrm{d}}{\mathrm{d}t}",
        r"\ddt": r"\frac{\mathrm{d}}{\mathrm{d}t}",
        r"\nabl": r"\nabla",
        r"\ooo": r"\infty",
        r"\2int": r"\iint",
        r"\3int": r"\iiint",
    },
    "数学符号": {
        r"\xx": r"\times",
        r"\inn": r"\in",
        r"\subeq": r"\subseteq",
        r"\prop": r"\propto",
        r"\and": r"\cap",
        r"\orr": r"\cup",
        r"\Sq": r"\square",
        r"\hba": r"\hbar",
        r"\lscr": r"\ell",
        r"\para": r"\parallel",
        r"\ox": r"\otimes",
        r"\opl": r"\oplus",
    },
    "常用算子": {
        r"\argmax": r"\operatorname{arg\,max}",
        r"\argmin": r"\operatorname{arg\,min}",
        r"\rank": r"\operatorname{rank}",
        r"\tr": r"\operatorname{tr}",
        r"\trace": r"\mathrm{Tr}",
        r"\diag": r"\operatorname{diag}",
        r"\Var": r"\operatorname{Var}",
        r"\Cov": r"\operatorname{Cov}",
        r"\re": r"\mathrm{Re}",
        r"\im": r"\mathrm{Im}",
        r"\hsin": r"\sinh",
        r"\hcos": r"\cosh",
        r"\htan": r"\tanh",
    },
    "物理与化学": {
        r"\kbt": r"k_{B}T",
        r"\msun": r"M_{\odot}",
        r"\solm": r"M_{\odot}",
        r"\hel4": r"{}^{4}_{2}\mathrm{He}",
        r"\hel3": r"{}^{3}_{2}\mathrm{He}",
    },
}

DEFAULT_MACROS: Dict[str, str] = {
    cmd: exp for grp in DEFAULT_MACRO_GROUPS.values() for cmd, exp in grp.items()
}

DEFAULT_MACRO_CATEGORIES: Dict[str, str] = {
    cmd: cat for cat, grp in DEFAULT_MACRO_GROUPS.items() for cmd in grp
}

# Blog shorthand batch added in config schema v7 (and v5 holds the remaining pre-v8 presets so
# upgrading from the oldest v1 schema preserves legacy expectations while v5/v6 -> v8 never
# resurrects deleted defaults).
_V7_NEW_MACRO_KEYS: Tuple[str, ...] = (
    r"\@e", r"\:e", r"\@z", r"\@t", r"\@T", r"\@k", r"\@l", r"\@L",
    r"\@m", r"\@r", r"\@s", r"\@S", r"\@o", r"\@O",
    r"\:i", r"\:j", r"\:k", r"\:x", r"\:y", r"\:z",
    r"\ddt", r"\2int", r"\3int", r"\para", r"\ox", r"\opl",
)
_V5_NEW_MACRO_KEYS: Tuple[str, ...] = tuple(
    k for k in DEFAULT_MACROS if k not in _V7_NEW_MACRO_KEYS and k != r"\lscr"
)


def merge_new_default_macros(
    current_macros: Dict[str, str],
    new_keys: Tuple[str, ...] | List[str],
) -> Dict[str, str]:
    """Incrementally add only newly introduced preset keys for a release migration,
    never resurrecting older default macros that a user deliberately deleted."""
    merged = dict(current_macros or {})
    for key in new_keys:
        if key not in merged and key in DEFAULT_MACROS:
            merged[key] = DEFAULT_MACROS[key]
    return merged

_GREEK_EXPANSIONS = frozenset({
    r"\alpha", r"\beta", r"\gamma", r"\delta", r"\epsilon", r"\varepsilon",
    r"\zeta", r"\eta", r"\theta", r"\vartheta", r"\iota", r"\kappa", r"\lambda",
    r"\mu", r"\nu", r"\xi", r"\pi", r"\varpi", r"\rho", r"\varrho", r"\sigma",
    r"\varsigma", r"\tau", r"\upsilon", r"\phi", r"\varphi", r"\chi", r"\psi",
    r"\omega", r"\Gamma", r"\Delta", r"\Theta", r"\Lambda", r"\Xi", r"\Pi",
    r"\Sigma", r"\Upsilon", r"\Phi", r"\Psi", r"\Omega",
})


def infer_macro_category(cmd: str, expansion: str = "") -> str:
    """Infer a sensible display category for any custom or imported macro."""
    c = (cmd or "").strip()
    e = (expansion or "").strip()
    if c in DEFAULT_MACRO_CATEGORIES:
        return DEFAULT_MACRO_CATEGORIES[c]
    if e in _GREEK_EXPANSIONS:
        return "希腊字母"
    if e.startswith(("^", "_")):
        return "上下标"
    if any(tok in e for tok in (r"\mathbb", r"\mathcal", r"\mathbf", r"\mathfrak", r"\mathscr", r"\mathrm{d}", r"\mathrm{e}", r"\mathrm{i}")):
        return "数集与字体"
    if any(tok in e for tok in (r"\operatorname", r"\sinh", r"\cosh", r"\tanh", r"\mathrm{Tr}", r"\mathrm{Re}", r"\mathrm{Im}")):
        return "常用算子"
    if any(tok in e for tok in (r"\int", r"\iint", r"\iiint", r"\oint", r"\partial", r"\nabla", r"\infty", r"\displaystyle")):
        return "微积分与导数"
    if any(tok in e for tok in (r"\odot", r"\mathrm{He}", r"k_{B}", r"\ce{", r"\SI{", r"\unit{")):
        return "物理与化学"
    if e.startswith("\\") and "{" not in e:
        return "数学符号"
    return "自定义"

KNOWN_MATH_FONTS: List[str] = [
    "Latin Modern Math",
    "New Computer Modern Math",
    "STIX Two Math",
    "XITS Math",
    "TeX Gyre Termes Math",
    "TeX Gyre Pagella Math",
    "Fira Math",
    "Libertinus Math",
    "Cambria Math",
]

BUNDLED_MATH_FONTS: Dict[str, Tuple[str, str]] = {
    "Latin Modern Math": ("latinmodern-math.otf", "Latin Modern Math (OpenType)"),
    "STIX Two Math": ("STIXTwoMath-Regular.otf", "STIX Two Math Regular (OpenType)"),
}

# Verified official CTAN HTTPS mirrors (TUNA first for fast domestic access, MIT as global fallback)
DOWNLOADABLE_MATH_FONTS: Dict[str, Tuple[str, str, Tuple[str, ...]]] = {
    "Latin Modern Math": (
        "latinmodern-math.otf",
        "Latin Modern Math (OpenType)",
        (
            "https://mirrors.tuna.tsinghua.edu.cn/CTAN/fonts/lm-math/opentype/latinmodern-math.otf",
            "https://mirrors.mit.edu/CTAN/fonts/lm-math/opentype/latinmodern-math.otf",
        ),
    ),
    "New Computer Modern Math": (
        "NewCMMath-Regular.otf",
        "New Computer Modern Math Regular (OpenType)",
        (
            "https://mirrors.tuna.tsinghua.edu.cn/CTAN/fonts/newcomputermodern/otf/NewCMMath-Regular.otf",
            "https://mirrors.mit.edu/CTAN/fonts/newcomputermodern/otf/NewCMMath-Regular.otf",
        ),
    ),
    "STIX Two Math": (
        "STIXTwoMath-Regular.otf",
        "STIX Two Math Regular (OpenType)",
        (
            "https://mirrors.tuna.tsinghua.edu.cn/CTAN/fonts/stix2-otf/STIXTwoMath-Regular.otf",
            "https://mirrors.mit.edu/CTAN/fonts/stix2-otf/STIXTwoMath-Regular.otf",
        ),
    ),
    "XITS Math": (
        "XITSMath-Regular.otf",
        "XITS Math Regular (OpenType)",
        (
            "https://mirrors.tuna.tsinghua.edu.cn/CTAN/fonts/xits/XITSMath-Regular.otf",
            "https://mirrors.mit.edu/CTAN/fonts/xits/XITSMath-Regular.otf",
        ),
    ),
    "TeX Gyre Termes Math": (
        "texgyretermes-math.otf",
        "TeX Gyre Termes Math (OpenType)",
        (
            "https://mirrors.tuna.tsinghua.edu.cn/CTAN/fonts/tex-gyre-math/opentype/texgyretermes-math.otf",
            "https://mirrors.mit.edu/CTAN/fonts/tex-gyre-math/opentype/texgyretermes-math.otf",
        ),
    ),
    "TeX Gyre Pagella Math": (
        "texgyrepagella-math.otf",
        "TeX Gyre Pagella Math (OpenType)",
        (
            "https://mirrors.tuna.tsinghua.edu.cn/CTAN/fonts/tex-gyre-math/opentype/texgyrepagella-math.otf",
            "https://mirrors.mit.edu/CTAN/fonts/tex-gyre-math/opentype/texgyrepagella-math.otf",
        ),
    ),
    "Fira Math": (
        "FiraMath-Regular.otf",
        "Fira Math Regular (OpenType)",
        (
            "https://mirrors.tuna.tsinghua.edu.cn/CTAN/fonts/firamath/FiraMath-Regular.otf",
            "https://mirrors.mit.edu/CTAN/fonts/firamath/FiraMath-Regular.otf",
        ),
    ),
    "Libertinus Math": (
        "LibertinusMath-Regular.otf",
        "Libertinus Math Regular (OpenType)",
        (
            "https://mirrors.tuna.tsinghua.edu.cn/CTAN/fonts/libertinus-fonts/otf/LibertinusMath-Regular.otf",
            "https://mirrors.mit.edu/CTAN/fonts/libertinus-fonts/otf/LibertinusMath-Regular.otf",
        ),
    ),
}

_FONT_MAGIC_HEADERS = (b"OTTO", b"\x00\x01\x00\x00", b"true", b"ttcf")
_MAX_FONT_BYTES = 32 * 1024 * 1024


def _is_https_url(url: str) -> bool:
    raw = (url or "").strip()
    if not raw:
        return False
    parsed = urllib.parse.urlparse(raw)
    return parsed.scheme.lower() == "https" and bool(parsed.hostname)


class _FontDownloadCancelled(Exception):
    """User cancelled a font download."""


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Check every redirect hop before connecting; rejects non-HTTPS targets."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_https_url(newurl):
            if fp is not None:
                fp.close()
            raise OSError("Redirected to non-HTTPS URL")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_https_url(req: urllib.request.Request, timeout: float):
    opener = urllib.request.build_opener(_HttpsOnlyRedirectHandler())
    return opener.open(req, timeout=timeout)


def _cleanup_stale_font_parts(target_dir: Path, filename: str, exclude: Optional[Path] = None) -> None:
    """Safely remove leftover `.<filename>.*.part` files from interrupted downloads."""
    prefix = f".{filename}."
    try:
        entries = list(target_dir.iterdir())
    except OSError:
        return
    for entry in entries:
        try:
            if exclude is not None and entry == exclude:
                continue
            if not (entry.name.startswith(prefix) and entry.name.endswith(".part")):
                continue
            if len(entry.name) <= len(prefix) + len(".part"):
                continue
            if not stat.S_ISREG(entry.lstat().st_mode):
                continue
            entry.unlink(missing_ok=True)
        except OSError:
            pass


def can_download_math_font(font_name: str) -> bool:
    return (font_name or "").strip() in DOWNLOADABLE_MATH_FONTS

_FONT_STEM_MAP: Dict[str, str] = {
    "latinmodern-math": "Latin Modern Math",
    "latinmodernmath": "Latin Modern Math",
    "newcmmath": "New Computer Modern Math",
    "newcomputermodernmath": "New Computer Modern Math",
    "stixtwomath": "STIX Two Math",
    "stix2math": "STIX Two Math",
    "xitsmath": "XITS Math",
    "xits-math": "XITS Math",
    "texgyretermes-math": "TeX Gyre Termes Math",
    "texgyrepagella-math": "TeX Gyre Pagella Math",
    "firamath": "Fira Math",
    "libertinusmath": "Libertinus Math",
    "cambria": "Cambria Math",
}


def _match_canonical_math_font(token: str) -> Optional[str]:
    norm = (token or "").lower().replace(" ", "").replace("_", "-")
    if not norm:
        return None
    norm_compact = norm.replace("-", "")
    for key, canonical in _FONT_STEM_MAP.items():
        if key in norm or key.replace("-", "") in norm_compact:
            return canonical
    return None


_INSTALLED_MATH_FONTS_STATE: Dict[str, Optional[List[str]]] = {"fonts": None}
_QT_BUNDLED_STATE: Dict[str, object] = {"loaded": False, "families": []}


def detect_installed_math_fonts(force_refresh: bool = False) -> List[str]:
    """Detect math fonts with fontconfig on Linux and the registry and font folders on Windows."""
    cached = _INSTALLED_MATH_FONTS_STATE["fonts"]
    if cached is not None and not force_refresh:
        return list(cached)

    if sys.platform == "linux":
        try:
            families = subprocess.check_output(
                ["fc-list", "--format=%{family}\n"], text=True, errors="replace", timeout=3
            )
        except (OSError, subprocess.SubprocessError):
            families = ""
        names = {name.strip().casefold() for line in families.splitlines() for name in line.split(",")}
        ordered = [font for font in KNOWN_MATH_FONTS if font.casefold() in names]
        _INSTALLED_MATH_FONTS_STATE["fonts"] = ordered
        return list(ordered)

    found: List[str] = []

    dirs = [
        Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts",
    ]
    for d in dirs:
        if not d.exists():
            continue
        try:
            for p in d.iterdir():
                canonical = _match_canonical_math_font(p.stem)
                if canonical and canonical not in found:
                    found.append(canonical)
        except OSError:
            continue

    font_reg_subkey = r"Software\Microsoft\Windows NT\CurrentVersion\Fonts"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, font_reg_subkey, 0, winreg.KEY_READ) as key:
                idx = 0
                while True:
                    try:
                        val_name, val_data, _ = winreg.EnumValue(key, idx)
                        idx += 1
                    except OSError:
                        break
                    for probe in (str(val_name), Path(str(val_data)).stem):
                        canonical = _match_canonical_math_font(probe)
                        if canonical and canonical not in found:
                            found.append(canonical)
        except OSError:
            continue

    ordered = [f for f in KNOWN_MATH_FONTS if f in found]
    for f in found:
        if f not in ordered:
            ordered.append(f)
    if "Cambria Math" not in ordered:
        ordered.append("Cambria Math")
    _INSTALLED_MATH_FONTS_STATE["fonts"] = list(ordered)
    return ordered


def bundled_font_path(font_name: str = "Latin Modern Math") -> Optional[Path]:
    """Locate a bundled `.otf` OpenType Math font inside `wordtex/assets/fonts/`."""
    entry = BUNDLED_MATH_FONTS.get(font_name)
    if not entry:
        return None
    filename, _ = entry
    candidates = [
        WordTeXConfig.app_root() / "wordtex" / "assets" / "fonts" / filename,
        Path(__file__).resolve().parent / "assets" / "fonts" / filename,
    ]
    for cand in candidates:
        if cand.exists() and cand.is_file():
            return cand
    return None


def list_available_bundled_fonts() -> List[str]:
    return [name for name in BUNDLED_MATH_FONTS if bundled_font_path(name) is not None]


def font_preview_specimen_path(font_name: str) -> Optional[Path]:
    """Locate a bundled pure-vector SVG specimen for an uninstalled open-source math font."""
    slug = re.sub(r"[^a-z0-9]+", "-", (font_name or "").strip().lower()).strip("-")
    if not slug:
        return None
    filename = f"{slug}.svg"
    candidates = [
        WordTeXConfig.app_root() / "wordtex" / "assets" / "font_previews" / filename,
        Path(__file__).resolve().parent / "assets" / "font_previews" / filename,
    ]
    for cand in candidates:
        if cand.exists() and cand.is_file():
            return cand
    return None


def ensure_bundled_fonts_loaded_in_qt() -> List[str]:
    """Load bundled `.otf` math fonts into the current Qt process once so live previews
    always render genuine OpenType TeX glyphs without re-parsing `.otf` files."""
    if _QT_BUNDLED_STATE["loaded"]:
        return list(_QT_BUNDLED_STATE["families"])  # type: ignore[arg-type]
    if "PyQt5.QtGui" not in sys.modules:
        return []
    loaded: List[str] = []
    try:
        from PyQt5.QtGui import QFontDatabase

        for name in BUNDLED_MATH_FONTS:
            p = bundled_font_path(name)
            if p is not None:
                fid = QFontDatabase.addApplicationFont(str(p))
                if fid >= 0:
                    loaded.extend(QFontDatabase.applicationFontFamilies(fid))
        _QT_BUNDLED_STATE["loaded"] = True
        _QT_BUNDLED_STATE["families"] = list(loaded)
    except Exception:
        pass
    return loaded


def register_font_file_in_qt(font_path: Path) -> List[str]:
    """Register an installed `.otf`/`.ttf` file into the current Qt process so previews use it immediately."""
    if "PyQt5.QtGui" not in sys.modules or not font_path.exists():
        return []
    try:
        from PyQt5.QtGui import QFontDatabase

        fid = QFontDatabase.addApplicationFont(str(font_path))
        if fid >= 0:
            fams = list(QFontDatabase.applicationFontFamilies(fid))
            existing = list(_QT_BUNDLED_STATE["families"])  # type: ignore[arg-type]
            for fam in fams:
                if fam not in existing:
                    existing.append(fam)
            _QT_BUNDLED_STATE["families"] = existing
            return fams
    except Exception:
        pass
    return []


def _resolve_user_fonts_dir(dest_fonts_dir: Optional[Path]) -> Optional[Path]:
    if dest_fonts_dir is not None:
        return Path(dest_fonts_dir)
    if sys.platform == "linux":
        return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "fonts"
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_app:
        return None
    return Path(local_app) / "Microsoft" / "Windows" / "Fonts"


def _register_per_user_font_file(dst: Path, reg_value_name: str, update_registry: bool = True) -> None:
    if update_registry and sys.platform == "linux":
        register_font_file_in_qt(dst)
    elif update_registry:
        import ctypes

        reg_path = r"Software\Microsoft\Windows NT\CurrentVersion\Fonts"
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, reg_value_name, 0, winreg.REG_SZ, str(dst))

        try:
            ctypes.windll.gdi32.AddFontResourceW(str(dst))
            res = ctypes.c_ulong(0)
            # HWND_BROADCAST=0xFFFF, WM_FONTCHANGE=0x001D, SMTO_ABORTIFHUNG=0x0002
            ctypes.windll.user32.SendMessageTimeoutW(
                0xFFFF, 0x001D, 0, 0, 0x0002, 250, ctypes.byref(res)
            )
        except Exception:
            pass

        register_font_file_in_qt(dst)

    _INSTALLED_MATH_FONTS_STATE["fonts"] = None


def install_bundled_math_font(
    font_name: str = "Latin Modern Math",
    dest_fonts_dir: Optional[Path] = None,
    update_registry: bool = True,
    lang: Optional[str] = None,
) -> Tuple[bool, str]:
    """Silently install a bundled OpenType Math font per-user (zero UAC admin rights,
    zero Word restart required via `AddFontResourceW` + `WM_FONTCHANGE`)."""
    def _ret(ok: bool, message: str) -> Tuple[bool, str]:
        if lang is not None:
            from wordtex.i18n import localize_font_message

            return ok, localize_font_message(message, lang)
        return ok, message

    entry = BUNDLED_MATH_FONTS.get(font_name)
    src = bundled_font_path(font_name)
    if not entry or src is None:
        return _ret(False, f"内置资源中未包含 {font_name} 字体文件")

    filename, reg_value_name = entry
    target_dir = _resolve_user_fonts_dir(dest_fonts_dir)
    if target_dir is None:
        return _ret(False, "无法解析当前用户的 LOCALAPPDATA 字体目录")

    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        dst = target_dir / filename
        if not dst.exists() or dst.stat().st_size != src.stat().st_size:
            shutil.copy2(src, dst)
        _register_per_user_font_file(dst, reg_value_name, update_registry=update_registry)
        return _ret(True, f"已为当前用户安装 {font_name}（无需重启 Word，立即生效）")
    except Exception as exc:
        return _ret(False, f"安装 {font_name} 失败：{exc}")


def download_and_install_math_font(
    font_name: str,
    dest_fonts_dir: Optional[Path] = None,
    update_registry: bool = True,
    timeout: float = 20.0,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    url_overrides: Optional[Tuple[str, ...]] = None,
    lang: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[bool, str]:
    """Download an open-source OpenType Math font from official CTAN HTTPS mirrors
    and install it per-user without admin rights or restarting Word."""
    def _ret(ok: bool, message: str) -> Tuple[bool, str]:
        if lang is not None:
            from wordtex.i18n import localize_font_message

            return ok, localize_font_message(message, lang)
        return ok, message

    spec = DOWNLOADABLE_MATH_FONTS.get(font_name)
    if not spec:
        return _ret(False, f"暂无 {font_name} 的在线下载地址")
    filename, reg_value_name, default_urls = spec
    urls = url_overrides if url_overrides is not None else default_urls

    target_dir = _resolve_user_fonts_dir(dest_fonts_dir)
    if target_dir is None:
        return _ret(False, "无法解析当前用户的 LOCALAPPDATA 字体目录")

    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return _ret(False, f"无法创建字体目录：{exc}")

    part_path = target_dir / f".{filename}.{uuid.uuid4().hex[:8]}.part"
    dst = target_dir / filename
    _cleanup_stale_font_parts(target_dir, filename, exclude=part_path)
    last_err = "No download URL configured"

    for url in urls:
        if cancel_event is not None and cancel_event.is_set():
            return _ret(False, "Font download cancelled")
        if not _is_https_url(str(url)):
            last_err = "Untrusted non-HTTPS URL"
            continue
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "WordTeX"}, method="GET")
            downloaded = 0
            total = 0
            with _open_https_url(req, timeout=timeout) as resp, open(part_path, "wb") as out_f:
                if cancel_event is not None and cancel_event.is_set():
                    raise _FontDownloadCancelled()
                if not _is_https_url(resp.geturl()):
                    raise OSError("Redirected to non-HTTPS URL")
                cl = (resp.headers.get("Content-Length") or "").strip()
                if cl and cl.isascii() and cl.isdigit():
                    total = int(cl)
                    if total > _MAX_FONT_BYTES:
                        raise OSError(f"Font file too large ({total} B)")
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise _FontDownloadCancelled()
                    chunk = resp.read(32768)
                    if not chunk:
                        break
                    downloaded += len(chunk)
                    if downloaded > _MAX_FONT_BYTES:
                        raise OSError(f"Font file exceeds maximum size ({_MAX_FONT_BYTES} B)")
                    out_f.write(chunk)
                    if progress_cb is not None:
                        progress_cb(downloaded, total)
                if total > 0 and downloaded != total:
                    raise OSError(f"Incomplete font download ({downloaded}/{total} B)")
                if getattr(resp, "length", None):
                    raise OSError("Incomplete font download (connection closed early)")
            if cancel_event is not None and cancel_event.is_set():
                raise _FontDownloadCancelled()
            if downloaded < 32768:
                raise OSError(f"File too small ({downloaded} B)")
            with open(part_path, "rb") as check_f:
                magic = check_f.read(4)
            if magic not in _FONT_MAGIC_HEADERS:
                raise OSError("Invalid OpenType/TrueType font header")
            for delay in (*_IO_RETRY_DELAYS, None):
                try:
                    os.replace(str(part_path), str(dst))
                    break
                except OSError:
                    if delay is None:
                        raise
                    time.sleep(delay)
            _register_per_user_font_file(dst, reg_value_name, update_registry=update_registry)
            return _ret(True, f"已下载并安装 {font_name}（无需重启 Word，立即生效）")
        except _FontDownloadCancelled:
            try:
                part_path.unlink(missing_ok=True)
            except OSError:
                pass
            return _ret(False, "Font download cancelled")
        except Exception as exc:
            last_err = str(exc)
            try:
                part_path.unlink(missing_ok=True)
            except OSError:
                pass
            _log.warning("Failed downloading font %s from %s: %s", font_name, url, exc)

    return _ret(False, last_err)


def pick_default_math_font() -> str:
    installed = detect_installed_math_fonts()
    for preferred in ("Latin Modern Math", "New Computer Modern Math", "STIX Two Math", "XITS Math"):
        if preferred in installed:
            return preferred
    return installed[0] if installed else "Latin Modern Math"


@dataclass
class WordTeXConfig:
    # Schema version used for seamless config migrations across upgrades
    config_version: int = CURRENT_CONFIG_VERSION

    # Trigger mode inside Word: "backslash" | "dollar" | "hotkey"
    trigger_mode: str = "backslash"

    # Global Word-scoped shortcut to summon popup or re-edit selected equation
    edit_hotkey: str = "Ctrl+\\"

    # Preferred OpenType Math font injected into Word equations
    math_font: str = field(default_factory=pick_default_math_font)

    # Equation font size in points (12.0 pt = 小四号 standard default; 0.0 = follow paragraph size)
    font_size_pt: float = 12.0

    # Force TeX Display Style (\displaystyle) inside inline equations; False (recommended academic
    # publishing standard) uses compact \textstyle inline and full \displaystyle for Display/Numbered
    display_math_style: bool = False

    # Equation numbering style for Ctrl+Shift+Enter: "paren" | "chapter_hyphen" | "chapter_dot" | "bracket"
    numbering_style: str = "paren"

    # Settings UI appearance: strictly "light" (明色) | "dark" (暗色)
    theme: str = "light"

    # UI display language for Settings Center & formula popup: "zh_CN" (default) | "en_US"
    language: str = DEFAULT_LANGUAGE

    # Dedicated classic color skin for the in-Word formula editing popup:
    # "mono_light" | "warm_ivory" | "oxford_navy" | "forest_sage" |
    # "bordeaux_ink" | "nordic_slate" | "mono_dark" | "midnight_slate"
    popup_skin: str = "mono_light"

    # Auto-pair braces `{` -> `{}` inside snippet editor
    auto_pair_braces: bool = True

    # Show live rendered equation preview inside popup
    show_live_preview: bool = True

    # Passive background update check (once per 24h, at most one non-modal tray notice per version).
    # Its state is kept in `update_state.py`; the state fields v0.3.2 wrote here are ignored.
    auto_check_updates: bool = True

    # When to expand custom macro shorthands inside the input box:
    # "keep" (keep shorthand, expand on preview & insert) |
    # "on_tab" (expand when accepting with Tab) |
    # "auto" (expand automatically on delimiter/boundary keys)
    macro_expand_mode: str = "auto"

    # Custom user LaTeX macros expanded before conversion
    custom_macros: Dict[str, str] = field(default_factory=lambda: dict(DEFAULT_MACROS))

    # Optional display category per custom macro (`\cmd` -> category name in MACRO_CATEGORIES)
    macro_categories: Dict[str, str] = field(default_factory=lambda: dict(DEFAULT_MACRO_CATEGORIES))

    @property
    def axmath_display_style(self) -> bool:
        return self.display_math_style

    @classmethod
    def app_root(cls) -> Path:
        """Return the root installation/application directory containing `wordtex/`."""
        env_root = os.environ.get("WORDTEX_APP_ROOT", "").strip()
        if env_root:
            return Path(env_root).resolve()
        return Path(__file__).resolve().parent.parent

    @classmethod
    def default_install_config_dir(cls) -> Path:
        """Default portable config directory directly under the installation path (`<InstallDir>/config`)."""
        if sys.platform == "linux" and not os.environ.get("WORDTEX_APP_ROOT"):
            return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "WordTeX"
        return cls.app_root() / "config"

    @classmethod
    def _pointer_file(cls) -> Path:
        if sys.platform == "linux" and not os.environ.get("WORDTEX_APP_ROOT"):
            return cls.default_install_config_dir() / "data_location.json"
        return cls.app_root() / "data_location.json"

    @staticmethod
    def _is_dir_writable(folder: Path) -> bool:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            probe = folder / f".wtx_probe_{uuid.uuid4().hex[:8]}"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return True
        except OSError:
            return False

    @classmethod
    def data_dir(cls) -> Path:
        """Return the active configuration directory, resolved once per session:
          1. `WORDTEX_CONFIG_DIR` environment override (if set)
          2. Custom migrated directory recorded in `<InstallDir>/data_location.json`
          3. Directly inside `<InstallDir>/config` (default portable behavior)
          4. Fallback `%APPDATA%/WordTeX` only if `<InstallDir>` is read-only.

        If a custom directory is unavailable, 3/4 is used read-only: `save()` is refused for the
        whole session so defaults can never replace the real data once the directory is back."""
        return cls._data_dir_state().path

    @staticmethod
    def _data_dir_key() -> Tuple[str, ...]:
        return tuple(
            os.environ.get(name, "").strip()
            for name in ("WORDTEX_CONFIG_DIR", "WORDTEX_APP_ROOT", "APPDATA", "XDG_CONFIG_HOME")
        )

    @classmethod
    def _data_dir_state(cls) -> _DataDirState:
        key = cls._data_dir_key()
        state = _DATA_DIR_STATE["current"]
        if state is None or state.key != key:
            state = cls._resolve_data_dir(key)
            _DATA_DIR_STATE["current"] = state
        return state

    @classmethod
    def _resolve_data_dir(cls, key: Tuple[str, ...]) -> _DataDirState:
        env_dir = os.environ.get("WORDTEX_CONFIG_DIR", "").strip()
        if env_dir:
            env_path = Path(env_dir).resolve()
            try:
                env_path.mkdir(parents=True, exist_ok=True)
                return _DataDirState(key, env_path, source="env")
            except OSError:
                return cls._unavailable_state(key, "env", env_path)

        try:
            raw_ptr = _read_bytes_with_retry(cls._pointer_file())
            meta = json.loads(raw_ptr.decode("utf-8-sig")) if raw_ptr is not None else {"data_dir": ""}
            raw_target = meta["data_dir"].strip()
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return cls._unavailable_state(key, "pointer", None)

        if raw_target:
            cand = Path(raw_target)
            if not cand.is_absolute():
                cand = (cls.app_root() / cand).resolve()
            if _path_key(cand) != _path_key(cls.default_install_config_dir()):
                try:
                    available = cand.is_dir()
                except OSError:
                    available = False
                if not available:
                    return cls._unavailable_state(key, "pointer", cand)
                warning = ""
                if not cls._is_dir_writable(cand):
                    warning = f"自定义配置目录不可写：{cand}。可以读取现有配置，但更改无法保存。"
                elif not config_dir_has_data(cand):
                    warning = f"自定义配置目录中没有找到配置文件：{cand}。当前使用默认设置，更改设置后会在该目录新建配置。"
                return _DataDirState(key, cand, source="pointer", warning=warning)

        return _DataDirState(key, cls._install_or_appdata_dir())

    @classmethod
    def _unavailable_state(cls, key: Tuple[str, ...], source: str, wanted: Optional[Path]) -> _DataDirState:
        if wanted is None:
            what = f"无法读取配置目录记录文件：{cls._pointer_file()}"
        else:
            what = f"自定义配置目录当前不可用：{wanted}"
        return _DataDirState(
            key,
            cls._install_or_appdata_dir(import_legacy=False),
            source=source,
            block_reason=f"{what}。为避免覆盖原有数据，本次不会保存更改。",
            blocked_dir=wanted,
            warning=(
                f"{what}。本次使用临时设置运行，更改不会保存，原有数据不受影响；"
                "请恢复该目录（如重新连接磁盘）后重启 WordTeX，或在设置中重新选择配置目录。"
            ),
        )

    @classmethod
    def _install_or_appdata_dir(cls, import_legacy: bool = True) -> Path:
        local_cfg_dir = cls.default_install_config_dir()
        if cls._is_dir_writable(local_cfg_dir):
            # One-time seamless import from legacy `%APPDATA%/WordTeX` if local config is brand-new
            appdata = os.environ.get("APPDATA")
            if import_legacy and appdata and not (local_cfg_dir / "config.json").exists():
                legacy_dir = Path(appdata) / "WordTeX"
                if (legacy_dir / "config.json").exists():
                    # config.json goes last: while it is missing, the next start retries the import
                    for fname in reversed(CONFIG_DATA_FILES):
                        dst = local_cfg_dir / fname
                        if dst.exists():
                            continue
                        try:
                            raw = _read_bytes_with_retry(legacy_dir / fname)
                            if raw is not None:
                                _atomic_write_bytes(dst, raw)
                        except OSError as exc:
                            _note_unreadable(legacy_dir / fname, exc)
                            reason = _BLOCKED_FILES[_path_key(legacy_dir / fname)]
                            for name in CONFIG_DATA_FILES:
                                _BLOCKED_FILES[_path_key(local_cfg_dir / name)] = reason
                            break
            return local_cfg_dir

        appdata = os.environ.get("APPDATA")
        fallback = (Path(appdata) / "WordTeX") if appdata else (Path.home() / ".wordtex")
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback

    @classmethod
    def config_path(cls) -> Path:
        return cls.data_dir() / "config.json"

    @classmethod
    def load_warning(cls) -> Optional[str]:
        """User-facing (Chinese) summary of problems met while locating or loading configuration."""
        parts = [cls._data_dir_state().warning, *_LOAD_WARNINGS.values()]
        return "\n".join(p for p in parts if p) or None

    @classmethod
    def load(cls, path: Path | None = None) -> "WordTeXConfig":
        target = path or cls.config_path()
        _clear_load_warning(target)
        # Logged here, not while resolving: that first happens before the log file is set up
        if path is None and cls._data_dir_state().warning:
            _log.warning("%s", cls._data_dir_state().warning)
        try:
            raw = _read_bytes_with_retry(target)
        except OSError as exc:
            _note_unreadable(target, exc)
            return cls()
        if raw is None:
            _note_absent(target)
            cfg = cls()
            # A migrated folder without config.json may simply not be synced yet: don't create one there
            if path is not None or cls._data_dir_state().source != "pointer":
                try:
                    cfg.save(target)
                except OSError as exc:
                    _log.warning("Could not create %s: %s", target, exc)
            return cfg
        try:
            data = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(data, dict):
                raise ValueError("top-level JSON value is not an object")
        except (ValueError, RecursionError):
            _note_damaged(target, raw, "已损坏，已恢复为默认设置")
            return cls()

        data, bad_fields = _sanitize_config_fields(data)
        try:
            defaults = asdict(cls())
            merged = {**defaults, **{k: v for k, v in data.items() if k in defaults}}
            if isinstance(data.get("custom_macros"), dict):
                merged["custom_macros"] = data["custom_macros"]
            if isinstance(data.get("macro_categories"), dict):
                merged["macro_categories"] = {
                    str(k).strip(): str(v).strip()
                    for k, v in data["macro_categories"].items()
                    if str(k).strip().startswith("\\") and str(v).strip() in MACRO_CATEGORIES
                }
            else:
                merged["macro_categories"] = {}

            try:
                saved_version = int(data.get("config_version", 1))
            except (TypeError, ValueError):
                saved_version = 1

            needs_save = bool(bad_fields)
            if saved_version < CURRENT_CONFIG_VERSION:
                # Migrate legacy v0.1.0 default `Alt+=` (which conflicted with Word's native
                # equation shortcut & triggered Alt Ribbon KeyTips) to conflict-free `Ctrl+\`.
                if saved_version < 2:
                    raw_hotkey = str(data.get("edit_hotkey", "")).strip()
                    if raw_hotkey in ("", "Alt+=", "Alt + ="):
                        merged["edit_hotkey"] = "Ctrl+\\"
                    elif "强制接管" in raw_hotkey:
                        merged["edit_hotkey"] = "Alt+="
                # Ensure Settings UI `theme` is strictly "light" or "dark"
                if saved_version < 3 and str(data.get("theme", "auto")).strip() in ("", "auto"):
                    merged["theme"] = "light"
                # Adopt standard academic LaTeX typography (inline \textstyle + display \displaystyle)
                if saved_version < 4:
                    merged["display_math_style"] = False
                # Merge categorized Mynvim_config math macro presets without overwriting user macros
                if saved_version < 5:
                    merged["custom_macros"] = merge_new_default_macros(
                        merged.get("custom_macros") or {},
                        _V5_NEW_MACRO_KEYS,
                    )
                # Default to live standard-LaTeX auto-expansion so input box stays readable
                if saved_version < 6 and str(data.get("macro_expand_mode", "keep")).strip() == "keep":
                    merged["macro_expand_mode"] = "auto"
                # Merge newly supplemented zero-conflict blog macros without resurrecting deleted presets
                if saved_version < 7:
                    merged["custom_macros"] = merge_new_default_macros(
                        merged.get("custom_macros") or {},
                        _V7_NEW_MACRO_KEYS,
                    )
                # Rename colliding default `\lll` -> `\lscr` so built-in `\lll` (⋘) is never shadowed
                if saved_version < 8:
                    cur_macros = dict(merged.get("custom_macros") or {})
                    if cur_macros.get(r"\lll") == r"\ell":
                        cur_macros.pop(r"\lll", None)
                    if r"\lscr" not in cur_macros:
                        cur_macros[r"\lscr"] = r"\ell"
                    merged["custom_macros"] = cur_macros
                merged["config_version"] = CURRENT_CONFIG_VERSION
                needs_save = True
            elif "font_size_pt" not in data or "display_math_style" not in data or "popup_skin" not in data:
                needs_save = True

            # Ensure every macro in `custom_macros` has a valid display category
            cat_map = dict(merged.get("macro_categories") or {})
            for cmd, exp in (merged.get("custom_macros") or {}).items():
                if cmd not in cat_map or cat_map[cmd] not in MACRO_CATEGORIES:
                    cat_map[cmd] = infer_macro_category(cmd, exp)
            merged["macro_categories"] = {
                k: v for k, v in cat_map.items() if k in (merged.get("custom_macros") or {})
            }

            raw_theme = str(merged.get("theme", "light")).strip()
            if raw_theme not in ("light", "dark"):
                # If a skin id was previously stored in `theme`, move it to `popup_skin`
                if raw_theme not in ("", "auto") and "popup_skin" not in data:
                    merged["popup_skin"] = raw_theme
                merged["theme"] = "dark" if "dark" in raw_theme or raw_theme == "midnight_slate" else "light"
                needs_save = True

            if "display_math_style" not in data and "axmath_display_style" in data:
                merged["display_math_style"] = bool(data["axmath_display_style"])
                needs_save = True

            merged["language"] = normalize_language(merged.get("language", DEFAULT_LANGUAGE))

            cfg = cls(**merged)
        except Exception:
            _log.exception("Unexpected error while loading %s", target)
            _note_damaged(target, raw, "无法解析，已恢复为默认设置")
            return cls()

        if bad_fields:
            _note_damaged(target, raw, f"中有 {len(bad_fields)} 项无效（{'、'.join(bad_fields[:5])}），已改用默认值或忽略")
        if needs_save:
            try:
                cfg.save(target)
            except OSError as exc:
                _log.warning("Could not write migrated config %s: %s", target, exc)
        return cfg

    def save(self, path: Path | None = None) -> None:
        """Persist to disk. Raises `OSError` on failure, `ConfigWriteBlockedError` when saving is
        refused for this session to protect data that could not be loaded."""
        _save_data_file(path or self.config_path(), asdict(self))


_ENUM_FIELDS: Dict[str, Tuple[str, ...]] = {
    "trigger_mode": ("backslash", "dollar", "hotkey"),
    "numbering_style": ("paren", "chapter_hyphen", "chapter_dot", "chapter", "bracket"),
    "macro_expand_mode": ("keep", "on_tab", "auto"),
}
_BOOL_FIELDS = (
    "display_math_style", "axmath_display_style", "auto_pair_braces", "show_live_preview", "auto_check_updates"
)
_MAX_FONT_SIZE_PT = 1638.0  # Word's own upper limit


def _sanitize_config_fields(data: Dict[str, object]) -> Tuple[Dict[str, object], List[str]]:
    """Return `(usable_fields, invalid_names)`; an invalid field or macro never affects the others."""
    clean = dict(data)
    bad: List[str] = []

    def _drop(name: str) -> None:
        clean.pop(name, None)
        bad.append(name)

    if "config_version" in clean:
        version = clean["config_version"]
        try:
            if isinstance(version, bool):
                raise ValueError("boolean version")
            clean["config_version"] = int(version)  # type: ignore[call-overload]
        except (TypeError, ValueError, OverflowError):
            # Unknown version: skip migrations, which would otherwise reset valid fields
            _drop("config_version")
            clean["config_version"] = CURRENT_CONFIG_VERSION

    for name, allowed in _ENUM_FIELDS.items():
        if name in clean:
            value = clean[name]
            norm = value.strip().lower() if isinstance(value, str) else ""
            if norm in allowed:
                clean[name] = norm
            else:
                _drop(name)

    for name in ("edit_hotkey", "math_font", "theme", "popup_skin", "language"):
        if name in clean:
            value = clean[name]
            if not isinstance(value, str):
                _drop(name)
            elif not value.strip():
                clean.pop(name)

    for name in _BOOL_FIELDS:
        if name in clean:
            if clean[name] in (0, 1):  # also matches False / True
                clean[name] = bool(clean[name])
            else:
                _drop(name)

    if "font_size_pt" in clean:
        size = clean["font_size_pt"]
        try:
            if isinstance(size, bool):
                raise ValueError("boolean size")
            pt = float(size)  # type: ignore[arg-type]
            if not math.isfinite(pt) or pt > _MAX_FONT_SIZE_PT:
                raise ValueError("size out of range")
            clean["font_size_pt"] = max(0.0, pt)
        except (TypeError, ValueError, OverflowError):
            _drop("font_size_pt")

    if "custom_macros" in clean:
        macros = clean["custom_macros"]
        if not isinstance(macros, dict):
            _drop("custom_macros")
        else:
            usable = {k: v for k, v in macros.items() if k.strip().startswith("\\") and isinstance(v, str)}
            bad.extend(f"宏 {k}" for k in macros if k not in usable)
            clean["custom_macros"] = usable

    if "macro_categories" in clean and not isinstance(clean["macro_categories"], dict):
        _drop("macro_categories")

    return clean, bad



def export_macros_to_path(
    macros: Dict[str, str],
    target: Path,
    categories: Optional[Dict[str, str]] = None,
) -> int:
    """Export custom LaTeX macros (and optional categories) as a clean UTF-8 JSON bundle."""
    cleaned = {
        str(k).strip(): str(v).strip()
        for k, v in (macros or {}).items()
        if str(k).strip().startswith("\\") and str(v).strip()
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    payload: Dict[str, object] = {"app": "WordTeX", "custom_macros": cleaned}
    if categories:
        payload["macro_categories"] = {
            k: categories[k]
            for k in cleaned
            if k in categories and categories[k] in MACRO_CATEGORIES
        }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return len(cleaned)


def import_macros_bundle_from_path(
    source: Path,
    base_macros: Optional[Dict[str, str]] = None,
    base_categories: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[str, str], Dict[str, str], int]:
    """Import and merge a JSON macro pack (`{"custom_macros": {...}, "macro_categories": {...}}`
    or flat `{...}`). Returns `(merged_macros, merged_categories, imported_count)`; entries whose
    expansion is not a string are skipped."""
    raw = json.loads(source.read_text(encoding="utf-8-sig"))
    data = raw.get("custom_macros", raw) if isinstance(raw, dict) else None
    raw_cats = raw.get("macro_categories", {}) if isinstance(raw, dict) else {}
    if not isinstance(data, dict):
        raise ValueError("JSON 顶层结构应为字典映射")
    merged = dict(base_macros or {})
    merged_cats = dict(base_categories or {})
    imported = 0
    for k, v in data.items():
        if not isinstance(v, str):
            continue
        ks = str(k).strip()
        vs = v.strip()
        if ks.startswith("\\") and vs:
            merged[ks] = vs
            c_val = str(raw_cats.get(ks, "")).strip() if isinstance(raw_cats, dict) else ""
            merged_cats[ks] = c_val if c_val in MACRO_CATEGORIES else infer_macro_category(ks, vs)
            imported += 1
    return merged, merged_cats, imported


def import_macros_from_path(
    source: Path,
    base_macros: Optional[Dict[str, str]] = None,
) -> Tuple[Dict[str, str], int]:
    """Import and merge a JSON macro pack (`{"custom_macros": {...}}` or flat `{...}`).
    Returns `(merged_macros, imported_count)`."""
    merged, _cats, imported = import_macros_bundle_from_path(source, base_macros=base_macros)
    return merged, imported


@dataclass
class WordTeXUsageStore:
    """Lightweight persistent store for recent formula history, pinned favorites,
    unsaved draft recovery, and adaptive command frecency."""

    formula_history: List[str] = field(default_factory=list)
    command_usage: Dict[str, int] = field(default_factory=dict)
    pinned_formulas: List[str] = field(default_factory=list)
    last_unsaved_draft: str = ""

    MAX_HISTORY: int = 30
    MAX_PINS: int = 30

    @classmethod
    def usage_path(cls) -> Path:
        return WordTeXConfig.config_path().parent / "usage.json"

    @classmethod
    def load(cls, path: Path | None = None) -> "WordTeXUsageStore":
        target = path or cls.usage_path()
        _clear_load_warning(target)
        try:
            raw = _read_bytes_with_retry(target)
        except OSError as exc:
            _note_unreadable(target, exc)
            return cls()
        if raw is None:
            _note_absent(target)
            return cls()
        try:
            data = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(data, dict):
                raise ValueError("top-level JSON value is not an object")
        except (ValueError, RecursionError):
            _note_damaged(target, raw, "已损坏，历史与收藏已重置")
            return cls()

        bad: List[str] = []

        def _formulas(name: str, limit: int) -> List[str]:
            items = data.get(name, [])
            if not isinstance(items, list):
                bad.append(name)
                return []
            if any(not isinstance(x, str) for x in items):
                bad.append(name)
            return [x.strip() for x in items if isinstance(x, str) and x.strip()][:limit]

        hist = _formulas("formula_history", cls.MAX_HISTORY)
        pins = _formulas("pinned_formulas", cls.MAX_PINS)
        draft = data.get("last_unsaved_draft", "")
        if not isinstance(draft, str):
            bad.append("last_unsaved_draft")
            draft = ""
        usage_raw = data.get("command_usage", {})
        usage: Dict[str, int] = {}
        if not isinstance(usage_raw, dict):
            bad.append("command_usage")
            usage_raw = {}
        for k, v in usage_raw.items():
            ks = k.strip()
            if ks.startswith("\\"):
                try:
                    cnt = int(v)
                except (TypeError, ValueError, OverflowError):
                    bad.append(f"command_usage {ks}")
                    continue
                if cnt > 0:
                    usage[ks] = min(cnt, 5000)

        store = cls(
            formula_history=hist,
            command_usage=usage,
            pinned_formulas=pins,
            last_unsaved_draft=draft.strip(),
        )
        if bad:
            _note_damaged(target, raw, f"中有 {len(bad)} 项无效（{'、'.join(bad[:5])}），已忽略")
            store.save(target)
        return store

    def save(self, path: Path | None = None) -> bool:
        """Persist to disk; returns `False` (and logs why) when the data could not be written."""
        try:
            _save_data_file(
                path or self.usage_path(),
                {
                    "formula_history": self.formula_history[: self.MAX_HISTORY],
                    "command_usage": self.command_usage,
                    "pinned_formulas": self.pinned_formulas[: self.MAX_PINS],
                    "last_unsaved_draft": self.last_unsaved_draft,
                },
            )
            return True
        except OSError as exc:
            _log.warning("Could not save usage data: %s", exc)
            return False

    def record_completion(self, trigger: str, persist: bool = False, path: Path | None = None) -> None:
        trig = (trigger or "").strip()
        if not trig.startswith("\\"):
            return
        self.command_usage[trig] = min(5000, self.command_usage.get(trig, 0) + 1)
        if persist:
            self.save(path)

    def record_formula(self, latex: str, persist: bool = True, path: Path | None = None) -> None:
        cleaned = (latex or "").strip()
        if not cleaned or cleaned == "\\":
            return
        self.formula_history = [cleaned] + [x for x in self.formula_history if x != cleaned]
        self.formula_history = self.formula_history[: self.MAX_HISTORY]
        if self.last_unsaved_draft == cleaned:
            self.last_unsaved_draft = ""

        for cmd in re.findall(r"\\[A-Za-z]+", cleaned):
            self.command_usage[cmd] = min(5000, self.command_usage.get(cmd, 0) + 1)

        if persist:
            self.save(path)

    def is_pinned(self, latex: str) -> bool:
        cleaned = (latex or "").strip()
        return bool(cleaned and cleaned in self.pinned_formulas)

    def toggle_pin(self, latex: str, persist: bool = True, path: Path | None = None) -> bool:
        """Toggle favorite status for `latex`. Returns `True` if now pinned, `False` if unpinned."""
        cleaned = (latex or "").strip()
        if not cleaned or cleaned == "\\":
            return False
        if cleaned in self.pinned_formulas:
            self.pinned_formulas = [x for x in self.pinned_formulas if x != cleaned]
            now_pinned = False
        else:
            self.pinned_formulas = [cleaned] + [x for x in self.pinned_formulas if x != cleaned]
            self.pinned_formulas = self.pinned_formulas[: self.MAX_PINS]
            now_pinned = True
        if persist:
            self.save(path)
        return now_pinned

    def save_unsaved_draft(self, draft: str, persist: bool = True, path: Path | None = None) -> None:
        cleaned = (draft or "").strip()
        if not cleaned or cleaned == "\\" or len(cleaned) < 2:
            return
        self.last_unsaved_draft = cleaned
        if persist:
            self.save(path)

    def clear_unsaved_draft(self, persist: bool = True, path: Path | None = None) -> None:
        if self.last_unsaved_draft:
            self.last_unsaved_draft = ""
            if persist:
                self.save(path)


def _save_data_file(target: Path, payload: Dict[str, object]) -> None:
    """Shared save path of `config.json` / `usage.json`, enforcing the session's write protection."""
    reason = _BLOCKED_FILES.get(_path_key(target), "")
    make_parent = True
    state = _DATA_DIR_STATE["current"]
    if state is not None and state.key == WordTeXConfig._data_dir_key():
        parent = _path_key(target.parent)
        in_active_dir = parent == _path_key(state.path)
        if state.block_reason and (
            in_active_dir or (state.blocked_dir is not None and parent == _path_key(state.blocked_dir))
        ):
            reason = reason or state.block_reason
        elif in_active_dir and state.source != "default":
            # A vanished custom folder (unplugged drive, renamed sync folder) must not be re-created empty
            make_parent = False
            if not target.parent.is_dir():
                raise FileNotFoundError(f"配置目录当前不可用：{target.parent}")
            if _path_key(target) in _ABSENT_FILES and target.exists():
                reason = reason or (
                    f"{target.name} 在 WordTeX 启动后才出现在配置目录中（可能刚完成同步），"
                    "为避免覆盖，本次不会写回。请重启 WordTeX 以加载它。"
                )
    if reason:
        raise ConfigWriteBlockedError(reason)
    try:
        content = json.dumps(payload, ensure_ascii=False, indent=2)
        _atomic_write_text(target, content, make_parent=make_parent)
    except (TypeError, ValueError) as exc:
        raise OSError(f"{target.name} 含有无法保存的内容：{exc}") from exc
    _ABSENT_FILES.discard(_path_key(target))


def _atomic_write_text(target: Path, content: str, encoding: str = "utf-8", make_parent: bool = True) -> None:
    _atomic_write_bytes(target, content.encode(encoding), make_parent=make_parent)


def _atomic_write_bytes(target: Path, content: bytes, make_parent: bool = True) -> None:
    """Atomically write via same-directory temp file + fsync + `os.replace` so crashes or OneDrive
    sync conflicts never truncate `config.json` / `usage.json`. Briefly retries a locked target."""
    if make_parent:
        target.parent.mkdir(parents=True, exist_ok=True)
    # Not `tempfile`: on Windows it retries practically forever in a folder without write permission
    tmp_path = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp_path, "xb") as tmp_f:
            tmp_f.write(content)
            tmp_f.flush()
            try:
                os.fsync(tmp_f.fileno())
            except OSError:
                pass
        for delay in (*_IO_RETRY_DELAYS, None):
            try:
                os.replace(str(tmp_path), str(target))
                return
            except PermissionError:
                if delay is None:
                    raise
                time.sleep(delay)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


STARTUP_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_APP_NAME = "WordTeX"


def is_autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_REG_KEY, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, STARTUP_APP_NAME)
            return bool(val)
    except OSError:
        return False


def migrate_config_data(
    target_dir: Path,
    adopt_existing_if_present: bool = False,
    remove_old_files: bool = True,
) -> Tuple[bool, str, Path]:
    """Move `config.json` and `usage.json` to `target_dir` and update `<InstallDir>/data_location.json`.
    Unrelated files in either folder are never touched.

    With `adopt_existing_if_present`, files already in `target_dir` (either one counts) are kept
    as they are, a missing one is filled in from the current directory, and nothing is removed from
    the old directory. Otherwise existing target files are backed up to `.bak` and replaced.

    If `target_dir` equals `<InstallDir>/config`, removes `data_location.json` so the installation
    stays 100% self-contained and portable across folder moves.

    While the current custom directory is unavailable there is nothing to copy: only the location is
    switched, which also lifts the write protection so the caller can save its in-memory settings."""
    state = WordTeXConfig._data_dir_state()
    old_dir = state.path.resolve()
    try:
        dest = Path(target_dir).resolve()
    except Exception as exc:
        return False, f"目标路径无效：{exc}", old_dir

    if dest == old_dir and not state.block_reason:
        return True, f"当前配置已位于该目录：{dest}", dest
    if state.source == "env":
        return (
            False,
            "当前配置目录由环境变量 WORDTEX_CONFIG_DIR 指定，无法在此迁移。请先修改或删除该环境变量，再重启 WordTeX。",
            old_dir,
        )

    try:
        if not WordTeXConfig._is_dir_writable(dest):
            return False, f"目标目录无写入权限：{dest}", old_dir

        adopting = adopt_existing_if_present and config_dir_has_data(dest)
        if state.blocked_dir is not None and dest == state.blocked_dir.resolve() and not adopting:
            return False, f"为避免覆盖原有数据，请选择直接加载该目录中的已有配置，或重启 WordTeX：{dest}", old_dir
        if not adopting and any(_path_key(old_dir / name) in _BLOCKED_FILES for name in CONFIG_DATA_FILES):
            return False, "本次启动时未能读取现有配置，请重启 WordTeX 后再迁移。", old_dir
    except OSError as exc:
        return False, f"迁移配置数据失败：{exc}", old_dir

    has_source = not state.block_reason and old_dir.is_dir()
    copied_files: List[str] = []
    originals: Dict[str, Optional[bytes]] = {}
    backups: List[str] = []
    try:
        for name in CONFIG_DATA_FILES:
            existing = _read_bytes_with_retry(dest / name)
            if existing is not None:
                if adopting:
                    continue
                bak = _backup_bytes(dest / name, existing)
                if bak is None:
                    raise OSError(f"无法备份目标目录中已有的 {name}")
                backups.append(bak.name)
            incoming = _read_bytes_with_retry(old_dir / name) if has_source else None
            if incoming is not None:
                originals[name] = existing
                _atomic_write_bytes(dest / name, incoming)
                copied_files.append(name)

        is_default = dest == WordTeXConfig.default_install_config_dir().resolve()
        ptr = WordTeXConfig._pointer_file()
        if is_default:
            ptr.unlink(missing_ok=True)
        else:
            _atomic_write_text(ptr, json.dumps({"data_dir": str(dest)}, ensure_ascii=False, indent=2))
    except Exception as exc:
        _log.exception("Config migration to %s failed", dest)
        for name, before in originals.items():
            try:
                if before is None:
                    (dest / name).unlink(missing_ok=True)
                else:
                    _atomic_write_bytes(dest / name, before)
            except OSError:
                _log.warning("Could not roll back %s", dest / name)
        return False, f"迁移配置数据失败，仍使用原目录：{exc}", old_dir

    _DATA_DIR_STATE["current"] = _DataDirState(
        WordTeXConfig._data_dir_key(), dest, source="default" if is_default else "pointer"
    )
    from wordtex.logger import refresh_log_path

    refresh_log_path()
    for name in CONFIG_DATA_FILES:
        for folder in (old_dir, dest):
            _BLOCKED_FILES.pop(_path_key(folder / name), None)
            _LOAD_WARNINGS.pop(_path_key(folder / name), None)
            _ABSENT_FILES.discard(_path_key(folder / name))

    if remove_old_files and has_source and not adopting:
        for name in copied_files:
            try:
                (old_dir / name).unlink(missing_ok=True)
            except OSError as exc:
                _log.warning("Could not remove migrated file %s: %s", old_dir / name, exc)
        try:
            if old_dir.is_dir() and not any(old_dir.iterdir()):
                old_dir.rmdir()
        except OSError:
            pass

    if adopting:
        return True, f"已切换并加载已有配置目录：{dest}", dest
    if not has_source:
        return True, f"已切换配置目录（原目录不可用，未复制其中的数据）：{dest}", dest
    note = f"（目标目录原有文件已备份为 {'、'.join(backups)}）" if backups else ""
    return True, f"已迁移配置数据至：{dest}{note}", dest


def resolve_autostart_command() -> str:
    """Resolve the cleanest zero-console launch command for Windows HKCU Run startup."""
    root = WordTeXConfig.app_root()
    exe_launcher = root / "WordTeX.exe"
    if exe_launcher.exists():
        return f'"{exe_launcher}"'
    pyw_entry = root / "WordTeX.pyw"
    bundled_pyw = root / "runtime" / "pythonw.exe"
    if bundled_pyw.exists() and pyw_entry.exists():
        return f'"{bundled_pyw}" "{pyw_entry}"'
    python_exe = Path(sys.executable)
    pythonw_exe = python_exe.with_name("pythonw.exe")
    if pythonw_exe.exists() and pyw_entry.exists():
        return f'"{pythonw_exe}" "{pyw_entry}"'
    repo_bat = root / "run_WordTeX.bat"
    return f'"{repo_bat}"'


def set_autostart_enabled(enabled: bool, launch_command: str | None = None) -> bool:
    if sys.platform != "win32":
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_REG_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                if not launch_command:
                    launch_command = resolve_autostart_command()
                winreg.SetValueEx(key, STARTUP_APP_NAME, 0, winreg.REG_SZ, launch_command)
            else:
                try:
                    winreg.DeleteValue(key, STARTUP_APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False
