"""Seeing the screen: capture the active window and read its text, with PaddleOCR or Windows' built-in OCR.

`[screen] ocr` in config.toml picks the reader: "paddle" makes far fewer mistakes, "windows" is quicker
(scripts/compare_ocr.py measures both). If PaddleOCR isn't installed or fails, Windows OCR takes over.

Only on request, only the active window (not every monitor), in memory: the picture is never saved, and only
the recognised text is used. Nebula's own window is left out of the picture first, because its caption
shows what you just said and would otherwise be "read" back.

Measured on this laptop: a generated test image read perfectly in 0.17 s; a full 1920x1080 screen in 0.53 s.
"""
from __future__ import annotations

import asyncio
import ctypes
import io
import logging
import os
import time
from ctypes import wintypes
from dataclasses import dataclass

log = logging.getLogger("proton.screen")
MAX_TEXT = 6000            # characters of screen text passed on (an article page is usually less)


@dataclass
class ScreenText:
    title: str
    app: str
    lines: list[str]
    seconds: float

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


# ── finding the window ───────────────────────────────────────────────────────

_user32 = ctypes.windll.user32
_dwm = ctypes.windll.dwmapi
GW_HWNDNEXT, DWMWA_EXTENDED_FRAME_BOUNDS = 2, 9
WDA_EXCLUDEFROMCAPTURE = 0x11
GWL_EXSTYLE, NOT_FOR_WORK = -20, 0x20 | 0x80 | 0x08000000   # click-through, tool and never-active windows (overlays)
_ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _title(hwnd) -> str:
    n = _user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    _user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _pid(hwnd) -> int:
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _rect(hwnd) -> tuple[int, int, int, int] | None:
    r = wintypes.RECT()
    if _dwm.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        if not _user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return None
    return (r.left, r.top, r.right, r.bottom) if r.right - r.left > 40 and r.bottom - r.top > 40 else None


def _usable(hwnd) -> bool:
    return bool(_user32.IsWindowVisible(hwnd)) and not _user32.IsIconic(hwnd) and bool(_title(hwnd)) \
        and _pid(hwnd) != os.getpid() and not _user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & NOT_FOR_WORK \
        and _rect(hwnd) is not None


def target_window():
    """The window you are working in: the foreground one, or the next one down if Nebula itself has focus."""
    hwnd = _user32.GetForegroundWindow()
    for _ in range(200):
        if not hwnd:
            return None
        if _usable(hwnd):
            return hwnd
        hwnd = _user32.GetWindow(hwnd, GW_HWNDNEXT)
    return None


def _own_windows() -> list[tuple[int, tuple[int, int, int, int]]]:
    rects, me = [], os.getpid()

    def visit(hwnd, _):
        if _pid(hwnd) == me and _user32.IsWindowVisible(hwnd):
            r = _rect(hwnd)
            if r:
                rects.append((hwnd, r))
        return True
    _user32.EnumWindows(_ENUM(visit), 0)
    return rects


def _app_name(hwnd) -> str:
    try:
        import psutil
        return psutil.Process(_pid(hwnd)).name().removesuffix(".exe")
    except Exception:
        return ""


# ── capture and OCR ──────────────────────────────────────────────────────────

def capture(hwnd):
    from PIL import ImageDraw, ImageGrab
    box, own = _rect(hwnd), _own_windows()
    unseen = [w for w, _ in own if _user32.SetWindowDisplayAffinity(w, WDA_EXCLUDEFROMCAPTURE)]
    try:
        if unseen:
            _dwm.DwmFlush()                       # takes effect with the next picture Windows puts together
            _dwm.DwmFlush()
        img = ImageGrab.grab(bbox=box, all_screens=True)
    finally:
        for w in unseen:
            _user32.SetWindowDisplayAffinity(w, 0)
    draw = ImageDraw.Draw(img)
    for w, (l, t, r, b) in own:
        if w not in unseen:                       # couldn't look through this one: blank it out
            draw.rectangle((l - box[0], t - box[1], r - box[0], b - box[1]), fill="white")
    return img


async def _ocr_async(img) -> list[str]:
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG")
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(buf.getvalue())
    await writer.store_async()
    await writer.flush_async()
    stream.seek(0)
    bitmap = await (await BitmapDecoder.create_async(stream)).get_software_bitmap_async()
    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("Windows has no OCR language installed")
    result = await engine.recognize_async(bitmap)
    return [line.text for line in result.lines]


_paddle_models = None                              # the models folder when PaddleOCR is the chosen reader


def choose_ocr(engine: str, models_dir) -> None:
    global _paddle_models
    from proton import paddle_ocr
    _paddle_models = models_dir if engine == "paddle" and paddle_ocr.available(models_dir) else None
    if engine == "paddle" and _paddle_models is None:
        log.info("the PaddleOCR models aren't installed; using Windows OCR")


def ocr(img) -> list[str]:
    if _paddle_models is not None:
        from proton import paddle_ocr
        try:
            return paddle_ocr.read(img, _paddle_models)
        except Exception:
            log.exception("PaddleOCR failed; using Windows OCR")
    return windows_ocr(img)


def windows_ocr(img) -> list[str]:
    if max(img.size) > 9000:                       # Windows OCR's limit is 10000 px
        scale = 9000 / max(img.size)
        img = img.resize((int(img.width * scale), int(img.height * scale)))
    return asyncio.run(_ocr_async(img))


def warm_up() -> None:
    """Load the OCR engine once in the background (no screenshot: a blank 64x64 image), so the first
    "what's on my screen" doesn't pay the cold start (seconds when memory is tight)."""
    try:
        from PIL import Image
        t0 = time.perf_counter()
        ocr(Image.new("RGB", (64, 64), "white"))
        log.info("OCR ready in %.2fs", time.perf_counter() - t0)
    except Exception as e:                         # screen reading just stays cold (or unavailable)
        log.warning("OCR warm-up failed: %s", e)


def read_active_window() -> ScreenText | None:
    hwnd = target_window()
    if hwnd is None:
        return None
    t0 = time.perf_counter()
    lines = ocr(capture(hwnd))
    found = ScreenText(_title(hwnd), _app_name(hwnd), lines, time.perf_counter() - t0)
    log.info("read %d lines (%d chars) from %r in %.2fs", len(lines), len(found.text), found.title, found.seconds)
    return found
