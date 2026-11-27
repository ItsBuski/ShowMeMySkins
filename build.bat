@echo off
rem Genera dist\ShowMeMySkins\ShowMeMySkins.exe y dist\ShowMeMySkins-<version>-win64.zip
rem La version se lee de APP_VERSION en overlay.py.
cd /d "%~dp0"
for /f tokens^=2^ delims^=^" %%v in ('findstr /b /c:"APP_VERSION = " overlay.py') do set VER=%%v
if "%VER%"=="" (echo No se pudo leer APP_VERSION & exit /b 1)
".venv\Scripts\pyinstaller.exe" overlay.py --noconfirm --clean --windowed --onedir ^
  --name ShowMeMySkins --icon icon.ico --version-file version_info.txt ^
  --exclude-module tkinter --exclude-module PySide6.QtWebEngineCore ^
  --exclude-module PySide6.QtQml --exclude-module PySide6.QtQuick ^
  --exclude-module PySide6.QtMultimedia --exclude-module PySide6.Qt3DCore
if errorlevel 1 exit /b 1
copy /y LEEME.txt dist\ShowMeMySkins\ >nul
rem Zip con rutas estandar (/), que es lo que espera el actualizador
".venv\Scripts\python.exe" -c "import shutil;shutil.make_archive('dist/ShowMeMySkins-%VER%-win64','zip','dist','ShowMeMySkins')"
if errorlevel 1 exit /b 1
echo Listo: dist\ShowMeMySkins-%VER%-win64.zip
