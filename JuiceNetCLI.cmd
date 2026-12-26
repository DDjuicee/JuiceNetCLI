@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONPATH=%~dp0src"
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
echo.
echo   JuiceNetCLI  /  Different Vendors. One Language.
echo.
echo   [1]  Cisco IOS commands on Huawei VRP
echo   [2]  Huawei VRP commands on Cisco IOS
echo   [3]  Trunk VLAN lab - Cisco IOS on Huawei VRP
echo   [4]  Exit
echo.
choice /c 1234 /n /m "  Simulation  [1-4]  "
if errorlevel 4 exit /b 0
if errorlevel 3 goto trunk
if errorlevel 2 goto cisco
"%PY%" -m juicenetcli simulate --vendor huawei --syntax cisco
goto done
:cisco
"%PY%" -m juicenetcli simulate --vendor cisco --syntax huawei
goto done
:trunk
"%PY%" -m juicenetcli simulate --vendor huawei --syntax cisco --trunk
:done
if errorlevel 1 pause
endlocal
