"""Rule-based understanding: normalized text -> Intent(name, slots), or None if no rule matches.

Rules are tried in order; a builder may return None to let later rules try. Anything that falls
through goes to the local LLM (see llm.py), which may rewrite it into one of these phrasings.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from proton.nlu.parse import DURATION_SPAN, parse_duration


@dataclass
class Intent:
    name: str
    slots: dict = field(default_factory=dict)


_RULES: list[tuple[re.Pattern, object]] = []


def rule(*patterns: str):
    def register(fn):
        for p in patterns:
            _RULES.append((re.compile(p), fn))
        return fn
    return register


def parse(text: str) -> Intent | None:
    text = text.strip()
    if not text:
        return None
    for pattern, builder in _RULES:
        m = pattern.search(text)
        if m:
            intent = builder(m, text)
            if intent is not None:
                return intent
    return None


def _clean(s: str | None) -> str:
    s = (s or "").strip()
    s = re.sub(r"^(?:the|a|an|my|to|that)\s+", "", s)
    return s.strip()


def _strip_duration(s: str) -> str:
    return re.sub(r"\s+", " ", DURATION_SPAN.sub(" ", s)).strip()


_TIME_PHRASE = (r"(?:(?:at|by|on|for|until)\s+[\w:]+(?:\s+(?:am|pm|oclock))?(?:\s+\d{2})?"
                r"|tomorrow|today|tonight|noon|midnight|this (?:morning|afternoon|evening)"
                r"|(?:next |on )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
                r"|in the (?:morning|afternoon|evening)|day after tomorrow)")


def _strip_time(s: str) -> str:
    s = re.sub(r"\b(?:at |by |for )?(?:half|quarter) (?:past|to) \d{1,2}(?:\s*(?:am|pm))?", " ", s)
    s = re.sub(r"\b" + _TIME_PHRASE + r"\b", " ", s)
    s = re.sub(r"\b\d{1,2}(?::\d{2})?\s*(?:am|pm|oclock)\b", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return re.sub(r"(?:\s+(?:at|on|by|for|until))+$", "", s).strip()


# ── Conversation control ─────────────────────────────────────────────────────

@rule(r"^(?:stop|stop it|stop that|quiet|be quiet|shut up|enough|that's enough|thats enough|silence|"
      r"stop talking|ok stop|alright stop|stop the alarm|stop the timer|turn off the alarm|dismiss)$")
def _stop(m, t):
    return Intent("stop")


@rule(r"^(?:cancel|never mind|nevermind|forget it|nothing|no thanks|no thank you|that's all|thats all|"
      r"that's it|thats it|i'm done|im done|bye|goodbye|good bye|exit)$")
def _cancel(m, t):
    return Intent("cancel")


@rule(r"^(?:yes|yeah|yep|yup|sure|ok|okay|do it|go ahead|confirm|correct|right|please do|"
      r"yes please|of course|absolutely|send it|yes send it)$")
def _yes(m, t):
    return Intent("yes")


@rule(r"^(?:no|nope|nah|don't|dont|no don't|no dont|don't do it|dont do it|negative|wait no)$")
def _no(m, t):
    return Intent("no")


@rule(r"^(?:repeat|repeat that|say that again|what did you say|come again|pardon)$")
def _repeat(m, t):
    return Intent("repeat")


@rule(r"^(?:help|what can you do|what are your skills|what do you do|how can you help(?: me)?)$",
      r"^what(?: all| else)?(?: things)? do$",                       # "what can you do" without the politeness
      r"^(?:what|which)(?: are)?(?: all)?(?: the| your)?(?: \w+)? (?:features|abilities|skills|functions)"
      r"(?: do you have| have you got| you have)?$",
      r"^(?:list|show|tell me)(?: me)?(?: all)?(?: of)? your (?:features|abilities|skills|functions|commands)$")
def _help(m, t):
    return Intent("help")


@rule(r"^(?:stop listening|go to sleep|mute (?:yourself|the mic(?:rophone)?)|turn off (?:the )?mic(?:rophone)?)$")
def _sleep(m, t):
    return Intent("assistant.sleep")


_HOLOGRAM = r"(?: the| your| my)? (?:hologram|holographic (?:view|mode|display|orb|interface)|hologram (?:view|mode)|orb)"


@rule(r"^(?:enter|open|show|show me|launch|start|bring up|switch to|go to|display|activate)" + _HOLOGRAM + r"$",
      r"^hologram(?: view| mode)?(?: on)?$")
def _ui_hologram(m, t):
    return Intent("ui.hologram")


@rule(r"^(?:exit|leave|close|closed|clothes|toasts?|hide|stop|turn off|deactivate)" + _HOLOGRAM + r"$", r"^hologram off$")
def _ui_hologram_off(m, t):
    return Intent("ui.hologram_off")


# What the hologram can do, by voice (the same as its buttons, keys and hand gestures).
_ORB = r"(?:(?:the|your|my) )?(?:hologram|orb|view|sphere|globe)"
_GESTURES = r"(?:(?:the|my|your) )?(?:hand (?:gestures?|tracking|controls?)|gestures?|gesture (?:mode|controls?))"


@rule(r"^zoom (?P<z>in|out)(?: (?:on|of|to))?(?: " + _ORB + r")?(?: (?:a (?:bit|little)(?: more)?|more|again|further))?$",
      r"^make " + _ORB + r" (?P<z2>bigger|larger|smaller)$")
def _holo_zoom(m, t):
    return Intent("ui.holo", {"action": "out" if "out" in (m[1] or "") or "smaller" in t else "in"})


@rule(r"^(?:spin|rotate)(?: (?:it|" + _ORB + r"))?(?: (?:a?round|again))?(?: to)?(?: the)?(?: (?:left|right))?$",
      r"^turn " + _ORB + r"(?: (?:a?round|to))?(?: the)?(?: (?:left|right))?$")
def _holo_spin(m, t):
    side = re.search(r"\b(?:left|right)$", t)
    return Intent("ui.holo", {"action": f"spin_{side[0]}" if side else "spin"})


@rule(r"^stop (?:the )?(?:spinning|rotating|turning)(?: (?:it|" + _ORB + r"))?$")
def _holo_still(m, t):
    return Intent("ui.holo", {"action": "spin_stop"})


@rule(r"^(?:reset|cent(?:er|re)) (?:" + _ORB + r"|the zoom)(?: view)?$")
def _holo_reset(m, t):
    return Intent("ui.holo", {"action": "reset"})


@rule(r"^(?:turn|switch) (?P<a>on|off) " + _GESTURES + r"$", r"^(?:turn |switch )?" + _GESTURES + r" (?P<b>on|off)$",
      r"^(?P<on>enable|start|activate|use|open)?(?: )?" + _GESTURES + r"$",
      r"^(?P<off>disable|stop|deactivate|close|exit) " + _GESTURES + r"$",
      # "gestures" is often heard as "justice"; only after on/off words, where justice makes no sense
      r"^(?:turn|switch) (?P<c>on|off|up)(?: hand)? (?:justices?|just his|districts|tissues)$",
      r"^(?:open|enable|start|activate)(?: hand)? (?:justices?|districts|tissues)$",
      r"^(?P<off2>close|disable|stop|exit)(?: hand)? (?:justices?|districts|tissues)$",
      r"^(?:let me )?(?P<hands>control|move|use) (?:it|" + _ORB + r") with my hands?$")
def _holo_gestures(m, t):
    g = m.groupdict()
    off = g.get("off") or g.get("off2") or "off" in (g.get("a"), g.get("b")) or g.get("c") in ("off", "up")
    return Intent("ui.holo", {"action": "gestures_off" if off else "gestures_on"})


@rule(r"^(?:be|make (?:yourself|the hologram)|(?:show )?the hologram(?: in)?) full ?screen$",
      r"^(?:go|make (?:it|yourself)|be|get) (?:big|bigger|large|larger)$", r"^expand(?: yourself| the hologram)?$")
def _ui_large(m, t):
    return Intent("ui.console")


@rule(r"^(?:go|make (?:it|yourself)|be|get) (?:small|smaller|tiny)$",
      r"^(?:go )?back to (?:the|your) corner$")
def _ui_small(m, t):
    return Intent("ui.compact")


# Switch the desktop robot between its small floating view and the full console ("space") view.
_VIEW_THINGS = r"(?:space|console|interface|hud|command (?:center|centre)|big view|full view)"


@rule(r"^(?:enter|open|show|launch|start|bring up|switch to|go to|show me)(?: the| your| my)? " + _VIEW_THINGS +
      r"(?: mode| view)?$")
def _ui_console(m, t):
    return Intent("ui.console")


@rule(r"^(?:exit|leave|close|hide|minimi[sz]e|shrink)(?: the| your| my)? " + _VIEW_THINGS + r"(?: mode| view)?$",
      r"^(?:go |switch )?(?:back )?(?:to )?(?:compact|small|mini) (?:mode|view)$")
def _ui_compact(m, t):
    return Intent("ui.compact")


# ── Routines and memory (before reminders, so "every day at 7 remind me to ..." is a routine) ──

_WEEKDAY_NAMES = r"monday|tuesday|wednesday|thursday|friday|saturday|sunday"


@rule(r"\b(?:what|which|list|show|tell me)\b.*\broutines?\b", r"^(?:my )?routines$")
def _routine_list(m, t):
    return Intent("routine.list")


@rule(r"^(?:delete|remove|cancel|stop|turn off|get rid of) (?P<which>.*?)\broutines?\b(?P<rest>.*)$")
def _routine_delete(m, t):
    which = (m.group("which") + " " + m.group("rest")).strip()
    return Intent("routine.delete", {"which": which, "all": bool(re.search(r"\ball\b", which))})


@rule(r"\b(?:every|each) (?:day|morning|afternoon|evening|night|week ?day|weekend|" + _WEEKDAY_NAMES + r")s?\b",
      r"\bon (?:" + _WEEKDAY_NAMES + r")s\b")
def _routine_add(m, t):
    return Intent("routine.add", {"text": t})


@rule(r"^(?:when|whenever|if) i say (?P<phrase>.+?) (?:i mean|it means|that means|you should|i want you to|please)\s+(?P<cmd>.+)$")
def _shortcut_teach(m, t):
    return Intent("shortcut.teach", {"phrase": m.group("phrase").strip(), "command": m.group("cmd").strip()})


@rule(r"^(?:no|nope|not that|wrong|that's wrong|thats wrong|that's not what i meant|thats not what i meant)"
      r"(?: (?:i (?:meant|said|wanted|asked for)|i want))\s+(?P<cmd>.+)$",
      r"^i (?:meant|said)\s+(?P<cmd>.+)$")
def _shortcut_correct(m, t):
    return Intent("shortcut.correct", {"command": m.group("cmd").strip()})


@rule(r"^what (?:shortcuts|phrases) (?:do you know|have you (?:learned|learnt))\b", r"^(?:list|show)(?: me)? (?:my |your |the )?shortcuts$",
      r"^what have you learned to do$")
def _shortcut_list(m, t):
    return Intent("shortcut.list")


@rule(r"^forget (?:the |that )?shortcut(?: for)?(?: (?P<phrase>.+))?$")
def _shortcut_forget(m, t):
    return Intent("shortcut.forget", {"phrase": (m.group("phrase") or "").strip()})


@rule(r"^what (?:did|have) you (?:just |recently )?(?:learn|learned|learnt|pick up|picked up)\b",
      r"^what(?:'s| is) new in your memory$")
def _memory_recent(m, t):
    return Intent("memory.recent")


@rule(r"^(?:stop remembering|don'?t remember (?:this|that|anything)(?: for now)?|pause (?:your )?memory|"
      r"incognito(?: mode)?(?: on)?|stop learning)$")
def _memory_pause(m, t):
    return Intent("memory.pause")


@rule(r"^(?:start remembering(?: again)?|resume (?:your )?memory|you can remember (?:again|now|things again)|"
      r"incognito(?: mode)? off|start learning(?: again)?)$")
def _memory_resume(m, t):
    return Intent("memory.resume")


@rule(r"^what (?:did|have) (?:i|we) (?:ask|asked|tell|told|say|said|talk|talked|discuss|discussed)\b",
      r"\bwhat did we talk about\b", r"^do you remember (?:when|what|the)\b", r"\bdid i (?:ask|tell) you\b",
      r"\bwhat (?:was|were) (?:the|that|those) .+? (?:you|that you) (?:suggested|recommended|told me about|mentioned)\b")
def _memory_recall(m, t):
    return Intent("memory.recall", {"query": t})


@rule(r"\bwhat do you (?:know|remember) about me\b", r"^what have you remembered$",
      r"\bwhat(?:'s| is) in your memory\b", r"^what do you remember$")
def _memory_list(m, t):
    return Intent("memory.list")


@rule(r"^forget (?:everything|all of it|all that|all)(?: you know| you remember| about me)?$")
def _memory_forget_all(m, t):
    return Intent("memory.forget", {"all": True})


@rule(r"^forget (?:that |about )?(?P<fact>(?!it$).{3,})$")
def _memory_forget(m, t):
    return Intent("memory.forget", {"fact": m.group("fact")})


@rule(r"^remember (?:that )?(?P<fact>(?!to\b).{3,})$")
def _memory_add(m, t):
    return Intent("memory.add", {"fact": m.group("fact")})


@rule(r"^snooze(?: (?:it|the alarm|alarm|that|the timer))?(?: for (?P<n>\d+) (?:minutes?|mins?))?$")
def _snooze(m, t):
    return Intent("alarm.snooze", {"minutes": int(m.group("n")) if m.group("n") else 9})


@rule(r"^(?:good morning|morning|daily briefing|(?:give me )?(?:my|a|the) (?:daily |morning )?(?:briefing|brief|rundown)|"
      r"brief me|status report|catch me up|what(?:'s| is) my day(?: looking)? like|how(?:'s| does) my day look(?:ing)?(?: like)?)$")
def _briefing(m, t):
    return Intent("briefing")


# ── Writing, code and typing (before "open ...", so "open notepad and write ..." lands here) ──

_CODE_WORDS = (r"(?:code|program|script|function|class|app|website|web page|webpage|html|css|python|javascript|"
               r"typescript|java|c sharp|sql|query|algorithm|bash|powershell|game|api|regex|dockerfile)")


@rule(r"^(?:open (?:vs code|visual studio code|code|notepad) and )?(?:write|create|generate|make|build|code|program)"
      r"(?: me| us)? (?P<req>.*\b" + _CODE_WORDS + r"\b.*)$")
def _code_write(m, t):
    req = m.group("req").strip()
    if re.match(r"^(?:a |an |my |some )?(?:\w+ )?(?:note|reminder|e ?mail|letter|list|to do|message|story|poem|essay|"
                r"speech|paragraph|summary|report|article|bio|caption|toast)s?\b", req):
        return None
    return Intent("code.write", {"request": req})


@rule(r"^(?:run|execute|test|start|launch) (?:it|that|the code|the script|the program|my code|this code|the app|this)$")
def _code_run(m, t):
    return Intent("code.run")


@rule(r"^(?:open notepad and )?(?:write|type|draft|compose|put|jot)(?: me| down)? (?P<what>.+?) (?:in|into|on|to) "
      r"(?:a )?(?:new )?(?:notepad|text file|file|document)(?: file)?$",
      r"^open notepad and (?:write|type|draft|compose|put|jot)(?: me| down)? (?P<what>.+)$",
      r"^(?:write|draft|compose|prepare)(?: me| up)? (?P<what>(?:a|an|some|my) (?:\w+ ){0,3}(?:letter|essay|poem|story|"
      r"application|speech|paragraph|summary|report|resume|cv|article|blog post|caption|bio|introduction|"
      r"proposal|toast|thank you note|apology)s?\b.*)$")
def _compose(m, t):
    what = m.group("what").strip()
    literal = not re.match(r"^(?:a|an|some|my|me a|me an)\b", what) and not re.search(r"\babout\b", what)
    return Intent("write.notepad", {"text": what, "literal": literal})


@rule(r"^(?:type|enter|write) (?P<text>.+?) (?:in|into|in to) (?:the )?(?P<field>[a-z0-9 ]+?) (?:box|field|bar)"
      r"(?P<submit> and (?:press|hit) enter| and (?:submit|search))?$")
def _browser_type(m, t):
    return Intent("browser.type", {"text": m.group("text"), "field": m.group("field"),
                                   "submit": bool(m.group("submit"))})


@rule(r"^(?:type|dictate|type out|type in|write out)(?: this| the following)? (?P<text>.+)$")
def _type(m, t):
    return Intent("type.text", {"text": m.group("text")})


@rule(r"^(?:copy (?:that|it|this|what you said|the answer)(?: to (?:the |my )?clipboard)?|copy to (?:the )?clipboard)$")
def _copy(m, t):
    return Intent("clipboard.copy")


# ── Copied text -> audio file ────────────────────────────────────────────────

@rule(r"^(?:narrate|record) (?:my |the )?(?:clipboard|copied text|text i copied|what i copied)$",
      r"^(?:turn|convert|make) (?:my |the )?(?:clipboard|copied text|text i copied|what i copied) (?:in ?to|to) "
      r"(?:an? )?(?:audio|recording|audio ?book|audio file|voice recording)$",
      r"^(?:make|create) (?:an? )?(?:audio file|recording|audio recording|audio) (?:of|from) "
      r"(?:my |the )?(?:clipboard|copied text|text i copied|what i copied)$")
def _narrate(m, t):
    return Intent("narrate.clipboard")


# ── The camera and Nebula's own browser ──────────────────────────────────────

_CAMERA = r"(?: (?:through|with|on|in|from|using) (?:the |my |your )?(?:camera|webcam))"


@rule(r"^(?:what|who)(?: (?:do|can|are))?(?: you)? see(?:ing)?(?: right now| now)?" + _CAMERA + r"?$",
      r"^(?:have a |take a )?look(?: around| at (?:me|this))?" + _CAMERA + r"$", r"^look around(?: the room)?$",
      r"^what(?:'s| is) (?:in front of (?:you|the camera|the laptop)|(?:on|in) (?:the |my )?(?:camera|webcam))$",
      r"^what am i holding(?: up)?$")
def _camera_look(m, t):
    return Intent("camera.look")


@rule(r"^how many people (?:(?:do|can) )?(?:you )?(?:see|are (?:here|there|in (?:the|this|my) room))" + _CAMERA + r"?$",
      r"^is (?:anyone|anybody|someone|somebody) (?:here|there|behind me|in (?:the|this|my) room)$")
def _camera_count(m, t):
    return Intent("camera.count")


@rule(r"^(?:do you )?see (?:a |an |any |my |the )?(?P<o>[a-z ]+?)(?P<cam>" + _CAMERA + r")?$",
      r"^is there (?:a |an |any )?(?P<o>[a-z ]+?)(?P<cam>" + _CAMERA + r")$")
def _camera_find(m, t):
    from proton.vision import known_object
    if known_object(m.group("o")) or m.group("cam"):       # "can you see a problem with this" is for chat
        return Intent("camera.find", {"object": m.group("o")})
    return None


@rule(r"^read (?:this|that|it|what i(?:'m| am) holding)" + _CAMERA + r"$",
      r"^read (?:this|the|my) (?:paper|letter|label|sign|receipt|card|book|packet|note i(?:'m| am) holding)" + _CAMERA + r"?$",
      r"^what does (?:this|the) (?:paper|letter|label|sign|receipt|card|packet) say$")
def _camera_read(m, t):
    return Intent("camera.read")


@rule(r"^browse (?:to )?(?:the )?(?P<site>.+?)(?: (?:website|site))?$",
      r"^(?:open|go to) (?P<site>.+?) in your (?:own )?browser$")
def _browser_open(m, t):
    if re.search(r"\b(?:and|then)\b", m.group("site")):
        return None                                        # several steps: a job for the agent
    return Intent("browser.open", {"site": m.group("site")})


@rule(r"^(?:click|press|tap)(?: on)?(?: the)? (?P<target>.+?)(?: (?:button|link|tab|checkbox))?$")
def _browser_click(m, t):
    if re.search(r"\b(?:and|then)\b", m.group("target")):
        return None
    return Intent("browser.click", {"target": m.group("target")})


@rule(r"^(?:stop|finish) browsing$", r"^close (?:your|nebula's) (?:own )?browser$")
def _browser_close(m, t):
    return Intent("browser.close")


# ── The screen (before "open ...", "copy that", maths) ──────────────────────

_SCREEN_THING = r"(?:screen|window|page|article|email|mail|document|doc|text|chat|message|pdf|website|site|post|thread)"


@rule(r"^(?:summari[sz]e|sum up|give me (?:a |the )?(?:summary|gist) of|tl ?dr)(?: (?:this|that|the|my))?(?: "
      + _SCREEN_THING + r")?(?: for me)?$", r"^what(?:'s| is) the gist(?: of (?:this|that))?$")
def _screen_summary(m, t):
    return Intent("screen.summary")


@rule(r"^(?:read|read out|read me)(?: what(?:'s| is) on)? (?:my |the |this )?(?:screen|window|page)(?: out| to me)?$",
      r"^read (?:this|that|it)(?: out)?(?: to me| for me)?$", r"^what does (?:it|this|that)(?: screen| window| page)? say$")
def _screen_read(m, t):
    return Intent("screen.read")


@rule(r"^copy (?:the |all the |all )?text (?:on|from|in) (?:my |the |this )?" + _SCREEN_THING + r"$",
      r"^copy (?:what(?:'s| is) on )?(?:my |the )?screen$")
def _screen_copy(m, t):
    return Intent("screen.copy")


@rule(r"^what(?:'s| is) on (?:my |the )?screen$", r"^what am i looking at$", r"^(?:can you )?see my screen$",
      r"^look at (?:my |the |this )?(?:screen|window|page)$", r"^what(?:'s| is) (?:this|that)(?: window| page)?$")
def _screen_describe(m, t):
    return Intent("screen.describe")


@rule(r"^what (?:does|do) (?:this|that|the) (?:error|message|warning|code|line|notification|popup)s?"
      r"(?: on (?:my|the) screen)? mean$",
      r"^explain (?:this|that|the) (?:error|message|warning|code|screen|page|function|chart|table|graph|email|text)"
      r"(?: to me)?(?: on (?:my|the) screen)?$",
      r"^(?:how do i|how can i|how to) fix (?:this|that) (?:error|problem|issue|bug)$",
      r"^what(?:'s| is) wrong (?:here|with (?:this|my) code)$",
      r"\b(?:on (?:my|the) screen|(?:in|on|from|according to) this " + _SCREEN_THING + r"|(?:this|that) (?:email|mail|article|document|page|"
      r"chat|message|error|code|website|post) (?:say|says|mean|means|about))\b")
def _screen_ask(m, t):
    # "close this window", "reply to this email" etc. are commands, not questions about the screen
    if re.match(r"^(?:close|minimi[sz]e|maximi[sz]e|switch|open|go to|bookmark|scroll|zoom|save|print|share|delete|"
                r"reply|send|forward|take|turn)\b", t):
        return None
    return Intent("screen.ask", {"question": t})


# ── Calculations, conversions, chance ────────────────────────────────────────

_AMOUNT = r"(?P<n>\d+(?:\.\d+)?|a|an|one)"


@rule(r"^(?:convert |change |what(?:'s| is) |how much is |how many \w+ (?:is|are) )?" + _AMOUNT +
      r" (?P<frm>[a-z][a-z ]*?) (?:to|in|into|in to) (?P<to>[a-z][a-z ]*?)(?: please)?$",
      r"^how many (?P<to>[a-z][a-z ]*?) (?:are )?(?:there )?(?:in|is|make|makes) " + _AMOUNT + r" (?P<frm>[a-z][a-z ]*)$")
def _convert(m, t):
    from proton.nlu.maths import currency, unit
    n = m.group("n")
    amount = 1.0 if n in ("a", "an", "one") else float(n)
    frm, to = m.group("frm").strip(), m.group("to").strip()
    if unit(frm) and unit(to):
        return Intent("calc.convert", {"amount": amount, "from": frm, "to": to})
    if currency(frm) and currency(to):
        return Intent("calc.currency", {"amount": amount, "from": currency(frm), "to": currency(to)})
    return None


@rule(r"^(?:what(?:'s| is)|whats|calculate|compute|how much is|solve|work out|evaluate|find)\s+.+$", r"^[\d(].*$",
      r"^-\d", r"^(?:the )?(?:square|cube) root of .+$", r"^(?:the )?factorial of .+$")
def _calc(m, t):
    from proton.nlu.maths import to_expression
    expr = to_expression(t)
    return Intent("calc.math", {"expression": expr}) if expr else None


@rule(r"\b(?:flip|toss) a coin\b", r"^heads or tails$")
def _coin(m, t):
    return Intent("random.coin")


@rule(r"\broll (?:a |the |(?P<n>\d) )?(?:dice|die)\b")
def _dice(m, t):
    return Intent("random.dice", {"count": int(m.group("n") or 1)})


@rule(r"\b(?:pick|choose|give me|generate|say) a random number(?: (?:between|from) (?P<a>\d+) (?:and|to) (?P<b>\d+))?")
def _random_number(m, t):
    return Intent("random.number", {"low": int(m.group("a") or 1), "high": int(m.group("b") or 100)})


# ── Windows itself ───────────────────────────────────────────────────────────

@rule(r"^(?:log ?off|log ?out|sign ?out|sign me out|log me out)(?: of (?:the |my )?(?:computer|pc|windows|laptop))?$")
def _logoff(m, t):
    return Intent("power.logoff")


@rule(r"\b(?:turn on|enable|switch to|use|activate|go|put on|change to) (?:the )?(?P<mode>dark|light) (?:mode|theme)\b",
      r"\b(?:turn off|disable|deactivate) (?:the )?(?P<off>dark|light) (?:mode|theme)\b",
      r"^(?P<bare>dark|light) (?:mode|theme)(?: on)?$")
def _theme(m, t):
    g = m.groupdict()
    mode = g.get("mode") or g.get("bare") or ("light" if g.get("off") == "dark" else "dark")
    return Intent("theme.set", {"mode": mode})


@rule(r"^(?:turn|switch) (?P<s>on|off) (?:the |my )?(?P<k>wi ?fi|bluetooth)$",
      r"^(?:turn|switch) (?:the |my )?(?P<k2>wi ?fi|bluetooth) (?P<s2>on|off)$",
      r"^(?P<v>enable|disable|connect|disconnect) (?:the |my )?(?P<k3>wi ?fi|bluetooth)$")
def _radio(m, t):
    g = m.groupdict()
    kind = (g.get("k") or g.get("k2") or g.get("k3")).replace(" ", "")
    state = g.get("s") or g.get("s2") or ("on" if g.get("v") in ("enable", "connect") else "off")
    return Intent("radio.set", {"kind": "wifi" if kind == "wifi" else "bluetooth", "state": state})


@rule(r"\b(?:empty|clear|clean)(?: out)? (?:the |my )?(?:recycle bin|recycling bin|trash|bin)\b")
def _recycle(m, t):
    return Intent("recycle.empty")


@rule(r"^(?:minimi[sz]e (?:all|everything|all (?:the )?windows|all (?:my )?apps)|show (?:me )?(?:the |my )?desktop|"
      r"go to (?:the )?desktop|hide (?:all|everything|all windows)|close all(?: the| my)? (?:windows|apps)|"
      r"clear (?:the |my )?screen)$")
def _desktop(m, t):
    return Intent("window.desktop")


@rule(r"^minimi[sz]e(?: this| the| that| current)?(?: window| app)?$")
def _minimize(m, t):
    return Intent("window.minimize")


@rule(r"^(?:maximi[sz]e|full ?screen|make (?:it|this|this window) (?:full ?screen|bigger))(?: this| the| that)?(?: window| app)?$")
def _maximize(m, t):
    return Intent("window.maximize")


@rule(r"^(?:switch|go back|change|jump|flip) (?:over )?to (?:the |my )?(?P<app>.+?)(?: window| app| tab)?$")
def _focus(m, t):
    if re.search(r"\b(?:mode|theme|tab)\b", m.group("app")):
        return None
    return Intent("window.focus", {"name": m.group("app")})


@rule(r"^(?P<verb>find|search for|look for|locate|where is|where's|wheres|open)(?: my| the| a)? (?P<kind>file|document|pdf|"
      r"photo|picture|image|presentation|powerpoint|ppt|spreadsheet|excel file|word file|word document|folder|video|song)s?"
      r"(?P<named> (?:called|named|titled|with the name|about))? (?P<q>.+)$")
def _find_file(m, t):
    if m.group("verb") == "open" and not m.group("named"):
        return None                     # "open file explorer" is an app, not a file search
    return Intent("files.find", {"query": m.group("q").strip(), "kind": m.group("kind")})


@rule(r"\bmy (?P<pub>public |external |internet )?ip(?: address)?\b", r"^(?:what(?:'s| is) )?(?:the |my )?ip(?: address)?$")
def _ip(m, t):
    return Intent("net.ip", {"public": bool(m.groupdict().get("pub"))})


@rule(r"\b(?:am i (?:connected|online)|is (?:the |my )?(?:internet|wi ?fi|network|connection) (?:working|connected|on|up|"
      r"down|ok)|internet (?:connection|status)|check (?:the |my )?(?:internet|connection|network))\b")
def _internet(m, t):
    return Intent("net.status")


@rule(r"\b(?:uptime|how long (?:has|have) (?:my |the |this )?(?:pc|computer|laptop|system) been (?:on|running|up))\b")
def _uptime(m, t):
    return Intent("system.uptime")


@rule(r"\b(?:what(?:'s| is) (?:using|eating|hogging|taking(?: up)?) (?:up )?(?:all )?(?:my |the )?(?:memory|ram|cpu|"
      r"processor)|top processes|what(?:'s| is) slowing (?:down )?(?:my |the )?(?:pc|computer|laptop)(?: down)?|"
      r"which apps? (?:is|are) using)\b")
def _top(m, t):
    return Intent("system.top")


# ── Time and date ────────────────────────────────────────────────────────────

@rule(r"^(?:what(?:'s| is)? the time|what time is it|tell me the time|time|current time|what time it is)(?: now| right now)?$")
def _time(m, t):
    return Intent("time.now")


@rule(r"^(?:what(?:'s| is)? (?:the |today's |todays )?(?:date|day)(?: today)?|what day is (?:it|today)|"
      r"which day is (?:it|today)|today's date|todays date)$")
def _date(m, t):
    return Intent("date.today")


# ── Timers ───────────────────────────────────────────────────────────────────

@rule(r"\b(?:cancel|stop|delete|remove|clear) (?:all )?(?:(?:the|my) )?(?:(?P<label>[\w ]+?) )?timers?\b")
def _timer_cancel(m, t):
    label = _clean(m.group("label"))
    return Intent("timer.cancel", {"label": None if label in ("", "all", "all the", "all my") else label,
                                   "all": " all " in f" {t} "})


@rule(r"\b(?:how (?:much|long)(?: time)? (?:is )?left|time left|how long until|remaining time)\b.*\btimer",
      r"^(?:how much time is left|how long is left|check (?:my |the )?timers?|what(?:'s| is) left on (?:my |the )?timer)$")
def _timer_remaining(m, t):
    return Intent("timer.remaining")


@rule(r"\btimer\b", r"\bcount ?down\b")
def _timer_set(m, t):
    if re.search(r"\b(?:cancel|stop|delete|remove|left|remaining)\b", t):
        return None
    seconds = parse_duration(t)
    if seconds is None:   # "set a timer for 5" means 5 minutes, as on a smart speaker
        bare = re.search(r"\bfor (\d+(?:\.\d+)?)$", t) or re.search(r"^(\d+(?:\.\d+)?) timer$", t)
        if bare:
            seconds = int(float(bare.group(1)) * 60)
    label = None
    lm = re.search(r".*\b(?:for|called|named|labell?ed)\s+(?:the\s+)?(?P<l>[a-z][a-z ]*?)(?:\s+timer)?$", _strip_duration(t))
    if lm and lm.group("l") not in ("a", "an", "the", "timer", "me"):
        label = lm.group("l")
    lm2 = re.search(r"\b(?:set|start)?\s*(?:a |an )?(?P<l>[a-z]+(?: [a-z]+)?) timer\b", _strip_duration(t))
    if not label and lm2 and lm2.group("l") not in ("a", "an", "the", "set a", "start a", "set", "start", "new"):
        label = re.sub(r"^(?:set|start|a|an|the)\s+", "", lm2.group("l"))
        if label in ("set", "start", "a", "an", "new"):
            label = None
    return Intent("timer.set", {"seconds": seconds, "label": label})


# ── Alarms ───────────────────────────────────────────────────────────────────

@rule(r"\b(?:cancel|delete|remove|turn off|clear) (?:all )?(?:(?:my|the) )?alarms?\b")
def _alarm_cancel(m, t):
    return Intent("alarm.cancel", {"all": "all" in t, "text": t})


@rule(r"\b(?:what|which|list|show|tell me)\b.*\balarms?\b", r"\bany alarms?\b", r"^(?:my )?alarms$")
def _alarm_list(m, t):
    return Intent("alarm.list")


_IN = r"\b(?:in|after)\s+(?:like\s+|about\s+|around\s+|roughly\s+|just\s+|exactly\s+)?(?=\d|an?\b|half\b)"


def _relative_seconds(t: str) -> int | None:
    """Seconds for 'in 20 minutes' / 'in like 20 minutes' (relative), else None."""
    return parse_duration(t) if re.search(_IN, t) else None


@rule(r"\balarm\b", r"\bwake me(?: up)?\b")
def _alarm_set(m, t):
    seconds = _relative_seconds(t)
    if seconds:
        return Intent("alarm.set", {"text": t, "in_seconds": seconds})
    return Intent("alarm.set", {"text": t})


# ── Reminders ────────────────────────────────────────────────────────────────

@rule(r"\b(?:what|which|list|show|tell me|read)\b.*\breminders?\b", r"^(?:my )?reminders$",
      r"\bdo i have any reminders\b")
def _reminder_list(m, t):
    return Intent("reminder.list")


@rule(r"\b(?:cancel|delete|remove|clear) (?:all )?(?:(?:my|the) )?reminders?\b")
def _reminder_cancel(m, t):
    return Intent("reminder.cancel", {"all": "all" in t})


_REMIND = (r"remind me|(?:set|add|create) (?:a |an )?reminder|let me know|tell me|alert me|notify me|ping me|"
           r"i (?:need|have|want) to remember|don't let me forget|dont let me forget|make sure i (?:don't|dont) forget")


@rule(r"\bremind me\b", r"\b(?:set|add|create) (?:a |an )?reminder\b",
      r"^(?:let me know|tell me|alert me|notify me|ping me)\b(?=.*" + _IN + r")",
      r"^(?:i (?:need|have|want) to remember|don't let me forget|dont let me forget|make sure i (?:don't|dont) forget)\b")
def _reminder_set(m, t):
    rest = re.sub(r"^.*?\b(?:" + _REMIND + r")\b", "", t).strip()
    seconds = _relative_seconds(rest)
    body = rest
    if seconds:
        body = _strip_duration(re.sub(_IN, "", body))
    body = _strip_time(body)
    body = re.sub(r"^(?:to|about|for)\s+", "", body).strip()   # "that ..." is kept: "remind you that ..."
    body = re.sub(r"\s+(?:to|that|about)$", "", body).strip()
    body = re.sub(r"\b(?:i have|i need) to\b", "to", body) if body.startswith(("i have", "i need")) else body
    return Intent("reminder.set", {"text": body or None, "in_seconds": seconds, "when_text": rest})


# ── To-do list and notes ─────────────────────────────────────────────────────

_LIST = r"(?:to do|to do list|todo|tasks?|task list|shopping list|list)"


@rule(r"^(?:add|put) (?P<item>.+?) (?:to|on|in) (?:my |the )?" + _LIST + r"$")
def _todo_add(m, t):
    return Intent("todo.add", {"item": _clean(m.group("item"))})


@rule(r"^(?:add (?:a )?(?:task|to do)|new (?:task|to do))(?: to (?:my )?" + _LIST + r")?(?:\s+(?P<item>.+))?$")
def _todo_add2(m, t):
    return Intent("todo.add", {"item": _clean(m.group("item")) or None})


@rule(r"^(?:(?:remove|delete|cross off|tick off|check off|mark) (?P<item>.+?)(?: as (?:done|complete|completed|finished))?"
      r"(?: (?:from|off|on) (?:my |the )?" + _LIST + r")?|i (?:finished|completed|did) (?P<item2>.+))$")
def _todo_done(m, t):
    item = _clean(m.group("item") or m.group("item2"))
    if not item or re.search(r"\b(?:alarm|timer|reminder|note|event)s?\b", item):
        return None
    if not re.search(_LIST + r"|\bdone\b|\bcomplete|\bfinished|\bcross off|\btick off|\bcheck off", t):
        return None
    return Intent("todo.done", {"item": item})


@rule(r"^(?:clear|empty|delete) (?:my |the )?(?:whole |entire )?" + _LIST + r"$")
def _todo_clear(m, t):
    return Intent("todo.clear")


@rule(r"\b(?:what(?:'s| is)?|read|show|tell me|list)\b.*\b(?:to do|todo|tasks|task list|shopping list)\b",
      r"^(?:my )?(?:to do list|to do|tasks)$", r"\bwhat do i (?:have|need) to do\b")
def _todo_list(m, t):
    return Intent("todo.list")


@rule(r"^(?:take|make|write|create|add) (?:a )?note(?:\s+(?:that|saying|about))?(?:\s+(?P<text>.+))?$",
      r"^note (?:that |down )?(?P<text>.+)$", r"\b(?:jot|write|note|put) (?:this |it )?down(?: that)?\s+(?P<text>.+)$")
def _note_add(m, t):
    return Intent("note.add", {"text": (m.group("text") or "").strip() or None})


@rule(r"\b(?:read|show|what are|list|what's in|whats in)\b.*\bnotes?\b")
def _note_read(m, t):
    return Intent("note.read")


# ── Volume, brightness, media ────────────────────────────────────────────────

def _number(t: str) -> int | None:
    m = re.search(r"\b(\d{1,3})\b", t)
    return int(m.group(1)) if m else None


@rule(r"^(?:unmute|un mute)(?: the)?(?: volume| sound| audio| pc| computer)?$", r"\bturn (?:the )?sound (?:back )?on\b")
def _unmute(m, t):
    return Intent("volume.unmute")


@rule(r"^mute(?: the)?(?: volume| sound| audio| pc| computer| speakers?)?$", r"\bturn (?:the )?sound off\b")
def _mute(m, t):
    return Intent("volume.mute")


@rule(r"\b(?:what(?:'s| is)? the volume|current volume|volume level|how loud)\b")
def _vol_get(m, t):
    return Intent("volume.get")


@rule(r"\bvolume\b", r"\b(?:louder|quieter|softer)\b", r"\bturn (?:it|this|the music|the sound) (?:up|down)\b",
      r"^turn (?:it )?(?:up|down)$")
def _volume(m, t):
    n = _number(t)
    if re.search(r"\b(?:max|maximum|full|all the way up|100)\b", t) and not re.search(r"\bdown\b", t):
        return Intent("volume.set", {"level": 100})
    if re.search(r"\b(?:set|change|make|put|turn)\b.*\b(?:to|at)\s+\d", t) or re.match(r"^volume (?:to |at )?\d+(?: percent)?$", t):
        return Intent("volume.set", {"level": n})
    if n is not None and re.search(r"\b\d+ percent\b", t) and not re.search(r"\bby\s+\d", t):
        return Intent("volume.set", {"level": n})     # "quieter, like 30 percent" means 30, not minus 30
    step = n if n is not None and re.search(r"\bby\s+\d", t) else 10
    if re.search(r"\b(?:down|lower|decrease|reduce|quieter|softer|less)\b", t):
        return Intent("volume.down", {"step": step})
    if re.search(r"\b(?:up|raise|increase|louder|more|higher)\b", t):
        return Intent("volume.up", {"step": step})
    if n is not None:
        return Intent("volume.set", {"level": n})
    return Intent("volume.get")


@rule(r"\b(?:brightness|brighter|dimmer|dim the screen|brighten)\b")
def _brightness(m, t):
    n = _number(t)
    if n is not None and not re.search(r"\bby\s+\d", t):
        return Intent("brightness.set", {"level": n})
    step = n or 20
    if re.search(r"\b(?:down|lower|decrease|reduce|dim|dimmer|less)\b", t):
        return Intent("brightness.down", {"step": step})
    return Intent("brightness.up", {"step": step})


@rule(r"^(?:next|skip)(?: (?:song|track|video|one|this song|this))?$", r"^play (?:the )?next (?:song|track)$",
      r"^skip\b(?!.*\b(?:ad|ads|intro)\b)")
def _next(m, t):
    return Intent("media.next")


@rule(r"^(?:previous|go back|last|back)(?: (?:song|track|video|one))?$", r"^play (?:the )?previous (?:song|track)$")
def _prev(m, t):
    return Intent("media.previous")


@rule(r"^stop (?:the )?(?:music|song|video|playback|media|playing)$")
def _media_stop(m, t):
    return Intent("media.stop")     # play/pause would *start* music if nothing was playing


@rule(r"^(?:pause|resume|continue|unpause|play)(?: (?:the )?(?:music|song|video|track|playback|media|it))?$",
      r"^pause (?:the )?(?:music|song|video|playback)$")
def _playpause(m, t):
    return Intent("media.playpause")


@rule(r"^play (?P<q>.+?)(?: on youtube)?$", r"^put on (?:some )?(?P<q>(?!the\b|my\b).+?)(?: on youtube)?$",
      r"^(?:i want to|let me|can i) (?:hear|listen to) (?:some )?(?P<q>.+)$")
def _play(m, t):
    return Intent("music.play", {"query": m.group("q").strip()})


# ── Apps, screen, power ──────────────────────────────────────────────────────

@rule(r"\b(?:take|grab|capture) (?:a )?(?:screenshot|screen shot|screen capture|picture of (?:my |the )?screen)\b",
      r"^screenshot$")
def _screenshot(m, t):
    return Intent("screenshot")


@rule(r"\b(?:cancel|abort|stop) (?:the )?(?:shutdown|shut down|restart|reboot)\b")
def _power_abort(m, t):
    return Intent("power.abort")


@rule(r"\b(?:shut ?down|turn off|power off|switch off) (?:the |my )?(?:computer|pc|laptop|system|machine)\b",
      r"^shut ?down$")
def _shutdown(m, t):
    return Intent("power.shutdown")


@rule(r"\b(?:restart|reboot) (?:the |my )?(?:computer|pc|laptop|system|machine)\b", r"^(?:restart|reboot)$")
def _restart(m, t):
    return Intent("power.restart")


@rule(r"\b(?:lock) (?:the |my )?(?:computer|pc|laptop|screen|system|machine|workstation)\b", r"^lock(?: it| up)?$")
def _lock(m, t):
    return Intent("power.lock")


@rule(r"\b(?:put|send) (?:the |my )?(?:computer|pc|laptop|system) to sleep\b",
      r"\b(?:sleep|hibernate) (?:the |my )?(?:computer|pc|laptop|system)\b")
def _sleep_pc(m, t):
    return Intent("power.sleep")


@rule(r"^(?:close|quit|exit) (?:the )?(?:app |application |program )?(?P<app>.+?)(?: app| application| window)?$")
def _close(m, t):
    app = _clean(m.group("app"))
    if app in ("it", "this", "that", "window", "this window", "the window"):
        return Intent("app.close", {"name": None})
    return Intent("app.close", {"name": app})


@rule(r"^(?:open|go to|visit|launch|load|pull up) (?:the )?(?P<site>.+?) (?:website|site|web site|homepage|home page|web page)$")
def _website(m, t):
    return Intent("web.open", {"site": _clean(m.group("site"))})


@rule(r"^(?:open|launch|start|run|fire up|bring up|show me|go to|load) (?:up )?(?:the )?(?:app |application |program |website )?"
      r"(?P<app>.+?)(?: app| application| website| site| please)?$")
def _open(m, t):
    app = _clean(m.group("app"))
    # these have their own skills; "show me the weather" is not an app called "weather"
    if re.match(r"^(?:a |the |my )?(?:timer|alarm|reminder|note|weather|forecast|calendar|schedule|agenda|to do|"
                r"e ?mail|inbox|news|headlines|battery)s?\b", app):
        return None
    return Intent("app.open", {"name": app})


# ── System info ──────────────────────────────────────────────────────────────

@rule(r"\bbattery\b", r"\bhow much (?:charge|power)\b", r"\bam i (?:charging|plugged in)\b")
def _battery(m, t):
    return Intent("system.battery")


@rule(r"\b(?:system (?:status|health|info|information|report)|how(?:'s| is) (?:my |the )?(?:pc|computer|system) "
      r"(?:doing|running)|cpu|processor|ram|memory usage|disk space|storage left|how much (?:memory|ram|space|storage))\b")
def _system(m, t):
    return Intent("system.status")


@rule(r"\bwhat (?:window|app|application|program) (?:is|am i)\b", r"\bactive window\b")
def _window(m, t):
    return Intent("window.active")


@rule(r"\b(?:read|what(?:'s| is)|what did i)\b.*\b(?:clipboard|copied|copy)\b")
def _clipboard(m, t):
    return Intent("clipboard.read")


# ── Weather, web ─────────────────────────────────────────────────────────────

@rule(r"\b(?:weather|forecast|temperature outside|how (?:hot|cold|warm) is it|is it (?:hot|cold|raining|sunny)|"
      r"(?:will|is) it (?:going to )?(?:rain|snow|be (?:hot|cold|sunny|cloudy))|do i need an umbrella)\b")
def _weather(m, t):
    day = "tomorrow" if "tomorrow" in t else "today"
    pm = re.search(r"\b(?:in|at|for) (?P<p>[a-z][a-z ]+?)(?: today| tomorrow| right now| now| this week)?$", t)
    place = pm.group("p") if pm and pm.group("p") not in ("the morning", "the evening", "the afternoon") else None
    return Intent("weather.get", {"place": place, "day": day})


@rule(r"^(?:search|look up|find)(?: on)? youtube (?:for )?(?P<q>.+)$", r"^youtube (?P<q>.+)$",
      r"^(?:search|look up|find) (?:for )?(?P<q2>.+?) on youtube$")
def _youtube(m, t):
    return Intent("search.youtube", {"query": (m.groupdict().get("q") or m.groupdict().get("q2")).strip()})


@rule(r"^google (?P<q>.+)$", r"^(?:search|look up)(?: on)? google (?:for )?(?P<q>.+)$",
      r"^(?:search|look up) (?:for )?(?P<q2>.+?) on google$")
def _google(m, t):
    return Intent("search.google", {"query": (m.groupdict().get("q") or m.groupdict().get("q2")).strip()})


@rule(r"^(?:what(?:'s| is| are) (?:the )?|tell me (?:the )?|read (?:me )?(?:the )?|give me (?:the )?|any |play (?:the )?)?"
      r"(?:latest |top |today's |todays |current |breaking )?(?P<kind>world |global |international |finance |financial |"
      r"business |market |markets )?(?:news|headlines)(?: today| now| headlines)?"
      r"(?: (?:about|on|in|for|from) (?P<topic>.+))?$")
def _news(m, t):
    kind = (m.group("kind") or "").strip()
    if kind and not m.group("topic"):
        return Intent("news.briefing", {"kind": "world" if kind in ("world", "global", "international") else "finance"})
    return Intent("news.get", {"topic": " ".join(w for w in (kind, m.group("topic")) if w) or None})


@rule(r"^(?:search|look up|search the web|search online|search the internet)(?: for| about)? (?P<q>.+)$",
      r"^(?:find|look) (?:information |info )?(?:about|on) (?P<q>.+) online$")
def _search(m, t):
    q = m.group("q").strip()
    if q.startswith(("wikipedia ", "on wikipedia ")):
        return Intent("search.wikipedia", {"query": re.sub(r"^(?:on )?wikipedia (?:for )?", "", q)})
    if re.search(r"\s(?:on|in|from) wikipedia$", q):
        return Intent("search.wikipedia", {"query": re.sub(r"\s(?:on|in|from) wikipedia$", "", q)})
    q = re.sub(r"\s+(?:on|in) (?:the )?(?:web|internet|google|online)$", "", q)
    return Intent("search.web", {"query": q})


@rule(r"\bwikipedia\b")
def _wiki(m, t):
    q = re.sub(r"\b(?:search|look up|check|on|in|from|according to|what does|say|says|about|for|wikipedia)\b", " ", t)
    q = re.sub(r"\s+", " ", q).strip()
    return Intent("search.wikipedia", {"query": q or None})


# ── Email, calendar, smart home ──────────────────────────────────────────────

@rule(r"\b(?:send|write|compose|draft) (?:an? )?(?:e ?mail|mail|message)\b", r"\b(?:e ?mail|mail) (?P<to2>[a-z]+)\b")
def _email_send(m, t):
    to = re.search(r"\bto (?P<to>[a-z][a-z ]*?)(?: (?:saying|that says|that|about|with|telling|subject)\b|$)", t)
    body = re.search(r"\b(?:saying|that says|telling (?:him|her|them) (?:that )?|that)\s+(?P<b>.+)$", t)
    who = to.group("to") if to else (m.groupdict().get("to2") if "to2" in m.groupdict() else None)
    if who in ("an", "a", "me"):
        who = None
    return Intent("email.send", {"to": who, "body": body.group("b") if body else None})


@rule(r"\b(?:read|open|what does|what did|tell me)\b.*\b(?:latest|last|newest|recent|new|first|top)\b.*\b(?:e ?mail|mail)\b",
      r"^read (?:me )?(?:my|the) e ?mails?$", r"\bwhat does (?:my |the )?(?:latest |last |new )?e ?mail say\b")
def _email_read(m, t):
    return Intent("email.read")


@rule(r"\b(?:check|read|any|do i have|new|unread|latest|recent)\b.*\b(?:e ?mails?|mails?|inbox)\b", r"^(?:e ?mails?|inbox)$")
def _email_check(m, t):
    return Intent("email.check")


@rule(r"^(?:add|put|schedule|create|book|set up)\b.*\b(?:calendar|event|meeting|appointment)\b",
      r"^(?:schedule|book) (?:a |an )?(?P<what>.+)$")
def _cal_add(m, t):
    title = re.sub(r"^(?:add|put|schedule|create|book|set up)\s+", "", t)
    title = re.sub(r"\b(?:to|on|in) (?:my |the )?calendar\b", " ", title)
    title = re.sub(r"^(?:a|an|the)\s+(?:new\s+)?(?:event|meeting|appointment)?\s*(?:called|named|for|about)?\s*", "", title)
    title = _strip_time(title)
    title = re.sub(r"\s+", " ", title).strip()
    return Intent("calendar.add", {"title": title or None, "when_text": t})


@rule(r"\b(?:what|what's|whats|any|show|list|read|check|do i have|tell me|how many|when is|when's)\b.*"
      r"\b(?:calendar|schedule|agenda|events?|meetings?|appointments?)\b",
      r"^(?:my )?(?:calendar|schedule|agenda)(?: for)?(?: today| tomorrow| this week)?$")
def _cal_list(m, t):
    rng = "tomorrow" if "tomorrow" in t else "week" if re.search(r"\b(?:week|upcoming|coming up|next few days)\b", t) else "today"
    return Intent("calendar.list", {"range": rng})


@rule(r"^(?:turn|switch) (?P<s1>on|off) (?:the |my )?(?P<d1>.+)$", r"^(?:turn|switch) (?:the |my )?(?P<d2>.+?) (?P<s2>on|off)$",
      r"^(?P<d3>.+? (?:lights?|lamp|fan|plug|ac|heater|tv)) (?P<s3>on|off)$")
def _home(m, t):
    g = m.groupdict()
    device = g.get("d1") or g.get("d2") or g.get("d3")
    state = g.get("s1") or g.get("s2") or g.get("s3")
    device = _clean(device)
    if re.search(r"\b(?:volume|sound|mic|microphone|wi ?fi|bluetooth|computer|pc|laptop|screen|alarm|timer|mode|theme)\b", device):
        return None
    return Intent("home.set", {"device": device, "state": state})


# ── Small talk ───────────────────────────────────────────────────────────────

@rule(r"\b(?:tell me a joke|make me laugh|say something funny|another joke|know any jokes)\b", r"^joke$")
def _joke(m, t):
    return Intent("joke")


@rule(r"^(?:thanks|thank you|thank you so much|thanks a lot|cheers|good job|well done|nice|great|awesome)$")
def _thanks(m, t):
    return Intent("thanks")


@rule(r"^(?:hi|hello|hey|good morning|good afternoon|good evening|yo|hiya)$")
def _greet(m, t):
    return Intent("greet")


QUESTION_START = re.compile(
    r"^(?:what|why|how|who|whom|whose|when|where|which|is|are|was|were|do|does|did|can|could|should|would|will|"
    r"explain|describe|define|tell me (?:about|why|how|what|who)|give me|i want to know|i wonder|"
    r"what's|whats|who's|whos|how's|hows|where's|wheres)\b"
)


def looks_like_question(text: str) -> bool:
    return bool(QUESTION_START.search(text))
