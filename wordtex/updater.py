"""Lightweight, zero-dependency GitHub Releases update checker & in-place upgrader for WordTeX.

Uses only Python standard library (`urllib.request`, `json`, `hashlib`, `subprocess`, `tempfile`)
to keep idle memory untouched. Downloads the matching Windows `Setup.exe` asset, verifies its
SHA-256 digest against the required `SHA256SUMS.txt`, validates the PE header, and launches a
detached silent in-place upgrade (`--silent --install-dir <dir> --keep-data-location --no-shortcuts`)
that preserves all user configuration, custom macros, and migrated data paths."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Collection, Dict, List, Optional, Tuple

from wordtex import __version__
from wordtex.config import WordTeXConfig
from wordtex.logger import get_logger

_log = get_logger("updater")

GITHUB_REPO = "QTH1225/WordTeX"
GITHUB_REPO_URL = f"https://github.com/{GITHUB_REPO}"
GITHUB_RELEASES_URL = f"{GITHUB_REPO_URL}/releases"
GITHUB_RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_ISSUES_URL = f"{GITHUB_REPO_URL}/issues"

COPYRIGHT_NOTICE = "Copyright (C) 2026 QTH1225"
LICENSE_SPDX = "GPL-3.0-or-later"
LICENSE_FULL_NAME = "GNU General Public License v3.0 or later"

_DETACHED_PROCESS = 0x00000008
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CHUNK_SIZE = 65536
_RETRY_DELAY_S = 1.0
_UPDATE_DIR_PREFIX = "WordTeX-update-"
_UPDATE_DIR_RE = re.compile(re.escape(_UPDATE_DIR_PREFIX) + r"[a-z0-9_]{8}")
_UPDATE_FILE_RE = re.compile(r"WordTeX-.+\.exe(\.part)?", re.IGNORECASE)
_ALLOWED_DOWNLOAD_HOSTS = frozenset({
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "raw.githubusercontent.com",
})
_ALLOWED_API_HOSTS = frozenset({"api.github.com"})
# Upper bounds for what a response may occupy in memory or on disk
_MAX_SMALL_RESPONSE_BYTES = 2 * 1024 * 1024
_MAX_INSTALLER_BYTES = 512 * 1024 * 1024
# An asset may have been re-published, a little larger, since the release was looked up
_INSTALLER_SIZE_SLACK = 32 * 1024 * 1024
# Installers downloaded by this process (path -> verified SHA-256); nothing else is ever launched
_VERIFIED_SHA256: Dict[str, str] = {}


def _is_trusted_https_url(
    url: str,
    allowed_hosts: Optional[Collection[str]] = _ALLOWED_DOWNLOAD_HOSTS,
) -> bool:
    raw = (url or "").strip()
    if not raw:
        return False
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return False
    if allowed_hosts is None:
        return True
    host = parsed.hostname.lower()
    return any(host == h.lower() for h in allowed_hosts)


@dataclass(frozen=True)
class ReleaseInfo:
    version: str
    tag_name: str
    name: str
    body: str
    html_url: str
    published_at: str
    installer_name: str = ""
    installer_url: str = ""
    installer_size: int = 0
    sha256_url: str = ""


@dataclass(frozen=True)
class UpdateCheckResult:
    ok: bool
    has_update: bool
    current_version: str
    release: Optional[ReleaseInfo] = None
    message: str = ""
    error: str = ""


def parse_semver(version_text: str) -> Tuple[int, ...]:
    """Parse version strings like `'v0.3.1'`, `'0.4.0'`, or `'1.2.3-beta.1'` into numeric tuples."""
    raw = (version_text or "").strip().lstrip("vV")
    core = re.split(r"[-+]", raw, maxsplit=1)[0]
    nums = [int(p) for p in re.findall(r"\d+", core)]
    return tuple(nums) if nums else (0,)


def is_newer_version(remote: str, current: str) -> bool:
    """Return True iff `remote` represents a strictly newer numeric version than `current`."""
    r_tup = parse_semver(remote)
    c_tup = parse_semver(current)
    max_len = max(len(r_tup), len(c_tup))
    r_pad = r_tup + (0,) * (max_len - len(r_tup))
    c_pad = c_tup + (0,) * (max_len - len(c_tup))
    if r_pad != c_pad:
        return r_pad > c_pad
    # Pre-release tag (e.g. 0.4.0-rc1) is older than final release (0.4.0)
    r_pre = "-" in (remote or "").strip().lstrip("vV")
    c_pre = "-" in (current or "").strip().lstrip("vV")
    return c_pre and not r_pre


def format_bytes_human(num_bytes: int) -> str:
    n = max(0, int(num_bytes or 0))
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def is_source_checkout(app_root: Optional[Path] = None) -> bool:
    root = (app_root or WordTeXConfig.app_root()).resolve()
    # Same rule as `IsSourceRepository` in InstallFiles.cs, which refuses to install there:
    # Setup.cs is never shipped, so it identifies a source tree downloaded as ZIP (without .git)
    return (root / ".git").exists() or (root / "installer" / "Setup.cs").is_file()


def is_standalone_runtime(app_root: Optional[Path] = None) -> bool:
    root = (app_root or WordTeXConfig.app_root()).resolve()
    return (root / "runtime" / "pythonw.exe").exists() or (root / "runtime" / "python.exe").exists()


def detect_runtime_edition(app_root: Optional[Path] = None) -> str:
    root = (app_root or WordTeXConfig.app_root()).resolve()
    if is_standalone_runtime(root):
        return "独立运行时版"
    if is_source_checkout(root):
        return "源码开发版"
    if (root / "Uninstall.exe").exists():
        return "已安装桌面版"
    return "便携目录版"


def recorded_install_dir() -> Optional[Path]:
    """Read `HKCU\\Software\\WordTeX\\InstallDir` if WordTeX was installed via Setup.exe."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\WordTeX", 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, "InstallDir")
            p = Path(str(val).strip())
            if str(val).strip() and p.exists():
                return p.resolve()
    except OSError:
        pass
    return None


def resolve_upgrade_target_dir(app_root: Optional[Path] = None) -> Tuple[Path, bool]:
    """Return `(target_install_dir, is_source_repo)`.
    When running from a Git checkout, avoids returning the repo root directly as target."""
    root = (app_root or WordTeXConfig.app_root()).resolve()
    if is_source_checkout(root):
        rec = recorded_install_dir()
        if rec is not None and not is_source_checkout(rec):
            return rec, True
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        fallback = Path(local_app) / "Programs" / "WordTeX" if local_app else (Path.home() / "WordTeX")
        return fallback, True
    return root, False


def select_release_assets(
    assets: List[Dict[str, object]],
    prefer_standalone: bool = False,
) -> Tuple[Optional[Dict[str, object]], str]:
    """Pick the best Windows `Setup.exe` asset plus optional `SHA256SUMS.txt` download URL."""
    std_setup: Optional[Dict[str, object]] = None
    standalone_setup: Optional[Dict[str, object]] = None
    any_setup: Optional[Dict[str, object]] = None
    sha_url = ""

    for asset in assets or []:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "").strip()
        dl_url = str(asset.get("browser_download_url") or "").strip()
        if not name or not dl_url.lower().startswith("https://"):
            continue
        low = name.lower()
        if low == "sha256sums.txt":
            sha_url = dl_url
        elif low.endswith(".exe") and "setup" in low:
            any_setup = any_setup or asset
            if "standalone" in low:
                standalone_setup = standalone_setup or asset
            else:
                std_setup = std_setup or asset

    if prefer_standalone:
        chosen = standalone_setup or std_setup or any_setup
    else:
        chosen = std_setup or standalone_setup or any_setup
    return chosen, sha_url


def parse_sha256_sums(sums_text: str, target_filename: str) -> Optional[str]:
    """Extract the expected lowercase 64-hex SHA-256 digest for `target_filename`."""
    target_low = (target_filename or "").strip().lower()
    if not target_low or not sums_text:
        return None
    for line in sums_text.splitlines():
        m = re.match(r"^\s*([A-Fa-f0-9]{64})\s+\*?(.+?)\s*$", line)
        if not m:
            continue
        digest, fname = m.group(1).lower(), Path(m.group(2).strip()).name.lower()
        if fname == target_low:
            return digest
    return None


class _UnsafeRedirectError(Exception):
    """A redirect leads to an address that is not trusted HTTPS; never retried."""


class _DownloadCancelled(Exception):
    """The user cancelled the download."""


class _DownloadRejected(Exception):
    """The download cannot be used; the message is shown to the user."""


class _TrustedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Checks every redirect before it is followed, not only the final URL."""

    def __init__(self, allowed_hosts: Optional[Collection[str]]) -> None:
        self._allowed_hosts = allowed_hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_trusted_https_url(newurl, allowed_hosts=self._allowed_hosts):
            fp.close()
            raise _UnsafeRedirectError("下载重定向到了不受信任的地址")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open_url(req: urllib.request.Request, timeout: float, allowed_hosts: Optional[Collection[str]]):
    return urllib.request.build_opener(_TrustedRedirectHandler(allowed_hosts)).open(req, timeout=timeout)


def _http_get_bytes(
    url: str,
    timeout: float = 10.0,
    accept: str = "*/*",
    allowed_hosts: Optional[Collection[str]] = None,
) -> bytes:
    """GET a small resource. When `allowed_hosts` is given, every redirect must stay on these hosts."""
    req = urllib.request.Request(
        url,
        headers={
            "Accept": accept,
            "User-Agent": f"WordTeX/{__version__}",
        },
        method="GET",
    )
    with _open_url(req, timeout, allowed_hosts) as resp:
        if allowed_hosts is not None and not _is_trusted_https_url(resp.geturl(), allowed_hosts=allowed_hosts):
            raise _UnsafeRedirectError("下载重定向到了不受信任的地址")
        data = resp.read(_MAX_SMALL_RESPONSE_BYTES + 1)
        if len(data) > _MAX_SMALL_RESPONSE_BYTES:
            raise _DownloadRejected("服务器返回的内容过大，已停止接收")
        # Unlike `read()`, a sized read reports a dropped connection only through the missing length
        if getattr(resp, "length", None):
            raise OSError("连接提前中断，内容不完整")
        return data


def check_latest_release(
    current_version: str = __version__,
    timeout: float = 8.0,
    prefer_standalone: Optional[bool] = None,
    api_url: str = GITHUB_RELEASES_API,
) -> UpdateCheckResult:
    """Query GitHub Releases API for the latest published WordTeX version."""
    if prefer_standalone is None:
        prefer_standalone = is_standalone_runtime()

    try:
        raw_bytes = _http_get_bytes(
            api_url,
            timeout=timeout,
            accept="application/vnd.github+json",
            allowed_hosts=_ALLOWED_API_HOSTS,
        )
        data = json.loads(raw_bytes.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return UpdateCheckResult(
                ok=False,
                has_update=False,
                current_version=current_version,
                error="仓库尚未发布正式 Release 版本，您可前往 GitHub 查看。",
            )
        if exc.code in (403, 429):
            return UpdateCheckResult(
                ok=False,
                has_update=False,
                current_version=current_version,
                error="GitHub API 访问频率暂时受限，请稍后再试或手动前往 Releases 下载。",
            )
        return UpdateCheckResult(
            ok=False,
            has_update=False,
            current_version=current_version,
            error=f"检查更新失败（HTTP {exc.code}），请稍后重试。",
        )
    except urllib.error.URLError:
        return UpdateCheckResult(
            ok=False,
            has_update=False,
            current_version=current_version,
            error="无法连接到 GitHub 服务器，请检查网络连接或系统代理。",
        )
    except TimeoutError:
        return UpdateCheckResult(
            ok=False,
            has_update=False,
            current_version=current_version,
            error="检查更新超时，请检查网络连接后重试。",
        )
    except (_UnsafeRedirectError, _DownloadRejected) as exc:
        return UpdateCheckResult(
            ok=False,
            has_update=False,
            current_version=current_version,
            error=str(exc),
        )
    except Exception as exc:
        return UpdateCheckResult(
            ok=False,
            has_update=False,
            current_version=current_version,
            error=f"解析版本信息失败：{exc}",
        )

    if not isinstance(data, dict):
        return UpdateCheckResult(
            ok=False,
            has_update=False,
            current_version=current_version,
            error="服务器返回的版本数据格式无效。",
        )

    if bool(data.get("draft")):
        return UpdateCheckResult(
            ok=False,
            has_update=False,
            current_version=current_version,
            error="未检测到已正式发布的 Release 版本。",
        )

    tag_name = str(data.get("tag_name") or "").strip()
    if not tag_name:
        return UpdateCheckResult(
            ok=False,
            has_update=False,
            current_version=current_version,
            error="未检测到有效的发布版本号。",
        )

    remote_ver = tag_name.lstrip("vV")
    assets = data.get("assets") if isinstance(data.get("assets"), list) else []
    chosen_asset, sha_url = select_release_assets(assets, prefer_standalone=prefer_standalone)

    inst_name = str(chosen_asset.get("name") or "").strip() if chosen_asset else ""
    inst_url = str(chosen_asset.get("browser_download_url") or "").strip() if chosen_asset else ""
    inst_size = int(chosen_asset.get("size") or 0) if chosen_asset else 0
    pub_raw = str(data.get("published_at") or "").strip()
    pub_date = pub_raw[:10] if len(pub_raw) >= 10 else pub_raw
    raw_html_url = str(data.get("html_url") or GITHUB_RELEASES_URL).strip()
    safe_html_url = raw_html_url if _is_trusted_https_url(raw_html_url, allowed_hosts={"github.com"}) else GITHUB_RELEASES_URL

    rel = ReleaseInfo(
        version=remote_ver,
        tag_name=tag_name,
        name=str(data.get("name") or f"WordTeX {tag_name}").strip(),
        body=str(data.get("body") or "").strip(),
        html_url=safe_html_url,
        published_at=pub_date,
        installer_name=inst_name,
        installer_url=inst_url,
        installer_size=inst_size,
        sha256_url=sha_url,
    )

    if is_newer_version(remote_ver, current_version):
        size_hint = f" · {format_bytes_human(inst_size)}" if inst_size > 0 else ""
        return UpdateCheckResult(
            ok=True,
            has_update=True,
            current_version=current_version,
            release=rel,
            message=f"发现新版本 v{remote_ver}{size_hint}",
        )
    return UpdateCheckResult(
        ok=True,
        has_update=False,
        current_version=current_version,
        release=rel,
        message=f"当前已是最新版本 (v{current_version})",
    )


def download_update_installer(
    release: ReleaseInfo,
    dest_dir: Optional[Path] = None,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    status_cb: Optional[Callable[[str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    timeout: float = 60.0,
    allowed_hosts: Optional[Collection[str]] = _ALLOWED_DOWNLOAD_HOSTS,
    max_attempts: int = 2,
) -> Tuple[bool, str, Optional[Path]]:
    """Stream-download `release.installer_url` to a temporary directory and verify SHA-256.

    Every failure, including one raised by a callback, is reported through the return value."""
    created_dir: Optional[Path] = None
    part_path: Optional[Path] = None
    try:
        if not _is_trusted_https_url(release.installer_url, allowed_hosts=allowed_hosts):
            return False, "该版本未附带受信任的 HTTPS 安装包地址，请前往 Releases 页面手动下载。", None
        safe_name = Path(release.installer_name or f"WordTeX-{release.version}-Setup.exe").name
        if not safe_name.lower().endswith(".exe"):
            return False, "下载资源不是有效的 Windows 安装程序 (.exe)。", None
        if not release.sha256_url:
            return False, "该版本未附带 SHA-256 校验文件，无法确认安装包完整，请前往 Releases 页面手动下载。", None
        if not _is_trusted_https_url(release.sha256_url, allowed_hosts=allowed_hosts):
            return False, "校验文件 SHA256SUMS.txt 地址不受信任，已中止升级。", None

        try:
            if dest_dir is not None:
                target_dir = Path(dest_dir)
                target_dir.mkdir(parents=True, exist_ok=True)
            else:
                cleanup_stale_update_dirs()
                target_dir = created_dir = Path(tempfile.mkdtemp(prefix=_UPDATE_DIR_PREFIX))
        except OSError as exc:
            return False, f"无法创建临时下载目录：{exc}", None
        part_path = target_dir / (safe_name + ".part")

        # Fetched first: without a usable checksum there is no point in downloading the installer
        attempts = max(1, int(max_attempts))
        expected_sha = _fetch_expected_sha256(
            release.sha256_url, safe_name, attempts, allowed_hosts, status_cb, cancel_check
        )
        actual_sha = _download_with_retry(
            release, part_path, attempts, timeout, allowed_hosts, progress_cb, status_cb, cancel_check
        )

        with open(part_path, "rb") as check_f:
            if check_f.read(2) != b"MZ":
                raise _DownloadRejected("下载内容不是有效的 Windows 可执行安装程序。")
        if status_cb:
            status_cb("正在校验安装包 SHA-256 完整性...")
        if actual_sha != expected_sha:
            _log.warning("SHA-256 mismatch for %s (expected=%s, actual=%s)", safe_name, expected_sha, actual_sha)
            raise _DownloadRejected("安装包 SHA-256 校验未通过，已自动丢弃以保障安全。")

        final_path = target_dir / safe_name
        try:
            _replace_with_retry(part_path, final_path)
        except OSError as exc:
            raise _DownloadRejected(f"保存安装包失败：{exc}") from exc
        _VERIFIED_SHA256[str(final_path)] = expected_sha
        return True, f"已下载并通过 SHA-256 校验：{safe_name}", final_path
    except _DownloadCancelled:
        failure = "已取消下载更新。"
    except _DownloadRejected as exc:
        failure = str(exc)
    except Exception as exc:
        _log.exception("Unexpected error while downloading an update")
        failure = f"下载安装包失败：{exc}"

    # Best effort: a file still held by antivirus must not hide the real outcome
    try:
        if part_path is not None:
            part_path.unlink(missing_ok=True)
        if created_dir is not None:
            created_dir.rmdir()
    except OSError as exc:
        _log.warning("Could not clean up the update download: %s", exc)
    return False, failure, None


def _raise_if_cancelled(cancel_check: Optional[Callable[[], bool]]) -> None:
    if cancel_check and cancel_check():
        raise _DownloadCancelled()


def _fetch_expected_sha256(
    url: str,
    installer_name: str,
    attempts: int,
    allowed_hosts: Optional[Collection[str]],
    status_cb: Optional[Callable[[str], None]],
    cancel_check: Optional[Callable[[], bool]],
) -> str:
    if status_cb:
        status_cb("正在获取 SHA-256 校验文件...")
    for attempt in range(1, attempts + 1):
        _raise_if_cancelled(cancel_check)
        try:
            sums_bytes = _http_get_bytes(url, timeout=10.0, allowed_hosts=allowed_hosts)
            break
        except Exception as exc:
            _log.warning("Attempt %d/%d failed fetching SHA256SUMS.txt: %s", attempt, attempts, exc)
            if attempt >= attempts or isinstance(exc, (_UnsafeRedirectError, _DownloadRejected)):
                raise _DownloadRejected(f"无法获取 SHA-256 校验文件，已中止升级以保障安全：{exc}") from exc
            time.sleep(_RETRY_DELAY_S)
    expected = parse_sha256_sums(sums_bytes.decode("utf-8", errors="ignore"), installer_name)
    if not expected:
        raise _DownloadRejected("校验文件 SHA256SUMS.txt 中未找到该安装包记录，已中止升级。")
    return expected


def _download_with_retry(
    release: ReleaseInfo,
    part_path: Path,
    attempts: int,
    timeout: float,
    allowed_hosts: Optional[Collection[str]],
    progress_cb: Optional[Callable[[int, int], None]],
    status_cb: Optional[Callable[[str], None]],
    cancel_check: Optional[Callable[[], bool]],
) -> str:
    """Download the complete installer to `part_path` and return its SHA-256."""
    name = part_path.name[: -len(".part")]
    req = urllib.request.Request(
        release.installer_url,
        headers={"User-Agent": f"WordTeX/{__version__}"},
        method="GET",
    )
    limit = _MAX_INSTALLER_BYTES
    if release.installer_size > 0:
        limit = min(limit, release.installer_size + _INSTALLER_SIZE_SLACK)
    for attempt in range(1, attempts + 1):
        _raise_if_cancelled(cancel_check)
        if status_cb:
            status_cb(
                f"正在下载 {name} ..."
                if attempt == 1
                else f"网络波动，正在重试下载 {name}（第 {attempt}/{attempts} 次）..."
            )
        try:
            hasher = hashlib.sha256()
            downloaded = 0
            total = int(release.installer_size or 0)
            with _open_url(req, timeout, allowed_hosts) as resp, open(part_path, "wb") as out_f:
                if not _is_trusted_https_url(resp.geturl(), allowed_hosts=allowed_hosts):
                    raise _UnsafeRedirectError("下载重定向到了不受信任的地址")
                cl_header = resp.headers.get("Content-Length")
                if cl_header and cl_header.isdigit():
                    total = int(cl_header)
                while True:
                    _raise_if_cancelled(cancel_check)
                    chunk = resp.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    if max(total, downloaded + len(chunk)) > limit:
                        raise _DownloadRejected("安装包大小与发布信息不符，已停止下载")
                    out_f.write(chunk)
                    hasher.update(chunk)
                    downloaded += len(chunk)
                    if progress_cb:
                        progress_cb(downloaded, total)
            # A dropped connection just ends the stream: chunked `read()` raises nothing
            if downloaded < 1024 or (total > 0 and downloaded != total):
                raise OSError(f"下载的安装包文件不完整（已接收 {downloaded} / {total or '未知'} 字节）")
            return hasher.hexdigest().lower()
        except _DownloadCancelled:
            raise
        except Exception as exc:
            _log.warning("Attempt %d/%d failed downloading %s: %s", attempt, attempts, name, exc)
            if attempt >= attempts or isinstance(exc, (_UnsafeRedirectError, _DownloadRejected)):
                raise _DownloadRejected(f"下载安装包失败：{exc}") from exc
            time.sleep(_RETRY_DELAY_S)
    raise _DownloadRejected("下载安装包失败。")


def _replace_with_retry(src: Path, dst: Path) -> None:
    """Rename a finished download; antivirus often holds a new `.exe` for a moment."""
    for delay in (0.1, 0.3, 0.6, None):
        try:
            src.replace(dst)
            return
        except PermissionError:
            if delay is None:
                raise
            time.sleep(delay)


def cleanup_stale_update_dirs(max_age_days: float = 3.0, temp_root: Optional[Path] = None) -> int:
    """Delete old `WordTeX-update-*` download folders and return how many were removed.

    Only folders named by our own `mkdtemp` call that contain nothing but WordTeX installers qualify."""
    removed = 0
    cutoff = time.time() - max_age_days * 86400
    try:
        candidates = list(Path(temp_root or tempfile.gettempdir()).glob(_UPDATE_DIR_PREFIX + "*"))
    except OSError:
        return 0
    for folder in candidates:
        try:
            info = folder.lstat()
            is_link = bool(info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
            if not _UPDATE_DIR_RE.fullmatch(folder.name) or is_link or not stat.S_ISDIR(info.st_mode):
                continue
            files = list(folder.iterdir())
            if any(not _UPDATE_FILE_RE.fullmatch(f.name) or not stat.S_ISREG(f.lstat().st_mode) for f in files):
                continue
            if max([info.st_mtime, *(f.lstat().st_mtime for f in files)]) > cutoff:
                continue
            for f in files:
                f.unlink()
            folder.rmdir()
            removed += 1
        except OSError as exc:
            _log.info("Could not remove old update folder %s: %s", folder, exc)
    return removed


def consume_last_upgrade_result() -> Optional[Dict[str, object]]:
    """Return and delete the result left by the silent installer in
    `%LOCALAPPDATA%\\WordTeX\\last_upgrade.json`: `ok`, `version`, `message`, and `log_path`.
    Returns `None` when there is no result or it is malformed."""
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if not local_app:
        return None
    result_path = Path(local_app) / "WordTeX" / "last_upgrade.json"
    try:
        raw = result_path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        _log.warning("Could not read the last upgrade result: %s", exc)
        return None
    try:
        result_path.unlink(missing_ok=True)
    except OSError as exc:
        _log.warning("Could not delete the last upgrade result: %s", exc)

    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        data = None
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("ok"), bool)
        or any(not isinstance(data.get(k), str) for k in ("version", "message", "log_path"))
    ):
        _log.warning("Ignoring a malformed last upgrade result")
        return None
    return {k: data[k] for k in ("ok", "version", "message", "log_path")}


def is_installer_intact(installer_path: Path) -> bool:
    """Hash the file again and compare it with the checksum verified when it was downloaded."""
    expected = _VERIFIED_SHA256.get(str(installer_path))
    if expected is None:
        return False
    hasher = hashlib.sha256()
    try:
        with open(installer_path, "rb") as f:
            while chunk := f.read(_CHUNK_SIZE):
                hasher.update(chunk)
        return hasher.hexdigest() == expected
    except OSError as exc:
        _log.warning("Could not verify the installer again: %s", exc)
        return False


def launch_silent_upgrade(
    installer_path: Path,
    install_dir: Optional[Path] = None,
    keep_autostart: bool = True,
    relaunch: bool = True,
) -> Tuple[bool, str]:
    """Launch the downloaded `WordTeX-Setup.exe` detached in silent in-place upgrade mode."""
    exe = Path(installer_path)
    if not exe.exists() or not exe.is_file():
        return False, "未找到已下载的安装程序文件。"
    # It may have waited in the temp folder for days since the download was verified
    if not is_installer_intact(exe):
        return False, "安装包在下载后发生了变化或无法读取，未通过 SHA-256 复核，已取消升级。请重新下载。"

    target_dir = Path(install_dir) if install_dir is not None else resolve_upgrade_target_dir()[0]
    cmd = [
        str(exe),
        "--silent",
        "--install-dir",
        str(target_dir),
        "--keep-data-location",
        "--no-shortcuts",
    ]
    if not keep_autostart:
        cmd.append("--no-autostart")
    if not relaunch:
        cmd.append("--no-launch")

    try:
        subprocess.Popen(
            cmd,
            cwd=str(exe.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=_DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP,
        )
        return True, f"正在升级 WordTeX 至 {target_dir} ..."
    except OSError as exc:
        _log.exception("Failed to launch silent upgrade installer %s", exe)
        return False, f"启动升级程序失败：{exc}"


def read_license_document(filename: str = "LICENSE") -> str:
    """Load verbatim `LICENSE` or bundled font license text from the application directory."""
    root = WordTeXConfig.app_root()
    candidates = [
        root / filename,
        root / "wordtex" / "assets" / "fonts" / filename,
        Path(__file__).resolve().parent.parent / filename,
        Path(__file__).resolve().parent / "assets" / "fonts" / filename,
    ]
    for p in candidates:
        if p.exists() and p.is_file():
            try:
                return p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
    return "未找到许可证文本文件，请访问 GitHub 仓库查看完整授权条款：\n" + GITHUB_REPO_URL
