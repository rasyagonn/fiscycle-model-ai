@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -c "import sys; sys.exit(sys.version_info[:2] != (3, 13))" >nul 2>&1
    if errorlevel 1 (
        py -3.13 -m venv .venv
        if errorlevel 1 goto fail
    ) else (
        python -m venv .venv
        if errorlevel 1 goto fail
    )
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto fail
if not defined FISCYCLE_WATER_V2_ARTIFACTS set "FISCYCLE_WATER_V2_ARTIFACTS=%CD%\artifacts\v2.1.0-optimized"
echo Buka http://127.0.0.1:8002/docs sesudah startup. Ctrl+C untuk berhenti.
".venv\Scripts\python.exe" -m uvicorn app.water_v2.api:app --host 127.0.0.1 --port 8002 --workers 1
if errorlevel 1 goto fail
exit /b 0
:fail
echo Startup gagal. Periksa Python 3.13, dependensi, folder artifacts, dan port 8002.
pause
exit /b 1
