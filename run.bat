@echo off
title QueueStorm Investigator Runner
echo ===================================================
echo   QueueStorm Investigator
echo ===================================================
echo.

:: Check if virtual environment exists
if not exist venv (
    echo [ERROR] Virtual environment 'venv' folder not found.
    echo Please run 'python -m venv venv' to create it.
    echo.
    pause
    exit /b 1
)

:: Check/Install dependencies
echo [1/3] Checking and installing dependencies...
call .\venv\Scripts\pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo [ERROR] Failed to install dependencies.
    pause
    exit /b %errorlevel%
)
echo.

:: Open browser
echo [2/3] Opening browser at http://127.0.0.1:8000/
start http://127.0.0.1:8000/
echo.

:: Start server
echo [3/3] Starting Uvicorn server on port 8000...
call .\venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
if %errorlevel% neq 0 (
    echo [ERROR] Server terminated with an error.
    pause
    exit /b %errorlevel%
)
