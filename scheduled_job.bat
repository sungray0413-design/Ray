@echo off
rem ============================================================
rem  Scheduled job for Windows Task Scheduler (run daily).
rem   1. competitor_snapshot.py --month-end : snapshot only on
rem      the last day of month (catch-up on day 1-7 if missed)
rem   2. backup_db.py --if-changed : back up data\competitor.db
rem      only when it changed since the last backup
rem  Output is appended to logs\scheduled.log
rem  No "pause" here: a scheduled task must never wait for input.
rem ============================================================
chcp 65001 >nul
cd /d "%~dp0"

rem Python prints Chinese/emoji; force UTF-8 so redirected output never crashes.
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

set "PY=%~dp0venv\Scripts\python.exe"
if not exist "logs" mkdir "logs"
set "LOG=%~dp0logs\scheduled.log"

if not exist "%PY%" (
    echo [%date% %time%] [ERROR] venv not found: "%PY%" >> "%LOG%"
    exit /b 1
)

echo. >> "%LOG%"
echo ===== [%date% %time%] scheduled job start ===== >> "%LOG%"

"%PY%" competitor_snapshot.py --month-end >> "%LOG%" 2>&1
set "SNAP_RC=%errorlevel%"

rem Back up even if the snapshot failed: it only copies when the database changed.
"%PY%" backup_db.py --if-changed >> "%LOG%" 2>&1
set "BACKUP_RC=%errorlevel%"

echo ===== [%date% %time%] end (snapshot=%SNAP_RC% backup=%BACKUP_RC%) ===== >> "%LOG%"

if not "%SNAP_RC%"=="0" exit /b 1
if not "%BACKUP_RC%"=="0" exit /b 1
exit /b 0
