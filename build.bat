@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    where pymanager.exe >nul 2>nul
    if not errorlevel 1 (
        pymanager exec -V:3.12 -m venv .venv
    ) else (
        py -3.12 -m venv .venv
    )
    if errorlevel 1 goto :error
)

call ".venv\Scripts\activate.bat"
python -m pip install --upgrade pip
if errorlevel 1 goto :error
python -m pip install -r requirements.txt
if errorlevel 1 goto :error
python -m pytest -q -p no:cacheprovider --basetemp=.build-test-tmp-v21
if errorlevel 1 goto :error

rem Keep unrelated developer runtimes out of PyInstaller's DLL discovery.
set "PATH=%VIRTUAL_ENV%\Scripts;%SystemRoot%\System32;%SystemRoot%;%SystemRoot%\System32\Wbem"
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name DotaMMRTracker ^
  --collect-submodules dota2parser ^
  --exclude-module PySide6.QtWebEngineCore ^
  --exclude-module PySide6.QtWebEngineWidgets ^
  --exclude-module PySide6.QtWebEngineQuick ^
  main.py
if errorlevel 1 goto :error

echo.
echo Build complete: %CD%\dist\DotaMMRTracker.exe
exit /b 0

:error
echo.
echo Build failed with exit code %errorlevel%.
exit /b %errorlevel%
