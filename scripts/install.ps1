[CmdletBinding()]
param(
    [switch]$Uninstall,
    [switch]$CheckOnly,
    [string]$InstallDir,
    [string]$MigrateConfigFrom,
    [string]$BackupConfigTo,
    [switch]$PurgeConfig,
    [switch]$NoShortcuts,
    [switch]$NoAutostart,
    [switch]$NoLaunch
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)

$RegAppKey = 'HKCU:\Software\WordTeX'
$RegUninstallKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\WordTeX'
$RegRunKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'

function Invoke-Quiet {
    # In PowerShell 5.1, 2>$null combined with ErrorActionPreference=Stop turns any stderr output of a
    # native program into a terminating error. Callers check $LASTEXITCODE instead.
    param([string]$Exe, [Parameter(ValueFromRemainingArguments)][string[]]$Arguments)
    $ErrorActionPreference = 'Continue'
    & $Exe @Arguments 2>$null
}

function Find-PythonRuntime {
    param([string]$PreferredRoot)
    if ($PreferredRoot) {
        foreach ($pair in @(
            @{ Py = 'runtime\python.exe'; Pyw = 'runtime\pythonw.exe' },
            @{ Py = 'runtime\Scripts\python.exe'; Pyw = 'runtime\Scripts\pythonw.exe' }
        )) {
            $embPy = Join-Path $PreferredRoot $pair.Py
            $embPyw = Join-Path $PreferredRoot $pair.Pyw
            if ((Test-Path -LiteralPath $embPy) -or (Test-Path -LiteralPath $embPyw)) {
                $usePy = if (Test-Path -LiteralPath $embPy) { $embPy } else { $embPyw }
                $usePyw = if (Test-Path -LiteralPath $embPyw) { $embPyw } else { $embPy }
                return [PSCustomObject]@{ Python = $usePy; Pythonw = $usePyw; IsEmbedded = $true }
            }
        }
    }
    $candidates = New-Object 'System.Collections.Generic.List[string]'
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike '*WindowsApps*') {
        $candidates.Add($cmd.Source)
    }

    $localPyRoot = Join-Path $env:LOCALAPPDATA 'Programs\Python'
    if (Test-Path -LiteralPath $localPyRoot) {
        Get-ChildItem -LiteralPath $localPyRoot -Directory -Filter 'Python3*' | Sort-Object Name -Descending | ForEach-Object {
            $p = Join-Path $_.FullName 'python.exe'
            if (Test-Path -LiteralPath $p) { $candidates.Add($p) }
        }
    }

    # Registered interpreters, including Anaconda (PEP 514). Fixed folders such as C:\Anaconda3 are not
    # searched: any user of the PC could create them and put a program there.
    foreach ($root in @('HKCU:\Software\Python', 'HKLM:\Software\Python', 'HKLM:\Software\WOW6432Node\Python')) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        foreach ($tag in @(Get-ChildItem -LiteralPath $root -ErrorAction SilentlyContinue | Get-ChildItem -ErrorAction SilentlyContinue)) {
            $key = $tag.OpenSubKey('InstallPath')
            if (-not $key) { continue }
            $dir = ([string]$key.GetValue('')).Trim()
            $key.Close()
            # Not Join-Path: it fails for a drive that does not exist
            if ($dir -and $dir -notlike '*WindowsApps*') {
                $p = $dir.TrimEnd('\') + '\python.exe'
                if (Test-Path -LiteralPath $p) { $candidates.Add($p) }
            }
        }
    }

    $ranked = @()
    foreach ($py in ($candidates | Select-Object -Unique)) {
        $minorTxt = Invoke-Quiet $py '-c' 'import sys; print(sys.version_info[1] if sys.version_info[0] == 3 else -1)'
        if ($LASTEXITCODE -eq 0 -and $minorTxt -match '^\d+$') {
            $minor = [int]$minorTxt
            if ($minor -ge 10) {
                $rank = switch ($minor) { 12 { 0 } 13 { 1 } 11 { 2 } 10 { 3 } default { 10 + $minor } }
                $ranked += [PSCustomObject]@{ Rank = $rank; Python = $py }
            }
        }
    }
    $best = $ranked | Sort-Object Rank | Select-Object -First 1
    if ($best) {
        $py = $best.Python
        $pyw = Join-Path (Split-Path -Parent $py) 'pythonw.exe'
        if (-not (Test-Path -LiteralPath $pyw)) { $pyw = $py }
        return [PSCustomObject]@{ Python = $py; Pythonw = $pyw; IsEmbedded = $false }
    }
    throw "未找到 Python 3.10 或更高版本。`n普通用户不需要安装 Python：请下载 WordTeX-<版本>-Setup.exe，双击即可安装。`n下载地址：https://github.com/QTH1225/WordTeX/releases/latest`n（只有从源码安装才需要 Python，推荐 3.12。）"
}

function Find-WordExecutable {
    foreach ($hive in @('HKLM:', 'HKCU:')) {
        $key = "$hive\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\WINWORD.EXE"
        if (Test-Path -LiteralPath $key) {
            $val = (Get-ItemProperty -LiteralPath $key).'(default)'
            if ($val) {
                $clean = $val.Trim('"')
                if (Test-Path -LiteralPath $clean) { return $clean }
            }
        }
    }
    return $null
}

function Stop-RunningWordTeX {
    # Other copies of WordTeX keep running
    param([string]$AppRoot)
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        [WordTeXSetup.InstallFiles]::IsRunningFrom($AppRoot, $_.Name, $_.ExecutablePath, $_.CommandLine)
    } | ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
}

function Register-FontSession {
    param([string]$FontPath)
    try {
        if (-not ('WordTeXSetup.FontNotify' -as [type])) {
            Add-Type -Namespace WordTeXSetup -Name FontNotify -MemberDefinition @'
[DllImport("gdi32.dll", CharSet = CharSet.Unicode)]
public static extern int AddFontResourceW(string lpFileName);
[DllImport("user32.dll", CharSet = CharSet.Auto)]
public static extern IntPtr SendMessageTimeout(
    IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam, uint fuFlags, uint uTimeout, out IntPtr lpdwResult);
'@
        }
        [void][WordTeXSetup.FontNotify]::AddFontResourceW($FontPath)
        [IntPtr]$res = [IntPtr]::Zero
        # HWND_BROADCAST = 0xFFFF, WM_FONTCHANGE = 0x001D, SMTO_ABORTIFHUNG = 0x0002
        [void][WordTeXSetup.FontNotify]::SendMessageTimeout([IntPtr]0xFFFF, 0x001D, [IntPtr]::Zero, [IntPtr]::Zero, 0x0002, 250, [ref]$res)
    } catch { }
}

function Install-BundledMathFonts {
    param([string]$AppRoot)
    $fontsMap = @(
        @{ File = 'latinmodern-math.otf'; RegName = 'Latin Modern Math (OpenType)'; Label = 'Latin Modern Math' },
        @{ File = 'STIXTwoMath-Regular.otf'; RegName = 'STIX Two Math Regular (OpenType)'; Label = 'STIX Two Math' }
    )
    $sysFonts = Join-Path $env:WINDIR 'Fonts'
    $userFonts = Join-Path $env:LOCALAPPDATA 'Microsoft\Windows\Fonts'
    $regFonts = 'HKCU:\Software\Microsoft\Windows NT\CurrentVersion\Fonts'

    foreach ($item in $fontsMap) {
        $src = Join-Path $AppRoot ("wordtex\assets\fonts\" + $item.File)
        if (-not (Test-Path -LiteralPath $src)) { continue }
        if (Test-Path -LiteralPath (Join-Path $sysFonts $item.File)) { continue }
        try {
            New-Item -ItemType Directory -Path $userFonts -Force | Out-Null
            $dst = Join-Path $userFonts $item.File
            Copy-Item -LiteralPath $src -Destination $dst -Force
            # New-Item -Force would replace an existing key and drop every other per-user font registration
            if (-not (Test-Path -LiteralPath $regFonts)) { New-Item -Path $regFonts -Force | Out-Null }
            Set-ItemProperty -LiteralPath $regFonts -Name $item.RegName -Value $dst
            Register-FontSession -FontPath $dst
            Write-Output "已为当前用户配置开源数学字体：$($item.Label)"
        } catch {
            Write-Output "提示：跳过自动安装字体 $($item.Label)：$_"
        }
    }
}

function New-WordTeXShortcuts {
    param([string]$AppRoot, [string]$Launcher, [string]$Uninstaller)
    $icon = Join-Path $AppRoot 'docs\assets\wordtex-logo.ico'
    $progDir = Join-Path ([Environment]::GetFolderPath('Programs')) 'WordTeX'
    New-Item -ItemType Directory -Path $progDir -Force | Out-Null
    $links = @(
        @{ Path = (Join-Path ([Environment]::GetFolderPath('Desktop')) 'WordTeX.lnk'); Target = $Launcher; Icon = $icon; Text = 'WordTeX — Word LaTeX 公式输入助手' },
        @{ Path = (Join-Path $progDir 'WordTeX.lnk'); Target = $Launcher; Icon = $icon; Text = 'WordTeX — Word LaTeX 公式输入助手' }
    )
    if (Test-Path -LiteralPath $Uninstaller) {
        $links += @{ Path = (Join-Path $progDir '卸载 WordTeX.lnk'); Target = $Uninstaller; Icon = $Uninstaller; Text = '卸载 WordTeX' }
    }
    foreach ($l in $links) {
        try { [WordTeXSetup.ShellShortcut]::Create($l.Path, $l.Target, $AppRoot, $l.Icon, $l.Text) }
        catch { Write-Output "提示：创建快捷方式失败：$($l.Path)（$($_.Exception.Message)）" }
    }
}

function Remove-WordTeXShortcuts {
    # Shortcuts of another copy of WordTeX stay
    param([string]$AppRoot, [bool]$Registered)
    $progDir = Join-Path ([Environment]::GetFolderPath('Programs')) 'WordTeX'
    foreach ($path in @((Join-Path ([Environment]::GetFolderPath('Desktop')) 'WordTeX.lnk'),
                        (Join-Path $progDir 'WordTeX.lnk'), (Join-Path $progDir '卸载 WordTeX.lnk'))) {
        if (-not (Test-Path -LiteralPath $path)) { continue }
        $to = try { [WordTeXSetup.ShellShortcut]::GetTarget($path) } catch { '' }
        $ours = if ($to) { [WordTeXSetup.InstallFiles]::IsInside($to, $AppRoot) } else { $Registered }
        if ($ours) { Remove-Item -LiteralPath $path -Force }
    }
    [WordTeXSetup.InstallFiles]::TryRemoveEmptyDir($progDir)
}

function Lock-InstallDir {
    param([string]$AppRoot)
    try { return [WordTeXSetup.InstallFiles]::AcquireLock($AppRoot, [WordTeXSetup.InstallFiles]::SilentLockWaitMs) }
    catch [WordTeXSetup.InstallBusyException] {
        Write-Host "错误：$($_.Exception.Message)"
        exit ([WordTeXSetup.InstallFiles]::ExitBusy)
    }
}

$sourceRoot = Split-Path -Parent $PSScriptRoot

if ($CheckOnly) {
    $rt = Find-PythonRuntime
    $word = Find-WordExecutable
    [PSCustomObject]@{
        WordPath   = $word
        PythonExe  = $rt.Python
        PythonwExe = $rt.Pythonw
        SourceRoot = $sourceRoot
    }
    return
}

# File rules (what belongs to WordTeX, staged switch, rollback) are shared with Setup.exe
Add-Type -TypeDefinition ([IO.File]::ReadAllText((Join-Path $sourceRoot 'installer\InstallFiles.cs'))) `
    -ReferencedAssemblies 'System.Core', 'System.Web.Extensions'
$files = [WordTeXSetup.InstallFiles]
$log = [Action[string]] { param($line) Write-Host $line }
$recordedDir = if (Test-Path -LiteralPath $RegAppKey) {
    (Get-ItemProperty -LiteralPath $RegAppKey -ErrorAction SilentlyContinue).InstallDir
}
$sourceIsRepo = $files::IsSourceRepository($sourceRoot)

if ($Uninstall) {
    $targetDir = $InstallDir
    if (-not $targetDir -and -not $sourceIsRepo -and $files::HasMarker($sourceRoot)) { $targetDir = $sourceRoot }
    if (-not $targetDir) { $targetDir = $recordedDir }
    if (-not $targetDir) { $targetDir = Join-Path $env:LOCALAPPDATA 'Programs\WordTeX' }
    $targetDir = $files::NormalizeDir($targetDir)
    $registered = (-not $recordedDir) -or $files::SamePath($recordedDir, $targetDir)
    Write-Output "正在卸载 WordTeX：$targetDir"
    $dirLock = Lock-InstallDir $targetDir
    try {
        Stop-RunningWordTeX -AppRoot $targetDir

        if ($BackupConfigTo) { $files::BackupConfig($targetDir, $BackupConfigTo, $log) }

        $failed = $files::RemoveProgramFiles($targetDir, [bool]$PurgeConfig, $null, $log)
        if ($failed.Count -gt 0) {
            throw "有 $($failed.Count) 个文件被占用，未能删除（例如 $($failed[0])）。请关闭占用它的程序后重新卸载。"
        }

        Remove-WordTeXShortcuts -AppRoot $targetDir -Registered $registered
        $runCmd = [string](Get-ItemProperty -LiteralPath $RegRunKey -ErrorAction SilentlyContinue).WordTeX
        if ($runCmd -and ($registered -or $runCmd.IndexOf("$targetDir\", [StringComparison]::OrdinalIgnoreCase) -ge 0)) {
            Remove-ItemProperty -LiteralPath $RegRunKey -Name 'WordTeX' -ErrorAction SilentlyContinue
        }
        if ($registered) {
            if (Test-Path -LiteralPath $RegUninstallKey) { Remove-Item -LiteralPath $RegUninstallKey -Recurse -Force }
            if (Test-Path -LiteralPath $RegAppKey) { Remove-Item -LiteralPath $RegAppKey -Recurse -Force }
            $files::DeleteStateFiles((Join-Path $env:LOCALAPPDATA 'WordTeX'))
        }
    }
    finally { $dirLock.Dispose() }
    Write-Output "WordTeX 卸载完成。"
    return
}

# Setting up again keeps the user's choice about starting with Windows. A portable copy is not registered,
# but its start menu entry is there.
$setUpBefore = ($recordedDir -and $files::ClassifyTarget($recordedDir) -eq 'ExistingWordTeX') -or
    (Test-Path -LiteralPath (Join-Path ([Environment]::GetFolderPath('Programs')) 'WordTeX\WordTeX.lnk'))
if ($setUpBefore -and -not (Get-ItemProperty -LiteralPath $RegRunKey -ErrorAction SilentlyContinue).WordTeX) { $NoAutostart = $true }

# --- Portable package: use it where it is, no Python and no copying needed ---
$portableExe = Join-Path $sourceRoot 'WordTeX.exe'
$hasBundledRuntime = (Test-Path -LiteralPath (Join-Path $sourceRoot 'runtime\pythonw.exe')) -or
    (Test-Path -LiteralPath (Join-Path $sourceRoot 'runtime\Scripts\pythonw.exe'))
if (-not $sourceIsRepo -and $hasBundledRuntime -and (Test-Path -LiteralPath $portableExe)) {
    if ($InstallDir -and -not $files::SamePath($InstallDir, $sourceRoot)) {
        throw '便携包在解压目录中直接使用：请先把整个文件夹移动到想要的位置再运行 Install.cmd，或改用 Setup.exe 安装到指定目录。'
    }
    if ($MigrateConfigFrom) { $files::CarryOverConfig($sourceRoot, $MigrateConfigFrom, $recordedDir, $false, $log) }
    Install-BundledMathFonts -AppRoot $sourceRoot
    if (-not $NoShortcuts) {
        New-WordTeXShortcuts -AppRoot $sourceRoot -Launcher $portableExe -Uninstaller (Join-Path $sourceRoot 'Uninstall.exe')
    }
    if (-not $NoAutostart) { Set-ItemProperty -LiteralPath $RegRunKey -Name 'WordTeX' -Value "`"$portableExe`"" }
    if (-not $NoLaunch) { Start-Process -FilePath $portableExe -WorkingDirectory $sourceRoot }
    Write-Output "WordTeX 已就绪：$sourceRoot"
    Write-Output '快捷方式与自启都指向此文件夹；移动文件夹后请重新运行 Install.cmd。'
    return
}

# --- Install / upgrade from source ---
if (-not $InstallDir) { $InstallDir = $recordedDir }
if (-not $InstallDir) { $InstallDir = Join-Path $env:LOCALAPPDATA 'Programs\WordTeX' }
$targetDir = $files::ResolveInstallTarget($InstallDir, $false)
$configDir = Join-Path $targetDir 'config'
$stage = Join-Path $targetDir $files::StageName
$launcherExe = Join-Path $targetDir 'WordTeX.exe'
$uninstExe = Join-Path $targetDir 'Uninstall.exe'
$venvDir = Join-Path $targetDir 'runtime'
$hadRuntime = $true # only known once an interrupted switch has been undone
Write-Output "安装目录：$targetDir"

$initContent = [IO.File]::ReadAllText((Join-Path $sourceRoot 'wordtex\__init__.py'))
$version = if ($initContent -match '__version__\s*=\s*"([^"]+)"') { $Matches[1] } else { 'unknown' }

$switched = $false
$dirLock = Lock-InstallDir $targetDir
trap { if ($dirLock) { $dirLock.Dispose() }; break } # held until everything is registered
try {
    if (Test-Path -LiteralPath (Join-Path $targetDir $files::JournalName)) { Stop-RunningWordTeX -AppRoot $targetDir }
    $hadRuntime = $files::PrepareStage($targetDir)
    if ($files::IsWritableByOthers($targetDir)) {
        Write-Output '提示：这台电脑的其他用户也能修改该安装目录。多人共用电脑时，建议安装到默认位置。'
    }
    New-Item -ItemType Directory -Path (Join-Path $stage 'scripts'), (Join-Path $stage 'installer'), (Join-Path $stage 'docs\assets') -Force | Out-Null
    foreach ($file in @('WordTeX.pyw', 'run_WordTeX.bat', 'requirements.txt', 'README.md', 'LICENSE', 'pyproject.toml', 'Install.cmd', 'Uninstall.cmd',
                        'scripts\install.ps1', 'installer\InstallFiles.cs', 'docs\assets\wordtex-logo.ico', 'docs\assets\sponsor-qr.jpg')) {
        Copy-Item -LiteralPath (Join-Path $sourceRoot $file) -Destination (Join-Path $stage $file)
    }
    Copy-Item -LiteralPath (Join-Path $sourceRoot 'wordtex') -Destination (Join-Path $stage 'wordtex') -Recurse
    Get-ChildItem -LiteralPath (Join-Path $stage 'wordtex') -Directory -Recurse -Filter '__pycache__' | Remove-Item -Recurse -Force

    $buildNative = Join-Path $PSScriptRoot 'build_native.ps1'
    if (Test-Path -LiteralPath $buildNative) {
        & $buildNative -Kind Launcher -OutFile (Join-Path $stage 'WordTeX.exe')
        & $buildNative -Kind Setup -OutFile (Join-Path $stage 'Uninstall.exe')
    } else {
        foreach ($exe in @('WordTeX.exe', 'Uninstall.exe')) {
            Copy-Item -LiteralPath (Join-Path $sourceRoot $exe) -Destination (Join-Path $stage $exe)
        }
    }

    # Python packages: prefer an isolated <InstallDir>\runtime venv if the system Python lacks them
    $rt = Find-PythonRuntime -PreferredRoot $targetDir
    $depsCheckCode = 'import PyQt5.QtWidgets, PyQt5.QtNetwork, win32com.client, lxml.etree, latex2mathml'
    Invoke-Quiet $rt.Python '-c' $depsCheckCode
    if ($LASTEXITCODE -ne 0) {
        $venvPy = Join-Path $venvDir 'Scripts\python.exe'
        if (-not $rt.IsEmbedded) {
            Write-Output "正在安装目录创建独立运行环境（不改动系统 Python）：$venvDir"
            Invoke-Quiet $rt.Python '-m' 'venv' $venvDir
            if ($LASTEXITCODE -ne 0) { throw "创建独立运行环境失败：$venvDir" }
            $rt = [PSCustomObject]@{ Python = $venvPy; Pythonw = (Join-Path $venvDir 'Scripts\pythonw.exe'); IsEmbedded = $true }
        }
        Write-Output "正在安装轻量 Python 依赖..."
        foreach ($index in @('https://pypi.tuna.tsinghua.edu.cn/simple', 'https://pypi.org/simple')) {
            Invoke-Quiet $rt.Python '-m' 'pip' 'install' '--disable-pip-version-check' '--timeout' '30' '--retries' '1' `
                '-r' (Join-Path $stage 'requirements.txt') '-i' $index | Out-Host
            if ($LASTEXITCODE -eq 0) { break }
            Write-Output "从 $index 安装未成功。"
        }
        Invoke-Quiet $rt.Python '-c' $depsCheckCode
        if ($LASTEXITCODE -ne 0) {
            throw 'Python 依赖安装或校验失败（注意：Python 3.14 可能尚无预编译 PyQt5 wheel）。请改用 Python 3.12，或直接下载免 Python 的 Setup.exe。'
        }
    }

    $utf8 = New-Object Text.UTF8Encoding($false)
    $entries = @(Get-ChildItem -LiteralPath $stage -Recurse -File | ForEach-Object {
        [PSCustomObject]@{
            Path = $_.FullName.Substring($stage.Length + 1).Replace('\', '/')
            Sha256 = $files::Sha256Hex($_.FullName)
        }
    })
    $rtPayload = @{ python = $rt.Python; pythonw = $rt.Pythonw } | ConvertTo-Json
    [IO.File]::WriteAllText((Join-Path $stage 'runtime.json'), $rtPayload, $utf8)
    $manifestJson = [PSCustomObject]@{ Version = $version; Files = $entries } | ConvertTo-Json -Depth 5
    [IO.File]::WriteAllText((Join-Path $stage $files::ManifestName), $manifestJson, $utf8)

    Stop-RunningWordTeX -AppRoot $targetDir
    # Only one WordTeX runs at a time: the install being replaced would keep the new one from starting
    if ($recordedDir -and -not $files::SamePath($recordedDir, $targetDir)) { Stop-RunningWordTeX -AppRoot $recordedDir }
    $files::SwitchToStage($targetDir, $log)
    $switched = $true
}
finally {
    # While a journal exists the stage is still needed to finish the rollback
    if (-not $switched -and -not (Test-Path -LiteralPath (Join-Path $targetDir $files::JournalName))) {
        $files::DeleteTree($stage) | Out-Null
        if (-not $hadRuntime) { $files::DeleteTree($venvDir) | Out-Null }
        $files::TryRemoveEmptyDir($targetDir)
    }
}
New-Item -ItemType Directory -Path $configDir -Force | Out-Null

# Only auto-migrate from a previous install directory when the target has no configuration yet
if (-not $MigrateConfigFrom -and $recordedDir -and -not $files::SamePath($recordedDir, $targetDir) -and -not $files::HasExistingConfig($targetDir)) {
    $MigrateConfigFrom = $files::FindConfigDir($recordedDir)
}
if ($MigrateConfigFrom) { $files::CarryOverConfig($targetDir, $MigrateConfigFrom, $recordedDir, $false, $log) }

# Silently install bundled OpenType TeX math font (Latin Modern Math) per-user
Install-BundledMathFonts -AppRoot $targetDir

if (-not $NoShortcuts) { New-WordTeXShortcuts -AppRoot $targetDir -Launcher $launcherExe -Uninstaller $uninstExe }

New-Item -Path $RegAppKey -Force | Out-Null
Set-ItemProperty -LiteralPath $RegAppKey -Name 'InstallDir' -Value $targetDir
Set-ItemProperty -LiteralPath $RegAppKey -Name 'ConfigDir' -Value $configDir
Set-ItemProperty -LiteralPath $RegAppKey -Name 'Version' -Value $version

New-Item -Path $RegUninstallKey -Force | Out-Null
Set-ItemProperty -LiteralPath $RegUninstallKey -Name 'DisplayName' -Value 'WordTeX'
Set-ItemProperty -LiteralPath $RegUninstallKey -Name 'DisplayVersion' -Value $version
Set-ItemProperty -LiteralPath $RegUninstallKey -Name 'Publisher' -Value 'WordTeX'
Set-ItemProperty -LiteralPath $RegUninstallKey -Name 'InstallLocation' -Value $targetDir
Set-ItemProperty -LiteralPath $RegUninstallKey -Name 'DisplayIcon' -Value $launcherExe
Set-ItemProperty -LiteralPath $RegUninstallKey -Name 'UninstallString' -Value "`"$uninstExe`" --uninstall"
Set-ItemProperty -LiteralPath $RegUninstallKey -Name 'QuietUninstallString' -Value "`"$uninstExe`" --uninstall --silent"

if (-not $NoAutostart) { Set-ItemProperty -LiteralPath $RegRunKey -Name 'WordTeX' -Value "`"$launcherExe`"" }
$dirLock.Dispose()
if (-not $NoLaunch) { Start-Process -FilePath $launcherExe -WorkingDirectory $targetDir }

Write-Output "WordTeX v$version 已成功安装至：$targetDir"
