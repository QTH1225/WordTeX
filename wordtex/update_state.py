"""State of the passive update check, kept per machine in `%LOCALAPPDATA%\\WordTeX\\update_state.json`.

It never goes into `config.json`: that file may live in a synced folder, and a background check must
not write there (it could create a default configuration before the real one has been synced)."""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Optional

from wordtex.config import _atomic_write_text
from wordtex.logger import get_logger
from wordtex.updater import GITHUB_REPO_URL, ReleaseInfo

_log = get_logger("update_state")

UPDATE_CHECK_INTERVAL_SECONDS = 86400.0
_RELEASE_DOWNLOAD_PREFIX = f"{GITHUB_REPO_URL}/releases/download/"


def _state_path() -> Optional[Path]:
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    return Path(local_app) / "WordTeX" / "update_state.json" if local_app else None


def _valid_timestamp(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    try:
        ts = float(value)
    except OverflowError:
        return 0.0
    return ts if math.isfinite(ts) and ts >= 0 else 0.0


def _valid_release(value: object) -> Optional[ReleaseInfo]:
    """Rebuild a stored release; anything that does not belong to this repository is dropped."""
    if not isinstance(value, dict):
        return None
    for f in fields(ReleaseInfo):
        expected = int if f.name == "installer_size" else str
        if type(value.get(f.name)) is not expected:
            return None
    release = ReleaseInfo(**{f.name: value[f.name] for f in fields(ReleaseInfo)})
    if not release.version or not release.html_url.startswith(GITHUB_REPO_URL + "/"):
        return None
    if any(url and not url.startswith(_RELEASE_DOWNLOAD_PREFIX) for url in (release.installer_url, release.sha256_url)):
        return None
    return release


@dataclass
class UpdateCheckState:
    last_success_ts: float = 0.0
    last_notified_version: str = ""
    available: Optional[ReleaseInfo] = None

    @classmethod
    def load(cls) -> "UpdateCheckState":
        """Read the state file; unusable parts fall back to their defaults."""
        state = cls()
        path = _state_path()
        if path is None:
            return state
        try:
            data = json.loads(path.read_bytes().decode("utf-8-sig"))
        except FileNotFoundError:
            return state
        except (OSError, ValueError, RecursionError) as exc:
            _log.warning("Ignoring an unreadable update state file: %s", exc)
            return state
        if not isinstance(data, dict):
            return state
        state.last_success_ts = _valid_timestamp(data.get("last_success_ts"))
        if isinstance(data.get("last_notified_version"), str):
            state.last_notified_version = data["last_notified_version"]
        state.available = _valid_release(data.get("available"))
        return state

    def save(self) -> None:
        path = _state_path()
        if path is None:
            return
        try:
            _atomic_write_text(path, json.dumps(asdict(self), indent=2))
        except OSError as exc:
            _log.warning("Could not save the update state: %s", exc)

    def is_due(self, now: float) -> bool:
        # A timestamp in the future comes from a wrong clock and must not suspend the checks
        return now < self.last_success_ts or now - self.last_success_ts >= UPDATE_CHECK_INTERVAL_SECONDS
