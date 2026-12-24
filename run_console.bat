@echo off
rem Same app, but with a visible console so you can watch what it does.
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo Run setup first:  powershell -ExecutionPolicy Bypass -File setup.ps1
  pause
  exit /b 1
)
"%~dp0.venv\Scripts\python.exe" "%~dp0dictate.py"
pause
