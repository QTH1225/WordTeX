"""Regression tests for configuration loading, saving, write protection, and migration."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

import pytest

from wordtex import config, logger
from wordtex.config import (
    DEFAULT_MACROS,
    ConfigWriteBlockedError,
    WordTeXConfig,
    WordTeXUsageStore,
    config_dir_has_data,
    migrate_config_data,
)


# --- Macro import -----------------------------------------------------------------------------


def test_macro_import_accepts_a_utf8_bom(tmp_path):
    pack = tmp_path / "macros.json"
    pack.write_text(json.dumps({"custom_macros": {r"\zz": "z"}}), encoding="utf-8-sig")
    assert config.import_macros_bundle_from_path(pack)[0] == {r"\zz": "z"}


def test_macro_import_skips_values_that_are_not_text(tmp_path):
    pack = tmp_path / "macros.json"
    pack.write_text(
        json.dumps({r"\a": None, r"\b": ["x"], r"\c": 1, r"\d": {"x": "y"}, r"\ok": " x "}), encoding="utf-8"
    )
    merged, cats, count = config.import_macros_bundle_from_path(pack, base_macros={r"\a": "kept"})
    assert merged == {r"\a": "kept", r"\ok": "x"} and set(cats) == {r"\ok"} and count == 1


# --- Diagnostic report ------------------------------------------------------------------------

FAKE_HOME = "C:\\Users\\li.lei"


@pytest.fixture
def report(tmp_path, monkeypatch):
    """Build a report for user `li.lei` from the given log text."""
    log = tmp_path / "wordtex.log"
    monkeypatch.setenv("USERPROFILE", FAKE_HOME)
    monkeypatch.setenv("USERNAME", "li.lei")
    monkeypatch.setitem(logger._STATE, "path", log)

    def _build(text, diag=None, **kw):
        log.write_text(text, encoding="utf-8")
        return logger.format_diagnostic_report(diag or {}, **kw)

    return _build


def test_report_hides_user_folder_and_name(report):
    text = report(
        f"Cannot read {FAKE_HOME}\\cfg\\config.json\n"
        "FileNotFoundError: 'c:\\\\users\\\\LI.LEI\\\\cfg\\\\x.json'\n"
        "opened C:/Users/li.lei/a.txt and C:\\Users\\LILEI~1\\Temp\\b.txt\n"
        "owner=li.lei",
        diag={"rows": [("目录", FAKE_HOME + "\\x", True)]},
        config_dir=Path(FAKE_HOME) / "cfg",
    )
    assert "li.lei" not in text.lower() and "lilei" not in text.lower()
    assert "Config Dir: %USERPROFILE%\\cfg" in text
    assert "%USERPROFILE%\\cfg\\config.json" in text and "<用户名>" in text


def test_report_hides_formula_commands_but_keeps_the_log_readable(report):
    text = report(
        "2026-01-01 10:00:00,000 [INFO] wordtex.word_bridge: Left one formula as text: "
        "未知命令 \\mysecret，是否指 \\mysec？\n"
        "wordtex.omml_engine.LatexSyntaxError: 未知环境 secretenv\n"
        "LatexSyntaxError: \\SI 缺少花括号参数\n"
        'File "D:\\apps\\wordtex\\config.py", line 5, in load\n'
        "Removed D:\\apps\\old"
    )
    for leaked in ("mysec", "secretenv", "\\SI"):
        assert leaked not in text
    assert "[INFO] wordtex.word_bridge: Left one formula as text: 未知命令 <已隐藏>" in text
    assert 'File "D:\\apps\\wordtex\\config.py", line 5' in text and "D:\\apps\\old" in text


# --- Single instance --------------------------------------------------------------------------

_MUTEX_SCRIPT = r"""
import ctypes, uuid
import wordtex.__main__ as m

m.MUTEX_NAME = "Local\\WordTeX_Test_" + uuid.uuid4().hex
first, running = m._acquire_single_instance_mutex()
assert first and running is False
assert m._acquire_single_instance_mutex() == (None, True)
m._kernel32.CloseHandle(first)
again, running = m._acquire_single_instance_mutex()
assert again and running is False


class Refusing:
    def CreateMutexW(self, *_args):
        ctypes.set_last_error(self.error)
        return None


m._kernel32 = Refusing()
for error, expected in ((5, True), (8, False), (0, False)):
    m._kernel32.error = error
    assert m._acquire_single_instance_mutex() == (None, expected), error
print("OK")
"""


def test_single_instance_detection(isolated_user_dirs):
    """In its own process with its own mutex name: importing the entry point changes process state."""
    done = subprocess.run(
        [sys.executable, "-c", _MUTEX_SCRIPT],
        cwd=Path(config.__file__).resolve().parents[1],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True, text=True, timeout=60,
    )
    assert done.returncode == 0 and done.stdout.strip() == "OK", done.stderr


@pytest.fixture
def app(isolated_user_dirs) -> Path:
    return isolated_user_dirs / "app"


@pytest.fixture
def custom(app, tmp_path) -> Path:
    """A custom config directory holding real user data, as seen at the next start."""
    folder = tmp_path / "drive" / "cfg"
    WordTeXConfig(popup_skin="oxford_navy", custom_macros={r"\mine": "x"}).save(folder / "config.json")
    WordTeXUsageStore(pinned_formulas=["PIN"]).save(folder / "usage.json")
    (app / "data_location.json").write_text(json.dumps({"data_dir": str(folder)}), encoding="utf-8")
    config.reset_config_runtime_state()
    return folder


def _snapshot(folder: Path) -> dict:
    return {p.name: p.read_bytes() for p in folder.iterdir()}


def _write_config(path: Path, **overrides) -> bytes:
    raw = json.dumps({**asdict(WordTeXConfig(popup_skin="oxford_navy")), **overrides}).encode()
    path.write_bytes(raw)
    return raw


def _lock_reads(monkeypatch, *targets: Path) -> None:
    real = Path.read_bytes
    monkeypatch.setattr(
        Path, "read_bytes", lambda self: _raise(PermissionError("locked")) if self in targets else real(self)
    )


def _raise(exc: Exception):
    raise exc


# --- Data directory -----------------------------------------------------------------------------


def test_offline_custom_dir_is_never_overwritten_after_it_returns(app, custom):
    before = _snapshot(custom)
    custom.parent.rename(custom.parent.with_name("offline"))

    cfg = WordTeXConfig.load()
    store = WordTeXUsageStore.load()
    assert cfg.popup_skin == "mono_light"
    assert str(custom) in WordTeXConfig.load_warning()
    assert not custom.exists()

    custom.parent.with_name("offline").rename(custom.parent)
    for target in (None, custom / "config.json"):
        with pytest.raises(ConfigWriteBlockedError):
            cfg.save(target)
    assert store.save() is False
    store.record_formula(r"\alpha")
    assert _snapshot(custom) == before
    assert not (app / "config" / "config.json").exists()

    config.reset_config_runtime_state()  # restart
    assert WordTeXConfig.load().popup_skin == "oxford_navy"
    assert WordTeXConfig.load_warning() is None


def test_custom_dir_vanishing_mid_session_is_not_recreated(custom):
    cfg, store = WordTeXConfig.load(), WordTeXUsageStore.load()
    custom.parent.rename(custom.parent.with_name("offline"))
    with pytest.raises(OSError):
        cfg.save()
    assert store.save() is False
    assert not custom.parent.exists()

    # The data was loaded from there, so saving works again once the folder is back
    custom.parent.with_name("offline").rename(custom.parent)
    cfg.save()
    assert store.save() is True


def test_files_synced_after_start_are_not_overwritten(custom):
    real = _snapshot(custom)
    for name in real:
        (custom / name).unlink()
    cfg, store = WordTeXConfig.load(), WordTeXUsageStore.load()
    assert "没有找到配置文件" in WordTeXConfig.load_warning()
    assert not list(custom.iterdir())

    for name, raw in real.items():
        (custom / name).write_bytes(raw)
    with pytest.raises(ConfigWriteBlockedError):
        cfg.save()
    assert store.save() is False
    assert _snapshot(custom) == real


@pytest.mark.parametrize("name", config.CONFIG_DATA_FILES)
def test_migration_refuses_files_synced_after_start(app, custom, tmp_path, name):
    target = custom / name
    data = target.read_bytes()
    target.unlink()
    cfg, store = WordTeXConfig.load(), WordTeXUsageStore.load()
    target.write_bytes(data)
    before = _snapshot(custom)
    pointer = (app / "data_location.json").read_bytes()
    dest = tmp_path / "new"
    dest.mkdir()

    ok, msg, active = migrate_config_data(dest)

    assert not ok and name in msg and active == custom
    assert (app / "data_location.json").read_bytes() == pointer
    assert _snapshot(custom) == before and not list(dest.iterdir())
    if name == "config.json":
        with pytest.raises(ConfigWriteBlockedError):
            cfg.save()
    else:
        assert store.save() is False


def test_empty_custom_dir_can_still_be_initialised(custom):
    for p in list(custom.iterdir()):
        p.unlink()
    cfg, store = WordTeXConfig.load(), WordTeXUsageStore.load()
    for _ in range(2):
        cfg.save()
        assert store.save() is True
    assert config_dir_has_data(custom)


@pytest.mark.parametrize("raw", [b"{broken", b"[]", b"{}", b'{"data_dir": 5}'])
def test_damaged_pointer_blocks_writes(app, raw):
    (app / "data_location.json").write_bytes(raw)
    cfg = WordTeXConfig.load()
    assert "data_location.json" in WordTeXConfig.load_warning()
    with pytest.raises(ConfigWriteBlockedError):
        cfg.save()


def test_data_dir_is_resolved_once_and_follows_env_changes(tmp_path, monkeypatch):
    probes = []
    real = WordTeXConfig._is_dir_writable
    monkeypatch.setattr(WordTeXConfig, "_is_dir_writable", staticmethod(lambda p: probes.append(p) or real(p)))
    for _ in range(5):
        WordTeXConfig.data_dir()
    assert len(probes) == 1

    monkeypatch.setenv("WORDTEX_CONFIG_DIR", str(tmp_path / "env"))
    assert WordTeXConfig.data_dir() == (tmp_path / "env").resolve()
    monkeypatch.delenv("WORDTEX_CONFIG_DIR")
    assert WordTeXConfig.data_dir() == WordTeXConfig.default_install_config_dir()


def test_legacy_appdata_import_is_retried_when_a_file_is_locked(app, monkeypatch):
    legacy = Path(os.environ["APPDATA"]) / "WordTeX"
    WordTeXConfig(popup_skin="oxford_navy").save(legacy / "config.json")
    WordTeXUsageStore(pinned_formulas=["PIN"]).save(legacy / "usage.json")
    config.reset_config_runtime_state()
    with monkeypatch.context() as m:
        _lock_reads(m, legacy / "usage.json")
        cfg = WordTeXConfig.load()
        assert "usage.json" in WordTeXConfig.load_warning()
        with pytest.raises(ConfigWriteBlockedError):
            cfg.save()

    config.reset_config_runtime_state()
    assert WordTeXConfig.load().popup_skin == "oxford_navy"
    assert WordTeXUsageStore.load().pinned_formulas == ["PIN"]


# --- Loading ------------------------------------------------------------------------------------


def test_locked_files_are_not_treated_as_damaged(app, monkeypatch):
    WordTeXConfig(popup_skin="oxford_navy").save()
    WordTeXUsageStore(pinned_formulas=["PIN"]).save()
    folder = WordTeXConfig.data_dir()
    before = _snapshot(folder)
    with monkeypatch.context() as m:
        _lock_reads(m, folder / "config.json", folder / "usage.json")
        cfg, store = WordTeXConfig.load(), WordTeXUsageStore.load()
    assert "占用" in WordTeXConfig.load_warning()
    with pytest.raises(ConfigWriteBlockedError):
        cfg.save()
    assert store.save() is False
    assert migrate_config_data(app / "elsewhere")[0] is False
    assert _snapshot(folder) == before


def test_short_read_lock_is_retried(tmp_path, monkeypatch):
    target = tmp_path / "config.json"
    _write_config(target)
    real, failures = Path.read_bytes, [1, 1]
    monkeypatch.setattr(
        Path, "read_bytes", lambda self: _raise(PermissionError()) if failures and failures.pop() else real(self)
    )
    assert WordTeXConfig.load(target).popup_skin == "oxford_navy"
    assert WordTeXConfig.load_warning() is None


def test_bom_is_accepted(tmp_path):
    for cls, name, attr in (
        (WordTeXConfig(popup_skin="oxford_navy"), "config.json", "popup_skin"),
        (WordTeXUsageStore(pinned_formulas=["PIN"]), "usage.json", "pinned_formulas"),
    ):
        cls.save(tmp_path / name)
        (tmp_path / name).write_bytes(b"\xef\xbb\xbf" + (tmp_path / name).read_bytes())
        assert getattr(type(cls).load(tmp_path / name), attr) == getattr(cls, attr)
    assert not list(tmp_path.glob("*.bak"))


@pytest.mark.parametrize(
    "field, value",
    [
        ("custom_macros", None),
        ("macro_categories", 3),
        ("edit_hotkey", None),
        ("trigger_mode", 5),
        ("math_font", []),
        ("numbering_style", "zzz"),
        ("font_size_pt", "big"),
        ("font_size_pt", float("nan")),
        ("show_live_preview", "yes"),
        ("theme", {}),
        ("config_version", None),
    ],
)
def test_one_bad_field_only_resets_that_field(tmp_path, field, value):
    target = tmp_path / "config.json"
    raw = _write_config(target, edit_hotkey="Ctrl+;", **{field: value}) if field != "edit_hotkey" else _write_config(
        target, edit_hotkey=value
    )
    cfg = WordTeXConfig.load(target)
    assert cfg.popup_skin == "oxford_navy"
    assert getattr(cfg, field) == getattr(WordTeXConfig(), field)
    if field != "edit_hotkey":
        assert cfg.edit_hotkey == "Ctrl+;"
    assert (tmp_path / "config.json.bak").read_bytes() == raw
    assert "config.json.bak" in WordTeXConfig.load_warning()
    assert WordTeXConfig.load(target) == cfg
    assert WordTeXConfig.load_warning() is None


def test_one_bad_macro_does_not_drop_the_others(tmp_path):
    target = tmp_path / "config.json"
    _write_config(target, custom_macros={r"\good": "x", r"\num": 1, r"\list": ["x"]})
    cfg = WordTeXConfig.load(target)
    assert cfg.custom_macros == {r"\good": "x"} and cfg.popup_skin == "oxford_navy"


def test_bad_usage_fields_are_isolated(tmp_path):
    target = tmp_path / "usage.json"
    target.write_text(
        json.dumps({"formula_history": 5, "pinned_formulas": ["PIN", 3], "command_usage": {r"\a": 2, r"\b": "x"}}),
        encoding="utf-8",
    )
    store = WordTeXUsageStore.load(target)
    assert (store.formula_history, store.pinned_formulas, store.command_usage) == ([], ["PIN"], {r"\a": 2})
    assert (tmp_path / "usage.json.bak").exists()


def test_backups_never_replace_an_earlier_different_one(tmp_path):
    target = tmp_path / "config.json"
    for raw in (b"{first", b"[1]", b"[1]", b"{third"):
        target.write_bytes(raw)
        WordTeXConfig.load(target)
    assert [(tmp_path / f"config.json{s}").read_bytes() for s in (".bak", ".bak.1", ".bak.2")] == [
        b"{first", b"[1]", b"{third",
    ]
    assert not (tmp_path / "config.json.bak.3").exists()


def test_damaged_file_is_kept_when_backup_fails(tmp_path, monkeypatch):
    target = tmp_path / "config.json"
    target.write_bytes(b"{broken")
    monkeypatch.setattr(config, "_atomic_write_bytes", lambda *_a, **_k: _raise(OSError("disk full")))
    cfg = WordTeXConfig.load(target)
    monkeypatch.undo()
    with pytest.raises(ConfigWriteBlockedError):
        cfg.save(target)
    assert target.read_bytes() == b"{broken"


def test_migration_from_oldest_schema(tmp_path):
    target = tmp_path / "config.json"
    target.write_text(
        json.dumps(
            {
                "edit_hotkey": "Alt+=",
                "theme": "auto",
                "display_math_style": True,
                "macro_expand_mode": "keep",
                "custom_macros": {r"\mine": "x", r"\R": "custom"},
            }
        ),
        encoding="utf-8",
    )
    cfg = WordTeXConfig.load(target)
    assert (cfg.edit_hotkey, cfg.theme, cfg.display_math_style, cfg.macro_expand_mode) == (
        "Ctrl+\\", "light", False, "auto",
    )
    assert cfg.custom_macros == {**DEFAULT_MACROS, r"\mine": "x", r"\R": "custom"}
    assert json.loads(target.read_text(encoding="utf-8"))["config_version"] == config.CURRENT_CONFIG_VERSION


# --- Saving -------------------------------------------------------------------------------------


def test_save_retries_a_short_lock_and_reports_a_long_one(tmp_path, monkeypatch):
    target = tmp_path / "config.json"
    real, calls = os.replace, []

    def _replace(src, dst, fail_first=2):
        calls.append(1)
        if len(calls) <= fail_first:
            raise PermissionError("locked")
        real(src, dst)

    monkeypatch.setattr(config.os, "replace", _replace)
    WordTeXConfig(popup_skin="oxford_navy").save(target)
    assert len(calls) == 3 and WordTeXConfig.load(target).popup_skin == "oxford_navy"

    before = target.read_bytes()
    monkeypatch.setattr(config.os, "replace", lambda *_a: _raise(PermissionError("locked")))
    with pytest.raises(PermissionError):
        WordTeXConfig().save(target)
    assert WordTeXUsageStore().save(target) is False
    assert target.read_bytes() == before
    assert not list(tmp_path.glob("*.tmp"))
    assert sum(config._IO_RETRY_DELAYS) < 0.25


# --- Migration ----------------------------------------------------------------------------------


def test_migration_moves_only_own_files(app, tmp_path):
    shared = tmp_path / "Docs"
    shared.mkdir()
    (shared / "package.json").write_text("mine", encoding="utf-8")
    WordTeXConfig(popup_skin="oxford_navy").save()
    (app / "config" / "notes.json").write_text("n", encoding="utf-8")

    assert migrate_config_data(shared)[0]
    assert sorted(p.name for p in shared.iterdir()) == ["config.json", "package.json"]
    assert [p.name for p in (app / "config").iterdir()] == ["notes.json"]
    assert migrate_config_data(app / "config")[0]
    assert [p.name for p in shared.iterdir()] == ["package.json"]
    assert WordTeXConfig.load().popup_skin == "oxford_navy"


def test_migration_backs_up_existing_target_files(tmp_path):
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "usage.json").write_bytes(b"OLD")
    WordTeXConfig().save()
    WordTeXUsageStore(pinned_formulas=["PIN"]).save()
    ok, msg, _ = migrate_config_data(dest)
    assert ok and "usage.json.bak" in msg
    assert (dest / "usage.json.bak").read_bytes() == b"OLD"
    assert WordTeXUsageStore.load().pinned_formulas == ["PIN"]


def test_adopting_a_folder_with_only_usage_keeps_it_and_fills_in_config(app, tmp_path):
    dest = tmp_path / "dest"
    assert config_dir_has_data(dest) is False
    WordTeXUsageStore(pinned_formulas=["THEIRS"]).save(dest / "usage.json")
    assert config_dir_has_data(dest) is True
    WordTeXConfig(popup_skin="oxford_navy").save()
    WordTeXUsageStore(pinned_formulas=["OURS"]).save()

    ok, _, new_dir = migrate_config_data(dest, adopt_existing_if_present=True)
    assert ok and new_dir == dest.resolve()
    assert WordTeXUsageStore.load().pinned_formulas == ["THEIRS"]
    assert WordTeXConfig.load().popup_skin == "oxford_navy"
    assert config_dir_has_data(app / "config") and not list(dest.glob("*.bak"))


@pytest.mark.parametrize("to_default", [False, True])
def test_pointer_failure_aborts_without_losing_anything(app, tmp_path, monkeypatch, to_default):
    WordTeXConfig(popup_skin="oxford_navy").save()
    dest = tmp_path / "dest"
    if to_default:
        assert migrate_config_data(dest)[0]
        dest = app / "config"
    dest.mkdir(exist_ok=True)
    (dest / "config.json").write_bytes(b"OLD")
    source = WordTeXConfig.data_dir()
    before = _snapshot(source)

    pointer = app / "data_location.json"
    real_unlink, real_replace = Path.unlink, os.replace
    with monkeypatch.context() as m:
        m.setattr(
            Path, "unlink",
            lambda self, **kw: _raise(PermissionError("locked")) if self == pointer else real_unlink(self, **kw),
        )
        m.setattr(
            config.os, "replace",
            lambda a, b: _raise(PermissionError("locked")) if Path(b) == pointer else real_replace(a, b),
        )
        ok, msg, active = migrate_config_data(dest)
    assert not ok and "仍使用原目录" in msg and active == source.resolve()
    assert _snapshot(source) == before
    assert (dest / "config.json").read_bytes() == b"OLD"
    config.reset_config_runtime_state()
    assert WordTeXConfig.load().popup_skin == "oxford_navy"


def test_migration_is_refused_with_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("WORDTEX_CONFIG_DIR", str(tmp_path / "env"))
    WordTeXConfig(popup_skin="oxford_navy").save()
    ok, msg, active = migrate_config_data(tmp_path / "dest")
    assert not ok and "WORDTEX_CONFIG_DIR" in msg and active == (tmp_path / "env").resolve()
    assert WordTeXConfig.load().popup_skin == "oxford_navy" and not (tmp_path / "dest").exists()


def test_switching_away_from_an_offline_dir_lifts_the_write_block(custom, tmp_path):
    before = _snapshot(custom)
    offline = custom.parent.with_name("offline")
    custom.parent.rename(offline)
    cfg = WordTeXConfig.load()
    offline.rename(custom.parent)

    # The original folder may be loaded again, but never replaced by the temporary defaults
    assert migrate_config_data(custom)[0] is False
    assert _snapshot(custom) == before

    assert migrate_config_data(tmp_path / "new")[0]
    cfg.save()
    assert config_dir_has_data(tmp_path / "new") and _snapshot(custom) == before

    assert migrate_config_data(custom, adopt_existing_if_present=True)[0]
    assert WordTeXConfig.load().popup_skin == "oxford_navy"
