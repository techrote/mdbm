@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || goto :directory_fail
where py >nul 2>nul
if errorlevel 1 (
  python -I -c "import sys; assert sys.version_info >= (3,11), 'Python 3.11 or newer is required'" || goto :fail
  python -I -m venv .venv || goto :fail
) else (
  py -3 -I -c "import sys; assert sys.version_info >= (3,11), 'Python 3.11 or newer is required'" || goto :fail
  py -3 -I -m venv .venv || goto :fail
)
set "PIP_TARGET="
set "PIP_PREFIX="
set "PIP_USER="
".venv\Scripts\python.exe" -I -m pip --disable-pip-version-check install -r requirements.txt || goto :fail
".venv\Scripts\python.exe" -I -c "import prompt_toolkit, markdown_it, mdit_py_plugins, pygments, wcwidth, send2trash, regex" || goto :fail
echo Setup complete. Open 0Start.cmd to launch MDBM.
pause
popd
exit /b 0
:fail
echo Setup failed. Check the messages above; no dependencies were bundled.
pause
popd
exit /b 1
:directory_fail
echo Setup failed. The MDBM folder could not be opened.
pause
exit /b 1
