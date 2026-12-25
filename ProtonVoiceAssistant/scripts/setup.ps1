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

if (-not (Test-Path (Join-Path $models "parakeet\encoder-model.int8.onnx"))) {
    Write-Host "Downloading the speech-to-text model (Parakeet, about 620 MB)"
    & $py -I -c "import sys; from huggingface_hub import snapshot_download; snapshot_download('istupakov/parakeet-tdt-0.6b-v2-onnx', local_dir=sys.argv[1], allow_patterns=['*int8*', 'vocab.txt', 'config.json', 'nemo128.onnx'])" (Join-Path $models "parakeet")
}

Write-Host "Downloading the Piper voice (en_US-lessac-medium, about 60 MB)"
New-Item -ItemType Directory -Force (Join-Path $models "piper") | Out-Null
& $py -m piper.download_voices en_US-lessac-medium --download-dir (Join-Path $models "piper")

Write-Host "Downloading the memory search model (bge-small, about 65 MB)"
& $py -I -c "import sys; from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir=sys.argv[1])" $models

Write-Host "Downloading the current Silero voice detector (about 2 MB)"
$silero = Join-Path $models "silero"
New-Item -ItemType Directory -Force $silero | Out-Null
Invoke-WebRequest -UseBasicParsing -OutFile (Join-Path $silero "silero_vad_v6.onnx") `
    "https://raw.githubusercontent.com/snakers4/silero-vad/446da2a/src/silero_vad/data/silero_vad.onnx"

Write-Host "Downloading the PaddleOCR text-reading models (about 6 MB)"
& $py -I -c "import sys; from huggingface_hub import snapshot_download as d; [d('PaddlePaddle/' + m, local_dir=sys.argv[1] + '/' + m, allow_patterns=['inference.onnx', 'inference.yml']) for m in ('PP-OCRv6_tiny_det_onnx', 'PP-OCRv6_tiny_rec_onnx')]" (Join-Path $models "paddleocr")

$yolo = Join-Path $models "yolo"
if (-not (Test-Path (Join-Path $yolo "yolo26n.onnx"))) {
    # Ultralytics needs PyTorch to convert its model once, so that happens in a separate environment
    Write-Host "Preparing the object-recognition model (downloads PyTorch once; takes several minutes)"
    $build = Join-Path $home_ "build-yolo"
    $bpy = Join-Path $build "Scripts\python.exe"
    if (-not (Test-Path $bpy)) { py -3.12 -m venv $build }
    & $bpy -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
    & $bpy -m pip install ultralytics==8.4.254 onnx onnxslim onnxruntime
    New-Item -ItemType Directory -Force $yolo | Out-Null
    Push-Location $build
    & $bpy -c "from ultralytics import YOLO; YOLO('yolo26n.pt').export(format='onnx', imgsz=640)"
    Copy-Item "yolo26n.onnx" $yolo
    Pop-Location
    Write-Host "  (the folder $build is no longer needed and can be deleted)"
}

if (Get-Command npm -ErrorAction SilentlyContinue) {
    Write-Host "Installing the browser helper (Playwright MCP)"
    $browser = Join-Path $home_ "browser"
    New-Item -ItemType Directory -Force $browser | Out-Null
    $env:PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD = "1"      # it drives the Chrome you already have
    npm install --prefix $browser --save-exact --no-fund "@playwright/mcp@0.0.88"

    Write-Host "Downloading the hologram's hand tracker (MediaPipe, about 30 MB)"
    $hands = Join-Path $models "hands"
    $build = Join-Path $home_ "build-hands"
    New-Item -ItemType Directory -Force $hands, $build | Out-Null
    npm install --prefix $build --no-fund "@mediapipe/tasks-vision@0.10.35"
    Copy-Item (Join-Path $build "node_modules\@mediapipe\tasks-vision\wasm\*") $hands
    Invoke-WebRequest -UseBasicParsing -OutFile (Join-Path $hands "hand_landmarker.task") `
        "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task"
} else {
    Write-Host "Node.js isn't installed, so 'browse to ...' and the hologram's hand gestures won't work. Get it from https://nodejs.org and run this again."
}

Write-Host ""
Write-Host "Done. Next:"
Write-Host "  - Ollama with gemma2:2b gives Proton its conversation skills (ollama pull gemma2:2b)."
Write-Host "  - Test the microphone:  $py -m proton mic-test   (run from $root)"
Write-Host "  - Start:                $root\..\start_proton.bat"
Write-Host "  - Start at login:       $py -m proton autostart install"
