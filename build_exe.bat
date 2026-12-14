@echo off
cd /d "%~dp0"

if exist ".venv\Scripts\activate.bat" (
    call ".venv\Scripts\activate.bat"
)

echo ============================================================
echo  Building Surface Temperature Test Automation v3.29 (.exe)
echo ============================================================
python -m pip install -r requirements.txt || goto :error
python -m pip install pyinstaller || goto :error
call "%~dp0prebuild.bat" --no-pause || goto :error

python -m PyInstaller --noconfirm --clean --onefile --noconsole ^
  --name "SurfaceTempAutomation_v3.29" ^
  --add-data "config/settings.json;config" ^
  --distpath "%~dp0release" ^
  --workpath "%~dp0release\_temp\build" ^
  --specpath "%~dp0release\_temp" ^
  main.py || goto :error

echo.
echo Selesai! Fail .exe berada di folder: release\SurfaceTempAutomation_v3.29.exe
if exist "%~dp0release\_temp" rmdir /s /q "%~dp0release\_temp"
explorer "%~dp0release"
pause
exit /b 0

:error
echo.
echo Build gagal. Semak ralat di atas.
pause
exit /b 1
