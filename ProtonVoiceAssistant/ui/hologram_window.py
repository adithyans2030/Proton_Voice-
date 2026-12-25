"""Nebula's face: the hologram in a floating window of its own (small in the corner, or filling the screen).

It has the same methods as the robot (ui/overlay.py), so the voice app can use either: set_state, show_text,
set_view, run, stop. The page is the one in ui/hologram; hologram.serve() gives it to this window from this PC.
Commands travel through the window itself (pywebview), not over the network, so no website can send any.

The camera is on only while hand gestures are. This window may use it without asking; nothing else is
ever loaded in here.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
from pathlib import Path

from ui.hologram import serve

log = logging.getLogger("proton.hologram")
SMALL = (320, 400)             # size of the small view, before Windows' display scaling
MARGIN = 16
VIEWS = {"hologram": "large", "console": "large", "hologram_off": "small", "compact": "small"}


def available() -> bool:
    """Can this PC show it? It needs the pywebview package and Windows' WebView2 (part of Windows 11)."""
    try:
        from webview.platforms import winforms
        return bool(winforms.is_chromium)
    except Exception as exc:
        log.warning("the hologram window can't be used: %s", exc)
        return False


class _Buttons:
    """What the page may ask for. pywebview shows the page every public method here, so there is only one."""

    def __init__(self, ui):
        self._ui = ui

    def press(self, name):
        self._ui._pressed(str(name))


class HologramUI:
    def __init__(self, home: Path | None = None, hands: Path | None = None):
        home = home or Path(os.environ.get("PROTON_HOME") or
                            Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Proton")
        self.profile, self.hands = home / "hologram-window", hands or home / "models" / "hands"
        self.wake_words = "Hey Nebula"
        self.pause_callback = self.resume_callback = self.exit_callback = None
        self.view = "small"
        self._out: queue.Queue = queue.Queue()      # for the page; None ends it
        self._window = self._server = self._corner = None
        self._closing = False

    # ── what the voice app calls (from any thread; never waits for the window) ──

    def set_state(self, state: str) -> None:
        self._out.put({"state": state})

    def show_text(self, text: str, seconds: float = 8) -> None:
        self._out.put({"text": text, "seconds": seconds})

    def set_view(self, view: str) -> None:
        """"hologram"/"console" (fills the screen), "hologram_off"/"compact" (small), or "holo.<action>"."""
        if view in VIEWS:
            self._out.put({"view": VIEWS[view]})
        elif view.startswith("holo."):
            self._out.put({"action": view.removeprefix("holo.")})

    def show(self) -> None:
        pass

    def hide(self) -> None:
        self.set_view("compact")

    # ── the window ───────────────────────────────────────────────────────────

    def run(self) -> None:
        """Show the window; returns when it is closed. Must be called on the main thread."""
        import webview
        self._server = serve(self.hands)
        url = f"http://127.0.0.1:{self._server.server_port}/"
        self._window = webview.create_window(
            "Nebula", url, js_api=_Buttons(self), width=SMALL[0], height=SMALL[1], min_size=(200, 200),
            frameless=True, easy_drag=False, on_top=True, background_color="#000000", transparent=True)
        self._window.events.loaded += self._loaded
        self._window.events.shown += lambda: self._place("small")
        self._window.events.closed += self._closed
        try:
            webview.start(gui="edgechromium", private_mode=False, storage_path=str(self.profile))
        finally:
            self._closed()
            self._server.shutdown()
            self._server.server_close()

    def stop(self) -> None:
        if self._window is not None and not self._closing:
            self._closed()
            self._window.destroy()

    def _closed(self) -> None:
        self._closing = True
        self._out.put(None)

    def _loaded(self) -> None:
        self._window.events.loaded -= self._loaded
        self._on_window(self._allow_camera)
        self._on_window(self._see_through)
        self._window.run_js(f"nebula.start({json.dumps(self.wake_words)})")
        self._give_way()
        threading.Thread(target=self._pump, name="hologram", daemon=True).start()

    def _give_way(self) -> None:
        """Drawing gets the processor only when nobody else needs it. Otherwise a full-screen hologram made
        speech recognition take 12 s instead of 1."""
        import psutil
        for p in psutil.Process().children(recursive=True):
            try:
                if p.name().lower() == "msedgewebview2.exe":
                    p.nice(psutil.IDLE_PRIORITY_CLASS)
            except psutil.Error:
                pass

    def _pump(self) -> None:
        """Pass everything on to the page, in order."""
        while (item := self._out.get()) is not None and not self._closing:
            try:
                if "view" in item:
                    self._place(item["view"])
                self._window.run_js(f"nebula.push({json.dumps(item)})")
            except Exception:
                if self._closing:
                    return
                log.exception("the hologram didn't take %s", list(item))

    def _on_window(self, fn) -> None:
        """Run fn(form) on the window's own thread, as Windows requires."""
        from System import Action
        form = self._window.native

        def run():
            try:
                fn(form)
            except Exception:
                log.exception("the hologram window")
        form.Invoke(Action(run))

    def _see_through(self, form) -> None:
        """Let the desktop show wherever the page is transparent (nebula.css: the dark part of the big view).
        Windows does this for windows with "blur behind" on; the empty region means: without any blur."""
        import ctypes
        from ctypes import wintypes
        from System.Drawing import Color

        class BlurBehind(ctypes.Structure):
            _fields_ = [("flags", wintypes.DWORD), ("enable", wintypes.BOOL), ("region", wintypes.HANDLE),
                        ("on_maximized", wintypes.BOOL)]
        gdi = ctypes.windll.gdi32
        gdi.CreateRectRgn.restype = wintypes.HANDLE
        region = gdi.CreateRectRgn(0, 0, -1, -1)
        enable, use_region = 1, 2
        ctypes.windll.dwmapi.DwmEnableBlurBehindWindow(
            wintypes.HWND(form.Handle.ToInt64()), ctypes.byref(BlurBehind(enable | use_region, True, region, False)))
        gdi.DeleteObject(wintypes.HANDLE(region))
        form.BackColor = Color.Black               # which now means "nothing here"
        backdrop_type, no_backdrop = 38, wintypes.DWORD(1)      # pywebview asks for Windows 11's grey one
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(form.Handle.ToInt64()), backdrop_type, ctypes.byref(no_backdrop), 4)

    def _allow_camera(self, form) -> None:
        from Microsoft.Web.WebView2.Core import CoreWebView2PermissionKind, CoreWebView2PermissionState
        ours = f"http://127.0.0.1:{self._server.server_port}/"

        def asked(sender, args):
            camera = args.PermissionKind == CoreWebView2PermissionKind.Camera and str(args.Uri).startswith(ours)
            args.State = CoreWebView2PermissionState.Allow if camera else CoreWebView2PermissionState.Deny
        form.webview.CoreWebView2.PermissionRequested += asked

    def _place(self, view: str) -> None:
        def move(form):
            from System.Drawing import Rectangle
            from System.Windows.Forms import Screen
            area = Screen.FromControl(form).WorkingArea
            if view == "large":
                if self.view == "small":
                    self._corner = form.Bounds         # to come back to where you had put it
                form.Bounds = area
                form.TopMost = True                    # come to the front, but let other windows cover it later
                form.TopMost = False
            else:
                if self.view == "small" and self._corner is not None:
                    return
                scale = form._scale
                w, h, gap = (int(n * scale) for n in (*SMALL, MARGIN))
                form.Bounds = self._corner or Rectangle(area.Right - w - gap, area.Bottom - h - gap, w, h)
                self._corner = form.Bounds
                form.TopMost = True
            self.view = view
        self._on_window(move)

    # ── buttons in the window ────────────────────────────────────────────────

    def _pressed(self, name: str) -> None:
        if name in ("large", "small"):
            self._out.put({"view": name})
        elif name == "pause" and self.pause_callback:
            self.pause_callback()
            self.set_state("sleeping")
        elif name == "resume" and self.resume_callback:
            self.resume_callback()
            self.set_state("idle")
        elif name == "exit":
            if self.exit_callback:
                self.exit_callback()
            self.stop()
