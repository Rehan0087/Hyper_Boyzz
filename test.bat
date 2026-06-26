@echo off
title QueueStorm Investigator Tester
echo ===================================================
echo   QueueStorm Investigator - Running Tests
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

:: Run Pytest
call .\venv\Scripts\python -m pytest tests/test_main.py -v --tb=short
if %errorlevel% neq 0 (
    echo.
    echo [FAIL] Some tests have failed.
    pause
    exit /b %errorlevel%
) else (
    echo.
    echo [SUCCESS] All tests passed!
    pause
)
