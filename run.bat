@echo off
rem Starts the app in the background (tray icon). Output goes to dictate.log.
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
  echo Run setup first:  powershell -ExecutionPolicy Bypass -File setup.ps1
  pause
  exit /b 1
)
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0dictate.py"
