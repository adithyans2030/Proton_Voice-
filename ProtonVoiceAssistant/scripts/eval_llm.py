"""Check the LLM fallback on requests the rules don't catch (needs Ollama running).

    python scripts\\eval_llm.py
Prints, per case: whether the rules alone matched, what the LLM rewrote it to, the final intent, and timing.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from proton.config import load_settings  # noqa: E402
from proton.dialog import READ_ONLY  # noqa: E402
from proton.llm import LLM  # noqa: E402
from proton.nlu.parse import normalize  # noqa: E402
from proton.nlu.rules import parse  # noqa: E402

CASES = [  # (what the user says, the intent we want; "chat" = should be answered, not acted on)
    ("could you wake me from my nap in like twenty minutes", "alarm.set"),
    ("it's way too loud in here", "volume.down"),
    ("make it a bit quieter, like thirty percent", "volume.set"),
    ("fire up spotify", "app.open"),
    ("i need to remember to buy eggs", "reminder.set"),
    ("i should probably write down that i owe priya 200 rupees", "note.add"),
    ("ugh, this song again", "media.next"),
    ("give me a bit more light on the screen", "brightness.up"),
    ("what's the plan for tomorrow", "calendar.list"),
    ("it's too bright, my eyes hurt", "brightness.down"),
    ("let me know in 15 minutes that the laundry is done", "reminder.set"),
    ("i can't hear anything", "volume.up"),
    ("put on some taylor swift", "music.play"),
    ("how's it looking outside", "weather.get"),
    ("i'm leaving my desk, secure the computer", "power.lock"),
    ("skip this one, i hate it", "media.next"),
    ("jot down that the meeting moved to friday", "note.add"),
    ("give me a countdown of 5 minutes", "timer.set"),
    ("why is the sky blue", "chat"),
    ("i'm bored", "chat"),
    ("what's a good name for a cat", "chat"),
    ("i'm feeling a bit stressed about exams", "chat"),
]


def main():
    s = load_settings()
    llm = LLM(s.llm_url, sys.argv[1] if len(sys.argv) > 1 else s.llm_model)   # optional: model to test
    if not llm.available():
        print(f"Ollama / {s.llm_model} not available at {s.llm_url}")
        return 1
    llm.warm()
    ok = 0
    for text, want in CASES:
        direct = parse(normalize(text))
        t = time.perf_counter()
        if direct:
            got, note = direct.name, "(rules)"
        else:
            kind, cmd = llm.rewrite(text)
            intent = parse(normalize(cmd)) if cmd else None
            if intent and kind == "question" and intent.name not in READ_ONLY:   # same rule as dialog.py
                intent = None
            got, note = (intent.name if intent else "chat"), f"-> {kind}: {cmd!r}"
        dt = time.perf_counter() - t
        hit = got == want
        ok += hit
        print(f"{'OK ' if hit else 'BAD'} {dt:4.1f}s  {text!r:58} {got:16} {note}")
    print(f"\n{ok}/{len(CASES)} correct")
    t = time.perf_counter()
    first = None
    for i, sentence in enumerate(llm.chat_stream([{"role": "user", "content": "Why is the sky blue?"}], s.user_name)):
        if first is None:
            first = time.perf_counter() - t
        print("   chat:", sentence)
    print(f"chat: first sentence after {first:.1f}s, whole answer {time.perf_counter() - t:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
