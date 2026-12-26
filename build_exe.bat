@echo off
chcp 65001 >nul
title Build Taqdeemi .exe
cd /d "%~dp0"
echo Installing build tools...
python -m pip install -r requirements.txt pyinstaller
if errorlevel 1 ( echo [X] pip failed & pause & exit /b )
echo Building Taqdeemi.exe ...
python -m PyInstaller --noconfirm --clean --onedir --name Taqdeemi ^
  --icon web\brand\app.ico --version-file version_info.txt ^
  --add-data "web;web" --add-data "dfbot\knowledge;dfbot\knowledge" ^
  --add-data "authorities.json;." --add-data "flow.yaml;." --add-data "flow_addon.yaml;." --add-data "flow_missing.yaml;." ^
  --collect-all playwright --hidden-import qrcode --hidden-import PIL.ImageQt ^
  app.py
if errorlevel 1 ( echo [X] Build failed & pause & exit /b )
echo.
echo Done: dist\Taqdeemi\Taqdeemi.exe
echo (Right-click the .exe ^> Properties ^> Details shows CompanyName and Copyright.)
pause
