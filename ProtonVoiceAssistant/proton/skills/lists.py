"""To-do list and quick notes."""
from __future__ import annotations

import difflib

from proton.nlu.rules import Intent
from proton.reply import Reply, ask, confirm
from proton.skills.base import skill


def _todos(s):
    return s.store("todo", {"items": []})


@skill("todo.add")
def todo_add(s, intent):
    item = intent.slots.get("item")
    if not item:
        return ask("What should I add?", lambda raw, norm: todo_add(s, Intent("todo.add", {"item": norm})))

    def add(data):
        if any(i["text"].lower() == item.lower() for i in data["items"]):
            return False
        data["items"].append({"text": item, "added": s.now().isoformat(timespec="seconds")})
        return True
    added = _todos(s).update(add)
    return Reply(f"I've added {item} to your list." if added else f"{item.capitalize()} is already on your list.")


@skill("todo.list")
def todo_list(s, intent):
    items = _todos(s).load()["items"]
    if not items:
        return Reply("Your to-do list is empty.")
    names = [i["text"] for i in items]
    head = f"You have {len(names)} thing{'s' if len(names) > 1 else ''} on your list: "
    shown = names[:8]
    text = head + (shown[0] if len(shown) == 1 else ", ".join(shown[:-1]) + " and " + shown[-1]) + "."
    if len(names) > 8:
        text += f" Plus {len(names) - 8} more."
    return Reply(text)


@skill("todo.done")
def todo_done(s, intent):
    item = intent.slots.get("item", "")
    items = _todos(s).load()["items"]
    texts = [i["text"].lower() for i in items]
    match = next((t for t in texts if t == item), None) or \
        next((t for t in texts if item in t or t in item), None) or \
        next(iter(difflib.get_close_matches(item, texts, n=1, cutoff=0.6)), None)
    if not match:
        return Reply(f"I couldn't find {item} on your list.")

    def remove(data):
        data["items"] = [i for i in data["items"] if i["text"].lower() != match]
    _todos(s).update(remove)
    return Reply(f"Done. I've taken {match} off your list.")


@skill("todo.clear")
def todo_clear(s, intent):
    n = len(_todos(s).load()["items"])
    if not n:
        return Reply("Your to-do list is already empty.")

    def do():
        _todos(s).save({"items": []})
        return Reply("Your to-do list is cleared.")
    return confirm(f"Clear all {n} items from your to-do list?", do)


def _notes(s):
    return s.store("notes", {"notes": []})


@skill("note.add")
def note_add(s, intent):
    text = intent.slots.get("text")
    if not text:
        return ask("What's the note?", lambda raw, norm: note_add(s, Intent("note.add", {"text": raw.strip()})))
    _notes(s).update(lambda d: d["notes"].append({"text": text, "at": s.now().isoformat(timespec="seconds")}))
    return Reply("Got it, I've saved that note.")


@skill("note.read")
def note_read(s, intent):
    notes = _notes(s).load()["notes"]
    if not notes:
        return Reply("You don't have any notes yet.")
    last = notes[-3:][::-1]
    lead = "Your latest note: " if len(last) == 1 else f"Your latest {len(last)} notes. "
    return Reply(lead + " ... ".join(n["text"].rstrip(".") + "." for n in last))
