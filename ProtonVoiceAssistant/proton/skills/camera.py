"""Camera skills: what's in view, is a certain thing there, how many people, and reading a paper you hold up."""
from __future__ import annotations

import logging

from proton.reply import Reply
from proton.skills.base import skill
from proton.vision import CameraError, describe, known_object, spoken

log = logging.getLogger("proton.skills.camera")


def _look(s):
    try:
        return s.pc.camera_look(s.settings.models_dir), None
    except CameraError as exc:
        return None, Reply(str(exc))


@skill("camera.look")
def look(s, intent):
    seen, problem = _look(s)
    if problem:
        return problem
    return Reply(f"I can see {describe(seen)}." if seen else "I don't recognise anything in view.")


@skill("camera.find")
def find(s, intent):
    want = known_object(intent.slots["object"])
    if want is None:
        return Reply(f"I haven't learned to recognise {intent.slots['object']}.")
    seen, problem = _look(s)
    if problem:
        return problem
    hits = [x for x in seen if x.name == want]
    if not hits:
        return Reply(f"No, I can't see {spoken(want)}.")
    if len(hits) > 1:
        return Reply(f"Yes, I can see {spoken(want, len(hits))}.")
    # the picture isn't mirrored, so its left is on your right when you face the camera
    x = hits[0].x
    where = "on your right" if x < 0.35 else "on your left" if x > 0.65 else "in the middle"
    return Reply(f"Yes, I can see {spoken(want)}, {where} as you face the camera.")


@skill("camera.count")
def count(s, intent):
    seen, problem = _look(s)
    if problem:
        return problem
    n = sum(x.name == "person" for x in seen)
    return Reply("I can't see anyone." if not n else f"I can see {spoken('person', n) if n > 1 else 'one person'}.")


@skill("camera.read")
def read(s, intent):
    try:
        lines = s.pc.camera_read()
    except CameraError as exc:
        return Reply(str(exc))
    except Exception as exc:
        log.exception("reading through the camera failed")
        return Reply(f"I couldn't read that: {exc}.")
    if not lines:
        return Reply("I can't make out any text. Hold it closer to the camera, flat and in good light.")
    text = " ".join(lines)
    s.state["last_text"] = text
    if len(text) <= 350:
        return Reply(f"It says: {text}")
    return Reply(f"There's a lot of text. It starts: {text[:300].rsplit(' ', 1)[0]}... "
                 "Say copy that for the whole text.")
