@echo off
title Update DeskAgent
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\update.ps1"
