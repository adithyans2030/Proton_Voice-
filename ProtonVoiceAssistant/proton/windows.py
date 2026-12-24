"""Everything that touches Windows itself. Skills only talk to this class, so tests can use a fake.

Safety rules: nothing here runs a shell command built from spoken text. Apps are launched by their
Start-menu entry (an AppID), websites through the default browser, and power actions only after the
dialog has asked for confirmation.
"""
from __future__ import annotations

import ctypes
import difflib
import json
import logging
import os
import re
import subprocess
import time
import webbrowser
from pathlib import Path

log = logging.getLogger("proton.windows")

CREATE_NO_WINDOW = 0x08000000
VK = {"playpause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2, "mute": 0xAD}


BUILTIN_APPS = {
    "notepad": ["notepad.exe"], "calculator": ["calc.exe"], "calc": ["calc.exe"], "paint": ["mspaint.exe"],
    "task manager": ["taskmgr.exe"], "file explorer": ["explorer.exe"], "explorer": ["explorer.exe"],
    "files": ["explorer.exe"], "my files": ["explorer.exe"], "this pc": ["explorer.exe", "shell:MyComputerFolder"],
    "downloads": ["explorer.exe", str(Path.home() / "Downloads")], "documents": ["explorer.exe", str(Path.home() / "Documents")],
    "desktop": ["explorer.exe", str(Path.home() / "Desktop")], "settings": ["explorer.exe", "ms-settings:"],
    "pictures": ["explorer.exe", str(Path.home() / "Pictures")], "music": ["explorer.exe", str(Path.home() / "Music")],
    "videos": ["explorer.exe", str(Path.home() / "Videos")], "recycle bin": ["explorer.exe", "shell:RecycleBinFolder"],
    "control panel": ["control.exe"], "snipping tool": ["explorer.exe", "ms-screenclip:"],
    "bluetooth settings": ["explorer.exe", "ms-settings:bluetooth"], "wifi settings": ["explorer.exe", "ms-settings:network-wifi"],
    "sound settings": ["explorer.exe", "ms-settings:sound"], "display settings": ["explorer.exe", "ms-settings:display"],
}

DEFAULT_ALIASES = {
    "chrome": "google chrome", "google chrome": "google chrome", "edge": "microsoft edge", "browser": "microsoft edge",
    "vs code": "visual studio code", "vscode": "visual studio code", "code": "visual studio code",
    "word": "word", "excel": "excel", "powerpoint": "powerpoint", "outlook": "outlook", "teams": "microsoft teams",
    "terminal": "terminal", "command prompt": "command prompt", "powershell": "windows powershell",
    "store": "microsoft store", "camera": "camera", "photos": "photos", "clock": "clock", "spotify": "spotify",
    "whatsapp": "whatsapp", "discord": "discord", "zoom": "zoom", "vlc": "vlc media player",
}

WEBSITES = {
    "world monitor": "https://worldmonitor.app", "finance monitor": "https://finance.worldmonitor.app",
    "youtube": "https://www.youtube.com", "google": "https://www.google.com", "gmail": "https://mail.google.com",
    "github": "https://github.com", "netflix": "https://www.netflix.com", "amazon": "https://www.amazon.in",
    "wikipedia": "https://en.wikipedia.org", "instagram": "https://www.instagram.com", "linkedin": "https://www.linkedin.com",
    "twitter": "https://x.com", "facebook": "https://www.facebook.com", "google maps": "https://maps.google.com",
    "maps": "https://maps.google.com", "google drive": "https://drive.google.com", "drive": "https://drive.google.com",
    "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai", "reddit": "https://www.reddit.com",
    "stack overflow": "https://stackoverflow.com", "whatsapp web": "https://web.whatsapp.com", "flipkart": "https://www.flipkart.com",
    "hotstar": "https://www.hotstar.com", "prime video": "https://www.primevideo.com", "google calendar": "https://calendar.google.com",
}


IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".webp", ".gif", ".bmp"}
SAFE_TO_OPEN = {".pdf", ".docx", ".doc", ".txt", ".md", ".pptx", ".ppt", ".xlsx", ".xls", ".csv", ".odt", ".rtf",
                ".mp3", ".wav", ".m4a", ".flac", ".aac", ".mp4", ".mkv", ".mov", ".avi", ".webm", ".zip"} | IMAGE_EXT

# Windows.Devices.Radios via PowerShell. Only whitelisted words are substituted for __KIND__ / __STATE__.
RADIO_PS = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and
  $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
[Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
[Windows.Devices.Radios.RadioAccessStatus,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
$null = Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus])
$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
$r = $radios | Where-Object { $_.Kind -eq '__KIND__' } | Select-Object -First 1
if (-not $r) { 'missing'; exit }
if ('__STATE__' -eq 'Status') { $r.State.ToString(); exit }
(Await ($r.SetStateAsync('__STATE__')) ([Windows.Devices.Radios.RadioAccessStatus])).ToString()
"""


class AppIndex:
    """Installed apps from the Start menu (Get-StartApps), cached for a day."""

    def __init__(self, cache: Path, aliases: dict[str, str] | None = None):
        self.cache = cache
        self.aliases = {**DEFAULT_ALIASES, **(aliases or {})}
        self._apps: dict[str, str] = {}

    def load(self, refresh: bool = False) -> dict[str, str]:
        if self._apps and not refresh:
            return self._apps
        if not refresh and self.cache.exists() and time.time() - self.cache.stat().st_mtime < 86400:
            self._apps = json.loads(self.cache.read_text(encoding="utf-8"))
            return self._apps
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command",
                                  "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
                                 capture_output=True, text=True, timeout=30, creationflags=CREATE_NO_WINDOW).stdout
            rows = json.loads(out or "[]")
            rows = rows if isinstance(rows, list) else [rows]
            self._apps = {r["Name"].lower(): r["AppID"] for r in rows if r.get("Name") and r.get("AppID")}
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            self.cache.write_text(json.dumps(self._apps), encoding="utf-8")
        except Exception:
            log.exception("could not list Start-menu apps")
        return self._apps

    def find(self, spoken: str) -> tuple[str, str] | None:
        """(display name, AppID) for a spoken app name, or None."""
        apps = self.load()
        name = self.aliases.get(spoken, spoken)
        if name in apps:
            return name, apps[name]
        starts = sorted((n for n in apps if n.startswith(name)), key=len)
        if starts:
            return starts[0], apps[starts[0]]
        words = [n for n in apps if re.search(rf"\b{re.escape(name)}\b", n)]
        if words:
            best = min(words, key=len)
            return best, apps[best]
        # A misheard name ("spotfy") may match, but never a different, shorter app: "photoshop" is not "photos".
        close = difflib.get_close_matches(name, list(apps), n=1, cutoff=0.85)
        if close and abs(len(close[0]) - len(name)) <= 2:
            return close[0], apps[close[0]]
        return None


class WindowsPC:
    def __init__(self, data_dir: Path, aliases: dict[str, str] | None = None):
        self.apps = AppIndex(data_dir / "start_apps.json", aliases)

    # ── Volume ────────────────────────────────────────────────────────────────

    def _endpoint(self):
        from pycaw.pycaw import AudioUtilities
        return AudioUtilities.GetSpeakers().EndpointVolume

    def get_volume(self) -> int:
        return round(self._endpoint().GetMasterVolumeLevelScalar() * 100)

    def set_volume(self, level: int) -> int:
        level = max(0, min(100, int(level)))
        ep = self._endpoint()
        ep.SetMute(0, None)
        ep.SetMasterVolumeLevelScalar(level / 100, None)
        return level

    def set_mute(self, mute: bool) -> None:
        self._endpoint().SetMute(1 if mute else 0, None)

    # ── Brightness ────────────────────────────────────────────────────────────

    def get_brightness(self) -> int | None:
        import screen_brightness_control as sbc
        values = sbc.get_brightness()
        return int(values[0]) if values else None

    def set_brightness(self, level: int) -> int:
        import screen_brightness_control as sbc
        level = max(0, min(100, int(level)))
        sbc.set_brightness(level)
        return level

    # ── Media keys ────────────────────────────────────────────────────────────

    def media_key(self, name: str) -> None:
        vk = VK[name]
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)

    # ── Apps, windows, web ────────────────────────────────────────────────────

    def open_app(self, spoken: str) -> str | None:
        """Launch an app or website. Returns what was opened, or None if nothing matched."""
        spoken = spoken.lower().strip()
        spoken = re.sub(r"^(?:my )?(.+?) folder$", r"\1", spoken)     # "downloads folder" -> "downloads"
        if spoken in BUILTIN_APPS:
            subprocess.Popen(BUILTIN_APPS[spoken], creationflags=CREATE_NO_WINDOW)
            return spoken
        found = self.apps.find(spoken)
        if found:
            name, app_id = found
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"], creationflags=CREATE_NO_WINDOW)
            return name
        site = WEBSITES.get(spoken) or WEBSITES.get(spoken.removesuffix(".com"))
        if site:
            webbrowser.open(site)
            return spoken
        if re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|in|io|dev|ai|edu|gov|co)(?:/\S*)?", spoken):
            webbrowser.open("https://" + spoken)
            return spoken
        self.apps.load(refresh=True)  # maybe it was installed after the cache was made
        found = self.apps.find(spoken)
        if not found:
            return None
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{found[1]}"], creationflags=CREATE_NO_WINDOW)
        return found[0]

    def open_url(self, url: str) -> None:
        webbrowser.open(url)

    def close_app(self, spoken: str | None) -> list[str]:
        """Politely close windows (as if you clicked X, so apps can ask to save). Returns closed titles."""
        import pygetwindow as gw
        if spoken is None:
            w = gw.getActiveWindow()
            if w and w.title:
                w.close()
                return [w.title]
            return []
        name = DEFAULT_ALIASES.get(spoken, spoken)
        closed = []
        for w in gw.getAllWindows():
            title = (w.title or "").lower()
            if title and (spoken in title or name in title) and "proton" not in title:
                try:
                    w.close()
                    closed.append(w.title)
                except Exception:
                    log.warning("could not close window %r", w.title)
        return closed

    def read_screen(self):
        """Text in the active window (Windows OCR), as proton.screen.ScreenText, or None if there's no window."""
        from proton.screen import read_active_window
        return read_active_window()

    def camera_look(self, models_dir):
        """What the webcam sees (list of proton.vision.Seen); the camera is on only while taking the picture."""
        from proton.vision import look
        return look(models_dir)

    def camera_read(self) -> list[str]:
        """Lines of text held up to the webcam."""
        from proton.vision import read_text
        return read_text()

    def active_window(self) -> str | None:
        import pygetwindow as gw
        w = gw.getActiveWindow()
        return w.title if w and w.title else None

    def clipboard(self) -> str:
        import pyperclip
        return pyperclip.paste() or ""

    def screenshot(self) -> Path:
        from PIL import ImageGrab
        folder = Path.home() / "Pictures" / "Screenshots"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"Proton {time.strftime('%Y-%m-%d %H-%M-%S')}.png"
        ImageGrab.grab(all_screens=True).save(path)
        return path

    # ── Power ─────────────────────────────────────────────────────────────────

    def lock(self) -> None:
        ctypes.windll.user32.LockWorkStation()

    def sleep(self) -> None:
        ctypes.windll.powrprof.SetSuspendState(0, 1, 0)

    def shutdown(self, restart: bool = False, delay: int = 30) -> None:
        subprocess.run(["shutdown", "/r" if restart else "/s", "/t", str(delay)], creationflags=CREATE_NO_WINDOW)

    def abort_shutdown(self) -> bool:
        return subprocess.run(["shutdown", "/a"], creationflags=CREATE_NO_WINDOW).returncode == 0

    def logoff(self) -> None:
        subprocess.run(["shutdown", "/l"], creationflags=CREATE_NO_WINDOW)

    # ── System info ───────────────────────────────────────────────────────────

    def battery(self):
        import psutil
        return psutil.sensors_battery()

    def stats(self) -> dict:
        import psutil
        disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
        return {"cpu": psutil.cpu_percent(interval=0.5), "ram": psutil.virtual_memory().percent,
                "disk_free_gb": disk.free / 1e9, "disk_pct": disk.percent}

    def uptime_seconds(self) -> float:
        import psutil
        return time.time() - psutil.boot_time()

    def top_processes(self, n: int = 3) -> list[tuple[str, float]]:
        """[(app name, memory in MB)] for the biggest memory users, grouped by program."""
        import psutil
        totals: dict[str, float] = {}
        for p in psutil.process_iter(["name", "memory_info"]):
            try:
                name = (p.info["name"] or "").removesuffix(".exe")
                if name and p.info["memory_info"]:
                    totals[name] = totals.get(name, 0) + p.info["memory_info"].rss / 2 ** 20
            except (psutil.Error, KeyError):
                continue
        for internal in ("System Idle Process", "System", "Registry", "MemCompression", "Memory Compression",
                         "svchost", "dwm", "csrss", "lsass", "services", "wininit", "smss"):
            totals.pop(internal, None)     # Windows' own parts; not something you can close
        return sorted(totals.items(), key=lambda kv: -kv[1])[:n]

    # ── Network ───────────────────────────────────────────────────────────────

    def local_ip(self) -> str | None:
        import socket
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("8.8.8.8", 80))     # UDP "connect" only picks a route; nothing is sent
                return s.getsockname()[0]
        except OSError:
            return None

    def wifi_name(self) -> str | None:
        try:
            out = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, text=True,
                                 timeout=10, creationflags=CREATE_NO_WINDOW).stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        m = re.search(r"^\s*SSID\s*:\s*(.+)$", out, flags=re.M)
        return m.group(1).strip() if m else None

    # ── Typing, clipboard, files ──────────────────────────────────────────────

    def type_text(self, text: str) -> None:
        """Type into whatever window has focus, like a keyboard would (any characters, via SendInput)."""
        from ctypes import wintypes

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class MOUSEINPUT(ctypes.Structure):   # only here so the union has the right size
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        def key(vk=0, scan=0, flags=0):
            return INPUT(type=1, u=_U(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))

        events = []
        for ch in text.replace("\r\n", "\n"):
            if ch == "\n":
                events += [key(vk=0x0D), key(vk=0x0D, flags=2)]
                continue
            units = ch.encode("utf-16-le")
            for i in range(0, len(units), 2):
                code = int.from_bytes(units[i:i + 2], "little")
                events += [key(scan=code, flags=4), key(scan=code, flags=4 | 2)]   # KEYEVENTF_UNICODE (+ KEYUP)
        arr = (INPUT * len(events))(*events)
        ctypes.windll.user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))

    def set_clipboard(self, text: str) -> None:
        import pyperclip
        pyperclip.copy(text)

    def documents_dir(self) -> Path:
        """The real Documents folder (it may have been moved into OneDrive)."""
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
                return Path(os.path.expandvars(winreg.QueryValueEx(k, "Personal")[0]))
        except OSError:
            return Path.home() / "Documents"

    def open_file(self, path: Path) -> None:
        os.startfile(str(path))

    def reveal(self, path: Path) -> None:
        subprocess.Popen(["explorer.exe", f"/select,{path}"])

    def open_in_notepad(self, path: Path) -> None:
        subprocess.Popen(["notepad.exe", str(path)])

    def open_in_editor(self, path: Path) -> str:
        """Open in VS Code if installed (else Notepad). Returns the editor's name."""
        import shutil
        code_exe = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Microsoft VS Code" / "Code.exe"
        if not code_exe.exists():
            found = shutil.which("code")
            code_exe = Path(found).parent.parent / "Code.exe" if found else code_exe
        if code_exe.exists():
            subprocess.Popen([str(code_exe), str(path)])
            return "VS Code"
        self.open_in_notepad(path)
        return "Notepad"

    def run_in_terminal(self, args: list[str], cwd: Path) -> None:
        """Run a program in a new, visible console that stays open, so you see its output."""
        subprocess.Popen(["cmd.exe", "/k", *args], cwd=str(cwd), creationflags=subprocess.CREATE_NEW_CONSOLE)

    def find_files(self, query: str, kind: str = "file", limit: int = 5, seconds: float = 5.0) -> list[Path]:
        """Search your personal folders for names containing every word of the query (newest first)."""
        exts = {
            "pdf": {".pdf"}, "photo": IMAGE_EXT, "picture": IMAGE_EXT, "image": IMAGE_EXT,
            "presentation": {".pptx", ".ppt"}, "powerpoint": {".pptx", ".ppt"}, "ppt": {".pptx", ".ppt"},
            "spreadsheet": {".xlsx", ".xls", ".csv"}, "excel file": {".xlsx", ".xls", ".csv"},
            "word file": {".docx", ".doc"}, "word document": {".docx", ".doc"},
            "document": {".pdf", ".docx", ".doc", ".txt", ".pptx", ".xlsx", ".md", ".odt"},
            "video": {".mp4", ".mkv", ".mov", ".avi", ".webm"}, "song": {".mp3", ".wav", ".m4a", ".flac", ".aac"},
        }.get(kind)
        words = [w for w in re.split(r"[\s_\-.]+", query.lower()) if len(w) > 1 and w not in ("the", "my", "file")]
        if not words:
            return []
        roots = [self.documents_dir()] + [Path.home() / d for d in ("Desktop", "Downloads", "Pictures", "Music", "Videos")]
        if os.environ.get("OneDrive"):
            roots += [Path(os.environ["OneDrive"]) / "Desktop", Path(os.environ["OneDrive"]) / "Pictures"]
        skip = {"node_modules", "appdata", "__pycache__", "venv", ".venv", "site-packages", ".git", "$recycle.bin"}
        found: dict[str, Path] = {}
        deadline = time.monotonic() + seconds
        for root in dict.fromkeys(r for r in roots if r.exists()):
            for dirpath, dirnames, filenames in os.walk(root):
                if time.monotonic() > deadline:
                    break
                depth = len(Path(dirpath).relative_to(root).parts)
                dirnames[:] = [d for d in dirnames if d.lower() not in skip and not d.startswith(".") and depth < 5]
                names = dirnames if kind == "folder" else filenames
                for name in names:
                    stem = name.lower().rsplit(".", 1)[0] if kind != "folder" else name.lower()
                    if all(w in stem for w in words) and (exts is None or Path(name).suffix.lower() in exts):
                        p = Path(dirpath) / name
                        found[str(p).lower()] = p
        def rank(p: Path):
            exact = p.stem.lower() == " ".join(words)
            try:
                mtime = p.stat().st_mtime
            except OSError:
                mtime = 0
            return (not exact, -mtime)
        return sorted(found.values(), key=rank)[:limit]

    # ── Windows settings ──────────────────────────────────────────────────────

    def set_theme(self, dark: bool) -> None:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                            0, winreg.KEY_SET_VALUE) as k:
            for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
                winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, 0 if dark else 1)
        result = ctypes.c_size_t()   # tell open apps and the taskbar to repaint
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "ImmersiveColorSet", 2, 200, ctypes.byref(result))

    def radio(self, kind: str, state: str) -> str:
        """Turn Wi-Fi or Bluetooth On/Off through the Windows radio API (no admin needed), or read 'Status'.
        Returns Windows' answer: Allowed / DeniedByUser / DeniedBySystem / Unspecified / missing / On / Off."""
        kind = {"wifi": "WiFi", "bluetooth": "Bluetooth"}[kind]
        state = {"on": "On", "off": "Off", "status": "Status"}[state]
        script = RADIO_PS.replace("__KIND__", kind).replace("__STATE__", state)
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, text=True, timeout=30, creationflags=CREATE_NO_WINDOW)
        return (out.stdout.strip().splitlines() or ["Unspecified"])[-1]

    def recycle_bin_count(self) -> int:
        from ctypes import wintypes

        class SHQUERYRBINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]
        info = SHQUERYRBINFO(ctypes.sizeof(SHQUERYRBINFO), 0, 0)
        ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
        return int(info.i64NumItems)

    def empty_recycle_bin(self) -> None:
        ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x1 | 0x2 | 0x4)  # no confirm, progress or sound

    # ── Windows (the on-screen kind) ──────────────────────────────────────────

    def show_desktop(self) -> None:
        u = ctypes.windll.user32
        u.keybd_event(0x5B, 0, 0, 0)       # Win + D
        u.keybd_event(0x44, 0, 0, 0)
        u.keybd_event(0x44, 0, 2, 0)
        u.keybd_event(0x5B, 0, 2, 0)

    def window_action(self, action: str) -> str | None:
        import pygetwindow as gw
        w = gw.getActiveWindow()
        if not w or not w.title or "proton" in w.title.lower():
            return None
        (w.minimize if action == "minimize" else w.maximize)()
        return w.title

    def focus_window(self, spoken: str) -> str | None:
        """Bring the first window whose title mentions the app to the front."""
        import pygetwindow as gw
        name = DEFAULT_ALIASES.get(spoken, spoken).lower()
        for w in gw.getAllWindows():
            title = (w.title or "").lower()
            if title and (spoken in title or name in title) and "proton" not in title:
                hwnd = w._hWnd
                u = ctypes.windll.user32
                u.ShowWindow(hwnd, 9)                      # SW_RESTORE
                u.keybd_event(0x12, 0, 0, 0)               # a tap of Alt lets us take focus
                u.SetForegroundWindow(hwnd)
                u.keybd_event(0x12, 0, 2, 0)
                return w.title
        return None
