@echo off
setlocal
pushd "%~dp0..\AxisLab" || exit /b 1
"apps\business-api\.venv\Scripts\python.exe" -X utf8 -m scripts.agent_lab start
set "rc=%errorlevel%"
popd
if not "%rc%"=="0" pause
exit /b %rc%
