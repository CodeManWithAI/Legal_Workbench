@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
powershell.exe -NoLogo -NoProfile -STA -File ".\scripts\demo-accounts.ps1"
set "rc=%errorlevel%"
popd
if not "%rc%"=="0" pause
exit /b %rc%
