@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
if exist "%ROOT%WordTeX.Setup.exe" (
    start "" "%ROOT%WordTeX.Setup.exe"
    exit /b 0
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%ROOT%scripts\install.ps1" %*
if errorlevel 1 (
    if "%~1"=="" pause
    exit /b 1
)
