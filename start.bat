@echo off
cd /d "%~dp0"
echo Starting TaskManager...
start "" python server.py
timeout /t 2 /nobreak >nul
start "" http://127.0.0.1:5000
exit