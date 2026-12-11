@echo off
title DeskAgent PC checklist
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\pc_checklist.ps1"
