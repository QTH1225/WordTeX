@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
if exist "%ROOT%WordTeX.exe" (
    start "" "%ROOT%WordTeX.exe"
    exit /b 0
)
where pythonw.exe >nul 2>nul
if %ERRORLEVEL% EQU 0 (
    start "" pythonw.exe "%ROOT%WordTeX.pyw"
    exit /b 0
)
start "" python.exe "%ROOT%WordTeX.pyw"
