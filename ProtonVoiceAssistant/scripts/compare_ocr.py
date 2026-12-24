"""Accuracy and speed of PaddleOCR against Windows OCR, on pictures drawn here (no screen is captured)."""
import re
import sys
import time
from pathlib import Path

import numpy as np
import psutil
from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from proton.config import default_home          # noqa: E402
from proton.paddle_ocr import PaddleOCR        # noqa: E402
from proton.screen import windows_ocr          # noqa: E402

PROSE = ["Hi Priya, please send the quarterly report by Thursday 5:30 PM.", "The invoice total is $1,284.50 (incl. 18% GST).",
         "Meeting moved to Room B-204; call +91 98450 12345 if late.", "Visit https://example.com/docs?id=42 for details."]
CODE = ["def total_price(items: list[dict], tax=0.18) -> float:", "    return sum(i['price'] * i['qty'] for i in items) * (1 + tax)",
        "TypeError: unsupported operand type(s) for +: 'int' and 'str'", "File \"C:\\Users\\me\\main.py\", line 12, in total_price"]
LONG = [f"{i:02d}. {PROSE[i % 4]}" for i in range(36)]


def draw(lines, font, size, fg, bg, wh=(1000, 260)):
    img = Image.new("RGB", wh, bg)
    d, f = ImageDraw.Draw(img), ImageFont.truetype(font, size)
    for i, line in enumerate(lines):
        d.text((24, 20 + i * int(size * 1.7)), line, font=f, fill=fg)
    return img


def photo(img):
    rng = np.random.default_rng(0)
    img = img.rotate(4, expand=True, fillcolor=(205, 200, 190), resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(0.9))
    a = np.asarray(img).astype(float)
    a = a * np.linspace(0.6, 1.0, a.shape[1])[None, :, None] + rng.normal(0, 8, a.shape)
    return Image.fromarray(a.clip(0, 255).astype(np.uint8))


CASES = {
    "light page 15px": (PROSE, draw(PROSE, "segoeui.ttf", 15, "black", "white")),
    "dark editor 14px": (CODE, draw(CODE, "consola.ttf", 14, (212, 212, 212), (30, 30, 30))),
    "tiny 11px": (PROSE, draw(PROSE, "segoeui.ttf", 11, (60, 60, 60), "white")),
    "low contrast": (PROSE, draw(PROSE, "segoeui.ttf", 15, (120, 120, 120), (175, 175, 175))),
    "photo of paper": (PROSE, photo(draw(PROSE, "times.ttf", 24, (30, 30, 30), (225, 222, 212)))),
    "full 1080p page": (LONG, draw(LONG, "segoeui.ttf", 16, "black", "white", (1920, 1080))),
}


def errors(truth, got):
    a, b = (re.sub(r"\s+", " ", " ".join(x)).strip() for x in (truth, got))
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
    return 100 * row[-1] / len(a)


if __name__ == "__main__":
    folder = default_home() / "models" / "paddleocr"
    me = psutil.Process()
    engines = {"windows": windows_ocr}
    for name, det, rec in [("v6 small", "PP-OCRv6_small_det_onnx", "PP-OCRv6_small_rec_onnx"),
                           ("v6 tiny", "PP-OCRv6_tiny_det_onnx", "PP-OCRv6_tiny_rec_onnx"),
                           ("v5 english", "PP-OCRv5_mobile_det_onnx", "en_PP-OCRv5_mobile_rec_onnx")]:
        if (folder / det).exists() and (folder / rec).exists():
            before = me.memory_info().private
            engines[name] = PaddleOCR(folder, det, rec).read
            print(f"{name}: {(me.memory_info().private - before) / 1e6:.0f} MB to load")
    for case, (truth, img) in CASES.items():
        for name, read in engines.items():
            if case == next(iter(CASES)):
                read(img)                       # warm-up
            t0 = time.perf_counter()
            got = read(img)
            print(f"{case:18s} {name:11s} errors {errors(truth, got):5.1f}%  {time.perf_counter() - t0:5.2f}s"
                  + (f"  {got[:2]}" if "-v" in sys.argv else ""), flush=True)
    print(f"peak memory {me.memory_info().peak_wset / 1e6:.0f} MB")
