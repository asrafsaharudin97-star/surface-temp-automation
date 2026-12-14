@echo off
setlocal
cd /d "%~dp0"

set "NO_PAUSE=0"
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"

if exist ".venv\Scripts\activate.bat" (
    call ".venv\Scripts\activate.bat"
)

echo ============================================================
echo  Pre-Build Quality Gate - Surface Temp Automation v1.0.0
echo ============================================================

echo [1/5] Checking Python version and required packages...
python --version || goto :fail
python -c "import PyInstaller, tkinter, pyvisa, numpy, matplotlib" || goto :fail

echo [2/5] Checking running process, main.py, asset, and config\settings.json...
tasklist /FI "IMAGENAME eq SurfaceTempAutomation_v1.0.0.exe" | find /I "SurfaceTempAutomation_v1.0.0.exe" >nul
if not errorlevel 1 (
    echo ERROR: SurfaceTempAutomation_v1.0.0.exe is currently running. Close it before building.
    goto :fail
)
if not exist "main.py" (
    echo ERROR: main.py not found.
    goto :fail
)
if not exist "asset\temperature.ico" (
    echo ERROR: asset\temperature.ico not found.
    goto :fail
)
python -c "import json, pathlib; json.loads(pathlib.Path('config/settings.json').read_text(encoding='utf-8'))" || goto :fail

echo [3/5] Compiling source Python modules...
python -m compileall -q main.py core drivers ui config reporting || goto :fail

echo [4/5] Running headless GUI startup smoke test...
python -c "import tkinter as tk; from ui.dashboard import SurfaceTempDashboardApp; root = tk.Tk(); root.withdraw(); app = SurfaceTempDashboardApp(root); root.update(); root.destroy()" || goto :fail

echo [5/5] Running unit test suite...
python -m unittest discover -s tests -v || goto :fail

echo.
echo [PASS] All pre-build checks succeeded.
if "%NO_PAUSE%"=="0" pause
exit /b 0

:fail
echo.
echo [FAIL] Pre-build check failed.
if "%NO_PAUSE%"=="0" pause
exit /b 1
