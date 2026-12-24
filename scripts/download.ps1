# Shared by get_models.ps1 and get_gpu.ps1: download one file and check its SHA-256.
# An interrupted download stays a .part file, so it is never mistaken for a finished one.
function Get-Pinned([string]$Url, [string]$Path, [string]$Sha256) {
  if (-not (Test-Path $Path)) {
    Write-Host "Downloading $(Split-Path $Path -Leaf) ..."
    curl.exe -L --fail --retry 3 --progress-bar -o "$Path.part" $Url
    if ($LASTEXITCODE -ne 0) { throw "Download failed: $Url" }
    Move-Item "$Path.part" $Path -Force
  }
  if ($Sha256) {
    $hash = (Get-FileHash $Path -Algorithm SHA256).Hash.ToLower()
    if ($hash -ne $Sha256) {
      Remove-Item $Path
      throw "Checksum mismatch for $Path (got $hash). The file was removed; run this script again."
    }
  }
}
