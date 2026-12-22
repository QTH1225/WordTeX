# Build the trimmed Python runtime that is bundled into the release (used by CI and locally).
# Every download is pinned by SHA-256, so a mirror can be used safely:
#   -PythonBaseUrl https://mirrors.huaweicloud.com/python -IndexUrl https://pypi.tuna.tsinghua.edu.cn/simple
[CmdletBinding()]
param(
    [string]$OutputDir,
    [string]$PythonBaseUrl = 'https://www.python.org/ftp/python',
    [string]$IndexUrl = 'https://pypi.org/simple',
    [string]$PipWheelUrl = 'https://files.pythonhosted.org/packages/44/3c/d717024885424591d5376220b5e836c2d5293ce2011523c9de23ff7bf068/pip-25.3-py3-none-any.whl',
    [switch]$SkipTrim
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$pyVer = '3.12.10'
$pySha = '4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3'
$pipSha = '9655943313a94722b7774661c21049070f6bbb0a1516bf02f7c8d5d9201514cd'

$repoRoot = Split-Path -Parent $PSScriptRoot
# For Sha256Hex: Get-FileHash may be missing when this is started from PowerShell 7
Add-Type -TypeDefinition ([IO.File]::ReadAllText((Join-Path $repoRoot 'installer\InstallFiles.cs'))) `
    -ReferencedAssemblies 'System.Core', 'System.Web.Extensions'
if (-not $OutputDir) { $OutputDir = Join-Path $repoRoot 'runtime' }
$rtDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDir)
if (Test-Path -LiteralPath $rtDir) {
    throw "输出目录已存在，请先删除它或换一个目录，以免混入旧文件：$rtDir"
}

function Get-PinnedFile {
    param([string]$Url, [string]$Path, [string]$Sha256)
    Write-Host "下载 $Url"
    Invoke-WebRequest -Uri $Url -OutFile $Path -UseBasicParsing
    $actual = [WordTeXSetup.InstallFiles]::Sha256Hex($Path)
    if ($actual -ne $Sha256) { throw "SHA-256 不匹配：$Url（期望 $Sha256，实际 $actual）" }
}

$tmpDir = Join-Path ([IO.Path]::GetTempPath()) ('wtx-runtime-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmpDir | Out-Null
try {
    $embedZip = Join-Path $tmpDir 'python-embed.zip'
    Get-PinnedFile "$PythonBaseUrl/$pyVer/python-$pyVer-embed-amd64.zip" $embedZip $pySha
    Expand-Archive -LiteralPath $embedZip -DestinationPath $rtDir

    # Enable site-packages in the embeddable Python ._pth file
    $pth = Join-Path $rtDir 'python312._pth'
    $pthText = [IO.File]::ReadAllText($pth) -replace '(?m)^#\s*import site\s*$', 'import site'
    [IO.File]::WriteAllText($pth, $pthText.TrimEnd() + "`r`nLib\site-packages`r`n", (New-Object Text.UTF8Encoding($false)))

    # pip runs straight from its pinned wheel and is never installed into the runtime
    $python = Join-Path $rtDir 'python.exe'
    $pipWheel = Join-Path $tmpDir 'pip-25.3-py3-none-any.whl'
    Get-PinnedFile $PipWheelUrl $pipWheel $pipSha
    & $python "$pipWheel/pip" install --isolated --disable-pip-version-check --no-warn-script-location --no-cache-dir --no-compile `
        --only-binary :all: --require-hashes --index-url $IndexUrl -r (Join-Path $repoRoot 'requirements-release.txt')
    if ($LASTEXITCODE -ne 0) { throw '安装锁定依赖失败。' }
}
finally {
    Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
}

function Remove-FromRuntime {
    param([string]$Base, [string[]]$Patterns)
    foreach ($pattern in $Patterns) {
        $hits = @(Get-Item -Path (Join-Path $Base $pattern) -Force -ErrorAction SilentlyContinue)
        # A pattern without a match means the package layout changed and the list needs a review
        if ($hits.Count -eq 0) { throw "裁剪规则没有匹配到文件，请核对依赖版本：$pattern" }
        $hits | Remove-Item -Recurse -Force
    }
}

if (-not $SkipTrim) {
    $sp = Join-Path $rtDir 'Lib\site-packages'
    $qtBin = Join-Path $sp 'PyQt5\Qt5\bin'

    # WordTeX imports QtCore, QtGui, QtWidgets and QtNetwork only. Kept on purpose although not imported:
    # Svg / Xml / DBus / PrintSupport / WinExtras (image and platform plugins), OpenSSL, and the VC runtime.
    Remove-FromRuntime (Join-Path $sp 'PyQt5') @(
        'bindings', 'uic', 'Qt5\qml', 'Qt5\qsci', 'Qt5\translations',
        'QtBluetooth.*', 'QtDesigner.*', 'QtHelp.*', 'QtLocation.*', 'QtMultimedia*', 'QtNfc.*', 'QtPositioning.*',
        'QtQml.*', 'QtQuick*', 'QtRemoteObjects.*', 'QtSensors.*', 'QtSerialPort.*', 'QtSql.*', 'QtTest.*',
        'QtTextToSpeech.*', 'QtWebChannel.*', 'QtWebSockets.*', 'QtXmlPatterns.*', '_QOpenGLFunctions*', 'QtOpenGL.*'
    )
    Remove-FromRuntime $qtBin @(
        'Qt5Bluetooth.dll', 'Qt5Designer.dll', 'Qt5Help.dll', 'Qt5Location.dll', 'Qt5Multimedia*.dll', 'Qt5Nfc.dll',
        'Qt5Positioning*.dll', 'Qt5Qml*.dll', 'Qt5Quick*.dll', 'Qt5RemoteObjects.dll', 'Qt5Sensors.dll',
        'Qt5SerialPort.dll', 'Qt5Sql.dll', 'Qt5Test.dll', 'Qt5TextToSpeech.dll', 'Qt5WebChannel.dll',
        'Qt5WebSockets.dll', 'Qt5WebView.dll', 'Qt5XmlPatterns.dll', 'Qt5OpenGL.dll',
        # OpenGL back ends: Qt loads them on demand when a GL context is created. WordTeX paints QWidgets
        # with the raster engine, and smoke_runtime.py fails if any of them gets loaded.
        'opengl32sw.dll', 'libEGL.dll', 'libGLESv2.dll', 'd3dcompiler_47.dll'
    )
    # Plugins of the modules removed above (they could not load any more) and of Qt modules never shipped
    Remove-FromRuntime (Join-Path $sp 'PyQt5\Qt5\plugins') @(
        'assetimporters', 'audio', 'geometryloaders', 'geoservices', 'mediaservice', 'playlistformats', 'position',
        'renderers', 'sceneparsers', 'sensorgestures', 'sensors', 'sqldrivers', 'texttospeech', 'webview'
    )
    # pywin32: the Pythonwin IDE, help file, and COM extensions other than propsys (taskbar icon) and shell
    Remove-FromRuntime $sp @('PyWin32.chm', 'pythonwin', 'adodbapi', 'isapi', 'win32com\demos', 'win32com\test', 'win32com\HTML')
    Get-ChildItem -LiteralPath (Join-Path $sp 'win32comext') -Directory |
        Where-Object { $_.Name -notin 'propsys', 'shell' } | Remove-Item -Recurse -Force

    $scripts = Join-Path $rtDir 'Scripts'
    if (Test-Path -LiteralPath $scripts) { Remove-Item -LiteralPath $scripts -Recurse -Force }
    # NOTE: never combine -LiteralPath with -Include in PowerShell 5.1 (it matches ALL files)
    Get-ChildItem -LiteralPath $rtDir -Recurse -File |
        Where-Object { $_.Extension -in '.pdb', '.pyi' } | Remove-Item -Force
}

$env:PYTHONDONTWRITEBYTECODE = '1'
& $python (Join-Path $PSScriptRoot 'smoke_runtime.py')
if ($LASTEXITCODE -ne 0) { throw '运行时冒烟检查失败。' }

$sizeMb = [Math]::Round(((Get-ChildItem -LiteralPath $rtDir -Recurse -File | Measure-Object -Property Length -Sum).Sum / 1MB), 1)
Write-Host "运行时已就绪：$rtDir（$sizeMb MB）"
