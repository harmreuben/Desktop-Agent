@echo off
title DeskAgent installer
echo Installing DeskAgent. Keep this window open until it says it is finished.
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1" %*
echo.
pause
