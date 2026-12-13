@echo off
echo ============================================================
echo  Building Surface Temperature Test Automation v3.29 (.exe)
echo ============================================================
pip install -r requirements.txt
pip install pyinstaller

pyinstaller --noconfirm --clean --onefile --noconsole ^
  --name "SurfaceTempAutomation_v3.29" ^
  --add-data "config/settings.json;config" ^
  main.py

echo.
echo Selesai! Fail .exe berada di folder: dist\SurfaceTempAutomation_v3.29.exe
pause
