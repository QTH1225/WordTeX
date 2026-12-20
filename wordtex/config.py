"""Configuration management for WordTeX."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import uuid
import winreg
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple


CURRENT_CONFIG_VERSION = 8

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

_FONT_STEM_MAP: Dict[str, str] = {
    "latinmodern-math": "Latin Modern Math",
    "latinmodernmath": "Latin Modern Math",
    "newcmmath": "New Computer Modern Math",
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
    """Scan Windows system/user font folders and HKCU/HKLM font registry keys for OpenType Math fonts."""
    cached = _INSTALLED_MATH_FONTS_STATE["fonts"]
    if cached is not None and not force_refresh:
        return list(cached)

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


def install_bundled_math_font(
    font_name: str = "Latin Modern Math",
    dest_fonts_dir: Optional[Path] = None,
    update_registry: bool = True,
) -> Tuple[bool, str]:
    """Silently install a bundled OpenType Math font per-user (zero UAC admin rights,
    zero Word restart required via `AddFontResourceW` + `WM_FONTCHANGE`)."""
    entry = BUNDLED_MATH_FONTS.get(font_name)
    src = bundled_font_path(font_name)
    if not entry or src is None:
        return False, f"内置资源中未包含 {font_name} 字体文件"

    filename, reg_value_name = entry
    if dest_fonts_dir is None:
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        if not local_app:
            return False, "无法解析当前用户的 LOCALAPPDATA 字体目录"
        target_dir = Path(local_app) / "Microsoft" / "Windows" / "Fonts"
    else:
        target_dir = Path(dest_fonts_dir)

    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        dst = target_dir / filename
        if not dst.exists() or dst.stat().st_size != src.stat().st_size:
            shutil.copy2(src, dst)

        if update_registry:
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

            ensure_bundled_fonts_loaded_in_qt()

        _INSTALLED_MATH_FONTS_STATE["fonts"] = None
        return True, f"已为当前用户安装 {font_name}（无需重启 Word，立即生效）"
    except Exception as exc:
        return False, f"安装 {font_name} 失败：{exc}"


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

    # Dedicated classic color skin for the in-Word formula editing popup:
    # "mono_light" | "warm_ivory" | "oxford_navy" | "forest_sage" |
    # "bordeaux_ink" | "nordic_slate" | "mono_dark" | "midnight_slate"
    popup_skin: str = "mono_light"

    # Auto-pair braces `{` -> `{}` inside snippet editor
    auto_pair_braces: bool = True

    # Show live rendered equation preview inside popup
    show_live_preview: bool = True

    # Passive background update check (once per 24h, at most one non-modal tray notice per version)
    auto_check_updates: bool = True
    last_update_check_ts: float = 0.0
    last_notified_version: str = ""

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
        return cls.app_root() / "config"

    @classmethod
    def _pointer_file(cls) -> Path:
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
        """Resolve the active configuration directory:
          1. `WORDTEX_CONFIG_DIR` environment override (if set)
          2. Custom migrated directory recorded in `<InstallDir>/data_location.json`
          3. Directly inside `<InstallDir>/config` (default portable behavior)
          4. Fallback `%APPDATA%/WordTeX` only if `<InstallDir>` is read-only."""
        env_dir = os.environ.get("WORDTEX_CONFIG_DIR", "").strip()
        if env_dir:
            p = Path(env_dir).resolve()
            p.mkdir(parents=True, exist_ok=True)
            return p

        ptr = cls._pointer_file()
        if ptr.exists():
            try:
                meta = json.loads(ptr.read_text(encoding="utf-8"))
                raw_target = str(meta.get("data_dir", "")).strip() if isinstance(meta, dict) else ""
                if raw_target:
                    cand = Path(raw_target)
                    if not cand.is_absolute():
                        cand = (cls.app_root() / cand).resolve()
                    if cls._is_dir_writable(cand):
                        return cand
            except Exception:
                pass

        local_cfg_dir = cls.default_install_config_dir()
        if cls._is_dir_writable(local_cfg_dir):
            # One-time seamless import from legacy `%APPDATA%/WordTeX` if local config is brand-new
            local_cfg_file = local_cfg_dir / "config.json"
            if not local_cfg_file.exists():
                appdata = os.environ.get("APPDATA")
                if appdata:
                    legacy_dir = Path(appdata) / "WordTeX"
                    legacy_cfg = legacy_dir / "config.json"
                    if legacy_cfg.exists():
                        for fname in ("config.json", "usage.json"):
                            src = legacy_dir / fname
                            dst = local_cfg_dir / fname
                            if src.exists() and not dst.exists():
                                try:
                                    shutil.copy2(src, dst)
                                except OSError:
                                    pass
            return local_cfg_dir

        appdata = os.environ.get("APPDATA")
        fallback = (Path(appdata) / "WordTeX") if appdata else (Path.home() / ".wordtex")
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback

    @classmethod
    def config_path(cls) -> Path:
        return cls.data_dir() / "config.json"

    @classmethod
    def load(cls, path: Path | None = None) -> "WordTeXConfig":
        target = path or cls.config_path()
        if not target.exists():
            cfg = cls()
            cfg.save(target)
            return cfg
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return cls()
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

            needs_save = False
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
                    cur_macros = dict(merged.get("custom_macros") or {})
                    for k, v in DEFAULT_MACROS.items():
                        if k not in cur_macros:
                            cur_macros[k] = v
                    merged["custom_macros"] = cur_macros
                # Default to live standard-LaTeX auto-expansion so input box stays readable
                if saved_version < 6 and str(data.get("macro_expand_mode", "keep")).strip() == "keep":
                    merged["macro_expand_mode"] = "auto"
                # Merge newly supplemented zero-conflict blog macros without overwriting user macros
                if saved_version < 7:
                    cur_macros = dict(merged.get("custom_macros") or {})
                    for k, v in DEFAULT_MACROS.items():
                        if k not in cur_macros:
                            cur_macros[k] = v
                    merged["custom_macros"] = cur_macros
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

            try:
                merged["font_size_pt"] = max(0.0, float(merged.get("font_size_pt", 12.0)))
            except (TypeError, ValueError):
                merged["font_size_pt"] = 12.0
            merged["display_math_style"] = bool(merged.get("display_math_style", False))
            raw_exp_mode = str(merged.get("macro_expand_mode", "auto")).strip()
            if raw_exp_mode not in ("keep", "on_tab", "auto"):
                merged["macro_expand_mode"] = "auto"
                needs_save = True
            else:
                merged["macro_expand_mode"] = raw_exp_mode

            cfg = cls(**merged)
            if needs_save:
                try:
                    cfg.save(target)
                except OSError:
                    pass
            return cfg
        except Exception:
            # Preserve a corrupted config.json before falling back to defaults so manual fixes remain possible
            try:
                raw_bytes = target.read_bytes()
                if raw_bytes:
                    bak_path = target.with_name(target.name + ".bak")
                    if not bak_path.exists() or bak_path.read_bytes() != raw_bytes:
                        shutil.copy2(target, bak_path)
            except OSError:
                pass
            return cls()

    def save(self, path: Path | None = None) -> None:
        target = path or self.config_path()
        _atomic_write_text(
            target,
            json.dumps(asdict(self), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )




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
    or flat `{...}`). Returns `(merged_macros, merged_categories, imported_count)`."""
    raw = json.loads(source.read_text(encoding="utf-8"))
    data = raw.get("custom_macros", raw) if isinstance(raw, dict) else None
    raw_cats = raw.get("macro_categories", {}) if isinstance(raw, dict) else {}
    if not isinstance(data, dict):
        raise ValueError("JSON 顶层结构应为字典映射")
    merged = dict(base_macros or {})
    merged_cats = dict(base_categories or {})
    imported = 0
    for k, v in data.items():
        ks = str(k).strip()
        vs = str(v).strip()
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
        if not target.exists():
            return cls()
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return cls()
            hist_raw = data.get("formula_history", [])
            hist = [str(x).strip() for x in hist_raw if isinstance(x, str) and str(x).strip()][: cls.MAX_HISTORY]
            pins_raw = data.get("pinned_formulas", [])
            pins = [str(x).strip() for x in pins_raw if isinstance(x, str) and str(x).strip()][: cls.MAX_PINS]
            draft_raw = data.get("last_unsaved_draft", "")
            draft = str(draft_raw).strip() if isinstance(draft_raw, str) else ""
            usage_raw = data.get("command_usage", {})
            usage: Dict[str, int] = {}
            if isinstance(usage_raw, dict):
                for k, v in usage_raw.items():
                    ks = str(k).strip()
                    if ks.startswith("\\"):
                        try:
                            cnt = int(v)
                            if cnt > 0:
                                usage[ks] = min(cnt, 5000)
                        except (TypeError, ValueError):
                            pass
            return cls(
                formula_history=hist,
                command_usage=usage,
                pinned_formulas=pins,
                last_unsaved_draft=draft,
            )
        except Exception:
            # Preserve a corrupted config.json before falling back to defaults so manual fixes remain possible
            try:
                raw_bytes = target.read_bytes()
                if raw_bytes:
                    bak_path = target.with_name(target.name + ".bak")
                    if not bak_path.exists() or bak_path.read_bytes() != raw_bytes:
                        shutil.copy2(target, bak_path)
            except OSError:
                pass
            return cls()

    def save(self, path: Path | None = None) -> None:
        target = path or self.usage_path()
        try:
            payload = {
                "formula_history": self.formula_history[: self.MAX_HISTORY],
                "command_usage": self.command_usage,
                "pinned_formulas": self.pinned_formulas[: self.MAX_PINS],
                "last_unsaved_draft": self.last_unsaved_draft,
            }
            _atomic_write_text(
                target,
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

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

def _atomic_write_text(target: Path, content: str, encoding: str = "utf-8") -> None:
    """Atomically write UTF-8 text via same-directory temp file + fsync + `os.replace`
    so crashes or OneDrive sync conflicts never truncate `config.json` / `usage.json`."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding=encoding,
            dir=str(target.parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_f:
            tmp_path = Path(tmp_f.name)
            tmp_f.write(content)
            tmp_f.flush()
            try:
                os.fsync(tmp_f.fileno())
            except OSError:
                pass
        os.replace(str(tmp_path), str(target))
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


STARTUP_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_APP_NAME = "WordTeX"


def is_autostart_enabled() -> bool:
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
    """Migrate WordTeX configuration (`config.json`, `usage.json`, and `*.json` macro files)
    to `target_dir` and update `<InstallDir>/data_location.json`.

    If `target_dir` equals `<InstallDir>/config`, removes `data_location.json` so the installation
    stays 100% self-contained and portable across folder moves."""
    try:
        dest = Path(target_dir).resolve()
    except Exception as exc:
        return False, f"目标路径无效：{exc}", WordTeXConfig.data_dir()

    old_dir = WordTeXConfig.data_dir().resolve()
    if dest == old_dir:
        return True, f"当前配置已位于该目录：{dest}", dest

    if not WordTeXConfig._is_dir_writable(dest):
        return False, f"目标目录无写入权限：{dest}", old_dir

    copied_files: List[str] = []
    try:
        dest_has_cfg = (dest / "config.json").exists()
        if not (adopt_existing_if_present and dest_has_cfg):
            if old_dir.exists():
                for item in old_dir.glob("*.json"):
                    if item.name == "data_location.json":
                        continue
                    shutil.copy2(item, dest / item.name)
                    copied_files.append(item.name)

        default_local = WordTeXConfig.default_install_config_dir().resolve()
        ptr = WordTeXConfig._pointer_file()
        if dest == default_local:
            try:
                ptr.unlink(missing_ok=True)
            except OSError:
                pass
        else:
            ptr.write_text(
                json.dumps({"data_dir": str(dest)}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        if remove_old_files and not (adopt_existing_if_present and dest_has_cfg) and old_dir != dest:
            for fname in copied_files:
                try:
                    (old_dir / fname).unlink(missing_ok=True)
                except OSError:
                    pass
            try:
                if old_dir.exists() and not any(old_dir.iterdir()):
                    old_dir.rmdir()
            except OSError:
                pass

        action_desc = "已切换并加载已有配置目录" if (adopt_existing_if_present and dest_has_cfg) else "已迁移配置数据至"
        return True, f"{action_desc}：{dest}", dest
    except Exception as exc:
        return False, f"迁移配置数据失败：{exc}", old_dir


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
