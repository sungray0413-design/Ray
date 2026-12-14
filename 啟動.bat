@echo off
chcp 65001 >nul
title Streamlit
cd /d "%~dp0"

rem ---- 使用這個資料夾裡的虛擬環境 venv ----
set "PY=%~dp0venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [ERROR] 找不到虛擬環境：%PY%
    echo 請在這個資料夾執行：
    echo   py -3.12 -m venv venv
    echo   venv\Scripts\python.exe -m pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)

"%PY%" -c "import streamlit" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] 這個環境還沒安裝套件，請執行：
    echo   venv\Scripts\python.exe -m pip install -r requirements.txt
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