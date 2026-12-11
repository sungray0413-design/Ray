@echo off
chcp 65001 >nul
title Streamlit
cd /d "%~dp0"

rem ---- Python to use. Default: .venv next to this file; otherwise system python. ----
rem ---- If your venv is somewhere else, replace the next line with its full path, e.g. ----
rem ---- set "PY=D:\詠聰離職交接程式\python\yt_video_reports\.venv\Scripts\python.exe" ----
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" -c "import streamlit" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] streamlit is not installed for this Python:
    "%PY%" -c "import sys; print(sys.executable)"
    echo Install it with:  "%PY%" -m pip install streamlit
    echo.
    pause
    exit /b 1
)

echo Starting Streamlit... The browser will open automatically.
echo Close this window to stop the app.
echo.
"%PY%" -m streamlit run app.py

echo.
echo Streamlit stopped.
pause
