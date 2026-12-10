@echo off
rem Catbot on the Zoobotz Discord server (zoo mode: no tools, no personal memory).
rem Settings are the ZOO_* / DISCORD_BOT_TOKEN lines in .env. Log: catbot_discord.log
cd /d "%~dp0"
venv\Scripts\python.exe catbot_discord.py %*
