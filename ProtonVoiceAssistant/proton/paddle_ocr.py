"""PaddleOCR (github.com/PaddlePaddle/PaddleOCR, Apache-2.0) without the PaddlePaddle framework.

Runs PaddleOCR's own published ONNX models on onnxruntime, which Nebula already has. The `paddleocr` package
itself isn't installed: it pins an older numpy than the rest of Nebula uses. Two steps, as in PaddleOCR:

  detection:    picture -> probability map -> one (possibly tilted) box per piece of text
  recognition:  each box, straightened to 48 px high -> characters (CTC decoding)
"""
from __future__ import annotations

import logging
import math
import threading
from pathlib import Path

import numpy as np

log = logging.getLogger("proton.paddle_ocr")
DET, REC = "PP-OCRv6_tiny_det_onnx", "PP-OCRv6_tiny_rec_onnx"
MAX_SIDE = 2560              # larger pictures are scaled down first
MIN_CONFIDENCE = 0.5
BATCH = 8
_MEAN = np.array([0.485, 0.456, 0.406], np.float32)
_STD = np.array([0.229, 0.224, 0.225], np.float32)


def _config(folder: Path) -> dict:
    import yaml
    return yaml.safe_load((folder / "inference.yml").read_text(encoding="utf-8"))


def ctc_decode(probs: np.ndarray, chars: list[str]) -> tuple[str, float]:
    """(steps, classes) -> (text, mean confidence): best class per step, repeats merged, blanks (0) dropped."""
    best = probs.argmax(axis=1)
    keep = (best != 0) & np.concatenate([[True], best[1:] != best[:-1]])
    if not keep.any():
        return "", 0.0
    return "".join(chars[i] for i in best[keep]), float(probs.max(axis=1)[keep].mean())


def join_lines(items: list[tuple[np.ndarray, str]]) -> list[str]:
    """Pieces of text in reading order; neighbours on the same row with only a word gap become one line."""
    boxes = sorted(((q[:, 0].min(), q[:, 1].min(), q[:, 0].max(), q[:, 1].max(), text) for q, text in items),
                   key=lambda b: (b[1] + b[3]) / 2)
    rows: list[list[tuple]] = []
    for b in boxes:
        if rows:
            _, top, _, bottom, _ = rows[-1][0]
            if abs((b[1] + b[3]) - (top + bottom)) / 2 < 0.5 * min(bottom - top, b[3] - b[1]):
                rows[-1].append(b)
                continue
        rows.append([b])
    lines = []
    for row in rows:
        row.sort(key=lambda b: b[0])
        end = None
        for left, top, right, bottom, text in row:
            if end is not None and left - end < bottom - top:
                lines[-1] += " " + text
            else:
                lines.append(text)
            end = right
    return lines


class PaddleOCR:
    def __init__(self, folder: Path, det: str = DET, rec: str = REC, threads: int = 4):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.log_severity_level = 3
        opts.enable_cpu_mem_arena = False      # picture sizes vary; the arena would keep the biggest one forever
        make = lambda name: ort.InferenceSession(str(folder / name / "inference.onnx"), opts,  # noqa: E731
                                                 providers=["CPUExecutionProvider"])
        post = _config(folder / det)["PostProcess"]
        self.thresh, self.box_thresh, self.unclip = post["thresh"], post["box_thresh"], post["unclip_ratio"]
        self.chars = ["", *map(str, _config(folder / rec)["PostProcess"]["character_dict"]), " "]
        self.det, self.rec = make(det), make(rec)
        self._det_in, self._rec_in = self.det.get_inputs()[0].name, self.rec.get_inputs()[0].name

    def detect(self, bgr: np.ndarray) -> list[np.ndarray]:
        """4-point boxes (top-left, top-right, bottom-right, bottom-left) in picture coordinates."""
        import cv2
        h, w = bgr.shape[:2]
        scale = min(1.0, MAX_SIDE / max(h, w))
        nh, nw = (max(32, round(x * scale / 32) * 32) for x in (h, w))
        x = (cv2.resize(bgr, (nw, nh)).astype(np.float32) / 255 - _MEAN) / _STD
        prob = self.det.run(None, {self._det_in: x.transpose(2, 0, 1)[None]})[0][0, 0]
        contours, _ = cv2.findContours((prob > self.thresh).astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        boxes = []
        for c in contours[:3000]:
            (cx, cy), (bw, bh), angle = cv2.minAreaRect(c)
            if min(bw, bh) < 3:
                continue
            bx, by, cw, ch = cv2.boundingRect(c)
            mask = np.zeros((ch, cw), np.uint8)
            cv2.fillPoly(mask, [c - (bx, by)], 1)
            if cv2.mean(prob[by:by + ch, bx:bx + cw], mask)[0] < self.box_thresh:
                continue
            grow = 2 * bw * bh * self.unclip / (2 * (bw + bh))       # the model marks a shrunken core of the text
            pts = cv2.boxPoints(((cx, cy), (bw + grow, bh + grow), angle)) * (w / nw, h / nh)
            pts = pts[np.argsort(pts[:, 0])]
            left, right = (p[np.argsort(p[:, 1])] for p in (pts[:2], pts[2:]))
            boxes.append(np.array([left[0], right[0], right[1], left[1]], np.float32))
        return boxes

    def _crop(self, bgr: np.ndarray, q: np.ndarray) -> np.ndarray | None:
        import cv2
        w = int(max(np.linalg.norm(q[0] - q[1]), np.linalg.norm(q[3] - q[2])))
        h = int(max(np.linalg.norm(q[0] - q[3]), np.linalg.norm(q[1] - q[2])))
        if w < 3 or h < 3:
            return None
        to = np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32)
        crop = cv2.warpPerspective(bgr, cv2.getPerspectiveTransform(q, to), (w, h), flags=cv2.INTER_CUBIC,
                                   borderMode=cv2.BORDER_REPLICATE)
        if h > 1.5 * w:                        # text running up the side
            crop = np.rot90(crop).copy()
        width = min(3200, max(16, math.ceil(48 * crop.shape[1] / crop.shape[0])))
        return cv2.resize(crop, (width, 48))

    def recognise(self, crops: list[np.ndarray]) -> list[tuple[str, float]]:
        out: list[tuple[str, float]] = [("", 0.0)] * len(crops)
        order = sorted(range(len(crops)), key=lambda i: crops[i].shape[1])     # similar widths together
        for at in range(0, len(order), BATCH):
            ids = order[at:at + BATCH]
            batch = np.zeros((len(ids), 3, 48, max(320, crops[ids[-1]].shape[1])), np.float32)
            for row, i in enumerate(ids):
                batch[row, :, :, :crops[i].shape[1]] = (crops[i].astype(np.float32) / 127.5 - 1).transpose(2, 0, 1)
            for i, probs in zip(ids, self.rec.run(None, {self._rec_in: batch})[0]):
                out[i] = ctc_decode(probs, self.chars)
        return out

    def read(self, img) -> list[str]:
        """Lines of text in a PIL picture."""
        bgr = np.asarray(img.convert("RGB"))[:, :, ::-1].copy()
        found = [(q, c) for q in self.detect(bgr) if (c := self._crop(bgr, q)) is not None]
        texts = self.recognise([c for _, c in found])
        return join_lines([(q, t.strip()) for (q, _), (t, conf) in zip(found, texts)
                           if t.strip() and conf >= MIN_CONFIDENCE])


_engine: PaddleOCR | None = None
_lock = threading.Lock()


def available(models_dir: Path) -> bool:
    return all((models_dir / "paddleocr" / m / "inference.onnx").exists() for m in (DET, REC))


def read(img, models_dir: Path) -> list[str]:
    """Read a picture, loading the models the first time."""
    global _engine
    with _lock:
        if _engine is None:
            _engine = PaddleOCR(models_dir / "paddleocr")
        return _engine.read(img)
