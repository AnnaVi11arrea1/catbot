@echo off
title Catbot Server
cd /d "%~dp0"

rem Clear any stale/orphaned Catbot instance first, so nothing piles up
echo Clearing any previous Catbot instance...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop_catbot.ps1"

echo Starting Catbot server...
rem voice ears + transparent 3D Cyber-Feline pet (Electron)
rem fallbacks: catbot_pet3d.py (porthole) / catbot_pet.py (classic 2D)
start "" /b venv\Scripts\pythonw.exe catbot_ears.py
start "" /b pet-electron\node_modules\electron\dist\electron.exe pet-electron
venv\Scripts\python.exe server.py
