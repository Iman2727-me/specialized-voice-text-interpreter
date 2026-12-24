# One-time setup: a private Python environment in .venv plus the local models. Nothing is installed system-wide.
#
#   powershell -ExecutionPolicy Bypass -File setup.ps1 [-SpeechOnly]
#
# Needs 64-bit Python 3.12 or newer (tested on 3.12 and 3.14) from python.org.
param([switch]$SpeechOnly)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

if (-not (Test-Path '.venv\Scripts\python.exe')) {
  if (-not (Get-Command python -ErrorAction SilentlyContinue)) { throw 'Python was not found. Install 64-bit Python 3.12+ from https://www.python.org/downloads/ and tick "Add to PATH".' }
  python -c "import sys, struct; sys.exit(0 if sys.version_info >= (3, 12) and struct.calcsize('P') == 8 else 1)"
  if ($LASTEXITCODE -ne 0) { throw 'This needs 64-bit Python 3.12 or newer. Check with: python --version' }
  Write-Host 'Creating .venv ...'
  python -m venv .venv
  if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python environment' }
}
Write-Host 'Installing Python packages ...'
& .venv\Scripts\python.exe -m pip install --disable-pip-version-check -q -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }

& "$PSScriptRoot\scripts\get_models.ps1" -SpeechOnly:$SpeechOnly
Write-Host ''
Write-Host 'Setup finished. Start the app with run.bat'
