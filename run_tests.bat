@echo off
cd /d "%~dp0"
pytest test_server.py -v --tb=short
pause