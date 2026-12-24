# Builds a self-contained Specialized Voice-Text Interpreter folder (no Python needed on the target PC) and zips it.
#
#   powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
#
# Run it from a SHORT folder path (e.g. C:\VoiceTextInterpreter); very long paths break Windows DLL loading.
# Needs: setup.ps1 to have finished (it creates .venv, models\ and llm\). Adds PyInstaller to .venv.
#   add -WithGpu to also pack the NVIDIA upgrade (gpu\ + models\large-v3-turbo, about +3.6 GB)
param([string]$Out, [switch]$WithGpu)

$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
if (-not $Out) { $Out = "$root\release" }
$python = "$root\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw 'Run setup.ps1 first.' }
& $python -m pip install --disable-pip-version-check -q pyinstaller==6.22.3
if ($LASTEXITCODE -ne 0) { throw 'Could not install PyInstaller' }
Set-Location $root
$work = Join-Path $env:TEMP 'voice_text_interpreter_build'
Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue

if (-not (Test-Path "$root\app.ico")) { & $python "$root\icons.py" "$root\app.ico" }
& $python -m PyInstaller --noconfirm --clean --onedir --windowed --name VoiceTextInterpreter --icon "$root\app.ico" `
  --distpath "$work\dist" --workpath "$work\work" --specpath "$work" `
  --collect-all faster_whisper --collect-all ctranslate2 --collect-all onnxruntime --collect-all av `
  --collect-all sounddevice --collect-all _sounddevice_data `
  --hidden-import pystray._win32 --hidden-import PIL.ImageDraw --hidden-import PIL.ImageTk `
  --paths "$root" "$root\dictate.py"
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }

$app = "$work\dist\VoiceTextInterpreter"
# data that lives next to the exe
New-Item -ItemType Directory -Force "$app\models" | Out-Null
Get-ChildItem "$root\models" -Directory | Where-Object { $WithGpu -or $_.Name -ne 'large-v3-turbo' } |
  ForEach-Object { Copy-Item $_.FullName "$app\models\$($_.Name)" -Recurse }
if (Test-Path "$root\llm") { Copy-Item "$root\llm" "$app\llm" -Recurse }
Copy-Item "$root\packs" "$app\packs" -Recurse
if ($WithGpu -and (Test-Path "$root\gpu")) { Copy-Item "$root\gpu" "$app\gpu" -Recurse }  # optional NVIDIA runtime
foreach ($f in 'vocab.txt','replacements.txt','README.md','NOTICE.txt','LICENSE','app.ico') {
  if (Test-Path "$root\$f") { Copy-Item "$root\$f" "$app\$f" }
}

New-Item -ItemType Directory -Force $Out | Out-Null
$zip = Join-Path $Out 'VoiceTextInterpreter-win64.zip'
Remove-Item $zip -ErrorAction SilentlyContinue
& $python -c "import shutil,sys; shutil.make_archive(sys.argv[1], 'zip', sys.argv[2])" ($zip -replace '\.zip$','') "$work\dist"
Write-Host "Built: $zip"
Write-Host "Folder: $app"
