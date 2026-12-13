@echo off
setlocal EnableExtensions DisableDelayedExpansion
if exist "%~dp0.runtime\python.exe" goto :portable
if not exist "%~dp0.venv\Scripts\python.exe" goto :missing
"%~dp0.venv\Scripts\python.exe" -I "%~dp0mdbm.py" %*
set "rc=%errorlevel%"
if not "%rc%"=="0" pause
exit /b %rc%
:portable
"%~dp0.runtime\python.exe" -I "%~dp0mdbm.py" %*
exit /b %errorlevel%
:missing
echo Run 1Setup.cmd first to create the environment and install dependencies.
pause
exit /b 1
