"""Lightweight rotating file logger, uncaught exception hook, and diagnostic report formatter.

Uses only Python's standard library (`logging`, `platform`, `traceback`) so idle memory
stays minimal while ensuring windowless `pythonw.exe` runs never lose crash tracebacks.
"""

from __future__ import annotations

import logging
import os
import platform
import re
import sys
import threading
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

from wordtex import __version__

LOG_FILENAME = "wordtex.log"
_MAX_LOG_BYTES = 512 * 1024
_BACKUP_COUNT = 2
_STATE: dict[str, object] = {"configured": False, "path": None, "explicit_path": False}


def get_log_path() -> Path:
    if _STATE.get("explicit_path") or not _STATE.get("configured"):
        cached = _STATE.get("path")
        if isinstance(cached, Path):
            return cached
    from wordtex.config import WordTeXConfig

    return WordTeXConfig.data_dir() / LOG_FILENAME


def refresh_log_path() -> Path:
    """Re-point the rotating file handler after config directory migration (unless pinned explicitly)."""
    if _STATE.get("configured") and not _STATE.get("explicit_path"):
        return configure_logging()
    return get_log_path()


def configure_logging(log_path: Optional[Path] = None) -> Path:
    """Attach a 512 KB × 2 rotating UTF-8 file handler to the `wordtex` logger once."""
    explicit = log_path is not None
    if explicit:
        target = Path(log_path)
    else:
        from wordtex.config import WordTeXConfig

        target = WordTeXConfig.data_dir() / LOG_FILENAME
    root_logger = logging.getLogger("wordtex")

    if _STATE.get("configured") and _STATE.get("path") == target:
        _STATE["explicit_path"] = explicit
        return target

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        for existing in list(root_logger.handlers):
            if isinstance(existing, RotatingFileHandler):
                root_logger.removeHandler(existing)
                try:
                    existing.close()
                except OSError:
                    pass
        handler = RotatingFileHandler(
            str(target),
            maxBytes=_MAX_LOG_BYTES,
            backupCount=_BACKUP_COUNT,
            encoding="utf-8",
            delay=True,
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        root_logger.setLevel(logging.INFO)
        root_logger.addHandler(handler)
        root_logger.propagate = False
        _STATE["configured"] = True
        _STATE["path"] = target
        _STATE["explicit_path"] = explicit
    except OSError:
        pass
    return target


def get_logger(name: str) -> logging.Logger:
    if not name.startswith("wordtex"):
        name = f"wordtex.{name}"
    return logging.getLogger(name)


def install_exception_hook() -> None:
    """Capture uncaught exceptions from windowless `pythonw.exe` runs into `wordtex.log`:
    main thread, worker threads, and ones Python cannot propagate (ctypes callbacks, `__del__`)."""
    prev_hook = sys.excepthook
    prev_thread_hook = threading.excepthook
    prev_unraisable_hook = sys.unraisablehook

    def _write(title: str, exc_type, exc_value, exc_tb) -> None:
        try:
            text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
            get_logger("wordtex.crash").error("%s:\n%s", title, text.rstrip())
        except Exception:
            pass

    def _log_uncaught(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            prev_hook(exc_type, exc_value, exc_tb)
            return
        _write("Uncaught exception", exc_type, exc_value, exc_tb)
        try:
            prev_hook(exc_type, exc_value, exc_tb)
        except Exception:
            pass

    def _log_thread(args) -> None:
        if not issubclass(args.exc_type, SystemExit):
            name = args.thread.name if args.thread is not None else "?"
            _write(f"Uncaught exception in thread {name}", args.exc_type, args.exc_value, args.exc_traceback)
        try:
            prev_thread_hook(args)
        except Exception:
            pass

    def _log_unraisable(args) -> None:
        title = args.err_msg or "Exception ignored in callback"
        _write(title, args.exc_type, args.exc_value, args.exc_traceback)
        try:
            prev_unraisable_hook(args)
        except Exception:
            pass

    sys.excepthook = _log_uncaught
    threading.excepthook = _log_thread
    sys.unraisablehook = _log_unraisable


def read_log_tail(max_lines: int = 30, log_path: Optional[Path] = None) -> str:
    target = Path(log_path) if log_path is not None else get_log_path()
    if not target.exists():
        return ""
    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[-max_lines:])
    except OSError:
        return ""


_USERS_DIR_RE = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+[^\\/:*?\"'<>|\r\n]+", re.IGNORECASE)
# Paths stay readable; every other backslash word in a log line may come from the user's formula
_PATH_OR_COMMAND_RE = re.compile(
    r"""(?P<path>File\ "[^"\r\n]*"|(?:\b[A-Z]:|%USERPROFILE%)[\\/][^\s"'<>|]*)|\\+[A-Za-z0-9@:]+\*?""", re.VERBOSE
)
_UNKNOWN_NAME_RE = re.compile(r"(未知命令|未知环境)\s.*")


_SHIELD_REDACT_RE = re.compile(
    r"""(?:\[(?:DEBUG|INFO|WARNING|ERROR|CRITICAL|OK|WARN)\])
      | (?:^(?:WordTeX|Edition|OS|Python|App\ Root|Config\ Dir|Config\ Warning|Language|Trigger\ Mode|Edit\ Hotkey|Math\ Font|Active\ Host|XSL\ Available|UIPI\ OK|Self\ Elevated|Word\ Elevated):)
      | (?:^---\ Recent\ wordtex\.log\ ---$)
      | (?:Microsoft\ Word|WPS\ Writer|WPS\ 文字)""",
    re.IGNORECASE | re.MULTILINE | re.VERBOSE,
)


def _redact_user(text: str) -> str:
    """Hide the user folder and the user name, whatever slashes or upper / lower case they appear in."""
    if sys.platform == "linux":
        text = text.replace(str(Path.home()) + "/", "$HOME/")
    home = os.environ.get("USERPROFILE", "").strip().rstrip("\\/")
    parts = [p for p in re.split(r"[\\/]+", home) if p]
    if len(parts) > 1:
        # A log may hold paths as `C:\x`, `C:/x`, or `C:\\x` (from `repr`)
        home_re = r"[\\/]+".join(re.escape(p) for p in parts) + r"(?![\w.\-])"
        text = re.sub(home_re, "%USERPROFILE%", text, flags=re.IGNORECASE)
    text = _USERS_DIR_RE.sub("%USERPROFILE%", text)
    names = {os.environ.get("USERNAME", "").strip(), parts[-1] if len(parts) > 1 else ""} - {""}
    if not names:
        return text
    # Shield log-level brackets and fixed report tokens so short usernames (info, word, admin, ...)
    # never corrupt `[INFO]` or `Microsoft Word`.
    name_pats = [
        re.compile(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_]|:[\\/])", re.IGNORECASE)
        for name in names
    ]
    out: list[str] = []
    pos = 0
    for m in _SHIELD_REDACT_RE.finditer(text):
        seg = text[pos : m.start()]
        for pat in name_pats:
            seg = pat.sub("<用户名>", seg)
        out.append(seg)
        out.append(m.group(0))
        pos = m.end()
    tail = text[pos:]
    for pat in name_pats:
        tail = pat.sub("<用户名>", tail)
    out.append(tail)
    return "".join(out)


def _redact_formula_names(log_text: str) -> str:
    """Hide the command and environment names that LaTeX error messages quote from a formula."""
    log_text = _UNKNOWN_NAME_RE.sub(r"\1 <已隐藏>", log_text)
    return _PATH_OR_COMMAND_RE.sub(lambda m: m.group("path") or "<已隐藏>", log_text)


def format_diagnostic_report(
    diag: dict,
    math_font: str = "",
    config_dir: Optional[Path] = None,
    *,
    config: Optional[object] = None,
) -> str:
    """Format a concise plain-text diagnostic snapshot for GitHub issue reports, without the user's
    folder, name, or formula commands. Other text is kept, so users should still look it over."""
    lines = [
        f"WordTeX v{__version__}",
    ]
    try:
        from wordtex.updater import detect_runtime_edition

        lines.append(f"Edition: {detect_runtime_edition()}")
    except Exception:
        pass
    lines.append(f"OS: {platform.platform()}")
    lines.append(f"Python: {sys.version.split()[0]} ({sys.executable})")
    try:
        from wordtex.config import WordTeXConfig

        lines.append(f"App Root: {WordTeXConfig.app_root()}")
        load_warn = WordTeXConfig.load_warning()
    except Exception:
        load_warn = None
    if config_dir is not None:
        lines.append(f"Config Dir: {config_dir}")
    if load_warn:
        lines.append(f"Config Warning: {load_warn.replace(chr(10), ' | ')}")
    if config is not None:
        for label, attr in (
            ("Language", "language"),
            ("Trigger Mode", "trigger_mode"),
            ("Edit Hotkey", "edit_hotkey"),
        ):
            val = getattr(config, attr, None)
            if val is not None and str(val).strip():
                lines.append(f"{label}: {val}")
    if math_font:
        lines.append(f"Math Font: {math_font}")
    host_name = str(diag.get("host_name") or "").strip() if isinstance(diag, dict) else ""
    if host_name:
        lines.append(f"Active Host: {host_name}")
    if isinstance(diag, dict):
        if "xsl_ok" in diag:
            lines.append(f"XSL Available: {diag.get('xsl_ok')}")
        if "uipi_ok" in diag:
            lines.append(f"UIPI OK: {diag.get('uipi_ok')}")
        if "self_elevated" in diag:
            lines.append(f"Self Elevated: {diag.get('self_elevated')}")
        if "word_elevated" in diag:
            lines.append(f"Word Elevated: {diag.get('word_elevated')}")
        for label, status_txt, is_ok in diag.get("rows", []):
            mark = "OK" if is_ok else "WARN"
            lines.append(f"- [{mark}] {label}: {status_txt}")
    tail = read_log_tail(max_lines=20)
    if tail:
        lines.append("")
        lines.append("--- Recent wordtex.log ---")
        lines.append(_redact_formula_names(_redact_user(tail)))
    return _redact_user("\n".join(lines))
