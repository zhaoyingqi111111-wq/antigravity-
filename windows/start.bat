@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if not errorlevel 1 goto use_py
where python >nul 2>&1
if not errorlevel 1 goto use_python
echo Python 3 was not found. Install it from https://www.python.org/downloads/windows/
pause
exit /b 1

:use_py
py -3 status_service.py %*
exit /b %errorlevel%

:use_python
python status_service.py %*
exit /b %errorlevel%
