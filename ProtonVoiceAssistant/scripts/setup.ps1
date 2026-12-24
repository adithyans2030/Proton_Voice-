# One-time setup: venv outside OneDrive, dependencies, offline models.
#   powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$home_ = Join-Path $env:LOCALAPPDATA "Proton"
$venv = Join-Path $home_ "venv"
$py = Join-Path $venv "Scripts\python.exe"

if (-not (Test-Path $py)) {
    Write-Host "Creating virtual environment in $venv"
    py -3.12 -m venv $venv
}
& $py -m pip install --upgrade pip
& $py -m pip install -r (Join-Path $root "requirements.txt")

$models = Join-Path $home_ "models"
$oww = Join-Path $models "openwakeword"
New-Item -ItemType Directory -Force $oww | Out-Null
Write-Host "Downloading the 'Hey Jarvis' wake-word model (about 6 MB)"
& $py -I -c "import sys; from openwakeword import utils; utils.download_models(model_names=['hey_jarvis'], target_directory=sys.argv[1])" $oww

if (-not (Test-Path (Join-Path $models "whisper-base.en\model.bin"))) {
    Write-Host "Downloading the offline speech-recognition model (about 150 MB)"
    & $py -I -c "import sys; from faster_whisper import download_model; download_model('base.en', output_dir=sys.argv[1])" (Join-Path $models "whisper-base.en")
}

if (-not (Test-Path (Join-Path $models "whisper-tiny.en\model.bin"))) {
    Write-Host "Downloading the 'Omi' wake-word model (Whisper tiny.en, about 75 MB)"
    & $py -I -c "import sys; from faster_whisper import download_model; download_model('tiny.en', output_dir=sys.argv[1])" (Join-Path $models "whisper-tiny.en")
}

Write-Host "Downloading the Piper voice (en_US-lessac-medium, about 60 MB)"
New-Item -ItemType Directory -Force (Join-Path $models "piper") | Out-Null
& $py -m piper.download_voices en_US-lessac-medium --download-dir (Join-Path $models "piper")

Write-Host "Downloading the memory search model (bge-small, about 65 MB)"
& $py -I -c "import sys; from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir=sys.argv[1])" $models

Write-Host ""
Write-Host "Done. Next:"
Write-Host "  - Ollama with gemma2:2b gives Proton its conversation skills (ollama pull gemma2:2b)."
Write-Host "  - Test the microphone:  $py -m proton mic-test   (run from $root)"
Write-Host "  - Start:                $root\..\start_proton.bat"
Write-Host "  - Start at login:       $py -m proton autostart install"
