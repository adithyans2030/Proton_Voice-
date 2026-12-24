"""Writing for you: documents in Notepad, code in VS Code (run only after you say yes), typing, clipboard.

Long jobs answer in two parts ("On it." straight away, then the result) because the local model can
take 10-60 seconds to write a page or a program.
"""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path

from proton.llm import OllamaBroken
from proton.reply import Reply, confirm
from proton.skills.base import skill

log = logging.getLogger("proton.writing")

LANGS = [  # (words that pick it, language name for the prompt, file extension)
    (r"\bhtml\b|\bweb ?page\b|\bwebsite\b|\blanding page\b", "HTML (one self-contained file with inline CSS and JavaScript)", ".html"),
    (r"\bjavascript\b|\bnode\b|\bjs\b", "JavaScript (Node.js)", ".js"),
    (r"\btypescript\b", "TypeScript", ".ts"),
    (r"\bjava\b", "Java", ".java"),
    (r"\bc sharp\b|\bc#\b", "C#", ".cs"),
    (r"\bc\s?plus\s?plus\b|\bcpp\b", "C++", ".cpp"),
    (r"\bsql\b|\bquery\b", "SQL", ".sql"),
    (r"\bbash\b|\bshell script\b", "Bash", ".sh"),
    (r"\bpowershell\b", "PowerShell", ".ps1"),
    (r"\bcss\b", "CSS", ".css"),
]
STOP = {"a", "an", "the", "that", "which", "to", "for", "me", "my", "in", "with", "and", "of", "python", "script",
        "program", "code", "function", "simple", "small", "basic", "write", "create", "make", "build", "app", "using"}

CODE_SYSTEM = ("You are an expert programmer. Write complete, working, well-structured code with short comments. "
               "Reply with ONLY one code block and nothing before or after it.")
DOC_SYSTEM = ("You write documents for the user, ready to paste into Notepad: plain text, no markdown, no asterisks, "
              "no hashes, no title like 'Here is'. Use sensible paragraphs. Keep it concise unless asked otherwise.")


def _folder(s, kind: str) -> Path:
    folder = s.pc.documents_dir() / "Proton" / kind
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _slug(text: str, fallback: str) -> str:
    words = [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP]
    return "_".join(words[:5]) or fallback


def _unique(folder: Path, stem: str, ext: str) -> Path:
    path = folder / f"{stem}{ext}"
    n = 2
    while path.exists():
        path = folder / f"{stem}_{n}{ext}"
        n += 1
    return path


def _strip_command(raw: str, patterns: list[str]) -> str:
    text = raw.strip()
    for p in patterns:
        text = re.sub(p, "", text, flags=re.I).strip()
    return text


def _llm_or_reply(s):
    if s.llm is None:
        return Reply("I need my language model for that, and it isn't running. Is Ollama started?")
    return None


# ── Documents in Notepad ─────────────────────────────────────────────────────

@skill("write.notepad")
def write_notepad(s, intent):
    raw = intent.slots.get("_raw", intent.slots["text"])
    if intent.slots.get("literal"):
        text = _strip_command(raw, [r"^\W*(?:(?:hey |ok |okay |hi )?(?:omi|jarvis)\W*)?(?:open notepad and )?(?:write|type|put|jot)(?: me| down)?\s+",
                                    r"\s+(?:in|into|on|to)\s+(?:a\s+)?(?:new\s+)?(?:notepad|text file|file|document)(?: file)?[.!]?$"])
        path = _unique(_folder(s, "Writing"), time.strftime("note_%Y-%m-%d_%H%M"), ".txt")
        path.write_text(text + "\n", encoding="utf-8")
        s.pc.open_in_notepad(path)
        return Reply("Done, it's in Notepad.")
    if (r := _llm_or_reply(s)) is not None:
        return r
    request = intent.slots["text"]

    def work():
        yield "On it."
        user = s.settings.user_name
        today = s.now().strftime("%A, %d %B %Y")
        facts = f" Today is {today}." + (f" The author's name is {user}; sign with it." if user else "")
        try:
            text = s.llm.generate(DOC_SYSTEM + facts, f"Write {request}.", num_predict=900)
        except Exception as exc:
            log.warning("writing failed: %s", exc)
            yield str(exc) if isinstance(exc, OllamaBroken) else "Sorry, my language model didn't answer."
            return
        text = re.sub(r"^\s*(?:sure|certainly|here(?:'s| is)[^\n]*)[:!.]?\s*\n", "", text, flags=re.I).strip()
        text = re.sub(r"[*#`]+", "", text)
        if user:   # small models still leave placeholders; fill the ones we know
            text = re.sub(r"\[(?:your|my) (?:full )?name\]", user, text, flags=re.I)
        text = re.sub(r"\[(?:today'?s )?date\]", today, text, flags=re.I)
        path = _unique(_folder(s, "Writing"), _slug(request, "document"), ".txt")
        path.write_text(text + "\n", encoding="utf-8")
        s.state["last_text"] = text
        s.pc.open_in_notepad(path)
        yield f"Done. It's open in Notepad, about {len(text.split())} words. I saved it in Documents, Proton, Writing."
    return Reply(sentences=work())


# ── Typing ───────────────────────────────────────────────────────────────────

@skill("type.text")
def type_text(s, intent):
    raw = intent.slots.get("_raw", intent.slots["text"])
    text = _strip_command(raw, [r"^\W*(?:(?:hey |ok |okay |hi )?(?:omi|jarvis)\W*)?(?:type|dictate|write)(?: out| in)?(?: this| the following)?[:,]?\s*"])
    if not text:
        return Reply("What should I type?")
    time.sleep(0.4)          # let focus settle back on your window
    s.pc.type_text(text)
    return Reply("")


@skill("clipboard.copy")
def copy(s, intent):
    text = s.state.get("last_text")
    if not text:
        return Reply("There's nothing to copy yet.")
    s.pc.set_clipboard(text)
    return Reply("Copied.")


# ── Code ─────────────────────────────────────────────────────────────────────

def _language(request: str) -> tuple[str, str]:
    for pattern, name, ext in LANGS:
        if re.search(pattern, request):
            return name, ext
    return "Python 3 (standard library only unless the task needs more)", ".py"


def extract_code(text: str) -> str:
    m = re.search(r"```[\w+#.-]*\s*\n(.*?)```", text, flags=re.S)
    if m:
        return m.group(1).rstrip() + "\n"
    return re.sub(r"^```[\w+#.-]*\s*|```\s*$", "", text.strip()).rstrip() + "\n"


@skill("code.write")
def code_write(s, intent):
    if (r := _llm_or_reply(s)) is not None:
        return r
    request = intent.slots["request"]
    lang, ext = _language(request)

    def work():
        yield "Writing the code now. This can take a minute."
        try:
            text = s.llm.generate(CODE_SYSTEM, f"Write {lang} code for this request: {request}", num_predict=1800,
                                  model=s.settings.code_model, timeout=300)
        except Exception as exc:
            log.warning("code generation failed: %s", exc)
            yield str(exc) if isinstance(exc, OllamaBroken) else "Sorry, my language model didn't answer."
            return
        code = extract_code(text)
        path = _unique(_folder(s, "Code"), _slug(request, "program"), ext)
        path.write_text(code, encoding="utf-8")
        s.state["last_code"] = str(path)
        editor = s.pc.open_in_editor(path)
        lines = code.count("\n")
        runnable = ext in (".py", ".js", ".html")
        yield (f"Done. {lines} lines in {path.name}, open in {editor}." +
               (" Have a look, then say run it if you want to try it." if runnable else ""))
    return Reply(sentences=work())


@skill("code.run")
def code_run(s, intent):
    last = s.state.get("last_code")
    if not last or not Path(last).exists():
        return Reply("I haven't written any code yet. Ask me to write some first.")
    path = Path(last)
    if path.suffix == ".html":
        s.pc.open_file(path)
        return Reply("Opening it in your browser.")
    runner = {".py": ["py", path.name], ".js": ["node", path.name]}.get(path.suffix)
    if runner is None:
        return Reply(f"I can run Python, JavaScript and web pages. Open {path.name} in its own tool to run it.")

    def do():
        s.pc.run_in_terminal(runner, path.parent)
        return Reply("Running it in a new window.")
    return confirm(f"This runs {path.name} on your computer. Did you check the code, and should I run it?", do,
                   on_no="Okay, I won't run it.")
