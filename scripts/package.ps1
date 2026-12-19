[CmdletBinding()]
param(
    [switch]$Standalone,
    [string]$EmbedRuntimeDir
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot

$initText = [IO.File]::ReadAllText((Join-Path $repoRoot 'wordtex\__init__.py'))
if ($initText -notmatch '__version__\s*=\s*"([^"]+)"') {
    throw '无法从 wordtex/__init__.py 解析版本号。'
}
$version = $Matches[1]

$fwDir = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
if (-not (Test-Path -LiteralPath $fwDir)) { $fwDir = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319' }
$csc = Join-Path $fwDir 'csc.exe'
if (-not (Test-Path -LiteralPath $csc)) {
    throw '未检测到 Windows .NET Framework 4.8 C# 编译器 (csc.exe)。'
}

$dist = Join-Path $repoRoot 'dist'
$work = Join-Path $dist ('build-' + [Guid]::NewGuid().ToString('N').Substring(0, 10))
$stage = Join-Path $work "WordTeX-$version"
New-Item -ItemType Directory -Path $dist, $stage -Force | Out-Null

try {
    $icoPath = Join-Path $repoRoot 'docs\assets\wordtex-logo.ico'
    $manifestPath = Join-Path $repoRoot 'installer\setup.manifest'

    # 1. Compile native zero-console WordTeX.exe launcher
    $launcherOut = Join-Path $stage 'WordTeX.exe'
    $lOpts = @('/nologo', '/codepage:65001', '/optimize+', '/target:winexe',
               '/reference:System.Windows.Forms.dll', '/reference:System.Web.Extensions.dll')
    if (Test-Path -LiteralPath $icoPath) { $lOpts += "/win32icon:$icoPath" }
    if (Test-Path -LiteralPath $manifestPath) { $lOpts += "/win32manifest:$manifestPath" }
    & $csc @lOpts "/out:$launcherOut" (Join-Path $repoRoot 'installer\Launcher.cs')
    if ($LASTEXITCODE -ne 0) { throw 'WordTeX.exe 启动器编译失败。' }
    Copy-Item -LiteralPath $launcherOut -Destination (Join-Path $repoRoot 'WordTeX.exe') -Force

    # 2. Stage payload files
    $topFiles = @('WordTeX.pyw', 'run_WordTeX.bat', 'requirements.txt', 'pyproject.toml', 'README.md', 'LICENSE', 'Install.cmd', 'Uninstall.cmd')
    foreach ($f in $topFiles) {
        $src = Join-Path $repoRoot $f
        if (Test-Path -LiteralPath $src) {
            Copy-Item -LiteralPath $src -Destination (Join-Path $stage $f) -Force
        }
    }

    $scriptsDst = Join-Path $stage 'scripts'
    New-Item -ItemType Directory -Path $scriptsDst -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $repoRoot 'scripts\install.ps1') -Destination (Join-Path $scriptsDst 'install.ps1') -Force

    foreach ($dirName in @('wordtex', 'docs')) {
        $srcDir = Join-Path $repoRoot $dirName
        if (Test-Path -LiteralPath $srcDir) {
            $dstDir = Join-Path $stage $dirName
            Copy-Item -LiteralPath $srcDir -Destination $dstDir -Recurse -Force
            Get-ChildItem -LiteralPath $dstDir -Directory -Recurse -Filter '__pycache__' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
        }
    }

    # Optional zero-Python standalone runtime bundling (`-Standalone -EmbedRuntimeDir <dir>`)
    if ($Standalone) {
        $rtSrc = $EmbedRuntimeDir
        if (-not $rtSrc) { $rtSrc = Join-Path $repoRoot 'runtime' }
        if (-not (Test-Path -LiteralPath (Join-Path $rtSrc 'pythonw.exe'))) {
            throw "独立运行时打包需要包含 pythonw.exe 的精简运行时目录 (-EmbedRuntimeDir)：$rtSrc"
        }
        $rtDst = Join-Path $stage 'runtime'
        Copy-Item -LiteralPath $rtSrc -Destination $rtDst -Recurse -Force
        Get-ChildItem -LiteralPath $rtDst -Directory -Recurse -Filter '__pycache__' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
    }

    # 3. Build embedded payload manifest for single-file Setup.exe
    $payloadFiles = Get-ChildItem -LiteralPath $stage -Recurse -File
    $manifestEntries = @()
    $idx = 0
    foreach ($pf in $payloadFiles) {
        $rel = $pf.FullName.Substring($stage.Length + 1).Replace('\', '/')
        $resName = 'WordTeX.Payload.' + $idx.ToString('000')
        $hash = (Get-FileHash -LiteralPath $pf.FullName -Algorithm SHA256).Hash
        $manifestEntries += [PSCustomObject]@{ Path = $rel; Resource = $resName; Sha256 = $hash }
        $idx++
    }

    $manifestJsonPath = Join-Path $work 'manifest.json'
    $manifestObj = [PSCustomObject]@{ Version = $version; Files = $manifestEntries }
    [IO.File]::WriteAllText($manifestJsonPath, ($manifestObj | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding($false)))

    # 4. Compile standalone graphical WordTeX.Setup.exe (with all payload resources embedded!)
    $setupStageOut = Join-Path $stage 'WordTeX.Setup.exe'
    $sOpts = @('/nologo', '/codepage:65001', '/optimize+', '/target:winexe',
               '/reference:System.Windows.Forms.dll', '/reference:System.Drawing.dll', '/reference:System.Web.Extensions.dll',
               "/resource:$manifestJsonPath,WordTeX.Manifest")
    if (Test-Path -LiteralPath $icoPath) { $sOpts += "/win32icon:$icoPath" }
    if (Test-Path -LiteralPath $manifestPath) { $sOpts += "/win32manifest:$manifestPath" }
    foreach ($me in $manifestEntries) {
        $fullF = Join-Path $stage ($me.Path.Replace('/', '\'))
        $sOpts += "/resource:$fullF,$($me.Resource)"
    }
    & $csc @sOpts "/out:$setupStageOut" (Join-Path $repoRoot 'installer\Setup.cs')
    if ($LASTEXITCODE -ne 0) { throw 'WordTeX.Setup.exe 安装向导编译失败。' }

    # 5. Export dist artifacts + SHA256SUMS.txt
    $pkgSuffix = if ($Standalone) { '-Standalone' } else { '' }
    $finalSetupExe = Join-Path $dist "WordTeX-$version$pkgSuffix-Setup.exe"
    $finalZip = Join-Path $dist "WordTeX-$version$pkgSuffix-windows.zip"
    Copy-Item -LiteralPath $setupStageOut -Destination $finalSetupExe -Force
    if (Test-Path -LiteralPath $finalZip) { Remove-Item -LiteralPath $finalZip -Force }
    Compress-Archive -LiteralPath $stage -DestinationPath $finalZip -CompressionLevel Optimal -Force

    $sums = @($finalSetupExe, $finalZip) | ForEach-Object {
        (Get-FileHash -LiteralPath $_ -Algorithm SHA256).Hash.ToLowerInvariant() + '  ' + [IO.Path]::GetFileName($_)
    }
    [IO.File]::WriteAllLines((Join-Path $dist 'SHA256SUMS.txt'), $sums, [Text.Encoding]::ASCII)

    Write-Output $finalSetupExe
    Write-Output $finalZip
    Write-Output (Join-Path $dist 'SHA256SUMS.txt')
}
finally {
    if (Test-Path -LiteralPath $work) {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }
}
