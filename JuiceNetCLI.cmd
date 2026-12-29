@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "PYTHONPATH=%~dp0src"
if not exist ".venv\Scripts\python.exe" goto systempython
".venv\Scripts\python.exe" -I -S -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 goto systempython
".venv\Scripts\python.exe" -P -m juicenetcli start %*
goto done
:systempython
python -I -S -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 goto pylauncher
python -P -m juicenetcli start %*
goto done
:pylauncher
py -3 -I -S -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 (
    echo JuiceNetCLI requires Python 3.11 or later.
    pause
    exit /b 1
)
py -3 -P -m juicenetcli start %*
:done
set "RESULT=%errorlevel%"
if not "%RESULT%"=="0" pause
exit /b %RESULT%
