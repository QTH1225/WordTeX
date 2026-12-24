@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
if exist "%ROOT%Uninstall.exe" (
    start "" "%ROOT%Uninstall.exe" --uninstall
    exit /b 0
)
if exist "%ROOT%WordTeX.Setup.exe" (
    start "" "%ROOT%WordTeX.Setup.exe" --uninstall
    exit /b 0
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%ROOT%scripts\install.ps1" -Uninstall %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" (
    if "%~1"=="" pause
    exit /b %CODE%
)
