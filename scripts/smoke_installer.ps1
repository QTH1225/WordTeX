# End-to-end check of a built Setup.exe: silent install, upgrade, refusal, and both kinds of uninstall.
# It writes HKCU\Software\WordTeX and stops running WordTeX processes, so it only runs on CI machines.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$SetupExe,
    # Optional published older Setup.exe, to test the upgrade that real users will go through
    [string]$PreviousSetupExe
)

$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true') { throw '此脚本会真实安装和卸载 WordTeX，只允许在 GitHub Actions 或一次性虚拟机中运行（后者需自行设置 GITHUB_ACTIONS=true）。' }

$SetupExe = (Resolve-Path -LiteralPath $SetupExe).ProviderPath
# Spaces and '&' guard against quoting regressions
$root = Join-Path $env:RUNNER_TEMP 'WordTeX CI & Smoke'
$resultPath = Join-Path $env:LOCALAPPDATA 'WordTeX\last_upgrade.json'
$quiet = @('--no-shortcuts', '--no-autostart', '--no-launch')
$utf8 = New-Object Text.UTF8Encoding($false)

function Assert-That([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw "检查未通过：$Message" }
}

function Invoke-Exe([string]$Exe, [string[]]$Arguments) {
    $p = Start-Process -FilePath $Exe -ArgumentList $Arguments -Wait -PassThru
    return $p.ExitCode
}

function Install-Silently([string]$Exe, [string]$Dir) {
    return Invoke-Exe $Exe (@('--silent', '--install-dir', "`"$Dir`"", '--keep-data-location') + $quiet)
}

function Read-Result {
    Assert-That (Test-Path -LiteralPath $resultPath) '没有写入 last_upgrade.json'
    $r = [IO.File]::ReadAllText($resultPath) | ConvertFrom-Json
    foreach ($key in 'ok', 'version', 'message', 'log_path') {
        Assert-That ($null -ne $r.PSObject.Properties[$key]) "last_upgrade.json 缺少 $key"
    }
    return $r
}

function Assert-Installed {
    foreach ($rel in 'WordTeX.exe', 'Uninstall.exe', 'WordTeX.pyw', 'runtime.json', 'installed_manifest.json', 'wordtex\__init__.py') {
        Assert-That (Test-Path -LiteralPath (Join-Path $root $rel)) "缺少已安装文件 $rel"
    }
    foreach ($rel in '.wtx-new', '.wtx-old', '.wtx-switch.json') {
        Assert-That (-not (Test-Path -LiteralPath (Join-Path $root $rel))) "残留临时内容 $rel"
    }
}

function Wait-Gone([string]$Path) {
    for ($i = 0; $i -lt 40 -and (Test-Path -LiteralPath $Path); $i++) { Start-Sleep -Milliseconds 500 }
    return -not (Test-Path -LiteralPath $Path)
}

function Show-Log {
    $log = Join-Path $env:LOCALAPPDATA 'WordTeX\setup.log'
    if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Encoding UTF8 | Write-Host }
}

try {
    Write-Host '== 1. 全新静默安装'
    $first = if ($PreviousSetupExe) { (Resolve-Path -LiteralPath $PreviousSetupExe).ProviderPath } else { $SetupExe }
    Assert-That ((Install-Silently $first $root) -eq 0) '静默安装返回非 0'

    Write-Host '== 2. 覆盖升级，保留配置与用户文件'
    $config = Join-Path $root 'config\config.json'
    New-Item -ItemType Directory -Path (Join-Path $root 'config'), (Join-Path $root 'my notes'), (Join-Path $root 'wordtex\__pycache__') -Force | Out-Null
    [IO.File]::WriteAllText($config, '{"math_font": "Latin Modern Math", "marker": "keep-me"}', $utf8)
    $userFile = Join-Path $root 'my notes\note.txt'
    [IO.File]::WriteAllText($userFile, 'mine', $utf8)
    [IO.File]::WriteAllText((Join-Path $root 'wordtex\__pycache__\old.cpython-312.pyc'), 'x', $utf8)
    # A module that the installed manifest lists but the new package no longer ships
    $stale = Join-Path $root 'wordtex\removed_module.py'
    [IO.File]::WriteAllText($stale, 'x = 1', $utf8)
    $manifestPath = Join-Path $root 'installed_manifest.json'
    $manifest = [IO.File]::ReadAllText($manifestPath) | ConvertFrom-Json
    $manifest.Files += [PSCustomObject]@{ Path = 'wordtex/removed_module.py'; Sha256 = '' }
    [IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 5), $utf8)

    Remove-Item -LiteralPath $resultPath -Force -ErrorAction SilentlyContinue
    Assert-That ((Install-Silently $SetupExe $root) -eq 0) '覆盖升级返回非 0'
    $result = Read-Result
    Assert-That ($result.ok -eq $true) '升级结果应为成功'
    Assert-Installed
    Assert-That ([IO.File]::ReadAllText($config).Contains('keep-me')) '升级改动了用户配置'
    Assert-That (Test-Path -LiteralPath $userFile) '升级删除了用户文件'
    Assert-That (-not (Test-Path -LiteralPath $stale)) '升级没有清理旧模块'
    Assert-That ((Get-Item -LiteralPath (Join-Path $root 'Uninstall.exe')).Length -lt 512000) 'Uninstall.exe 过大'
    $exeVersion = (Get-Item -LiteralPath (Join-Path $root 'WordTeX.exe')).VersionInfo.ProductVersion
    Assert-That ($exeVersion -eq $result.version) "exe 版本 $exeVersion 与 $($result.version) 不一致"

    Write-Host '== 3. 拒绝安装到有其他文件的目录'
    $foreign = Join-Path $env:RUNNER_TEMP 'someone else'
    New-Item -ItemType Directory -Path $foreign -Force | Out-Null
    [IO.File]::WriteAllText((Join-Path $foreign 'important.txt'), 'x', $utf8)
    Assert-That ((Install-Silently $SetupExe $foreign) -ne 0) '应拒绝安装到非空目录'
    Assert-That ((Read-Result).ok -eq $false) '升级结果应为失败'
    Assert-That (@(Get-ChildItem -LiteralPath $foreign -Force).Count -eq 1) '拒绝安装后目录内容有变化'

    Write-Host '== 3b. 另一个安装程序占用目录时放弃，不改动文件'
    Add-Type -TypeDefinition ([IO.File]::ReadAllText((Join-Path (Split-Path -Parent $PSScriptRoot) 'installer\InstallFiles.cs'))) `
        -ReferencedAssemblies 'System.Core', 'System.Web.Extensions'
    $dirLock = [WordTeXSetup.InstallFiles]::AcquireLock($root, 0)
    try {
        Assert-That ((Install-Silently $SetupExe $root) -eq [WordTeXSetup.InstallFiles]::ExitBusy) '目录被占用时安装的退出码不对'
        Assert-That ((Read-Result).ok -eq $false) '目录被占用时升级结果应为失败'
        Assert-That ((Invoke-Exe (Join-Path $root 'Uninstall.exe') @('--uninstall', '--silent')) -eq [WordTeXSetup.InstallFiles]::ExitBusy) '目录被占用时卸载的退出码不对'
        Assert-Installed
    }
    finally { $dirLock.Dispose() }

    Write-Host '== 4. 保留配置卸载'
    $uninstaller = Join-Path $root 'Uninstall.exe'
    Assert-That ((Invoke-Exe $uninstaller @('--uninstall', '--silent')) -eq 0) '保留配置卸载返回非 0'
    Assert-That (Wait-Gone $uninstaller) 'Uninstall.exe 没有自删除'
    Assert-That ([IO.File]::ReadAllText($config).Contains('keep-me')) '卸载没有保留配置'
    Assert-That (Test-Path -LiteralPath $userFile) '卸载删除了用户文件'
    $left = @(Get-ChildItem -LiteralPath $root -Force | ForEach-Object Name | Sort-Object)
    Assert-That (($left -join ',') -eq 'config,my notes') "卸载后残留：$($left -join ', ')"
    Assert-That (-not (Test-Path -LiteralPath 'HKCU:\Software\WordTeX')) '注册表 HKCU\Software\WordTeX 没有清理'

    Write-Host '== 5. 在保留的配置上重装，再清除卸载'
    Remove-Item -LiteralPath (Join-Path $root 'my notes') -Recurse -Force
    Assert-That ((Install-Silently $SetupExe $root) -eq 0) '重装返回非 0'
    Assert-Installed
    Assert-That ([IO.File]::ReadAllText($config).Contains('keep-me')) '重装改动了保留的配置'

    Write-Host '== 5b. 外部 data_location.json 升级保留迁移配置'
    $extCfgDir = Join-Path $env:RUNNER_TEMP 'WordTeX External Config'
    New-Item -ItemType Directory -Path $extCfgDir -Force | Out-Null
    $extCfg = Join-Path $extCfgDir 'config.json'
    [IO.File]::WriteAllText($extCfg, '{"math_font": "STIX Two Math", "marker": "keep-external"}', $utf8)
    $ptrFile = Join-Path $root 'data_location.json'
    [IO.File]::WriteAllText($ptrFile, (@{ data_dir = $extCfgDir } | ConvertTo-Json), $utf8)
    Assert-That ((Install-Silently $SetupExe $root) -eq 0) '带外部 data_location.json 的覆盖升级返回非 0'
    Assert-That (Test-Path -LiteralPath $ptrFile) '升级丢失了 data_location.json'
    Assert-That ([IO.File]::ReadAllText($extCfg).Contains('keep-external')) '升级改动了外部配置目录'
    Remove-Item -LiteralPath $ptrFile -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $extCfgDir -Recurse -Force -ErrorAction SilentlyContinue

    Write-Host '== 5c. 卸载未注册的副本不应删除主安装的 %LOCALAPPDATA%\WordTeX 状态'
    $secondary = Join-Path $env:RUNNER_TEMP 'WordTeX Secondary Copy'
    $stateDir = Join-Path $env:LOCALAPPDATA 'WordTeX'
    $stateMarker = Join-Path $stateDir 'update_state.json'
    New-Item -ItemType Directory -Path $secondary, $stateDir -Force | Out-Null
    [IO.File]::WriteAllText($stateMarker, '{"keep": "primary-state"}', $utf8)
    $primaryRecorded = (Get-ItemProperty -LiteralPath 'HKCU:\Software\WordTeX' -ErrorAction SilentlyContinue).InstallDir
    try {
        Assert-That ((Install-Silently $SetupExe $secondary) -eq 0) '安装副本返回非 0'
        # Restore primary registration so $secondary is explicitly unregistered
        Set-ItemProperty -LiteralPath 'HKCU:\Software\WordTeX' -Name 'InstallDir' -Value $root
        [IO.File]::WriteAllText($stateMarker, '{"keep": "primary-state"}', $utf8)
        $secUninst = Join-Path $secondary 'Uninstall.exe'
        Assert-That ((Invoke-Exe $secUninst @('--uninstall', '--silent', '--purge-config', '--install-dir', "`"$secondary`"")) -eq 0) '卸载副本返回非 0'
        Assert-That (Wait-Gone $secondary) '副本卸载后目录仍存在'
        Assert-That (Test-Path -LiteralPath $stateMarker) '卸载副本误删了主安装的 update_state.json'
        Assert-That ([IO.File]::ReadAllText($stateMarker).Contains('primary-state')) '卸载副本破坏了主安装的 update_state.json'
        Assert-That ((Get-ItemProperty -LiteralPath 'HKCU:\Software\WordTeX' -ErrorAction SilentlyContinue).InstallDir -eq $root) '卸载副本清除了主安装注册表'
    }
    finally {
        if ($primaryRecorded) {
            Set-ItemProperty -LiteralPath 'HKCU:\Software\WordTeX' -Name 'InstallDir' -Value $primaryRecorded -ErrorAction SilentlyContinue
        }
    }

    Assert-That ((Invoke-Exe $uninstaller @('--uninstall', '--silent', '--purge-config', '--install-dir', "`"$root`"")) -eq 0) '清除卸载返回非 0'
    Assert-That (Wait-Gone $root) '清除卸载后安装目录仍存在'
    foreach ($key in 'HKCU:\Software\WordTeX', 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\WordTeX') {
        Assert-That (-not (Test-Path -LiteralPath $key)) "注册表没有清理：$key"
    }
    Write-Host 'INSTALLER_SMOKE_OK'
}
catch {
    Show-Log
    throw
}
