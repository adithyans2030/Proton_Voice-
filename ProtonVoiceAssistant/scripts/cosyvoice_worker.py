"""Turns text (standard input, UTF-8) into a WAV file with CosyVoice. Started by proton/skills/narrate.py with the Python of
CosyVoice's own environment, because its libraries clash with Nebula's.

    python cosyvoice_worker.py <repo folder> <model folder> <output.wav> <voice>
"""
import os
import sys

repo, model, out, voice = sys.argv[1:5]
sys.path[:0] = [repo, os.path.join(repo, "third_party", "Matcha-TTS")]
text = sys.stdin.buffer.read().decode("utf-8")


def make(gpu: bool) -> None:
    import onnxruntime
    import soundfile
    import torch
    # two models (550 MB) that only voice cloning uses; the built-in voices never touch them
    real = onnxruntime.InferenceSession
    onnxruntime.InferenceSession = lambda path, *a, **k: None \
        if os.path.basename(str(path)) in ("campplus.onnx", "speech_tokenizer_v1.onnx") else real(path, *a, **k)
    from cosyvoice.cli.cosyvoice import CosyVoice
    tts = CosyVoice(model, fp16=gpu)
    part = out + ".part"
    with soundfile.SoundFile(part, "w", tts.sample_rate, 1, format="WAV") as f:
        for piece in tts.inference_sft(text, voice, stream=False):
            f.write(torch.as_tensor(piece["tts_speech"])[0].cpu().numpy())
    os.replace(part, out)


if __name__ == "__main__":
    import torch
    # it needs about 1.5 GB of graphics memory, which it shares with the language model
    make(torch.cuda.is_available() and torch.cuda.mem_get_info()[0] > 1.2e9)
