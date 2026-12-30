@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
rem Keep this list in sync with src\juicenetcli. An empty __main__.py exits successfully.
for %%F in (
    __init__ __main__ alternative audit capture check checkpoint compare
    doctor drivers ensp_live ensp_query ensp_windows errors executor expectations interface_changes launch main model output
    parser planner port_status practice preflight preview query_report replay route_check route_status script_review session
    simulator ssh start suite sweep terminal topology translation trunk_check views
    vlan_check vlan_status
) do (
    if not exist "src\juicenetcli\%%F.py" goto incomplete
    for %%A in ("src\juicenetcli\%%F.py") do if "%%~zA"=="0" goto incomplete
)
rem A semicolon in the absolute folder name would split PYTHONPATH on Windows.
set "PYTHONPATH=src"
if not exist ".venv\Scripts\python.exe" goto systempython
".venv\Scripts\python.exe" -I -S -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 goto systempython
".venv\Scripts\python.exe" -P -m juicenetcli open %*
goto done
:systempython
python -I -S -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 goto pylauncher
python -P -m juicenetcli open %*
goto done
:pylauncher
py -3 -I -S -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if errorlevel 1 (
    echo JuiceNetCLI requires Python 3.11 or later.
    pause
    exit /b 1
)
py -3 -P -m juicenetcli open %*
:done
set "RESULT=%errorlevel%"
if not "%RESULT%"=="0" pause
exit /b %RESULT%
:incomplete
echo Missing JuiceNetCLI source files or empty modules. Extract the entire ZIP into a new folder.
pause
exit /b 1
