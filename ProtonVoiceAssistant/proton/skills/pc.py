"""PC control: volume, brightness, media, apps, screenshots, power, system info."""
from __future__ import annotations

from proton.reply import Reply, confirm
from proton.skills.base import skill


@skill("volume.get")
def volume_get(s, intent):
    return Reply(f"Volume is at {s.pc.get_volume()} percent.")


@skill("volume.set")
def volume_set(s, intent):
    level = intent.slots.get("level")
    if level is None:
        return volume_get(s, intent)
    if level > 100:
        return Reply("Volume goes up to 100.")
    return Reply(f"Volume {s.pc.set_volume(level)}.")


@skill("volume.up", "volume.down")
def volume_step(s, intent):
    step = intent.slots.get("step", 10) * (1 if intent.name == "volume.up" else -1)
    return Reply(f"Volume {s.pc.set_volume(s.pc.get_volume() + step)}.")


@skill("volume.mute")
def mute(s, intent):
    s.pc.set_mute(True)
    return Reply("")  # speaking "muted" through a muted speaker is pointless; the robot shows it


@skill("volume.unmute")
def unmute(s, intent):
    s.pc.set_mute(False)
    return Reply("Sound is back on.")


@skill("brightness.set", "brightness.up", "brightness.down")
def brightness(s, intent):
    try:
        if intent.name == "brightness.set":
            level = s.pc.set_brightness(intent.slots["level"])
        else:
            current = s.pc.get_brightness()
            if current is None:
                return Reply("I can't read this screen's brightness.")
            step = intent.slots.get("step", 20) * (1 if intent.name == "brightness.up" else -1)
            level = s.pc.set_brightness(current + step)
    except Exception:
        return Reply("I can't change the brightness of this screen. External monitors often don't allow it.")
    return Reply(f"Brightness {level} percent.")


@skill("media.playpause")
def playpause(s, intent):
    s.pc.media_key("playpause")
    return Reply("")


@skill("media.next")
def next_track(s, intent):
    s.pc.media_key("next")
    return Reply("")


@skill("media.previous")
def prev_track(s, intent):
    s.pc.media_key("previous")
    return Reply("")


@skill("app.open")
def app_open(s, intent):
    name = intent.slots.get("name") or ""
    opened = s.pc.open_app(name)
    if not opened:
        return Reply(f"I couldn't find an app or website called {name}.")
    return Reply(f"Opening {opened.title() if opened.islower() else opened}.")


@skill("app.close")
def app_close(s, intent):
    name = intent.slots.get("name")
    closed = s.pc.close_app(name)
    if not closed:
        return Reply(f"I couldn't find an open {name} window." if name else "There's no window to close.")
    return Reply("Closed." if len(closed) == 1 else f"Closed {len(closed)} windows.")


@skill("screenshot")
def screenshot(s, intent):
    s.pc.screenshot()
    return Reply("Screenshot saved in your Pictures, in the Screenshots folder.")


@skill("media.stop")
def stop_media(s, intent):
    s.pc.media_key("stop")
    return Reply("")


@skill("power.lock")
def lock(s, intent):
    s.pc.lock()
    return Reply("Locking.")


@skill("power.sleep")
def sleep_pc(s, intent):
    def do():
        s.pc.sleep()
        return Reply("Good night.")
    return confirm("Put the computer to sleep?", do)


@skill("power.shutdown", "power.restart")
def shutdown(s, intent):
    restart = intent.name == "power.restart"
    verb = "restart" if restart else "shut down"

    def do():
        s.pc.shutdown(restart=restart, delay=30)
        return Reply(f"The computer will {verb} in 30 seconds. Say {s.settings.wake_words}, cancel the shutdown, to stop it.")
    return confirm(f"Are you sure you want to {verb} the computer? Unsaved work will be lost.", do)


@skill("power.abort")
def abort(s, intent):
    return Reply("Shutdown cancelled." if s.pc.abort_shutdown() else "There's no shutdown scheduled.")


@skill("system.battery")
def battery(s, intent):
    b = s.pc.battery()
    if b is None:
        return Reply("This PC doesn't have a battery.")
    state = "and charging" if b.power_plugged else "on battery"
    text = f"Battery is at {round(b.percent)} percent, {state}."
    if not b.power_plugged and b.secsleft and b.secsleft > 0 and b.secsleft != float("inf"):
        h, m = divmod(int(b.secsleft) // 60, 60)
        text += f" About {h} hour{'s' if h != 1 else ''} and {m} minutes left." if h else f" About {m} minutes left."
    return Reply(text)


@skill("system.status")
def status(s, intent):
    st = s.pc.stats()
    text = (f"CPU is at {round(st['cpu'])} percent and memory at {round(st['ram'])} percent. "
            f"You have {st['disk_free_gb']:.0f} gigabytes free on the main drive.")
    if st["ram"] > 90:
        text += " Memory is nearly full; closing a few apps would help."
    return Reply(text)


@skill("window.active")
def active(s, intent):
    title = s.pc.active_window()
    return Reply(f"You're looking at {title}." if title else "I can't tell which window is active.")


@skill("clipboard.read")
def clipboard(s, intent):
    text = (s.pc.clipboard() or "").strip()
    if not text:
        return Reply("Your clipboard is empty.")
    if len(text) > 300:
        return Reply(f"Your clipboard has {len(text.split())} words. It starts: {text[:250]}")
    return Reply(f"Your clipboard says: {text}")
