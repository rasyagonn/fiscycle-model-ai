@echo off
setlocal
cd /d "%~dp0"
if not defined FISCYCLE_V3_INGEST_TOKEN (
    echo Set FISCYCLE_V3_INGEST_TOKEN in this terminal before running the V3 service.
    exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
    python -c "import sys; sys.exit(sys.version_info[:2] != (3, 13))" >nul 2>&1
    if errorlevel 1 (
        py -3.13 -m venv .venv
        if errorlevel 1 exit /b 1
    ) else (
        python -m venv .venv
        if errorlevel 1 exit /b 1
    )
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 exit /b 1
if not defined FISCYCLE_V3_ARTIFACTS set "FISCYCLE_V3_ARTIFACTS=%CD%\artifacts\v3.0.0-shadow"
".venv\Scripts\python.exe" -m uvicorn app.water_v3.api:app --host 127.0.0.1 --port 8003 --workers 1 --no-proxy-headers
