# Optional upgrade for NVIDIA cards (~2.7 GB download, one time). Afterwards it all runs offline.
#
#   powershell -ExecutionPolicy Bypass -File scripts\get_gpu.ps1        (run setup.ps1 first)
#
#   gpu\                     cuBLAS 12.9 + cuDNN 9 runtime DLLs (NVIDIA, from PyPI: nvidia-cublas-cu12, nvidia-cudnn-cu12)
#   models\large-v3-turbo\   Whisper large-v3-turbo for CTranslate2 (dropbox-dash/faster-whisper-large-v3-turbo, MIT)
# The app uses these automatically when an NVIDIA GPU works, and falls back to small.en on the CPU otherwise.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)
. "$PSScriptRoot\download.ps1"
if (-not (Test-Path '.venv\Scripts\python.exe')) { throw 'Run setup.ps1 first.' }

# 1) NVIDIA runtime libraries: keep only the DLLs
$tmp = Join-Path $env:TEMP "voice_text_interpreter_gpu_$PID"
New-Item -ItemType Directory -Force $tmp, 'gpu', 'models\large-v3-turbo' | Out-Null
try {
  Write-Host 'Downloading NVIDIA cuBLAS + cuDNN (about 1.1 GB) ...'
  & .venv\Scripts\python.exe -m pip download --no-deps --disable-pip-version-check -q -d $tmp nvidia-cublas-cu12==12.9.2.10 nvidia-cudnn-cu12==9.27.0.42
  if ($LASTEXITCODE -ne 0) { throw 'pip download failed' }
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  $gpu = (Resolve-Path 'gpu').Path
  foreach ($whl in Get-ChildItem $tmp -Filter *.whl) {
    $zip = [IO.Compression.ZipFile]::OpenRead($whl.FullName)
    foreach ($e in $zip.Entries) {
      if ($e.FullName -match '^nvidia/(cublas|cudnn)/bin/[^/]+\.dll$' -and $e.Name -notmatch '^nvblas') {
        [IO.Compression.ZipFileExtensions]::ExtractToFile($e, (Join-Path $gpu $e.Name), $true)
      }
    }
    $zip.Dispose()
  }
} finally {
  Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
}

# 2) Whisper large-v3-turbo
$repo = 'https://huggingface.co/dropbox-dash/faster-whisper-large-v3-turbo/resolve/0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf'
$model = 'models\large-v3-turbo'
foreach ($f in 'config.json', 'preprocessor_config.json', 'tokenizer.json', 'vocabulary.json') { Get-Pinned "$repo/$f" "$model\$f" }
Get-Pinned "$repo/model.bin" "$model\model.bin" 'e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da'
Write-Host 'GPU upgrade ready.'
