@echo off
rem Fully stop Catbot — server, voice ears, and the desktop pet.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop_catbot.ps1"
