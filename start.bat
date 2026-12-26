@echo off
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
title Taqdeemi
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo.
  echo [X] Python is not installed or not on PATH.
  echo     Install it from python.org and tick "Add Python to PATH".
  echo.
  pause
  exit /b
)

if not exist ".installed_v2" (
  echo Installing required libraries - please wait...
  python -m pip install -r requirements.txt
  if errorlevel 1 ( echo [X] Library install failed. & pause & exit /b )
  python -m playwright install chromium
  if errorlevel 1 ( echo [X] Browser install failed. & pause & exit /b )
  echo done> .installed_v2
)

set "TESS=0"
where tesseract >nul 2>nul && set "TESS=1"
if exist "C:\Program Files\Tesseract-OCR\tesseract.exe" set "TESS=1"
if exist "%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe" set "TESS=1"
if "%TESS%"=="0" (
  echo.
  echo  Tesseract OCR is not installed - installing it now with winget...
  echo  If Windows asks for permission, click Yes.
  winget install -e --id UB-Mannheim.TesseractOCR --silent --accept-package-agreements --accept-source-agreements
  if errorlevel 1 (
    echo  [!] Automatic install failed. Install it manually from:
    echo      https://github.com/UB-Mannheim/tesseract/wiki
  )
)

echo.
echo  Opening the platform in your browser...
echo  Keep this window open while you use it. Close it to stop.
echo.
python app.py
pause
