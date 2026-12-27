"""Installer file rules and packaging scripts, exercised in temporary directories only.

`installer/InstallFiles.cs` has no registry, process, or UI access, so it is compiled once and
driven from Windows PowerShell 5.1, the host that `scripts/install.ps1` uses as well."""

from __future__ import annotations

import _winapi
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from wordtex import __version__

REPO = Path(__file__).resolve().parent.parent
POWERSHELL = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass"]
PS_FILES = sorted((REPO / "scripts").glob("*.ps1"))
CONFIG = '{"math_font": "Latin Modern Math"}'


def run_ps(script: str, folder: Path) -> subprocess.CompletedProcess:
    path = folder / "snippet.ps1"
    path.write_text(
        "$ErrorActionPreference = 'Stop'\n[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)\n" + script,
        encoding="utf-8-sig",
    )
    return subprocess.run(
        [*POWERSHELL, "-File", str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120
    )


def q(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


@pytest.fixture(scope="module")
def install_files_dll(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("install_files")
    dll = folder / "InstallFiles.dll"
    done = run_ps(
        f"Add-Type -TypeDefinition ([IO.File]::ReadAllText({q(REPO / 'installer' / 'InstallFiles.cs')})) "
        f"-ReferencedAssemblies 'System.Core', 'System.Web.Extensions' -OutputAssembly {q(dll)}",
        folder,
    )
    assert done.returncode == 0, done.stderr
    return dll


@pytest.fixture
def call(install_files_dll, tmp_path_factory):
    folder = tmp_path_factory.mktemp("ps")

    def _call(expression: str, ok: bool = True) -> str:
        done = run_ps(
            f"Add-Type -Path {q(install_files_dll)}\nAdd-Type -AssemblyName System.Web.Extensions\n"
            "$f = [WordTeXSetup.InstallFiles]\n$f::MoveAttempts = 2\n$f::MoveDelayMs = 10\n"
            "$log = [Action[string]] { param($line) Write-Host $line }\n" + expression,
            folder,
        )
        assert (done.returncode == 0) is ok, done.stdout + done.stderr
        return done.stdout.strip() if ok else done.stdout + done.stderr

    return _call


def put(root: Path, *rels: str, text: str = "x") -> None:
    for rel in rels:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def tree(root: Path) -> set:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


PROGRAM = (
    "WordTeX.exe", "WordTeX.pyw", "Uninstall.exe", "README.md", "scripts/install.ps1", "docs/assets/wordtex-logo.ico",
    "wordtex/__init__.py", "wordtex/ui/icons.py", "runtime/pythonw.exe", "runtime/python312.dll",
    "runtime/Lib/site-packages/latex2mathml/__init__.py",
)
GENERATED = (
    "runtime.json", "wordtex/__pycache__/a.pyc", "runtime/Lib/site-packages/latex2mathml/__pycache__/b.pyc",
)
USER = ("my notes/note.txt", "todo.md", "docs/mine.txt", "wordtex/my_macros.json")


def make_install(root: Path, manifest: bool = True) -> None:
    put(root, *PROGRAM, *GENERATED, *USER)
    put(root, "config/config.json", text=CONFIG)
    if manifest:
        files = [{"Path": p, "Sha256": ""} for p in PROGRAM]
        put(root, "installed_manifest.json", text=json.dumps({"Version": "0.3.1", "Files": files}))


def remove(root: Path, purge: bool = False, keep: str = "$null") -> str:
    return f"$left = $f::RemoveProgramFiles({q(root)}, ${str(purge).lower()}, {keep}, $log); \"failed=$($left.Count)\""


# --- Uninstall ---------------------------------------------------------------------------------


@pytest.mark.parametrize("manifest", [True, False], ids=["manifest", "legacy-0.3.0"])
def test_uninstall_removes_only_wordtex_files(call, tmp_path, manifest):
    root = tmp_path / "软件 & tools (x86)"
    make_install(root, manifest)
    assert "failed=0" in call(remove(root))
    assert tree(root) == {*USER, "config/config.json"}
    assert not (root / "runtime").exists()


def test_uninstall_purge_leaves_nothing_of_a_dedicated_folder(call, tmp_path):
    root = tmp_path / "WordTeX"
    make_install(root)
    for rel in USER:
        (root / rel).unlink()
    (root / "my notes").rmdir()
    put(root, "config/usage.json", "config/wordtex.log", "config/config.json.bak", "config/config.json.bak.1")
    call(remove(root, purge=True))
    assert not root.exists()


def test_uninstall_keeps_running_uninstaller_for_deferred_delete(call, tmp_path):
    root = tmp_path / "WordTeX"
    make_install(root)
    assert "failed=0" in call(remove(root, keep=q(root / "Uninstall.exe")))
    assert "Uninstall.exe" in tree(root) and "WordTeX.exe" not in tree(root)


def test_uninstall_respects_data_directory_inside_install(call, tmp_path):
    root = tmp_path / "WordTeX"
    make_install(root)
    put(root, "wordtex/data/config.json", text=CONFIG)
    put(root, "data_location.json", text=json.dumps({"data_dir": str(root / "wordtex" / "data")}))
    call(remove(root))
    assert {"wordtex/data/config.json", "data_location.json"} <= tree(root)
    assert "wordtex/__init__.py" not in tree(root)


def test_uninstall_purge_only_removes_own_files_from_shared_config_folder(call, tmp_path):
    root, shared = tmp_path / "WordTeX", tmp_path / "OneDrive"
    make_install(root)
    put(shared, "config.json", "usage.json", "wordtex.log", "thesis.docx", "other.json", "sub/a.txt")
    put(root, "data_location.json", text=json.dumps({"data_dir": str(shared)}))
    call(remove(root, purge=True))
    assert tree(shared) == {"thesis.docx", "other.json", "sub/a.txt"}


def test_uninstall_never_follows_junctions(call, tmp_path):
    root, outside = tmp_path / "WordTeX", tmp_path / "outside"
    make_install(root)
    put(outside, "a.dll", "config.json", "__pycache__/x.pyc", "wordtex-logo.ico")
    _winapi.CreateJunction(str(outside), str(root / "runtime" / "Lib" / "linked"))
    _winapi.CreateJunction(str(outside), str(root / "wordtex" / "assets"))
    (root / "config" / "config.json").unlink()
    (root / "config").rmdir()
    _winapi.CreateJunction(str(outside), str(root / "config"))
    call(remove(root, purge=True))
    assert tree(outside) == {"a.dll", "config.json", "__pycache__/x.pyc", "wordtex-logo.ico"}


def test_uninstall_ignores_manifest_paths_outside_the_folder(call, tmp_path):
    root = tmp_path / "WordTeX"
    make_install(root)
    put(tmp_path, "victim.txt")
    manifest = {"Version": "0.3.1", "Files": [{"Path": "../victim.txt"}, {"Path": "config/config.json"}]}
    put(root, "installed_manifest.json", text=json.dumps(manifest))
    call(remove(root))
    assert (tmp_path / "victim.txt").exists() and (root / "config" / "config.json").exists()


def test_uninstall_skips_unrelated_folders_and_repositories(call, tmp_path):
    plain, repo = tmp_path / "plain", tmp_path / "repo"
    put(plain, "README.md", "runtime/python.exe")
    make_install(repo)
    (repo / ".git").mkdir()
    before = tree(repo)
    call(remove(plain) + "\n" + remove(repo, purge=True))
    assert tree(plain) == {"README.md", "runtime/python.exe"} and tree(repo) == before


def test_failed_uninstall_can_be_repeated(call, tmp_path):
    root = tmp_path / "WordTeX"
    make_install(root)
    with open(root / "runtime" / "python312.dll", "rb"):
        assert "failed=1" in call(remove(root))
        assert (root / "config" / "config.json").exists()
    assert "failed=0" in call(remove(root))
    assert tree(root) == {*USER, "config/config.json"}


# --- Install target -------------------------------------------------------------------------------


def test_install_target_rules(call, tmp_path):
    foreign, empty, kept = tmp_path / "Software", tmp_path / "empty", tmp_path / "kept"
    put(foreign, "other/app.exe")
    empty.mkdir()
    put(kept, "config/config.json", text=CONFIG)
    put(kept, "todo.md")

    def resolve(path: Path, wizard: str = "$false") -> str:
        return f"$f::ResolveInstallTarget({q(path)}, {wizard})"

    lines = call("\n".join([resolve(foreign, "$true"), resolve(empty), resolve(kept), resolve(tmp_path / "new")]))
    assert lines.splitlines() == [str(foreign / "WordTeX"), str(empty), str(kept), str(tmp_path / "new")]
    assert "已拒绝安装" in call(resolve(foreign), ok=False)
    (foreign / ".git").mkdir()
    assert "源代码目录" in call(resolve(foreign, "$true"), ok=False)


# --- Upgrade switch ----------------------------------------------------------------------------------


def stage_new_version(root: Path) -> None:
    new = root / ".wtx-new"
    files = ("WordTeX.exe", "WordTeX.pyw", "Uninstall.exe", "wordtex/__init__.py", "wordtex/fresh.py", "runtime/pythonw.exe")
    put(new, *files, "runtime.json", text="new")
    manifest = {"Version": "9.9.9", "Files": [{"Path": p, "Sha256": ""} for p in files]}
    put(new, "installed_manifest.json", text=json.dumps(manifest))


def test_switch_upgrades_and_keeps_user_data(call, tmp_path):
    root = tmp_path / "WordTeX"
    make_install(root)
    put(root, "data_location.json", text="{}")
    call(f"$f::PrepareStage({q(root)})")
    stage_new_version(root)
    call(f"$f::SwitchToStage({q(root)}, $log)")
    assert tree(root) == {
        *USER, "config/config.json", "data_location.json", "installed_manifest.json", "runtime.json",
        "WordTeX.exe", "WordTeX.pyw", "Uninstall.exe", "wordtex/__init__.py", "wordtex/fresh.py", "runtime/pythonw.exe",
    }
    assert (root / "WordTeX.exe").read_text() == "new"
    assert (root / "config" / "config.json").read_text(encoding="utf-8") == CONFIG
    assert not list(root.glob(".wtx*"))


def test_switch_failure_restores_the_previous_version(call, tmp_path):
    root = tmp_path / "WordTeX"
    make_install(root)
    before = {p: (root / p).read_bytes() for p in tree(root)}
    call(f"$f::PrepareStage({q(root)})")
    stage_new_version(root)
    # Uninstall.exe is switched after the program directories, so earlier steps have to be undone
    with open(root / "Uninstall.exe", "rb"):
        assert "已恢复原有版本" in call(f"$f::SwitchToStage({q(root)}, $log)", ok=False)
    assert {p: (root / p).read_bytes() for p in tree(root)} == before
    assert not list(root.glob(".wtx*"))


def test_interrupted_switch_is_undone_by_the_next_run(call, tmp_path):
    root = tmp_path / "WordTeX"
    make_install(root)
    before = {p: (root / p).read_bytes() for p in tree(root)}
    stage_new_version(root)
    units = [
        {"Rel": "wordtex", "IsDir": True, "HadOld": True, "HasNew": True},
        {"Rel": "WordTeX.exe", "IsDir": False, "HadOld": True, "HasNew": True},
        {"Rel": "WordTeX.pyw", "IsDir": False, "HadOld": True, "HasNew": True},
    ]
    put(root, ".wtx-switch.json", text=json.dumps(units))
    (root / ".wtx-old").mkdir()
    # Power loss: the first unit was switched, the second only moved away, the third untouched
    (root / "wordtex").rename(root / ".wtx-old" / "wordtex")
    (root / ".wtx-new" / "wordtex").rename(root / "wordtex")
    (root / "WordTeX.exe").rename(root / ".wtx-old" / "WordTeX.exe")
    call(f"$f::PrepareStage({q(root)})")
    assert {p: (root / p).read_bytes() for p in tree(root)} == before
    assert [p.name for p in root.glob(".wtx*")] == [".wtx-new"]


def test_restored_runtime_is_reported_to_the_installer(call, tmp_path):
    # A failed install removes `runtime` unless it was there before; an interrupted switch may have moved it away
    root = tmp_path / "WordTeX"
    make_install(root)
    stage_new_version(root)
    put(root, ".wtx-switch.json", text=json.dumps([{"Rel": "runtime", "IsDir": True, "HadOld": True, "HasNew": True}]))
    (root / ".wtx-old").mkdir()
    (root / "runtime").rename(root / ".wtx-old" / "runtime")
    assert call(f"$f::PrepareStage({q(root)})") == "True"
    assert (root / "runtime" / "python312.dll").read_text() == "x"
    assert call(f"$f::PrepareStage({q(tmp_path / 'new')})") == "False"
    # Both installers have to use that result instead of looking before the restore
    setup = (REPO / "installer" / "Setup.cs").read_text(encoding="utf-8")
    script = (REPO / "scripts" / "install.ps1").read_text(encoding="utf-8-sig")
    assert re.findall(r"\bhadRuntime = (.+?);", setup) == ["true", "InstallFiles.PrepareStage(fullInstall)"]
    assert re.findall(r"\$hadRuntime = (\S+)", script) == ["$true", "$files::PrepareStage($targetDir)"]


@pytest.mark.parametrize("missing", ["WordTeX.exe", "runtime/pythonw.exe", "runtime.json", "installed_manifest.json"])
def test_incomplete_stage_never_replaces_the_installed_version(call, tmp_path, missing):
    root = tmp_path / "WordTeX"
    make_install(root)
    before = {p: (root / p).read_bytes() for p in tree(root)}
    stage_new_version(root)
    (root / ".wtx-new" / missing).unlink()
    assert f"缺少 {missing}" in call(f"$f::SwitchToStage({q(root)}, $log)", ok=False)
    assert {p: b for p, b in ((p, (root / p).read_bytes()) for p in tree(root)) if not p.startswith(".wtx")} == before
    assert not (root / ".wtx-switch.json").exists()


# --- Lock, running copies, access rights --------------------------------------------------------------------


def test_only_one_installer_works_on_a_directory(call, tmp_path):
    root, other = tmp_path / "软件 & WordTeX", tmp_path / "other"
    root.mkdir()
    _winapi.CreateJunction(str(root), str(tmp_path / "alias"))
    out = call(
        "function Try-Lock($dir) { try { $f::AcquireLock($dir, 0).Dispose(); 'free' } "
        "catch [WordTeXSetup.InstallBusyException] { 'busy' } }\n"
        f"$held = $f::AcquireLock({q(root)}, 0)\n"
        f"Try-Lock {q(root)}\nTry-Lock {q(str(root).upper() + chr(92))}\nTry-Lock {q(tmp_path / 'alias')}\nTry-Lock {q(other)}\n"
        f"$held.Dispose()\nTry-Lock {q(root)}"
    )
    assert out.splitlines() == ["busy", "busy", "busy", "free", "free"]


def test_lock_works_between_processes_and_ends_with_its_owner(call, install_files_dll, tmp_path):
    root = tmp_path / "WordTeX"
    owner = subprocess.Popen(
        [*POWERSHELL, "-Command", f"Add-Type -Path {q(install_files_dll)}; "
         f"$l = [WordTeXSetup.InstallFiles]::AcquireLock({q(root)}, 0); 'locked'; [Console]::In.ReadLine() | Out-Null; "
         "[Environment]::Exit(0)"],  # without Dispose, like a crash
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    try:
        assert owner.stdout.readline().strip() == "locked"
        assert "正在处理该目录" in call(f"$f::AcquireLock({q(root)}, 300)", ok=False)
    finally:
        owner.communicate("\n", timeout=60)
    call(f"$f::AcquireLock({q(root)}, 0).Dispose()")


def test_only_processes_of_the_target_directory_count_as_running(call, tmp_path):
    root, other = tmp_path / "my apps" / "WordTeX", tmp_path / "other"
    for folder in (root, other):
        put(folder, "WordTeX.exe", "WordTeX.pyw", "runtime/pythonw.exe")
    _winapi.CreateJunction(str(root), str(tmp_path / "alias"))
    python = r"C:\Python312\pythonw.exe"
    own = root / "runtime" / "pythonw.exe"
    cases = [
        (True, "WordTeX.exe", root / "WordTeX.exe", ""),
        (True, "WordTeX.exe", tmp_path / "alias" / "WordTeX.exe", ""),
        (False, "WordTeX.exe", other / "WordTeX.exe", ""),
        (False, "WordTeX.exe", "", ""),
        (True, "pythonw.exe", own, f'"{own}" "{root}\\WordTeX.pyw"'),
        # An interpreter outside the directory
        (True, "pythonw.exe", python, f'"{python}" "{root}\\WordTeX.pyw"'),
        (True, "python.exe", python, f'python -X utf8 -Wd "{str(root).upper()}\\wordtex.pyw" --flag'),
        (True, "pythonw.exe", python, f'pythonw "{tmp_path}\\alias\\WordTeX.pyw"'),
        (True, "pythonw.exe", own, "pythonw WordTeX.pyw"),
        (False, "pythonw.exe", python, f'"{python}" "{other}\\WordTeX.pyw"'),
        # Editors that only have the file open
        (False, "pythonw.exe", python, f'"{python}" -m idlelib "{root}\\WordTeX.pyw"'),
        (False, "pythonw.exe", python, f'"{python}" "C:\\Python312\\Lib\\idlelib\\idle.pyw" "{root}\\WordTeX.pyw"'),
        (False, "notepad.exe", r"C:\Windows\notepad.exe", f'notepad "{root}\\WordTeX.pyw"'),
        (False, "python.exe", python, ""),
    ]
    out = call("\n".join(f"$f::IsRunningFrom({q(root)}, {q(n)}, {q(e)}, {q(c)})" for _, n, e, c in cases))
    assert out.splitlines() == [str(expected) for expected, *_ in cases]


def test_new_directory_is_not_writable_by_other_users(call, tmp_path):
    shared = tmp_path / "drive"
    (shared / "existing").mkdir(parents=True)
    # What the root of a data drive hands down: Authenticated Users may modify, inherited by everything below
    subprocess.run(["icacls", str(shared), "/grant", "*S-1-5-11:(OI)(CI)(IO)(M)"], check=True, capture_output=True)
    subprocess.run(["icacls", str(shared / "existing"), "/grant", "*S-1-5-11:(OI)(CI)(M)"], check=True, capture_output=True)
    out = call(
        f"$f::PrepareStage({q(shared / 'WordTeX')}) | Out-Null\n$f::PrepareStage({q(shared / 'existing')}) | Out-Null\n"
        f"foreach ($d in {q(shared / 'WordTeX')}, {q(shared / 'WordTeX' / '.wtx-new')}, {q(shared / 'existing')}) {{ $f::IsWritableByOthers($d) }}\n"
        # Not Get-Acl: like Get-FileHash, it may be missing when the tests are started from PowerShell 7
        f"[IO.Directory]::GetAccessControl({q(shared / 'existing')}).AreAccessRulesProtected"
    )
    # A directory the user already had keeps its rights; the installers only warn
    assert out.splitlines() == ["False", "False", "True", "False"]
    put(shared / "WordTeX", "still-writable-for-the-user.txt")
    for text in ((REPO / "installer" / "Setup.cs").read_text(encoding="utf-8"),
                 (REPO / "scripts" / "install.ps1").read_text(encoding="utf-8-sig")):
        assert "IsWritableByOthers(" in text


# --- Configuration ---------------------------------------------------------------------------------------


def test_moving_the_install_carries_configuration_over(call, tmp_path):
    old, new, shared = tmp_path / "old", tmp_path / "new", tmp_path / "OneDrive"
    make_install(old)
    put(new, "config/config.json", text="{}")

    def carry(source: Path) -> str:
        return f"$f::CarryOverConfig({q(new)}, {q(source)}, {q(old)}, $false, $log)"

    call(carry(old / "config"))
    assert (new / "config" / "config.json").read_text(encoding="utf-8") == CONFIG
    assert (new / "config" / "config.json.bak").read_text() == "{}"
    assert (old / "config" / "config.json").exists()

    put(shared, "config.json", text=CONFIG)
    put(old, "data_location.json", text=json.dumps({"data_dir": str(shared)}))
    assert call(f"$f::FindConfigDir({q(old)})") == str(shared)
    call(carry(shared))
    assert json.loads((new / "data_location.json").read_text(encoding="utf-8")) == {"data_dir": str(shared)}


def test_offline_data_directory_still_counts_as_configured(call, tmp_path):
    put(tmp_path, "data_location.json", text=json.dumps({"data_dir": str(tmp_path / "unplugged")}))
    assert call(f"$f::HasExistingConfig({q(tmp_path)})") == "True"


def test_moving_the_install_keeps_an_offline_data_directory(call, tmp_path):
    old, new, usb = tmp_path / "old", tmp_path / "new", tmp_path / "usb"
    make_install(old)  # its config/config.json is outdated: the current one is on the unplugged drive
    put(old, "data_location.json", text=json.dumps({"data_dir": str(usb)}))
    new.mkdir()
    out = call(
        f"$from = $f::FindConfigDir({q(old)}); $from\n$f::CarryOverConfig({q(new)}, $from, {q(old)}, $false, $log)\n{remove(old)}"
    )
    assert out.splitlines()[0] == str(usb) and "当前不可用" in out
    assert tree(new) == {"data_location.json"}
    for folder in (old, new):
        assert json.loads((folder / "data_location.json").read_text(encoding="utf-8")) == {"data_dir": str(usb)}


def test_unreadable_data_location_is_carried_over_as_it_is(call, tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    make_install(old)
    put(old, "data_location.json", text="{broken")
    new.mkdir()
    call(f"$f::CarryOverConfig({q(new)}, $f::FindConfigDir({q(old)}), {q(old)}, $false, $log)")
    assert tree(new) == {"data_location.json"} and (new / "data_location.json").read_text() == "{broken"


def test_failed_migration_can_be_repeated(call, tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    make_install(old)
    put(old, "config/usage.json", text="{}")
    new.mkdir()
    carry = f"$f::CarryOverConfig({q(new)}, {q(old / 'config')}, {q(old)}, $false, $log)"
    # `usage.json` sorts after `config.json`, which has to stay missing for the source to be detected again
    opened = f"$h = [IO.File]::Open({q(old / 'config' / 'usage.json')}, 'Open', 'Read', 'None')\n"
    call(opened + carry, ok=False)
    assert call(f"$f::HasExistingConfig({q(new)})") == "False"
    call(carry)
    assert tree(new) == {"config/config.json", "config/usage.json"}
    # The previous install is found through the registry, so that is only updated after the migration
    setup = (REPO / "installer" / "Setup.cs").read_text(encoding="utf-8")
    assert 0 < setup.index("InstallFiles.CarryOverConfig(") < setup.index('appKey.SetValue("InstallDir"')


def test_backup_survives_the_purge(call, tmp_path):
    root, cloud, dest = tmp_path / "WordTeX", tmp_path / "OneDrive", tmp_path / "backup"
    make_install(root)
    put(cloud, "config.json", text="current")
    put(root, "data_location.json", text=json.dumps({"data_dir": str(cloud)}))
    put(dest, "config.json", text="earlier backup")
    _winapi.CreateJunction(str(root / "config"), str(tmp_path / "alias"))

    def backup(to: Path) -> str:
        return f"$f::BackupConfig({q(root)}, {q(to)}, $log)"

    for bad in (cloud, root, root / "config", root / "new", tmp_path / "alias"):
        assert "请另选一个目录" in call(backup(bad), ok=False), bad
    call(backup(dest) + "\n" + remove(root, purge=True))
    assert not (cloud / "config.json").exists()
    assert (dest / "config.json").read_text() == "current"
    assert (dest / "config.json.bak").read_text() == "earlier backup"


def test_backup_of_an_offline_data_directory_is_refused(call, tmp_path):
    root = tmp_path / "WordTeX"
    make_install(root)
    put(root, "data_location.json", text=json.dumps({"data_dir": str(tmp_path / "unplugged")}))
    assert "无法备份" in call(f"$f::BackupConfig({q(root)}, {q(tmp_path / 'backup')}, $log)", ok=False)
    assert not (tmp_path / "backup").exists()


def test_state_files_are_cleaned_up_and_do_not_block_an_install(call, tmp_path, monkeypatch):
    from wordtex import update_state

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    state = tmp_path / "WordTeX"
    update_state.UpdateCheckState(last_success_ts=1.0).save()
    assert tree(state) == {"update_state.json"}
    put(state, "setup.log", "last_upgrade.json", ".update_state.json.0123abcd.tmp")
    assert call(f"$f::ResolveInstallTarget({q(state)}, $false)") == str(state)
    put(state, "mine.txt")
    assert "已拒绝安装" in call(f"$f::ResolveInstallTarget({q(state)}, $false)", ok=False)
    call(f"$f::DeleteStateFiles({q(state)})")
    assert tree(state) == {"mine.txt"}
    (state / "mine.txt").unlink()
    call(f"$f::DeleteStateFiles({q(state)})\n$f::DeleteStateFiles({q(state)})")
    assert not state.exists()
    assert "InstallFiles.DeleteStateFiles(StateDir())" in (REPO / "installer" / "Setup.cs").read_text(encoding="utf-8")


def test_upgrade_result_is_complete_json_without_bom(call, tmp_path):
    state = tmp_path / "state"
    for ok in ("$true", "$false"):
        call(f"$f::WriteUpgradeResult({q(state)}, {ok}, '1.2.3', '失败：原因', [NullString]::Value)")
        raw = (state / "last_upgrade.json").read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf")
        assert json.loads(raw) == {"ok": ok == "$true", "version": "1.2.3", "message": "失败：原因", "log_path": ""}
    assert tree(state) == {"last_upgrade.json"}


# --- install.ps1 as a whole, with every system access replaced ----------------------------------------------


@pytest.mark.parametrize("name", ["plain & dir", "中文目录", "ไทย", "Ünï"])
def test_shortcut_paths_do_not_depend_on_the_system_code_page(call, tmp_path, name):
    # At least one of these names is missing from every ANSI code page, whatever Windows the test runs on
    folder = tmp_path / name
    put(folder, "app.exe", "app.ico")
    link = folder / f"{name}.lnk"
    out = call(
        f"[WordTeXSetup.ShellShortcut]::Create({q(link)}, {q(folder / 'app.exe')}, {q(folder)}, {q(folder / 'app.ico')}, {q(name)})\n"
        f"[WordTeXSetup.ShellShortcut]::GetTarget({q(link)})"
    )
    assert link.is_file()
    assert Path(out).name == "app.exe" and Path(out).parent.samefile(folder)


@pytest.mark.parametrize("rel", ["../evil.txt", "a/../../evil.txt", "C:/evil.txt", "/evil.txt"])
def test_paths_outside_the_install_directory_are_rejected(call, tmp_path, rel):
    assert "越界路径" in call(f"$f::ResolveUnder({q(tmp_path / 'app')}, {q(rel)})", ok=False)


def test_scripts_hash_files_without_get_filehash(call, tmp_path):
    put(tmp_path, "a.txt", text="abc")
    assert call(f"$f::Sha256Hex({q(tmp_path / 'a.txt')})") == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )
    for path in PS_FILES:
        assert not re.search(r"\(Get-FileHash", path.read_text(encoding="utf-8-sig")), path.name


def test_python_lookup_only_trusts_path_registry_and_profile():
    script = (REPO / "scripts" / "install.ps1").read_text(encoding="utf-8-sig")
    assert not re.search(r"Join-Path \$dir\b", script)  # fails for a drive that does not exist
    for text in (script, *((REPO / "installer" / name).read_text(encoding="utf-8") for name in ("Setup.cs", "Launcher.cs"))):
        code = "\n".join(ln for ln in text.splitlines() if not ln.strip().startswith(("#", "//")))
        # Folders that any user of the PC can create
        assert not re.search(r"(ana|mini)conda3|ProgramData", code, re.I)
        assert r"Software\Python" in code and "InstallPath" in code


def test_registered_anaconda_is_found(tmp_path):
    text = (REPO / "scripts" / "install.ps1").read_text(encoding="utf-8-sig")
    funcs = [re.search(rf"function {name} \{{.*?\n\}}", text, re.S).group(0) for name in ("Invoke-Quiet", "Find-PythonRuntime")]
    conda = Path(sys.executable).parent
    # Only the registry provider is replaced; the lookup itself is the real one
    done = run_ps(
        "\n".join(funcs) + f"""
$env:PATH = ''; $env:LOCALAPPDATA = {q(tmp_path)}
function Get-Command {{ }}
function Test-Path {{ param($LiteralPath) if ($LiteralPath -like 'HK*') {{ return $LiteralPath -like 'HKCU:*' }}
    Microsoft.PowerShell.Management\\Test-Path -LiteralPath $LiteralPath }}
function Get-ChildItem {{ [CmdletBinding()] param([Parameter(ValueFromPipeline)]$InputObject, $LiteralPath)
    process {{
        if ($LiteralPath) {{ return 'ContinuumAnalytics' }}
        foreach ($dir in 'Q:\\missing drive', {q(str(conda) + chr(92))}) {{
            $tag = [PSCustomObject]@{{ Dir = $dir }}
            $tag | Add-Member ScriptMethod OpenSubKey {{ param($n)
                $key = [PSCustomObject]@{{ Dir = $this.Dir }}
                $key | Add-Member ScriptMethod GetValue {{ param($n) $this.Dir }}
                $key | Add-Member ScriptMethod Close {{ }} -PassThru }} -PassThru
        }} }} }}
(Find-PythonRuntime).Python""",
        tmp_path,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert Path(done.stdout.strip()).samefile(conda / "python.exe")


# `HKCU:` and `HKLM:` become a drive that does not exist, so an access these stubs miss fails
# instead of reaching the real registry.
STUBS = r"""
$global:Reg = @{}
function Test-Path { param([Parameter(Position=0)]$Path, $LiteralPath, $PathType)
    $p = if ($LiteralPath) { $LiteralPath } else { $Path }
    if ($p -like 'FAKE:*') { return $global:Reg.ContainsKey($p) }
    if ($PathType) { return Microsoft.PowerShell.Management\Test-Path -LiteralPath $p -PathType $PathType }
    Microsoft.PowerShell.Management\Test-Path -LiteralPath $p }
function New-Item { param([string[]]$Path, $ItemType, [switch]$Force)
    if ($Path[0] -like 'FAKE:*') { $global:Reg[$Path[0]] = @{}; return }
    Microsoft.PowerShell.Management\New-Item -ItemType $ItemType -Path $Path -Force:$Force }
function Set-ItemProperty { param($LiteralPath, $Name, $Value) $global:Reg[$LiteralPath][$Name] = $Value }
function Get-ItemProperty { param($LiteralPath, $ErrorAction) [PSCustomObject]$global:Reg[$LiteralPath] }
function Remove-ItemProperty { param($LiteralPath, $Name, $ErrorAction) $global:Reg[$LiteralPath].Remove($Name) }
function Remove-Item { param([Parameter(ValueFromPipeline)]$InputObject, $LiteralPath, [switch]$Recurse, [switch]$Force)
    process {
        $p = if ($LiteralPath) { $LiteralPath } else { $InputObject.FullName }
        if ($p -like 'FAKE:*') { $global:Reg.Remove($p); return }
        Microsoft.PowerShell.Management\Remove-Item -LiteralPath $p -Recurse:$Recurse -Force:$Force } }
function Get-Process { }
# Really missing when Windows PowerShell inherits the module path of PowerShell 7
function Get-FileHash { throw 'Get-FileHash may be unavailable, use InstallFiles.Sha256Hex' }
function Get-CimInstance { }
function Stop-Process { process { throw 'unexpected Stop-Process' } }
function Start-Process { param($FilePath, $ArgumentList, $WorkingDirectory) Write-Host "START $FilePath" }
$fonts = 'FAKE:\Software\Microsoft\Windows NT\CurrentVersion\Fonts'
$run = 'FAKE:\Software\Microsoft\Windows\CurrentVersion\Run'
$app = 'FAKE:\Software\WordTeX'
$uninstall = 'FAKE:\Software\Microsoft\Windows\CurrentVersion\Uninstall\WordTeX'
$global:Reg[$fonts] = @{ 'Other Font' = 'other.otf' }
$global:Reg[$run] = @{ Other = 'x' }
"""


@pytest.fixture
def sandbox(tmp_path):
    src = tmp_path / "解压 & source"
    for name in ("wordtex", "installer", "scripts"):
        shutil.copytree(REPO / name, src / name, ignore=shutil.ignore_patterns("__pycache__"))
    for rel in ("docs/assets/wordtex-logo.ico", "docs/assets/sponsor-qr.jpg", "WordTeX.pyw", "run_WordTeX.bat", "requirements.txt",
                "README.md", "LICENSE", "pyproject.toml", "Install.cmd", "Uninstall.cmd"):
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, src / rel)
    script = src / "scripts" / "install.ps1"
    text = script.read_text(encoding="utf-8-sig")
    text = re.sub(r"HK(CU|LM):", "FAKE:", text)
    text = re.sub(r"\[Environment\]::GetFolderPath\('(\w+)'\)", lambda m: f"({q(tmp_path / m.group(1))})", text)
    assert not re.search(r"HK(CU|LM)|GetFolderPath", text)
    script.write_text(text, encoding="utf-8-sig")
    for name in ("Desktop", "Programs", "local"):
        (tmp_path / name).mkdir()

    def _run(body: str) -> str:
        done = run_ps(
            f"$env:LOCALAPPDATA = {q(tmp_path / 'local')}\n$env:PATH = {q(Path(sys.executable).parent)} + ';' + $env:PATH\n"
            f"$install = {q(script)}\n{STUBS}\n{body}\n$global:Reg | ConvertTo-Json -Depth 4 -Compress",
            tmp_path,
        )
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    return src, tmp_path, _run


def test_portable_install_cmd_works_in_place_without_python(sandbox):
    src, tmp, run = sandbox
    put(src, "WordTeX.exe", "Uninstall.exe", "runtime/pythonw.exe")
    for path in (*(src / "installer").iterdir(), *(src / "scripts").iterdir()):
        if path.name not in ("InstallFiles.cs", "install.ps1"):  # the only two that package.ps1 ships
            path.unlink()
    out = run("$env:PATH = ''\n& $install")
    reg = json.loads(out.splitlines()[-1])
    assert f"START {src / 'WordTeX.exe'}" in out
    assert reg[r"FAKE:\Software\Microsoft\Windows\CurrentVersion\Run"] == {"Other": "x", "WordTeX": f'"{src / "WordTeX.exe"}"'}
    fonts = reg[r"FAKE:\Software\Microsoft\Windows NT\CurrentVersion\Fonts"]
    assert fonts["Other Font"] == "other.otf"
    # A portable copy does not take over the "installed" registration
    assert r"FAKE:\Software\WordTeX" not in reg
    assert {p.name for p in tmp.glob("**/*.lnk")} == {"WordTeX.lnk", "卸载 WordTeX.lnk"}


def test_source_install_and_uninstall_round_trip(sandbox):
    src, tmp, run = sandbox
    target = tmp / "app & dir"
    # Subpackages are collected recursively, not from a list of names
    put(src, "wordtex/ui/brand_new_pkg/deep/module.py", text="x = 1\n")
    out = run(
        f"& $install -InstallDir {q(target)} -NoLaunch\n"
        f"if (-not (Test-Path -LiteralPath $uninstall)) {{ throw 'not registered' }}\n"
        f"if (-not (Test-Path -LiteralPath {q(target / 'wordtex/ui/brand_new_pkg/deep/module.py')})) {{ throw 'subpackage missing' }}\n"
        f"if (-not [IO.File]::ReadAllText({q(target / 'installed_manifest.json')}).Contains('wordtex/ui/brand_new_pkg/deep/module.py')) {{ throw 'not in manifest' }}\n"
        f"[IO.File]::WriteAllText({q(target / 'mine.txt')}, 'x')\n"
        f"[IO.File]::WriteAllText({q(target / 'config' / 'config.json')}, '{{}}')\n"
        f"(Get-Item -LiteralPath {q(target / 'WordTeX.exe')}).VersionInfo.ProductVersion\n"
        "& $install -Uninstall"
    )
    assert __version__ in out.splitlines()
    assert tree(target) == {"mine.txt", "config/config.json"}
    assert (src / "wordtex" / "__init__.py").exists()  # a source tree without .git is not an install
    reg = json.loads(out.splitlines()[-1])
    assert set(reg) == {r"FAKE:\Software\Microsoft\Windows\CurrentVersion\Run", r"FAKE:\Software\Microsoft\Windows NT\CurrentVersion\Fonts"}
    assert reg[r"FAKE:\Software\Microsoft\Windows\CurrentVersion\Run"] == {"Other": "x"}
    assert not list(tmp.glob("**/*.lnk")) and not (tmp / "Programs" / "WordTeX").exists()


def test_script_gives_up_with_its_own_exit_code_while_the_directory_is_locked(sandbox):
    src, tmp, run = sandbox
    target = tmp / "app"
    make_install(target)
    before = tree(target)
    rules = src / "installer" / "InstallFiles.cs"
    text = rules.read_text(encoding="utf-8")
    assert "SilentLockWaitMs = 30000;" in text
    rules.write_text(text.replace("SilentLockWaitMs = 30000;", "SilentLockWaitMs = 300;"), encoding="utf-8")
    out = run(
        f"Add-Type -TypeDefinition ([IO.File]::ReadAllText({q(rules)})) -ReferencedAssemblies 'System.Core', 'System.Web.Extensions'\n"
        f"$held = [WordTeXSetup.InstallFiles]::AcquireLock({q(target)}, 0)\n"
        f"& $install -InstallDir {q(target)}\n\"install=$LASTEXITCODE\"\n"
        f"& $install -Uninstall -InstallDir {q(target)}\n\"uninstall=$LASTEXITCODE\"\n$held.Dispose()"
    )
    assert "install=2" in out.splitlines() and "uninstall=2" in out.splitlines()
    assert "正在处理该目录" in out and "START" not in out
    assert tree(target) == before


def test_setting_up_again_keeps_autostart_switched_off(sandbox):
    src, _tmp, run = sandbox
    put(src, "WordTeX.exe", "Uninstall.exe", "runtime/pythonw.exe")
    out = run("& $install -NoLaunch\n$global:Reg[$run].Remove('WordTeX')\n& $install -NoLaunch")
    assert json.loads(out.splitlines()[-1])[r"FAKE:\Software\Microsoft\Windows\CurrentVersion\Run"] == {"Other": "x"}


# --- Setup.exe: compiled and inspected, never started -------------------------------------------------------


@pytest.fixture(scope="module")
def setup_exe(tmp_path_factory) -> Path:
    exe = tmp_path_factory.mktemp("setup") / "Setup.exe"
    done = subprocess.run(
        [*POWERSHELL, "-File", str(REPO / "scripts" / "build_native.ps1"), "-Kind", "Setup", "-OutFile", str(exe)],
        capture_output=True, text=True, errors="replace", timeout=120,
    )
    assert done.returncode == 0 and exe.is_file(), done.stdout + done.stderr
    return exe


def inspect_setup(exe: Path, folder: Path, script: str) -> str:
    done = run_ps(
        f"Add-Type -AssemblyName System.Windows.Forms\n$asm = [Reflection.Assembly]::LoadFrom({q(exe)})\n"
        "$any = [Reflection.BindingFlags]'Public,NonPublic,Static,Instance'\n" + script,
        folder,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout.strip()


def test_setup_window_cannot_be_closed_while_files_are_changed(setup_exe, tmp_path):
    # Not UserClosing: that one shows a message box as well
    out = inspect_setup(setup_exe, tmp_path, """
$type = $asm.GetType('WordTeXSetup.InstallForm')
$form = [Runtime.Serialization.FormatterServices]::GetUninitializedObject($type)
foreach ($working in $true, $false) {
    $type.GetField('_working', $any).SetValue($form, $working)
    $e = New-Object Windows.Forms.FormClosingEventArgs ([Windows.Forms.CloseReason]::WindowsShutDown), $false
    $type.GetMethod('OnFormClosing', $any).Invoke($form, [object[]]@($e.PSObject.BaseObject)) | Out-Null
    $e.Cancel
}""")
    assert out.split() == ["True", "False"]
    setup = (REPO / "installer" / "Setup.cs").read_text(encoding="utf-8")
    assert setup.count("_working = true;") == setup.count("await Task.Run(") == 2
    assert setup.count("_working = false;") == 4  # after success and failure of both


def test_setup_loads_nothing_from_its_own_folder(setup_exe, tmp_path):
    out = inspect_setup(setup_exe, tmp_path, """
$a = [Reflection.CustomAttributeExtensions]::GetCustomAttribute($asm, [Runtime.InteropServices.DefaultDllImportSearchPathsAttribute])
$a.Paths
$asm.GetType('WordTeXSetup.SetupCore').GetField('PowerShellExe', $any).GetValue($null)""").splitlines()
    assert out[0] == "System32"
    assert Path(out[1]).is_absolute() and Path(out[1]).is_file()
    setup = (REPO / "installer" / "Setup.cs").read_text(encoding="utf-8")
    assert '"powershell.exe"' not in setup
    assert re.search(r"Main\(string\[\] args\)\s*\{\s*SetupCore\.UseSystemDllsOnly\(\);", setup)


@pytest.mark.parametrize("reinstalled", [False, True])
def test_uninstaller_deletes_itself_after_its_window_is_closed(setup_exe, tmp_path, reinstalled):
    command = inspect_setup(
        setup_exe, tmp_path, "$asm.GetType('WordTeXSetup.SetupCore').GetField('SelfDeleteCommand', $any).GetRawConstantValue()"
    )
    root = tmp_path / "软件 & WordTeX"
    exe, manifest = root / "Uninstall.exe", root / "installed_manifest.json"
    put(root, "Uninstall.exe")
    window = subprocess.Popen([*POWERSHELL, "-Command", "[Console]::In.ReadLine() | Out-Null"], stdin=subprocess.PIPE)
    env = {**os.environ, "WTX_SELF_PID": str(window.pid), "WTX_SELF_EXE": str(exe),
           "WTX_MANIFEST": str(manifest), "WTX_INSTALL_DIR": str(root)}
    cleanup = subprocess.Popen([*POWERSHELL, "-Command", command], env=env)
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            cleanup.wait(4)
        assert exe.exists()
        if reinstalled:
            put(root, "installed_manifest.json")
    finally:
        window.communicate(b"\n", timeout=60)
        cleanup.wait(60)
    assert exe.exists() is reinstalled and root.exists() is reinstalled


# --- Scripts and release metadata ----------------------------------------------------------------------------


@pytest.mark.parametrize("path", PS_FILES, ids=lambda p: p.name)
def test_powershell_files_have_bom_and_parse(path, tmp_path):
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and "\ufffd" not in raw.decode("utf-8-sig")
    done = run_ps(
        f"$e = $null; [Management.Automation.Language.Parser]::ParseFile({q(path)}, [ref]$null, [ref]$e) | Out-Null\n"
        "if ($e.Count) { throw ($e | Out-String) }",
        tmp_path,
    )
    assert done.returncode == 0, done.stderr


def test_font_registry_key_is_never_recreated():
    for name in ("install.ps1", "package.ps1"):
        text = (REPO / "scripts" / name).read_text(encoding="utf-8-sig")
        lines = [ln for ln in text.splitlines() if re.search(r"New-Item -Path \$(reg|regFonts)\b", ln)]
        assert lines and all("if (-not (Test-Path" in ln for ln in lines)


def test_stderr_of_native_programs_does_not_abort_install_script(tmp_path):
    text = (REPO / "scripts" / "install.ps1").read_text(encoding="utf-8-sig")
    func = re.search(r"function Invoke-Quiet \{.*?\n\}", text, re.S).group(0)
    code = "import sys; sys.stderr.write('Traceback'); print('out'); sys.exit(3)"
    done = run_ps(f"{func}\n$o = Invoke-Quiet {q(sys.executable)} '-c' {q(code)}\n\"$o $LASTEXITCODE\"", tmp_path)
    assert done.stdout.strip() == "out 3", done.stderr
    assert not [ln for ln in text.replace(func, "").splitlines() if "2>$null" in ln]


def test_version_has_a_single_source():
    files = [*(REPO / "installer").iterdir(), *PS_FILES, REPO / "pyproject.toml", REPO / "README.md"]
    # Comments may name old releases; only quoted or attribute values count
    pattern = re.compile(rf"""["'=v-]{re.escape(__version__)}\b""")
    assert [f.name for f in files if pattern.search(f.read_text(encoding="utf-8-sig"))] == []


def test_release_requirements_are_fully_pinned():
    def names(text: str) -> set:
        return {m.lower() for m in re.findall(r"^([A-Za-z0-9_-]+)[=>]=", text, re.M)}

    locked = (REPO / "requirements-release.txt").read_text(encoding="utf-8")
    entries = re.findall(r"^[A-Za-z0-9_-]+==\S+ \\\n    --hash=sha256:[0-9a-f]{64}$", locked, re.M)
    assert len(entries) == len(names(locked))
    # The bundled release is a Windows runtime. Evaluate platform markers even on Linux CI.
    from packaging.requirements import Requirement

    lines = (REPO / "requirements.txt").read_text(encoding="utf-8").splitlines()
    requirements = [Requirement(line) for line in lines if line.strip() and not line.startswith("#")]
    windows = {req.name.lower() for req in requirements
               if req.marker is None or req.marker.evaluate({"sys_platform": "win32"})}
    assert windows <= names(locked)


def test_workflow_actions_are_pinned_to_commits():
    for path in (REPO / ".github" / "workflows").glob("*.yml"):
        for ref in re.findall(r"uses: (\S+)", path.read_text(encoding="utf-8")):
            assert ref.startswith("./") or re.search(r"@[0-9a-f]{40}$", ref), f"{path.name}: {ref}"
