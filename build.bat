@echo off
rem Genera dist\ShowMeMySkins\ShowMeMySkins.exe y dist\ShowMeMySkins-1.2.1-win64.zip
cd /d "%~dp0"
".venv\Scripts\pyinstaller.exe" overlay.py --noconfirm --clean --windowed --onedir ^
  --name ShowMeMySkins --icon icon.ico --version-file version_info.txt ^
  --exclude-module tkinter --exclude-module PySide6.QtWebEngineCore ^
  --exclude-module PySide6.QtQml --exclude-module PySide6.QtQuick ^
  --exclude-module PySide6.QtMultimedia --exclude-module PySide6.Qt3DCore
if errorlevel 1 exit /b 1
copy /y LEEME.txt dist\ShowMeMySkins\ >nul
powershell -NoProfile -Command "Compress-Archive -Path dist\ShowMeMySkins -DestinationPath dist\ShowMeMySkins-1.2.1-win64.zip -Force"
echo Listo: dist\ShowMeMySkins-1.2.1-win64.zip
