@echo off
cd /d "%~dp0"

if exist ".venv\Scripts\activate.bat" (
    call ".venv\Scripts\activate.bat"
)

echo ============================================================
echo  Building Surface Temperature Test Automation v1.0.0 (.exe)
echo ============================================================
python -m pip install -r requirements.txt || goto :error
python -m pip install pyinstaller || goto :error
call "%~dp0prebuild.bat" --no-pause || goto :error

python -m PyInstaller --noconfirm --clean --onefile --noconsole ^
  --name "SurfaceTempAutomation_v1.0.0" ^
  --icon="%~dp0asset\temperature.ico" ^
  --add-data "%~dp0config\settings.json;config" ^
  --add-data "%~dp0asset\temperature.ico;asset" ^
  --distpath "%~dp0surface_temperature_test" ^
  --workpath "%~dp0surface_temperature_test\_temp\build" ^
  --specpath "%~dp0surface_temperature_test\_temp" ^
  main.py || goto :error

echo.
echo Selesai! Fail .exe berada di folder: surface_temperature_test\SurfaceTempAutomation_v1.0.0.exe
if exist "%~dp0surface_temperature_test\_temp" rmdir /s /q "%~dp0surface_temperature_test\_temp"
explorer "%~dp0surface_temperature_test"
pause
exit /b 0

:error
echo.
echo Build gagal. Semak ralat di atas.
pause
exit /b 1
