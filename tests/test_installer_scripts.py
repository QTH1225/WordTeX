"""Installer file rules and packaging scripts, exercised in temporary directories only.

`installer/InstallFiles.cs` has no registry, process, or UI access, so it is compiled once and
driven from Windows PowerShell 5.1, the host that `scripts/install.ps1` uses as well."""

from __future__ import annotations

import _winapi
import json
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


def test_python_lookup_does_not_need_every_drive_to_exist():
    text = (REPO / "scripts" / "install.ps1").read_text(encoding="utf-8-sig")
    assert not re.search(r"Join-Path \$drv\b", text)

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
    assert names((REPO / "requirements.txt").read_text(encoding="utf-8")) <= names(locked)


def test_workflow_actions_are_pinned_to_commits():
    for path in (REPO / ".github" / "workflows").glob("*.yml"):
        for ref in re.findall(r"uses: (\S+)", path.read_text(encoding="utf-8")):
            assert ref.startswith("./") or re.search(r"@[0-9a-f]{40}$", ref), f"{path.name}: {ref}"
