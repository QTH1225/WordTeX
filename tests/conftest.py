"""Shared fixtures: keep every test away from the developer's real configuration and user folders."""

from __future__ import annotations

import pytest

from wordtex import config


@pytest.fixture(autouse=True)
def isolated_user_dirs(tmp_path_factory, monkeypatch):
    """Point the app root and per-user folders at an empty directory.

    Bundled fonts and licenses are still found, because their lookup also checks the package folder;
    installed fonts are detected once beforehand, while `LOCALAPPDATA` is still the real one."""
    config.detect_installed_math_fonts()
    root = tmp_path_factory.mktemp("isolated_env")
    for env_name, folder in (
        ("WORDTEX_APP_ROOT", "app"),
        ("APPDATA", "appdata"),
        ("LOCALAPPDATA", "localappdata"),
    ):
        target = root / folder
        target.mkdir()
        monkeypatch.setenv(env_name, str(target))
    # Unset rather than redirected: with an override active, migration is refused by design
    monkeypatch.delenv("WORDTEX_CONFIG_DIR", raising=False)
    config.reset_config_runtime_state()
    yield root
    config.reset_config_runtime_state()
