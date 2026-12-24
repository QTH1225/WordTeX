[CmdletBinding()]
param(
    [switch]$Standalone,
    [string]$EmbedRuntimeDir,
    [switch]$PlainName
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot

$initText = [IO.File]::ReadAllText((Join-Path $repoRoot 'wordtex\__init__.py'))
if ($initText -notmatch '__version__\s*=\s*"([^"]+)"') {
    throw '无法从 wordtex/__init__.py 解析版本号。'
}
$version = $Matches[1]
$buildNative = Join-Path $PSScriptRoot 'build_native.ps1'
# For Sha256Hex: Get-FileHash may be missing when this is started from PowerShell 7
Add-Type -TypeDefinition ([IO.File]::ReadAllText((Join-Path $repoRoot 'installer\InstallFiles.cs'))) `
    -ReferencedAssemblies 'System.Core', 'System.Web.Extensions'

$dist = Join-Path $repoRoot 'dist'
$work = Join-Path $dist ('build-' + [Guid]::NewGuid().ToString('N').Substring(0, 10))
$stage = Join-Path $work "WordTeX-$version"
New-Item -ItemType Directory -Path $dist, $stage -Force | Out-Null

try {
    # 1. Compile the zero-console launcher and the payload-free uninstaller
    $launcherOut = Join-Path $stage 'WordTeX.exe'
    & $buildNative -Kind Launcher -OutFile $launcherOut
    Copy-Item -LiteralPath $launcherOut -Destination (Join-Path $repoRoot 'WordTeX.exe') -Force
    & $buildNative -Kind Setup -OutFile (Join-Path $stage 'Uninstall.exe')

    # 2. Stage payload files (install.ps1 loads installer\InstallFiles.cs)
    $topFiles = @('WordTeX.pyw', 'run_WordTeX.bat', 'requirements.txt', 'pyproject.toml', 'README.md', 'LICENSE', 'Install.cmd', 'Uninstall.cmd',
                  'scripts\install.ps1', 'installer\InstallFiles.cs')
    New-Item -ItemType Directory -Path (Join-Path $stage 'scripts'), (Join-Path $stage 'installer') -Force | Out-Null
    foreach ($f in $topFiles) {
        Copy-Item -LiteralPath (Join-Path $repoRoot $f) -Destination (Join-Path $stage $f) -Force
    }

    $wordtexSrc = Join-Path $repoRoot 'wordtex'
    if (Test-Path -LiteralPath $wordtexSrc) {
        $wordtexDst = Join-Path $stage 'wordtex'
        Copy-Item -LiteralPath $wordtexSrc -Destination $wordtexDst -Recurse -Force
        Get-ChildItem -LiteralPath $wordtexDst -Directory -Recurse -Filter '__pycache__' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
    }
    # Only include runtime-required assets (skip large README demo videos/GIFs/screenshots)
    $stageAssets = Join-Path $stage 'docs\assets'
    New-Item -ItemType Directory -Path $stageAssets -Force | Out-Null
    foreach ($assetName in @('wordtex-logo.ico', 'sponsor-qr.jpg')) {
        $assetSrc = Join-Path $repoRoot ("docs\assets\" + $assetName)
        if (Test-Path -LiteralPath $assetSrc) {
            Copy-Item -LiteralPath $assetSrc -Destination (Join-Path $stageAssets $assetName) -Force
        }
    }

    # Optional zero-Python standalone runtime bundling (`-Standalone -EmbedRuntimeDir <dir>`)
    if ($Standalone) {
        $rtSrc = $EmbedRuntimeDir
        if (-not $rtSrc) { $rtSrc = Join-Path $repoRoot 'runtime' }
        if (-not (Test-Path -LiteralPath (Join-Path $rtSrc 'pythonw.exe'))) {
            throw "未找到精简运行时，请先运行 scripts\prepare_runtime.ps1，或用 -EmbedRuntimeDir 指定目录：$rtSrc"
        }
        $rtDst = Join-Path $stage 'runtime'
        Copy-Item -LiteralPath $rtSrc -Destination $rtDst -Recurse -Force
        Get-ChildItem -LiteralPath $rtDst -Directory -Recurse -Filter '__pycache__' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
    }

    # 3. Build single embedded payload ZIP + SHA-256 manifest (avoids Windows 32 KB csc.exe arg limit in -Standalone mode)
    $payloadFiles = Get-ChildItem -LiteralPath $stage -Recurse -File
    $manifestEntries = @()
    foreach ($pf in $payloadFiles) {
        $rel = $pf.FullName.Substring($stage.Length + 1).Replace('\', '/')
        $hash = [WordTeXSetup.InstallFiles]::Sha256Hex($pf.FullName)
        $manifestEntries += [PSCustomObject]@{ Path = $rel; Sha256 = $hash }
    }

    $manifestJsonPath = Join-Path $work 'manifest.json'
    $manifestObj = [PSCustomObject]@{ Version = $version; Files = $manifestEntries }
    [IO.File]::WriteAllText($manifestJsonPath, ($manifestObj | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding($false)))

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $payloadZipPath = Join-Path $work 'payload.zip'
    if (Test-Path -LiteralPath $payloadZipPath) { Remove-Item -LiteralPath $payloadZipPath -Force }
    [IO.Compression.ZipFile]::CreateFromDirectory($stage, $payloadZipPath, [IO.Compression.CompressionLevel]::Optimal, $false)

    # 4. Compile standalone graphical WordTeX.Setup.exe outside $stage so portable ZIP never double-packs it
    $setupStageOut = Join-Path $work 'WordTeX.Setup.exe'
    & $buildNative -Kind Setup -OutFile $setupStageOut -Resource "$manifestJsonPath,WordTeX.Manifest", "$payloadZipPath,WordTeX.Payload.zip"

    # 5. Export dist artifacts + standalone font pack + SHA256SUMS.txt
    $pkgSuffix = if ($Standalone -and -not $PlainName) { '-Standalone' } else { '' }
    $finalSetupExe = Join-Path $dist "WordTeX-$version$pkgSuffix-Setup.exe"
    $finalZip = Join-Path $dist "WordTeX-$version$pkgSuffix-windows.zip"
    Copy-Item -LiteralPath $setupStageOut -Destination $finalSetupExe -Force
    if (Test-Path -LiteralPath $finalZip) { Remove-Item -LiteralPath $finalZip -Force }
    Compress-Archive -LiteralPath $stage -DestinationPath $finalZip -CompressionLevel Optimal -Force

    $exportList = @($finalSetupExe, $finalZip)
    $fontSrc = Join-Path $repoRoot 'wordtex\assets\fonts\latinmodern-math.otf'
    $fontLic = Join-Path $repoRoot 'wordtex\assets\fonts\FONT-LICENSE.txt'
    if (Test-Path -LiteralPath $fontSrc) {
        $fontStage = Join-Path $work 'WordTeX-Fonts-LatinModernMath'
        New-Item -ItemType Directory -Path $fontStage -Force | Out-Null
        Copy-Item -LiteralPath $fontSrc -Destination (Join-Path $fontStage 'latinmodern-math.otf') -Force
        if (Test-Path -LiteralPath $fontLic) {
            Copy-Item -LiteralPath $fontLic -Destination (Join-Path $fontStage 'FONT-LICENSE.txt') -Force
        }
        $installFontPs1 = @'
$ErrorActionPreference = 'Stop'
$srcFont = Join-Path $PSScriptRoot 'latinmodern-math.otf'
if (-not (Test-Path -LiteralPath $srcFont)) {
    throw '未找到 latinmodern-math.otf'
}
$dstDir = Join-Path $env:LOCALAPPDATA 'Microsoft\Windows\Fonts'
New-Item -ItemType Directory -Path $dstDir -Force | Out-Null
$dst = Join-Path $dstDir 'latinmodern-math.otf'
Copy-Item -LiteralPath $srcFont -Destination $dst -Force
$reg = 'HKCU:\Software\Microsoft\Windows NT\CurrentVersion\Fonts'
# New-Item -Force would replace an existing key and drop every other per-user font registration
if (-not (Test-Path -LiteralPath $reg)) { New-Item -Path $reg -Force | Out-Null }
Set-ItemProperty -LiteralPath $reg -Name 'Latin Modern Math (OpenType)' -Value $dst
try {
    $cs = 'using System; using System.Runtime.InteropServices; public static class WtxFontBroadcast { [DllImport("gdi32.dll", CharSet = CharSet.Unicode)] public static extern int AddFontResourceW(string p); [DllImport("user32.dll", CharSet = CharSet.Auto)] public static extern IntPtr SendMessageTimeout(IntPtr h, uint m, IntPtr w, IntPtr l, uint f, uint t, out IntPtr r); }'
    Add-Type -TypeDefinition $cs
    [WtxFontBroadcast]::AddFontResourceW($dst) | Out-Null
    $res = [IntPtr]::Zero
    [WtxFontBroadcast]::SendMessageTimeout([IntPtr]0xFFFF, 0x001D, [IntPtr]::Zero, [IntPtr]::Zero, 2, 250, [ref]$res) | Out-Null
} catch { }
Write-Host 'Latin Modern Math 已免管理员安装完成。'
'@
        $installFontCmd = @'
@echo off
chcp 65001 >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-Font.ps1"
if %ERRORLEVEL% NEQ 0 (
    echo 安装字体失败，请尝试右键 latinmodern-math.otf 手动安装。
)
pause
'@
        [IO.File]::WriteAllText((Join-Path $fontStage 'Install-Font.ps1'), $installFontPs1, (New-Object Text.UTF8Encoding($true)))
        [IO.File]::WriteAllText((Join-Path $fontStage 'Install-Font.cmd'), $installFontCmd, (New-Object Text.UTF8Encoding($false)))
        $finalFontZip = Join-Path $dist 'WordTeX-Fonts-LatinModernMath.zip'
        if (Test-Path -LiteralPath $finalFontZip) { Remove-Item -LiteralPath $finalFontZip -Force }
        Compress-Archive -LiteralPath $fontStage -DestinationPath $finalFontZip -CompressionLevel Optimal -Force
        $exportList += $finalFontZip
    }

    $sums = $exportList | ForEach-Object {
        [WordTeXSetup.InstallFiles]::Sha256Hex($_) + '  ' + [IO.Path]::GetFileName($_)
    }
    [IO.File]::WriteAllLines((Join-Path $dist 'SHA256SUMS.txt'), $sums, [Text.Encoding]::ASCII)

    foreach ($outItem in $exportList) { Write-Output $outItem }
    Write-Output (Join-Path $dist 'SHA256SUMS.txt')
}
finally {
    if (Test-Path -LiteralPath $work) {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }
}
