@echo off
cd /d "%~dp0charge_system"
python start.py
if errorlevel 1 pause
