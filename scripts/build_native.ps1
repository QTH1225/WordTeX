# Compile the C# launcher and installer. The version comes from wordtex/__init__.py only.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Launcher', 'Setup')][string]$Kind,
    [Parameter(Mandatory)][string]$OutFile,
    [string[]]$Resource = @()
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot

$initText = [IO.File]::ReadAllText((Join-Path $repoRoot 'wordtex\__init__.py'))
if ($initText -notmatch '__version__\s*=\s*"((\d+)\.(\d+)\.(\d+)[^"]*)"') {
    throw '无法从 wordtex/__init__.py 解析版本号。'
}
$version = $Matches[1]
$numeric = "$($Matches[2]).$($Matches[3]).$($Matches[4]).0"

$csc = @('Framework64', 'Framework') |
    ForEach-Object { Join-Path $env:WINDIR "Microsoft.NET\$_\v4.0.30319\csc.exe" } |
    Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $csc) { throw '未检测到 Windows .NET Framework 4.8 C# 编译器 (csc.exe)。' }

if ($Kind -eq 'Launcher') {
    $sources = @('Launcher.cs')
    $manifestName = 'launcher.manifest'
    $refs = @('System.Windows.Forms.dll', 'System.Web.Extensions.dll')
} else {
    $sources = @('Setup.cs', 'InstallFiles.cs')
    $manifestName = 'setup.manifest'
    $refs = @('System.Windows.Forms.dll', 'System.Drawing.dll', 'System.Web.Extensions.dll',
              'System.IO.Compression.dll', 'System.IO.Compression.FileSystem.dll')
}

$tmp = Join-Path ([IO.Path]::GetTempPath()) ('wtx-build-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
    $utf8 = New-Object Text.UTF8Encoding($false)
    $verCs = Join-Path $tmp 'Version.cs'
    [IO.File]::WriteAllText($verCs, @"
[assembly: System.Reflection.AssemblyVersion("$numeric")]
[assembly: System.Reflection.AssemblyFileVersion("$numeric")]
[assembly: System.Reflection.AssemblyInformationalVersion("$version")]
"@, $utf8)
    $manifest = Join-Path $tmp $manifestName
    $manifestText = [IO.File]::ReadAllText((Join-Path $repoRoot "installer\$manifestName"))
    [IO.File]::WriteAllText($manifest, $manifestText.Replace('version="0.0.0.0"', "version=`"$numeric`""), $utf8)

    $opts = @('/nologo', '/codepage:65001', '/optimize+', '/target:winexe', "/out:$OutFile", "/win32manifest:$manifest",
              ('/win32icon:' + (Join-Path $repoRoot 'docs\assets\wordtex-logo.ico')))
    $opts += $refs | ForEach-Object { "/reference:$_" }
    $opts += $Resource | ForEach-Object { "/resource:$_" }
    $opts += $sources | ForEach-Object { Join-Path $repoRoot "installer\$_" }
    & $csc @opts $verCs
    if ($LASTEXITCODE -ne 0) { throw "$Kind 编译失败。" }
}
finally {
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
