# Try the whole speech pipeline without a microphone or hotkeys.
#
#   powershell -ExecutionPolicy Bypass -File scripts\try_without_mic.ps1 ["Any sentence you like"]
#
# Windows' built-in voice reads the sentence into a temporary .wav, the app transcribes and cleans it, and the
# .wav is deleted. A synthetic voice is easier to recognize than a real one: this shows that it works, not how accurate it is.
param([string]$Text = "Um, I pushed the the fix to git hub, and then I ran cube control on the cluster. Can you check the logs before Friday")
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)
if (-not (Test-Path '.venv\Scripts\python.exe')) { throw 'Run setup.ps1 first.' }

$wav = Join-Path $env:TEMP "voice_text_interpreter_$PID.wav"
Add-Type -AssemblyName System.Speech
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
$format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
try {
  $voice.SetOutputToWaveFile($wav, $format)
  $voice.Speak($Text)
  $voice.Dispose()
  Write-Host "spoken: $Text"
  & .venv\Scripts\python.exe dictate.py --transcribe $wav
} finally {
  Remove-Item $wav -ErrorAction SilentlyContinue
}
