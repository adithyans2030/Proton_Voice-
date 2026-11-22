"""Windows itself: sign out, dark mode, Wi-Fi and Bluetooth, recycle bin, windows on screen, finding files,
network and uptime."""
from __future__ import annotations

from pathlib import Path

import requests

from proton.reply import Reply, confirm
from proton.skills.base import skill
from proton.windows import SAFE_TO_OPEN


@skill("power.logoff")
def logoff(s, intent):
    def do():
        s.pc.logoff()
        return Reply("Signing you out.")
    return confirm("Sign out of Windows? Unsaved work will be lost.", do)


@skill("theme.set")
def theme(s, intent):
    dark = intent.slots.get("mode", "dark") == "dark"
    s.pc.set_theme(dark)
    return Reply(f"{'Dark' if dark else 'Light'} mode on.")


@skill("radio.set")
def radio(s, intent):
    kind, state = intent.slots["kind"], intent.slots["state"]
    name = "Wi-Fi" if kind == "wifi" else "Bluetooth"
    try:
        result = s.pc.radio(kind, state)
    except Exception:
        return Reply(f"I couldn't reach the {name} controls.")
    if result == "Allowed":
        return Reply(f"{name} is {state}.")
    if result == "missing":
        return Reply(f"This PC doesn't seem to have {name}, or it's switched off in the device settings.")
    if result.startswith("Denied"):
        return Reply(f"Windows won't let apps change {name}. Allow it under Settings, Privacy, Radios.")
    return Reply(f"Windows didn't confirm the {name} change.")


@skill("recycle.empty")
def recycle(s, intent):
    count = s.pc.recycle_bin_count()
    if not count:
        return Reply("The recycle bin is already empty.")

    def do():
        s.pc.empty_recycle_bin()
        return Reply("Recycle bin emptied.")
    return confirm(f"Permanently delete the {count} item{'s' if count != 1 else ''} in the recycle bin? "
                   "This can't be undone.", do)


@skill("window.desktop")
def desktop(s, intent):
    s.pc.show_desktop()
    return Reply("")


@skill("window.minimize", "window.maximize")
def window(s, intent):
    action = intent.name.split(".")[1]
    title = s.pc.window_action(action)
    return Reply("" if title else "There's no window to " + action + ".")


@skill("window.focus")
def focus(s, intent):
    name = intent.slots.get("name", "")
    title = s.pc.focus_window(name)
    if title:
        return Reply("")
    opened = s.pc.open_app(name)    # not open yet? start it, like a person would
    return Reply(f"{name.capitalize()} wasn't open, so I've started it." if opened else f"I couldn't find {name}.")


def _where(path: Path) -> str:
    parent = path.parent.name or str(path.parent)
    return f"in {parent}"


@skill("files.find")
def find(s, intent):
    query, kind = intent.slots["query"], intent.slots.get("kind", "file")
    hits = s.pc.find_files(query, kind)
    if not hits:
        return Reply(f"I couldn't find a {kind} called {query} in your Documents, Desktop, Downloads or Pictures.")
    best = hits[0]
    if best.is_dir():
        s.pc.open_file(best)
        what = f"Opening the {best.name} folder {_where(best)}."
    elif best.suffix.lower() in SAFE_TO_OPEN:
        s.pc.open_file(best)
        what = f"Opening {best.name} {_where(best)}."
    else:   # programs and scripts are shown, never started by voice
        s.pc.reveal(best)
        what = f"I found {best.name} {_where(best)} and showed it in File Explorer."
    if len(hits) > 1:
        what += f" There {'is' if len(hits) == 2 else 'are'} {len(hits) - 1} other match{'es' if len(hits) > 2 else ''} too."
    return Reply(what)


@skill("net.ip")
def ip(s, intent):
    if intent.slots.get("public"):
        try:
            public = s.net.get_text("https://api.ipify.org").strip()
        except requests.RequestException:
            return Reply("I can't reach the internet to check your public address.")
        return Reply(f"Your public IP address is {' dot '.join(public.split('.'))}.")
    local = s.pc.local_ip()
    if not local:
        return Reply("You're not connected to a network.")
    return Reply(f"Your local IP address is {' dot '.join(local.split('.'))}.")


@skill("net.status")
def net_status(s, intent):
    wifi = s.pc.wifi_name()
    try:
        ok = s.net.get_status("https://www.google.com/generate_204") < 400
    except requests.RequestException:
        ok = False
    where = f" on {wifi}" if wifi else ""
    return Reply(f"You're online{where}." if ok else f"You're connected{where}, but the internet isn't reachable."
                 if wifi else "You're offline.")


@skill("system.uptime")
def uptime(s, intent):
    secs = int(s.pc.uptime_seconds())
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    mins = rem // 60
    parts = [f"{n} {u}{'s' if n != 1 else ''}" for n, u in ((days, "day"), (hours, "hour"), (mins, "minute")) if n]
    text = " and ".join(parts[-2:]) if len(parts) <= 2 else f"{parts[0]}, {parts[1]} and {parts[2]}"
    advice = " A restart now and then keeps things quick." if days >= 7 else ""
    return Reply(f"Your PC has been on for {text or 'less than a minute'}.{advice}")


@skill("system.top")
def top(s, intent):
    procs = s.pc.top_processes(3)
    if not procs:
        return Reply("I couldn't read the running programs.")
    parts = [f"{name} with {mb / 1024:.1f} gigabytes" if mb >= 1024 else f"{name} with {mb:.0f} megabytes"
             for name, mb in procs]
    return Reply("The biggest memory users are " + ", ".join(parts[:-1]) + " and " + parts[-1] + ".")
