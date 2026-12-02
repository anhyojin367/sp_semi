@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PY=.local_validation\deploy_314\venv\Scripts\python.exe"
if not exist "%PY%" set "PY=.venv\Scripts\python.exe"
"%PY%" -X utf8 scripts\run_elice_validation.py
set "rc=%errorlevel%"
pause
exit /b %rc%
