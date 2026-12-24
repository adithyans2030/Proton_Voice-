# Optional: CosyVoice, for "turn my clipboard into audio". About 8 GB. Needs Python 3.11 and git.
#   powershell -ExecutionPolicy Bypass -File scripts\setup_cosyvoice.ps1
$ErrorActionPreference = "Stop"
$home_ = Join-Path $env:LOCALAPPDATA "Proton"
$repo = Join-Path $home_ "repos\CosyVoice"
$dir = Join-Path $home_ "cosyvoice"
$py = Join-Path $dir "venv\Scripts\python.exe"

if (-not (Test-Path $repo)) { git clone --depth 1 --recurse-submodules --shallow-submodules https://github.com/QwenAudio/CosyVoice $repo }
if (-not (Test-Path $py)) { py -3.11 -m venv (Join-Path $dir "venv") }
& $py -m pip install torch==2.3.1 torchaudio==2.3.1 --index-url https://download.pytorch.org/whl/cu121
& $py -m pip install numpy==1.26.4 "setuptools<81" wheel
& $py -m pip install --no-build-isolation conformer==0.3.2 diffusers==0.29.0 HyperPyYAML==1.2.3 "ruamel.yaml<0.18" hydra-core==1.3.2 `
    inflect==7.3.1 librosa==0.10.2 lightning==2.2.4 "matplotlib<3.10" modelscope==1.20.0 omegaconf==2.3.0 onnxruntime==1.18.0 `
    openai-whisper==20231117 "protobuf<5" pyarrow==18.1.0 pydantic==2.7.0 pyworld rich gdown wget soundfile==0.12.1 `
    transformers==4.51.3 x-transformers==2.11.24 wetext==0.0.4 networkx==3.1
& $py -I -c "import sys; from huggingface_hub import snapshot_download; snapshot_download('FunAudioLLM/CosyVoice-300M-SFT', local_dir=sys.argv[1], ignore_patterns=['*.zip', 'flow.decoder.estimator*', 'asset/*'])" (Join-Path $dir "CosyVoice-300M-SFT")
