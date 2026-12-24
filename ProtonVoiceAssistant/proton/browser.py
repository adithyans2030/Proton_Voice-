"""A browser Nebula can drive, through Microsoft's Playwright MCP server (github.com/microsoft/playwright-mcp,
Apache-2.0; installed by setup in %LOCALAPPDATA%\\Proton\\browser, needs Node.js).

The server is a small Node program started the first time it's needed. We talk to it the MCP way: one JSON-RPC
message per line over its stdin/stdout. It opens its own visible Chrome window with an empty, temporary
profile: none of your logins, cookies or history are in it, and nothing is kept when it closes.

Pages are described as an outline of their parts, each with a reference, which is what clicking uses:
    - link "Learn more" [ref=e12]
"""
from __future__ import annotations

import atexit
import difflib
import ipaddress
import json
import logging
import queue
import re
import shutil
import subprocess
import threading
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("proton.browser")
CLICKABLE = {"link", "button", "checkbox", "radio", "tab", "menuitem", "option", "switch", "combobox", "searchbox",
             "textbox", "treeitem"}
TYPEABLE = {"textbox", "searchbox", "combobox", "spinbutton"}
_ELEMENT = re.compile(r'^\s*- \'?([a-z]+)(?: "((?:[^"\\]|\\.)*)")?([^:]*)\[ref=([\w-]+)\][^:]*:?\s*(.*)$')


class BrowserError(RuntimeError):
    """The message is meant to be spoken."""


@dataclass
class Element:
    role: str
    name: str
    ref: str


def outline(snapshot: str) -> tuple[list[Element], str]:
    """(things you can click or type in, the readable text) from a page snapshot."""
    elements, text = [], []
    for line in snapshot.splitlines():
        m = _ELEMENT.match(line)
        if m:
            role, name, _, ref, inline = m.groups()
            name = (name or "").replace('\\"', '"') or (inline.strip().strip('"') if role in CLICKABLE else "")
            if role in CLICKABLE:
                elements.append(Element(role, name, ref))
            words = " ".join(dict.fromkeys(w for w in (name, inline.strip().strip('"')) if w))
        else:
            m = re.match(r'^\s*- (?:text: |heading |paragraph: |listitem: )(.*)$', line)
            words = re.sub(r"\[[^\]]*\]:?", "", m.group(1)).strip().strip('"') if m else ""
        if words and (not text or text[-1] != words):
            text.append(words)
    return elements, "\n".join(text)


def best_match(elements: list[Element], wanted: str, roles: set[str], exact: bool = False) -> Element | None:
    """The element whose name fits what was said (small mishearings are fine, a different number never is);
    None if nothing is close. exact: only the very name, for the agent, because you approved that name."""
    def plain(t):
        return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()
    want = plain(wanted)
    scored = []
    for e in elements:
        name = plain(e.name)
        if e.role not in roles or not name or not want:
            continue
        if name != want and (exact or re.findall(r"\d+", want) != re.findall(r"\d+", name)):
            continue
        score = 1.0 if name == want else difflib.SequenceMatcher(None, name, want).ratio()
        if name != want and re.search(rf"\b{re.escape(want)}\b", name):
            score = max(score, 0.85 + 0.1 * len(want) / len(name))
        scored.append((score, e))
    best = max(scored, key=lambda p: p[0], default=(0, None))      # the first one wins a tie
    return best[1] if best[0] >= 0.85 else None


def is_local(url: str) -> bool:
    """This PC or the home network (a router's admin page): not for the agent, which web pages can influence."""
    host = (urllib.parse.urlparse(url).hostname or "").rstrip(".").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".lan", ".home", ".internal")) or "." not in host:
        return True
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        return False


class Browser:
    def __init__(self, folder: Path, command: list[str] | None = None):
        self.folder, self._command = folder, command
        self._proc: subprocess.Popen | None = None
        self._replies: queue.Queue = queue.Queue()
        self._lock = threading.RLock()
        self._id = 0
        atexit.register(self.close)

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    # ── the MCP connection ───────────────────────────────────────────────────

    def _start(self) -> None:
        command = self._command
        if command is None:
            cli = self.folder / "node_modules" / "@playwright" / "mcp" / "cli.js"
            node = shutil.which("node")
            if node is None or not cli.exists():
                raise BrowserError("My browser helper isn't installed. Run the setup script first; it needs Node.js.")
            command = [node, str(cli), "--browser", "chrome", "--isolated", "--image-responses", "omit",
                       "--snapshot-mode", "none", "--viewport-size", "1280x800", "--timeout-navigation", "30000"]
        self._replies = replies = queue.Queue()
        self._proc = proc = subprocess.Popen(
            command, cwd=self.folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        def pump():
            for line in proc.stdout:
                try:
                    replies.put(json.loads(line))
                except json.JSONDecodeError:
                    log.debug("browser helper said %r", line[:200])
            replies.put(None)
        threading.Thread(target=pump, name="browser-read", daemon=True).start()
        self._request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "nebula", "version": "1.0"}}, 20)
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _send(self, message: dict) -> None:
        try:
            self._proc.stdin.write(json.dumps(message) + "\n")
            self._proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise BrowserError("My browser helper stopped working.") from exc

    def _request(self, method: str, params: dict, timeout: float) -> dict:
        self._id += 1
        self._send({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params})
        while True:
            try:
                reply = self._replies.get(timeout=timeout)
            except queue.Empty:
                self.close()             # its late answer must not be taken for the next one's
                raise BrowserError("The browser took too long to answer.") from None
            if reply is None:
                self._proc = None
                raise BrowserError("My browser helper stopped working.")
            if reply.get("id") == self._id and "method" not in reply:
                if "error" in reply:
                    raise BrowserError(f"The browser refused: {reply['error'].get('message', 'unknown error')}")
                return reply["result"]

    def _tool(self, name: str, args: dict, timeout: float = 45) -> str:
        with self._lock:
            if not self.running:
                self._start()
            result = self._request("tools/call", {"name": name, "arguments": args}, timeout)
        text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
        if result.get("isError"):
            log.warning("%s failed: %s", name, text[:500])
            first = re.sub(r"\x1b\[[0-9;]*m", "", text.replace("### Error", "")).strip().splitlines() or ["unknown"]
            raise BrowserError("The browser couldn't do that: " + first[0].removeprefix("Error: ")[:160])
        return text

    # ── what Nebula can do with it ───────────────────────────────────────────

    def page(self) -> tuple[str, str, list[Element], str]:
        """(title, address, elements, readable text) of the open page."""
        raw = self._tool("browser_snapshot", {})
        title, url = (re.search(rf"^- Page {k}: (.*)$", raw, re.M) for k in ("Title", "URL"))
        elements, text = outline(raw.split("```yaml", 1)[-1].rsplit("```", 1)[0])
        return title.group(1) if title else "", url.group(1) if url else "", elements, text

    def open(self, url: str) -> tuple[str, str, list[Element], str]:
        if urllib.parse.urlparse(url).scheme not in ("http", "https"):
            raise BrowserError("I can only open web addresses.")
        self._tool("browser_navigate", {"url": url})
        return self.page()

    def _find(self, wanted: str, roles: set[str], what: str, exact: bool = False) -> Element:
        if not self.running:
            raise BrowserError("I don't have a page open. Ask me to browse to a site first.")
        elements = self.page()[2]
        found = best_match(elements, wanted, roles, exact)
        if found is None and roles is TYPEABLE and not exact:              # "the search box" when the page has just one box
            boxes = [e for e in elements if e.role in roles]
            found = boxes[0] if len(boxes) == 1 else \
                next((e for e in boxes if "search" in wanted.lower()
                      and (e.role == "searchbox" or "search" in e.name.lower())), None)
        if found is None:
            raise BrowserError(f"I can't find {what} called {wanted} on this page.")
        return found

    def click(self, wanted: str, exact: bool = False) -> str:
        e = self._find(wanted, CLICKABLE, "anything", exact)
        self._tool("browser_click", {"element": e.name or e.role, "target": e.ref})
        return e.name

    def type(self, text: str, field: str, submit: bool = False, exact: bool = False) -> str:
        try:
            e = self._find(field, TYPEABLE, "a box", exact)
        except BrowserError:
            # some sites keep the search box behind a "Search" button until you click it
            if exact or not self.running or best_match(self.page()[2], field, {"link", "button"}) is None:
                raise
            self.click(field)
            e = self._find(field, TYPEABLE, "a box")
        self._tool("browser_type", {"element": e.name or e.role, "target": e.ref, "text": text, "submit": submit})
        return e.name or field

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            proc.stdin.close()                   # the server closes its Chrome window and exits
            proc.wait(8)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
