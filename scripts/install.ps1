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

    foreach ($drv in @('C:\', 'D:\', 'E:\')) {
        foreach ($rel in @('Anaconda3', 'Miniconda3', 'ProgramData\anaconda3', 'ProgramData\miniconda3')) {
            $p = Join-Path $drv "$rel\python.exe"
            if (Test-Path -LiteralPath $p) { $candidates.Add($p) }
        }
    }

    $ranked = @()
    foreach ($py in ($candidates | Select-Object -Unique)) {
        $minorTxt = & $py -c "import sys; print(sys.version_info[1] if sys.version_info[0] == 3 else -1)" 2>$null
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
    throw '未找到 Python 3.10 或更高版本。推荐使用免环境的 WordTeX Standalone 独立版安装包，或安装 Python 3.12。'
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

function Remove-IfCaseMismatch {
    param([string]$TargetPath)
    if (-not (Test-Path -LiteralPath $TargetPath -PathType Leaf)) { return }
    $parent = Split-Path -Parent $TargetPath
    $wantName = Split-Path -Leaf $TargetPath
    Get-ChildItem -LiteralPath $parent -Filter $wantName -File -ErrorAction SilentlyContinue | ForEach-Object {
        if ($_.Name -ieq $wantName -and $_.Name -cne $wantName) {
            Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue
        }
    }
}

function Stop-RunningWordTeX {
    Get-Process -Name 'WordTeX' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        ($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and $_.CommandLine -like '*WordTeX.pyw*'
    } | ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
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
            New-Item -Path $regFonts -Force | Out-Null
            Set-ItemProperty -LiteralPath $regFonts -Name $item.RegName -Value $dst
            Write-Output "已为当前用户配置开源数学字体：$($item.Label)"
        } catch {
            Write-Output "提示：跳过自动安装字体 $($item.Label)：$_"
        }
    }
}

$sourceRoot = if (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'WordTeX.pyw')) {
    $PSScriptRoot
} else {
    Split-Path -Parent $PSScriptRoot
}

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

if ($Uninstall) {
    $targetDir = $InstallDir
    if (-not $targetDir -and (Test-Path -LiteralPath $RegAppKey)) {
        $targetDir = (Get-ItemProperty -LiteralPath $RegAppKey -ErrorAction SilentlyContinue).InstallDir
    }
    if (-not $targetDir) {
        $targetDir = Join-Path $env:LOCALAPPDATA 'Programs\WordTeX'
    }
    $targetDir = [IO.Path]::GetFullPath($targetDir)
    Write-Output "正在卸载 WordTeX：$targetDir"
    Stop-RunningWordTeX

    $cfgDir = Join-Path $targetDir 'config'
    $ptrFile = Join-Path $targetDir 'data_location.json'
    if (Test-Path -LiteralPath $ptrFile) {
        try {
            $ptrObj = Get-Content -LiteralPath $ptrFile -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($ptrObj.data_dir -and (Test-Path -LiteralPath $ptrObj.data_dir)) {
                $cfgDir = [IO.Path]::GetFullPath($ptrObj.data_dir)
            }
        } catch { }
    }

    if ($BackupConfigTo -and (Test-Path -LiteralPath $cfgDir)) {
        $destBak = [IO.Path]::GetFullPath($BackupConfigTo)
        New-Item -ItemType Directory -Path $destBak -Force | Out-Null
        Get-ChildItem -LiteralPath $cfgDir -Filter '*.json' -File -ErrorAction SilentlyContinue | ForEach-Object {
            Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $destBak $_.Name) -Force
        }
        Write-Output "已备份配置数据至：$destBak"
    }

    $deskLnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'WordTeX.lnk'
    if (Test-Path -LiteralPath $deskLnk) { Remove-Item -LiteralPath $deskLnk -Force }
    $startFolder = Join-Path ([Environment]::GetFolderPath('Programs')) 'WordTeX'
    if (Test-Path -LiteralPath $startFolder) { Remove-Item -LiteralPath $startFolder -Recurse -Force }

    if (Test-Path -LiteralPath $RegRunKey) {
        Remove-ItemProperty -LiteralPath $RegRunKey -Name 'WordTeX' -ErrorAction SilentlyContinue
        Remove-ItemProperty -LiteralPath $RegRunKey -Name 'WordTex' -ErrorAction SilentlyContinue
    }
    if (Test-Path -LiteralPath $RegUninstallKey) { Remove-Item -LiteralPath $RegUninstallKey -Recurse -Force }
    if (Test-Path -LiteralPath $RegAppKey) { Remove-Item -LiteralPath $RegAppKey -Recurse -Force }

    if (Test-Path -LiteralPath $targetDir) {
        # Never wipe the git source repository if someone ran -Uninstall without -InstallDir pointing elsewhere
        if (-not (Test-Path -LiteralPath (Join-Path $targetDir '.git'))) {
            if ($PurgeConfig) {
                Remove-Item -LiteralPath $targetDir -Recurse -Force -ErrorAction SilentlyContinue
                if (Test-Path -LiteralPath $cfgDir) {
                    Remove-Item -LiteralPath $cfgDir -Recurse -Force -ErrorAction SilentlyContinue
                }
            } else {
                Get-ChildItem -LiteralPath $targetDir -Force | Where-Object { $_.Name -ne 'config' } | ForEach-Object {
                    Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue
                }
            }
        }
    }
    Write-Output "WordTeX 卸载完成。"
    return
}

# --- Install / Upgrade Flow ---
$rt = Find-PythonRuntime -PreferredRoot $sourceRoot
if (-not $InstallDir) {
    if (Test-Path -LiteralPath $RegAppKey) {
        $InstallDir = (Get-ItemProperty -LiteralPath $RegAppKey -ErrorAction SilentlyContinue).InstallDir
    }
    if (-not $InstallDir) {
        $InstallDir = Join-Path $env:LOCALAPPDATA 'Programs\WordTeX'
    }
}
$targetDir = [IO.Path]::GetFullPath($InstallDir)
$configDir = Join-Path $targetDir 'config'

Write-Output "安装目录：$targetDir"
Write-Output "配置目录：$configDir"
Stop-RunningWordTeX

New-Item -ItemType Directory -Path $targetDir, $configDir -Force | Out-Null

# Copy core release files if sourceRoot != targetDir
if (-not $sourceRoot.TrimEnd('\').Equals($targetDir.TrimEnd('\'), [StringComparison]::OrdinalIgnoreCase)) {
    foreach ($file in @('WordTeX.pyw', 'run_WordTeX.bat', 'requirements.txt', 'README.md', 'pyproject.toml')) {
        $src = Join-Path $sourceRoot $file
        if (Test-Path -LiteralPath $src) {
            $dstFile = Join-Path $targetDir $file
            Remove-IfCaseMismatch -TargetPath $dstFile
            Copy-Item -LiteralPath $src -Destination $dstFile -Force
        }
    }
    $wordtexDst = Join-Path $targetDir 'wordtex'
    $wordtexSrc = Join-Path $sourceRoot 'wordtex'
    if (Test-Path -LiteralPath $wordtexSrc) {
        if (Test-Path -LiteralPath $wordtexDst) { Remove-Item -LiteralPath $wordtexDst -Recurse -Force }
        Copy-Item -LiteralPath $wordtexSrc -Destination $wordtexDst -Recurse -Force
        Get-ChildItem -LiteralPath $wordtexDst -Directory -Recurse -Filter '__pycache__' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
    }
    $assetsDst = Join-Path $targetDir 'docs\assets'
    New-Item -ItemType Directory -Path $assetsDst -Force | Out-Null
    foreach ($assetName in @('wordtex-logo.ico', 'sponsor-qr.jpg')) {
        $assetSrc = Join-Path $sourceRoot ("docs\assets\" + $assetName)
        if (Test-Path -LiteralPath $assetSrc) {
            $dstAsset = Join-Path $assetsDst $assetName
            Remove-IfCaseMismatch -TargetPath $dstAsset
            Copy-Item -LiteralPath $assetSrc -Destination $dstAsset -Force
        }
    }
}

# Preserve existing external data_location.json unless user explicitly migrates config into <InstallDir>\config
$ptrPath = Join-Path $targetDir 'data_location.json'
$hasActiveExternalPtr = $false
if (Test-Path -LiteralPath $ptrPath) {
    try {
        $ptrObj = Get-Content -LiteralPath $ptrPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($ptrObj.data_dir) {
            $rawPtr = [string]$ptrObj.data_dir
            $resolvedPtr = if ([IO.Path]::IsPathRooted($rawPtr)) { [IO.Path]::GetFullPath($rawPtr) } else { [IO.Path]::GetFullPath((Join-Path $targetDir $rawPtr)) }
            if (Test-Path -LiteralPath $resolvedPtr -PathType Container) {
                $hasActiveExternalPtr = $true
            }
        }
    } catch { }
}
$hasExistingTargetCfg = (Test-Path -LiteralPath (Join-Path $configDir 'config.json')) -or $hasActiveExternalPtr

if ($MigrateConfigFrom -and (Test-Path -LiteralPath $ptrPath)) {
    Remove-Item -LiteralPath $ptrPath -Force
}

# Only auto-migrate from a previous install directory when target has no existing config yet
if (-not $MigrateConfigFrom -and -not $hasExistingTargetCfg -and (Test-Path -LiteralPath $RegAppKey)) {
    $oldInst = (Get-ItemProperty -LiteralPath $RegAppKey -ErrorAction SilentlyContinue).InstallDir
    if ($oldInst -and (-not $oldInst.TrimEnd('\').Equals($targetDir.TrimEnd('\'), [StringComparison]::OrdinalIgnoreCase))) {
        $oldCfg = Join-Path $oldInst 'config'
        if (Test-Path -LiteralPath (Join-Path $oldCfg 'config.json')) {
            $MigrateConfigFrom = $oldCfg
        }
    }
}
if ($MigrateConfigFrom) {
    $migPath = [IO.Path]::GetFullPath($MigrateConfigFrom)
    if ((Test-Path -LiteralPath $migPath -PathType Leaf) -and $migPath.EndsWith('.json')) {
        $migPath = Split-Path -Parent $migPath
    }
    if ((Test-Path -LiteralPath $migPath -PathType Container) -and (-not $migPath.TrimEnd('\').Equals($configDir.TrimEnd('\'), [StringComparison]::OrdinalIgnoreCase))) {
        Get-ChildItem -LiteralPath $migPath -Filter '*.json' -File | Where-Object { $_.Name -ne 'data_location.json' } | ForEach-Object {
            $dstCfgFile = Join-Path $configDir $_.Name
            if ((Test-Path -LiteralPath $dstCfgFile) -and ($_.Name -ieq 'config.json')) {
                Copy-Item -LiteralPath $dstCfgFile -Destination ($dstCfgFile + '.bak') -Force
            }
            Copy-Item -LiteralPath $_.FullName -Destination $dstCfgFile -Force
        }
        Write-Output "已从 $migPath 迁移配置数据至 $configDir"
    }
}

# Compile lightweight native WordTeX.exe launcher & Uninstall.exe if csc.exe is available
$fwDir = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
if (-not (Test-Path -LiteralPath $fwDir)) { $fwDir = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319' }
$csc = Join-Path $fwDir 'csc.exe'
$icoPath = Join-Path $sourceRoot 'docs\assets\wordtex-logo.ico'
$launcherSrc = Join-Path $sourceRoot 'installer\Launcher.cs'
$setupSrc = Join-Path $sourceRoot 'installer\Setup.cs'
$manifestSrc = Join-Path $sourceRoot 'installer\setup.manifest'
$launcherManifestSrc = Join-Path $sourceRoot 'installer\launcher.manifest'

$launcherExe = Join-Path $targetDir 'WordTeX.exe'
$uninstExe = Join-Path $targetDir 'Uninstall.exe'

if ((Test-Path -LiteralPath $csc) -and (Test-Path -LiteralPath $launcherSrc)) {
    Remove-IfCaseMismatch -TargetPath $launcherExe
    $cscArgs = @('/nologo', '/codepage:65001', '/optimize+', '/target:winexe', '/reference:System.Windows.Forms.dll', '/reference:System.Web.Extensions.dll')
    if (Test-Path -LiteralPath $icoPath) { $cscArgs += "/win32icon:$icoPath" }
    if (Test-Path -LiteralPath $launcherManifestSrc) { $cscArgs += "/win32manifest:$launcherManifestSrc" }
    elseif (Test-Path -LiteralPath $manifestSrc) { $cscArgs += "/win32manifest:$manifestSrc" }
    & $csc @cscArgs "/out:$launcherExe" $launcherSrc | Out-Null
}
if ((Test-Path -LiteralPath $csc) -and (Test-Path -LiteralPath $setupSrc)) {
    Remove-IfCaseMismatch -TargetPath $uninstExe
    $uArgs = @('/nologo', '/codepage:65001', '/optimize+', '/target:winexe', '/reference:System.Windows.Forms.dll', '/reference:System.Drawing.dll', '/reference:System.Web.Extensions.dll', '/reference:System.IO.Compression.dll', '/reference:System.IO.Compression.FileSystem.dll')
    if (Test-Path -LiteralPath $icoPath) { $uArgs += "/win32icon:$icoPath" }
    if (Test-Path -LiteralPath $manifestSrc) { $uArgs += "/win32manifest:$manifestSrc" }
    & $csc @uArgs "/out:$uninstExe" $setupSrc | Out-Null
}

# Ensure lightweight Python packages (prefer isolated <InstallDir>\runtime venv if system Python lacks deps)
$depsCheckCode = 'import PyQt5.QtWidgets, PyQt5.QtNetwork, win32com.client, lxml.etree, latex2mathml'
if (-not $rt.IsEmbedded) {
    & $rt.Python -c $depsCheckCode 2>$null
    if ($LASTEXITCODE -ne 0) {
        $venvDir = Join-Path $targetDir 'runtime'
        $venvPy = Join-Path $venvDir 'Scripts\python.exe'
        $venvPyw = Join-Path $venvDir 'Scripts\pythonw.exe'
        if (-not ((Test-Path -LiteralPath $venvPy) -and (Test-Path -LiteralPath $venvPyw))) {
            Write-Output "正在安装目录创建独立运行环境（不改动系统 Python）：$venvDir"
            & $rt.Python -m venv $venvDir 2>$null
        }
        if (Test-Path -LiteralPath $venvPy) {
            $rt = [PSCustomObject]@{
                Python = $venvPy
                Pythonw = if (Test-Path -LiteralPath $venvPyw) { $venvPyw } else { $venvPy }
                IsEmbedded = $false
            }
        }
        & $rt.Python -c $depsCheckCode 2>$null
        if ($LASTEXITCODE -ne 0) {
            $reqFile = Join-Path $targetDir 'requirements.txt'
            Write-Output "正在安装轻量 Python 依赖..."
            & $rt.Python -m pip install --disable-pip-version-check --timeout 15 --retries 1 -r $reqFile -i https://pypi.tuna.tsinghua.edu.cn/simple
            if ($LASTEXITCODE -ne 0) {
                Write-Output "镜像源安装未成功，正在回退至官方 PyPI..."
                & $rt.Python -m pip install --disable-pip-version-check --timeout 30 --retries 2 -r $reqFile -i https://pypi.org/simple
            }
            & $rt.Python -c $depsCheckCode 2>$null
            if ($LASTEXITCODE -ne 0) {
                throw 'Python 依赖安装或校验失败（注意：Python 3.14 可能尚无预编译 PyQt5 wheel）。请改用 Python 3.12，或直接下载免环境的 WordTeX Standalone 独立版安装包。'
            }
        }
    }
}

# Write runtime.json after verifying the selected interpreter/venv
$rtPayload = @{ python = $rt.Python; pythonw = $rt.Pythonw } | ConvertTo-Json
[IO.File]::WriteAllText((Join-Path $targetDir 'runtime.json'), $rtPayload, (New-Object Text.UTF8Encoding($false)))

# Silently install bundled OpenType TeX math font (Latin Modern Math) per-user
Install-BundledMathFonts -AppRoot $targetDir

# Read version from wordtex/__init__.py
$initContent = [IO.File]::ReadAllText((Join-Path $targetDir 'wordtex\__init__.py'))
$version = if ($initContent -match '__version__\s*=\s*"([^"]+)"') { $Matches[1] } else { '0.3.0' }

if (-not $NoShortcuts) {
    $wsh = New-Object -ComObject WScript.Shell
    $targetBin = if (Test-Path -LiteralPath $launcherExe) { $launcherExe } else { Join-Path $targetDir 'run_WordTeX.bat' }
    $iconLoc = if (Test-Path -LiteralPath $icoPath) { (Join-Path $targetDir 'docs\assets\wordtex-logo.ico') } else { $targetBin }

    $deskLnk = $wsh.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'WordTeX.lnk'))
    $deskLnk.TargetPath = $targetBin
    $deskLnk.WorkingDirectory = $targetDir
    if (Test-Path -LiteralPath $iconLoc) { $deskLnk.IconLocation = $iconLoc }
    $deskLnk.Description = 'WordTeX — Word LaTeX 公式输入助手'
    $deskLnk.Save()

    $progDir = Join-Path ([Environment]::GetFolderPath('Programs')) 'WordTeX'
    New-Item -ItemType Directory -Path $progDir -Force | Out-Null
    $menuLnk = $wsh.CreateShortcut((Join-Path $progDir 'WordTeX.lnk'))
    $menuLnk.TargetPath = $targetBin
    $menuLnk.WorkingDirectory = $targetDir
    if (Test-Path -LiteralPath $iconLoc) { $menuLnk.IconLocation = $iconLoc }
    $menuLnk.Save()

    if (Test-Path -LiteralPath $uninstExe) {
        $uLnk = $wsh.CreateShortcut((Join-Path $progDir '卸载 WordTeX.lnk'))
        $uLnk.TargetPath = $uninstExe
        $uLnk.WorkingDirectory = $targetDir
        $uLnk.Save()
    }
}

New-Item -Path $RegAppKey -Force | Out-Null
Set-ItemProperty -LiteralPath $RegAppKey -Name 'InstallDir' -Value $targetDir
Set-ItemProperty -LiteralPath $RegAppKey -Name 'ConfigDir' -Value $configDir
Set-ItemProperty -LiteralPath $RegAppKey -Name 'Version' -Value $version

New-Item -Path $RegUninstallKey -Force | Out-Null
Set-ItemProperty -LiteralPath $RegUninstallKey -Name 'DisplayName' -Value 'WordTeX'
Set-ItemProperty -LiteralPath $RegUninstallKey -Name 'DisplayVersion' -Value $version
Set-ItemProperty -LiteralPath $RegUninstallKey -Name 'Publisher' -Value 'WordTeX'
Set-ItemProperty -LiteralPath $RegUninstallKey -Name 'InstallLocation' -Value $targetDir
if (Test-Path -LiteralPath $launcherExe) {
    Set-ItemProperty -LiteralPath $RegUninstallKey -Name 'DisplayIcon' -Value $launcherExe
}
if (Test-Path -LiteralPath $uninstExe) {
    Set-ItemProperty -LiteralPath $RegUninstallKey -Name 'UninstallString' -Value "`"$uninstExe`" --uninstall"
    Set-ItemProperty -LiteralPath $RegUninstallKey -Name 'QuietUninstallString' -Value "`"$uninstExe`" --uninstall --silent"
}

if (-not $NoAutostart) {
    $runCmd = if (Test-Path -LiteralPath $launcherExe) { "`"$launcherExe`"" } else { "`"$($rt.Pythonw)`" `"$(Join-Path $targetDir 'WordTeX.pyw')`"" }
    Set-ItemProperty -LiteralPath $RegRunKey -Name 'WordTeX' -Value $runCmd
}

if (-not $NoLaunch) {
    if (Test-Path -LiteralPath $launcherExe) {
        Start-Process -FilePath $launcherExe -WorkingDirectory $targetDir
    } else {
        Start-Process -FilePath $rt.Pythonw -ArgumentList "`"$(Join-Path $targetDir 'WordTeX.pyw')`"" -WorkingDirectory $targetDir
    }
}

Write-Output "WordTeX v$version 已成功安装至：$targetDir"
