"""Smart-home devices, each defined in config.toml by an "on" and an "off" URL (IFTTT, Home Assistant, a plug API)."""
from __future__ import annotations

import difflib

import requests

from proton.reply import Reply
from proton.skills.base import skill


@skill("home.set")
def set_device(s, intent):
    devices = s.settings.devices
    spoken, state = intent.slots.get("device", ""), intent.slots.get("state", "on")
    if not devices:
        return Reply(f"I don't have any smart devices set up yet, so I can't turn {state} the {spoken}. "
                     "Add them under smart home devices in the config file.")
    name = spoken if spoken in devices else next(
        (n for n in devices if spoken in n or n in spoken), None) or next(
        iter(difflib.get_close_matches(spoken, list(devices), n=1, cutoff=0.6)), None)
    if not name:
        return Reply(f"I don't know a device called {spoken}. I know {', '.join(devices)}.")
    url = devices[name].get(state)
    if not url:
        return Reply(f"The {name} has no {state} address in the config file.")
    try:
        code = s.net.get_status(url)
    except requests.RequestException:
        return Reply(f"I couldn't reach the {name}.")
    return Reply(f"Turned {state} the {name}." if code < 400 else f"The {name} didn't respond properly. It said {code}.")
