@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
powershell.exe -NoLogo -NoProfile -File ".\scripts\desktop.ps1" start
set "rc=%errorlevel%"
popd
if not "%rc%"=="0" pause
exit /b %rc%
