@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if %errorlevel%==0 (
  py -3 status_service.py %*
  exit /b %errorlevel%
)
where python >nul 2>&1
if %errorlevel%==0 (
  python status_service.py %*
  exit /b %errorlevel%
)
echo Python 3 was not found. Install it from https://www.python.org/downloads/windows/
pause
exit /b 1
