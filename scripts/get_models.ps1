# Downloads the large files that aren't stored in git (one time, ~1.3 GB), then the app runs fully offline.
#
#   powershell -ExecutionPolicy Bypass -File scripts\get_models.ps1 [-SpeechOnly]
#
#   models\small.en\              Whisper small.en for CTranslate2  (Systran/faster-whisper-small.en, MIT)
#   models\llm\llama-3.2-1b.gguf  Llama 3.2 1B Instruct Q4_K_M      (bartowski/Llama-3.2-1B-Instruct-GGUF, Llama 3.2 Community License)
#   llm\                          llama.cpp b11774 Windows CPU build (ggml-org/llama.cpp, MIT); only llama-server + its DLLs are kept
#
# -SpeechOnly skips the optional text-cleanup model (~0.5 GB instead of ~1.3 GB). The app then uses its rules only.
# Every source is pinned to an exact version, and the large files are checked against a SHA-256.
# Safe to run again: finished files are kept, and an interrupted download is never mistaken for a finished one.
param([switch]$SpeechOnly)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)
. "$PSScriptRoot\download.ps1"

# 1) speech recognition
$whisper = 'models\small.en'
New-Item -ItemType Directory -Force $whisper | Out-Null
$repo = 'https://huggingface.co/Systran/faster-whisper-small.en/resolve/d1d751a5f8271d482d14ca55d9e2deeebbae577f'
foreach ($f in 'config.json', 'tokenizer.json', 'vocabulary.txt') { Get-Pinned "$repo/$f" "$whisper\$f" }
Get-Pinned "$repo/model.bin" "$whisper\model.bin" '62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a'

if ($SpeechOnly) { Write-Host 'Done (speech only).'; exit 0 }

# 2) text cleanup model
New-Item -ItemType Directory -Force 'models\llm', 'llm' | Out-Null
$repo = 'https://huggingface.co/bartowski/Llama-3.2-1B-Instruct-GGUF/resolve/067b946cf014b7c697f3654f621d577a3e3afd1c'
Get-Pinned "$repo/Llama-3.2-1B-Instruct-Q4_K_M.gguf" 'models\llm\llama-3.2-1b.gguf' '6f85a640a97cf2bf5b8e764087b1e83da0fdb51d7c9fab7d0fece9385611df83'

# 3) llama.cpp runtime
if (-not (Test-Path 'llm\llama-server.exe')) {
  $zip = Join-Path $env:TEMP "llama-b11774-$PID.zip"
  Get-Pinned 'https://github.com/ggml-org/llama.cpp/releases/download/b11774/llama-b11774-bin-win-cpu-x64.zip' $zip 'f189f1f16c95b89faa7a6d81a3bf7962d6cee1f25666cd9d8b4c04fe81385e8b'
  Expand-Archive $zip -DestinationPath 'llm' -Force
  Remove-Item $zip
  Get-ChildItem 'llm\*.exe' | Where-Object Name -ne 'llama-server.exe' | Remove-Item
  Get-ChildItem 'llm\*-impl.dll' | Where-Object Name -ne 'llama-server-impl.dll' | Remove-Item
}
Write-Host 'Done. Everything needed is in models\ and llm\.'
