"""Lightweight Word / WPS host detection and runtime health diagnostics.

Depends only on `ctypes` and the standard library so the idle tray process can run its
startup check without loading `win32com`, `lxml`, `latex2mathml`, or the OMML engine."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import wordtex._focus_tracker as _ft

user32 = ctypes.windll.user32
get_hwnd_class_name = _ft.get_hwnd_class_name

_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

# Same lookup order as `omml_engine.find_mml2omml_xsl` (kept in sync by a unit test)
_XSL_NAME = "MML2OMML.XSL"
_XSL_CANDIDATES = (
    r"C:\Program Files\Microsoft Office\root\Office16\MML2OMML.XSL",
    r"C:\Program Files (x86)\Microsoft Office\root\Office16\MML2OMML.XSL",
    r"C:\Program Files\Microsoft Office\Office16\MML2OMML.XSL",
    r"C:\Program Files (x86)\Microsoft Office\Office16\MML2OMML.XSL",
    r"C:\Program Files\Microsoft Office\Office15\MML2OMML.XSL",
)


def find_mml2omml_xsl_path() -> Optional[Path]:
    """Locate Office's `MML2OMML.XSL` without importing the OMML engine."""
    for raw in _XSL_CANDIDATES:
        candidate = Path(raw)
        if candidate.exists():
            return candidate
    for root_env in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(root_env)
        if not base:
            continue
        office_dir = Path(base) / "Microsoft Office"
        if office_dir.exists():
            for match in office_dir.rglob(_XSL_NAME):
                return match
    return None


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


def detect_host_app_name(opus_hwnd: int) -> str:
    """Return human-friendly host label (`'WPS 文字'`, `'Microsoft Word'`, or `''`)."""
    if not (opus_hwnd and user32.IsWindow(wintypes.HWND(opus_hwnd))):
        return ""
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(wintypes.HWND(opus_hwnd), ctypes.byref(pid))
    exe = _get_pid_process_name(int(pid.value))
    if exe == "wps.exe":
        return "WPS 文字"
    if exe == "winword.exe":
        return "Microsoft Word"
    return "Word / WPS"


def _enum_visible_opus_windows() -> List[int]:
    """Return visible `OpusApp` top-level windows in Z order (topmost first)."""
    found: List[int] = []

    def _collect(hwnd, _extra) -> bool:
        try:
            if hwnd and user32.IsWindowVisible(wintypes.HWND(hwnd)) and get_hwnd_class_name(hwnd) == "OpusApp":
                found.append(int(hwnd))
        except Exception:
            pass
        return True

    user32.EnumWindows(_WNDENUMPROC(_collect), 0)
    return found


def check_word_uipi_and_health(
    math_font: str = "Latin Modern Math",
    hook_active: bool = True,
) -> Dict[str, object]:
    """Run lightweight runtime diagnostics checking keyboard hook state, Office `MML2OMML.XSL`,
    Word / WPS process detection, Windows UIPI elevation parity, and OpenType Math font installation."""
    from wordtex.config import bundled_font_path, detect_installed_math_fonts

    xsl_path = find_mml2omml_xsl_path()
    installed_fonts = detect_installed_math_fonts()
    font_installed = math_font in installed_fonts
    has_bundled_font = bundled_font_path(math_font) is not None

    opus_candidates: List[int] = []
    if _ft.LAST_OPUS_HWND and user32.IsWindow(wintypes.HWND(_ft.LAST_OPUS_HWND)):
        opus_candidates.append(int(_ft.LAST_OPUS_HWND))
    for hwnd in _enum_visible_opus_windows():
        if hwnd not in opus_candidates:
            opus_candidates.append(hwnd)
    if not opus_candidates:
        first_opus = int(user32.FindWindowW("OpusApp", None) or 0)
        if first_opus and user32.IsWindowVisible(wintypes.HWND(first_opus)):
            opus_candidates.append(first_opus)

    self_elev = _is_pid_elevated(os.getpid())
    opus_hwnd = 0
    word_elev: Optional[bool] = None
    for cand_hwnd in opus_candidates:
        cand_pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(wintypes.HWND(cand_hwnd), ctypes.byref(cand_pid))
        cand_elev = _is_pid_elevated(int(cand_pid.value)) if cand_pid.value else None
        if not opus_hwnd:
            opus_hwnd, word_elev = cand_hwnd, cand_elev
        # Prefer surfacing any elevated Word/WPS window so UIPI mismatches are never masked
        if cand_elev is True and self_elev is False:
            opus_hwnd, word_elev = cand_hwnd, cand_elev
            break

    word_running = bool(opus_hwnd and user32.IsWindow(wintypes.HWND(opus_hwnd)))
    host_name = detect_host_app_name(opus_hwnd) if word_running else ""
    is_wps = host_name == "WPS 文字"
    uipi_mismatch = bool(word_elev is True and self_elev is False)
    uipi_unknown = bool(word_running and (word_elev is None or self_elev is None))
    host_label = host_name or "Word / WPS"

    if uipi_mismatch:
        uipi_detail = f"警告：{host_label} 以管理员运行，快捷键将被系统拦截"
        uipi_ok = False
    elif uipi_unknown:
        uipi_detail = f"未确认：{host_label} 权限状态未知，无法验证快捷键是否受限"
        uipi_ok = False
    elif word_running:
        uipi_detail = f"权限一致（{host_label} 通信正常）"
        uipi_ok = True
    else:
        uipi_detail = "正常（待打开 Word / WPS 文档）"
        uipi_ok = True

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
            uipi_detail,
            uipi_ok,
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
        "uipi_ok": uipi_ok,
        "math_font": math_font,
        "math_font_installed": font_installed,
        "rows": rows,
    }
