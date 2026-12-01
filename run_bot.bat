@echo off
title MeetBot - Personal Job Hunter
cd /d "%~dp0"
echo ========================================================
echo   Starting MeetBot (Personal Job Hunter Agent)
echo ========================================================
echo.
python main.py
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo Bot stopped with an error code %ERRORLEVEL%.
    pause
)
