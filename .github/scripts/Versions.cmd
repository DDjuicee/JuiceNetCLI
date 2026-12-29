@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
if not exist versions.py goto incomplete
if not exist versions.json goto incomplete
if not exist ".venv\Scripts\python.exe" goto systempython
".venv\Scripts\python.exe" -I -S -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 goto systempython
".venv\Scripts\python.exe" -I -B -S -X utf8 versions.py
goto done
:systempython
python -I -S -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 goto pylauncher
python -I -B -S -X utf8 versions.py
goto done
:pylauncher
py -3 -I -S -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 (
    echo JuiceNetCLI requires Python 3.11 or later.
    pause
    exit /b 1
)
py -3 -I -B -S -X utf8 versions.py
:done
set "RESULT=%errorlevel%"
if not "%RESULT%"=="0" pause
exit /b %RESULT%
:incomplete
echo Missing history files. Extract the complete history ZIP into a new folder.
pause
exit /b 1
