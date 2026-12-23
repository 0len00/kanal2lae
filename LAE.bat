@echo off
chcp 65001 >nul
cd /d "%~dp0"
python kanal2lae.py %*
echo.
pause
