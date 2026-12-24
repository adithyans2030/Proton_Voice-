"""Seeing through the webcam: one picture on request, objects recognised by Ultralytics YOLO26 nano.

The camera is on only for the second it takes to get a picture, and only after you ask; the picture stays in
memory and is never saved or sent anywhere. The model runs as ONNX on the CPU (PyTorch isn't needed, and the
4 GB GPU stays free for the language model). It knows the 80 everyday things of the COCO dataset.

YOLO (github.com/ultralytics/ultralytics) is AGPL-3.0: fine for personal use; distributing or hosting Nebula
with it means releasing Nebula's source under the AGPL too, or buying a licence from Ultralytics.
"""
from __future__ import annotations

import logging
import threading
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger("proton.vision")
MODEL = "yolo26n.onnx"
SIZE = 640
CONFIDENCE = 0.4

NAMES = ("person bicycle car motorcycle airplane bus train truck boat traffic_light fire_hydrant stop_sign "
         "parking_meter bench bird cat dog horse sheep cow elephant bear zebra giraffe backpack umbrella handbag tie "
         "suitcase frisbee skis snowboard sports_ball kite baseball_bat baseball_glove skateboard surfboard "
         "tennis_racket bottle wine_glass cup fork knife spoon bowl banana apple sandwich orange broccoli carrot "
         "hot_dog pizza donut cake chair couch potted_plant bed dining_table toilet tv laptop mouse remote keyboard "
         "cell_phone microwave oven toaster sink refrigerator book clock vase scissors teddy_bear hair_drier "
         "toothbrush").replace("_", "\u00a0").split(" ")
NAMES = [n.replace("\u00a0", " ") for n in NAMES]
SPOKEN = {"cell phone": "phone", "potted plant": "plant", "dining table": "table", "tv": "screen"}
SYNONYMS = {"phone": "cell phone", "mobile": "cell phone", "mobile phone": "cell phone", "plant": "potted plant",
            "table": "dining table", "desk": "dining table", "monitor": "tv", "television": "tv", "mug": "cup",
            "sofa": "couch", "bag": "backpack", "rucksack": "backpack", "fridge": "refrigerator", "bike": "bicycle",
            "motorbike": "motorcycle", "computer": "laptop", "someone": "person", "anyone": "person",
            "anybody": "person", "somebody": "person", "people": "person", "me": "person", "water bottle": "bottle",
            "ball": "sports ball", "glass": "wine glass", "teddy": "teddy bear", "remote control": "remote"}


class CameraError(RuntimeError):
    """The message is meant to be spoken."""


@dataclass
class Seen:
    name: str
    confidence: float
    x: float            # centre, 0 (left of the picture) .. 1 (right)


def known_object(word: str) -> str | None:
    """"mugs" -> "cup"; None if the model has no idea what that is."""
    w = word.strip().lower()
    for form in (w, w.removesuffix("s"), w.removesuffix("es")):
        if form in SYNONYMS or form in NAMES:
            return SYNONYMS.get(form, form)
    return None


def spoken(name: str, n: int = 1) -> str:
    word = SPOKEN.get(name, name)
    if n == 1:
        return ("an " if word[0] in "aeiou" else "a ") + word
    irregular = {"person": "people", "knife": "knives", "mouse": "mice", "sheep": "sheep", "skis": "skis",
                 "scissors": "scissors", "couch": "couches", "toothbrush": "toothbrushes", "bus": "buses",
                 "bench": "benches", "sandwich": "sandwiches", "wine glass": "wine glasses"}
    numbers = ["two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
    return f"{numbers[n - 2] if n <= 10 else n} {irregular.get(word, word + 's')}"


def describe(seen: list[Seen]) -> str:
    """"two people, a laptop and a cup"."""
    parts = [spoken(name, n) for name, n in Counter(s.name for s in seen).most_common()]
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1] if parts else ""


def take_picture() -> np.ndarray:
    """One BGR frame from the webcam. It gives black, then dark frames while it wakes up and adjusts to the
    light, so wait (up to 3 s) for a real picture and then a little longer."""
    import time
    import cv2
    cam = cv2.VideoCapture(0, cv2.CAP_DSHOW)
    try:
        if not cam.isOpened():
            raise CameraError("I can't open the camera. Another app may be using it, or it's blocked in Windows "
                              "privacy settings.")
        cam.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cam.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        frame, settled, deadline = None, 0, time.monotonic() + 3
        while settled < 10 and time.monotonic() < deadline:
            ok, got = cam.read()
            if ok:
                frame = got
                settled += got.mean() >= 6
            else:
                time.sleep(0.03)
    finally:
        cam.release()
    if frame is None:
        raise CameraError("The camera opened but gave me no picture.")
    if frame.mean() < 6:
        raise CameraError("The camera only shows black. Is its privacy cover closed?")
    return frame


def decode(out: np.ndarray, overlap: float = 0.6) -> list[tuple]:
    """The model's (4 + classes, 8400) guesses -> (centre x, centre y, width, height, confidence, class), keeping
    the surest of any guesses about the same thing (same class, mostly the same place)."""
    classes, conf = out[4:].argmax(axis=0), out[4:].max(axis=0)
    kept: list[tuple] = []
    for i in sorted(np.flatnonzero(conf >= CONFIDENCE), key=lambda i: -conf[i]):
        x, y, w, h = map(float, out[:4, i])
        for kx, ky, kw, kh, _, kc in kept:
            iw = min(x + w / 2, kx + kw / 2) - max(x - w / 2, kx - kw / 2)
            ih = min(y + h / 2, ky + kh / 2) - max(y - h / 2, ky - kh / 2)
            both = max(0.0, iw) * max(0.0, ih)
            if kc == classes[i] and both / (w * h + kw * kh - both) > overlap:
                break
        else:
            kept.append((x, y, w, h, float(conf[i]), int(classes[i])))
    return kept


class Detector:
    def __init__(self, path: Path):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 4
        opts.log_severity_level = 3
        self.session = ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])
        self.input = self.session.get_inputs()[0].name

    def detect(self, bgr: np.ndarray) -> list[Seen]:
        import cv2
        h, w = bgr.shape[:2]
        scale = SIZE / max(h, w)                     # fit in a square, the rest grey
        nh, nw = round(h * scale), round(w * scale)
        top, left = (SIZE - nh) // 2, (SIZE - nw) // 2
        square = np.full((SIZE, SIZE, 3), 114, np.uint8)
        square[top:top + nh, left:left + nw] = cv2.resize(bgr, (nw, nh))
        x = square[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255
        boxes = decode(self.session.run(None, {self.input: x})[0][0])
        return [Seen(NAMES[c], conf, float((cx - left) / nw)) for cx, _, _, _, conf, c in boxes]


_detector: Detector | None = None
_lock = threading.Lock()


def look(models_dir: Path) -> list[Seen]:
    """Take a picture and say what is in it."""
    global _detector
    path = models_dir / "yolo" / MODEL
    if not path.exists():
        raise CameraError("My object recognition model isn't installed. Run the setup script first.")
    frame = take_picture()
    with _lock:
        if _detector is None:
            _detector = Detector(path)
        seen = _detector.detect(frame)
    log.info("camera: %s", describe(seen) or "nothing recognised")
    return seen


def read_text() -> list[str]:
    """Take a picture and read the writing in it."""
    from PIL import Image
    from proton.screen import ocr
    return ocr(Image.fromarray(take_picture()[:, :, ::-1]))
