"""The hologram: a glowing holographic orb. ui/hologram_window.py shows it as Nebula's face; this module serves its
page, and opens it in a browser window for those who chose the robot (ui = "robot" in config.toml).

The look is the open-source interface of ultron-by-sagar-builds (MIT, see ui/hologram), running its original
Three.js scene and hand tracker. The robot, the console, the voice and everything Nebula can do are the same
with either. It needs no internet.

Hand gestures (the GESTURES button or G; off at first): pinch thumb and index finger and move to spin the orb,
pinch with both hands and spread them to zoom. MediaPipe finds the hands inside that window; the camera picture
isn't saved or sent anywhere. The browser asks once for permission to use the camera.

It is shown by Edge or Chrome in "app" mode (no tabs or address bar) with a profile folder of its own, so it
is separate from your normal browser and we can close exactly this window.

The page is served from 127.0.0.1 (this PC only), because browsers don't load MediaPipe from plain files.

To rebuild orb.js after changing src/:  npm install three@0.185.1 @mediapipe/tasks-vision@0.10.35 esbuild, then
    npx esbuild ui/hologram/src/main.ts --bundle --minify --format=iife --outfile=ui/hologram/orb.js
"""
from __future__ import annotations

import logging
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

log = logging.getLogger("proton.hologram")
PAGE = Path(__file__).with_name("hologram") / "index.html"
PORT = 47831          # fixed, because the browser remembers the camera permission per address
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript", ".wasm": "application/wasm",
         ".task": "application/octet-stream"}
BROWSERS = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"]


def find_browser() -> str | None:
    folders = [os.environ.get(v) for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    return next((str(p) for b in BROWSERS for f in folders if f and (p := Path(f) / b).exists()), None)


def serve(hands: Path, port: int = PORT) -> ThreadingHTTPServer:
    """Serve the page's own files and the hand tracker's, and nothing else, to this PC."""
    files = {"/": PAGE, **{f"/{n}": PAGE.with_name(n) for n in ("style.css", "nebula.css", "orb.js")},
             **{f"/hands/{n}": hands / n for n in (
                 "hand_landmarker.task", "vision_wasm_internal.js", "vision_wasm_internal.wasm",
                 "vision_wasm_nosimd_internal.js", "vision_wasm_nosimd_internal.wasm")}}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = files.get(self.path.split("?")[0])
            if path is None or not path.exists():
                return self.send_error(404)
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", TYPES[path.suffix])
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    class Server(ThreadingHTTPServer):
        allow_reuse_address = False      # on Windows that would let two programs share the port
        daemon_threads = True

        def handle_error(self, request, client_address):
            log.debug("the hologram page went away mid-download")
    try:
        server = Server(("127.0.0.1", port), Handler)
    except OSError:                      # taken: any free one will do (the camera question may come again)
        server = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, name="hologram-page", daemon=True).start()
    return server


class Hologram:
    def __init__(self, profile: Path | None = None, hands: Path | None = None):
        home = Path(os.environ.get("PROTON_HOME") or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Proton")
        self.profile, self.hands = profile or home / "hologram", hands or home / "models" / "hands"
        self._server: ThreadingHTTPServer | None = None
        self._proc: subprocess.Popen | None = None

    @property
    def showing(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def show(self) -> bool:
        if self.showing:
            return True
        browser = find_browser()
        if browser is None:
            log.warning("the hologram needs Microsoft Edge or Google Chrome")
            return False
        if self._server is None:
            self._server = serve(self.hands)
        self._proc = subprocess.Popen([
            browser, f"--app=http://127.0.0.1:{self._server.server_port}/", f"--user-data-dir={self.profile}", "--start-maximized",
            "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync",
            "--disable-background-networking", "--disable-component-update"])
        return True

    def hide(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            proc.terminate()                 # its page and graphics processes end with it
        server, self._server = self._server, None
        if server is not None:
            server.shutdown()
            server.server_close()
