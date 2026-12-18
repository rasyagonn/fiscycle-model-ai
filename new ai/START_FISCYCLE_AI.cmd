@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -c "import sys; sys.exit(sys.version_info[:2] != (3,13))" >nul 2>&1
    if errorlevel 1 (
        py -3.13 -m venv .venv || goto missing_python
    ) else (
        python -m venv .venv || goto failed
    )
)
".venv\Scripts\python.exe" -c "import sys; sys.exit(sys.version_info[:2] != (3,13))" || goto missing_python
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt || goto failed
".venv\Scripts\python.exe" tools\launch_final.py || goto failed
exit /b 0
:missing_python
echo Python 3.13 perlu tersedia. Periksa instalasi Python dan virtual environment .venv.
pause
exit /b 1
:failed
echo Startup gagal. Periksa pesan di atas, sambungan saat instalasi, model di artifacts, dan port 8003.
pause
exit /b 1
