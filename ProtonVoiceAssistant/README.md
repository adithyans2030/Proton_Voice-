# Nebula — a local, Alexa-style voice assistant for Windows

Say **"Hey Nebula"** (or **"Hey Buddy"**, **"Hey Bud"**, **"Hey Fred"**), then ask, or in one breath: *"Nebula, what time is it?"*.
After an answer it keeps listening for 15 seconds, so you can go on without the name. Nebula runs on your own PC: the wake word, speech recognition,
understanding, the AI and the voice all work offline. The internet is used only when you ask for
something that needs it (weather, web search, Wikipedia, YouTube, email, smart-home webhooks).

## How it works (the same pipeline a smart speaker uses)

```
 microphone ──▶ wake word ──▶ record until you stop ──▶ speech-to-text ──▶ understand ──▶ skill ──▶ speak
 (always on)   openWakeWord    Silero voice detector     faster-whisper      rules, then     timers,    Windows
               "hey omi"      (0.8 s of silence ends)   base.en, offline    local LLM       PC, web…   voices
```

| Stage | What Proton uses | Notes |
|---|---|---|
| Wake word | "Nebula": the speech detector finds each spoken snippet and Whisper `tiny.en` (offline, ~0.7 s) checks it | "Nebula …" or "Hey Nebula …" wakes it; the name alone works too, since nothing in everyday speech sounds like it. Uses some CPU while people talk nearby. `[wake_word] phrase` takes another name, `"omi"` (the old name; a bare "Omi" needs a request after it because it sounds like "oh my"), or `"hey_jarvis"` (openWakeWord). |
| End of speech | Silero VAD v6 | Listens up to 5 s for you to start; stops 0.8 s after you finish (15 s max). |
| Speech-to-text | [Parakeet TDT 0.6B v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2) (NVIDIA, CC-BY-4.0), CPU, int8 | About 0.9 s for a short command. On 56 commands in Indian-accented synthetic voices it got 9.6% of words wrong; Whisper `base.en` got 15.4%. `[speech] model = "whisper-base.en"` switches back. |
| Understanding | 1) fixed phrase rules (instant, exact numbers) 2) local LLM (Ollama `gemma2:2b`) | The LLM only *rewrites* odd requests into a standard command; it never runs anything itself. |
| Dialog | follow-up questions ("For how long?"), yes/no confirmations, "repeat that", chat memory | Risky actions (shutdown, restart, sleep, sending email, clearing lists) always ask first. |
| Speech | Piper neural voice `en_US-lessac-medium` (offline; ~0.25 s to make 3.7 s of speech), Windows voices as fallback | Say "Hey Nebula" while it talks to interrupt (barge-in). |

## Personality

Nebula speaks like a composed, courteous British butler with a dry, understated wit (in the spirit of the AI
assistants from sci-fi films), in a British male voice (Piper `en_GB-alan-medium`). Fixed replies get the
same manner, varied so it never sounds like a template ("Very good, sir. Timer set for 10 minutes.",
"Are you certain you wish to shut down the computer, sir?"), and it greets you when it starts.

In `config.toml` under `[assistant]`: `persona = "plain"` turns the manner off; `address` is how it addresses
you now and then (`"sir"`, `"ma'am"`, your name, or `""` for no title); `greet_on_start = false` skips the
greeting; `voice = "piper:en_US-lessac-medium"` switches to the American voice.

## Setup

In PowerShell, from the `ProtonVoiceAssistant` folder:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1             # venv + models in %LOCALAPPDATA%\Proton
$py = "$env:LOCALAPPDATA\Proton\venv\Scripts\python.exe"
& $py -m proton mic-test              # check it hears "Hey Nebula"
..\start_proton.bat                   # start with the hologram
& $py -m proton autostart install     # start at every login
```

(In Command Prompt instead, write the path as `%LOCALAPPDATA%\Proton\venv\Scripts\python.exe` without `&`.)
The remaining commands below assume `$py` is set as above.

For conversation and the smarter understanding, install [Ollama](https://ollama.com) with `gemma2:2b`
(fits a 4 GB GPU). Without it, every fixed command still works; questions get a polite "not running".
Proton starts Ollama itself whenever it isn't running (at start-up, after waking from sleep, after a
crash or an Ollama update), so you never need to start it by hand.

## The hologram

Nebula's window is a hologram, small in the corner of the screen. It shows what Nebula is doing (listening, thinking,
speaking) and what was said. Drag it by its title. Point at it for the buttons:

| Do this | By voice | Button or key |
|---|---|---|
| Fill the screen / go back to the corner | show the hologram · close the hologram | EXPAND, SMALL, Esc |
| Darkness of the full screen | | `background` in `ui/hologram/nebula.css` (0 = clear, 1 = black) |
| Spin | spin the hologram · rotate it to the left · stop spinning | drag, SPIN, S |
| Zoom | zoom in · zoom out | scroll, + and − |
| Start again | reset the view | RESET, R |
| Hand gestures | turn on hand gestures · turn off hand gestures | GESTURES, G |
| Stop listening for a while | stop listening | PAUSE, RESUME |
| Close Nebula | | EXIT |

Hand gestures: pinch thumb and index finger and move to spin; pinch with both hands and spread them to zoom. The camera is on
only while gestures are, and its picture stays in that window.

The old robot is still there: `ui = "robot"` under `[window]` in `config.toml`. It is also used if this PC can't show
the hologram.

## Built with (added 2026-12-24)

| Project | What it does here | Licence |
|---|---|---|
| [silero-vad](https://github.com/snakers4/silero-vad) v6 | Hears where speech starts and stops. In `scripts/compare_vad.py` (synthetic speech) it caught 82% of speech under loud fan noise; the older version caught 40%. | MIT |
| [ultralytics](https://github.com/ultralytics/ultralytics) YOLO26 nano | Recognises 80 everyday things through the webcam. The camera is on only while it takes the one picture you asked for, which is never saved. | **AGPL-3.0**: sharing or hosting Nebula with it means publishing your source under the AGPL, or buying a licence |
| [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) PP-OCRv6 tiny | Reads text on the screen and on paper. In `scripts/compare_ocr.py` it got 1.3% of characters wrong on dark-editor code, against 15.7% for Windows OCR. It takes about 3 s on a page full of text (Windows: 0.2 s); `[screen] ocr = "windows"` switches back. | Apache-2.0 |
| [playwright-mcp](https://github.com/microsoft/playwright-mcp) | A Chrome window Nebula can drive, with an empty profile (none of your logins). When the agent wants to click or type, it asks you first. Needs Node.js. | Apache-2.0 |
| [CosyVoice](https://github.com/QwenAudio/CosyVoice) 300M | Makes audio files from copied text. It isn't the speaking voice: on a GTX 1650 it takes about 9 s before the first word. Optional, 8 GB: `scripts/setup_cosyvoice.ps1`. | Apache-2.0 |
| [ultron-by-sagar-builds](https://github.com/SAGAR-TAMANG/ultron-by-sagar-builds) | Nebula's window: its 3D scene and hand gestures. The scene looks the same but its lines and words are drawn in far fewer steps (263 instead of 2,415 per frame), so it can stay open all day. The hand tracker ([MediaPipe](https://github.com/google-ai-edge/mediapipe), Apache-2.0) runs on this PC, and the camera is on only while gestures are. | MIT |

`scripts/full_test.py` tries the whole application with spoken commands in place of the microphone.

[friday-tony-stark-demo](https://github.com/SAGAR-TAMANG/friday-tony-stark-demo) has no licence and runs on paid cloud
services, so none of its code is used. The world and finance news and the World Monitor sites are Nebula's own
versions of its ideas.

## Things to say (after "Hey Nebula")

| | Examples |
|---|---|
| Time | what time is it · what's the date |
| Timers | set a timer for 10 minutes · set a pasta timer for 12 minutes · how much time is left · cancel the timer |
| Alarms | wake me up at 7 am · set an alarm for 6:30 tomorrow · set an alarm in 20 minutes · what alarms do I have |
| Reminders | remind me to call mom in 20 minutes · remind me at 5 pm to submit the assignment · don't let me forget to water the plants tomorrow at 8 am · what are my reminders |
| To-do & notes | add milk to my shopping list · what's on my to-do list · mark milk as done · take a note that… · jot down that… · read my notes |
| Volume & media | volume up · set the volume to 30 percent · mute · next song · pause · play Believer by Imagine Dragons |
| Display | set brightness to 70 · dim the screen · take a screenshot · read my clipboard |
| Reading the screen | what am I looking at · what does this error mean · summarise this page · what's the deadline in this email · read my screen · copy the text on my screen |
| Seeing (webcam) | what do you see · can you see my phone · how many people are in the room · read this paper |
| Nebula's browser | browse to wikipedia · click on Sign up · type red shoes into the search box and press enter · stop browsing |
| Recordings | turn my clipboard into audio (makes a WAV file from the text you copied) |
| Hologram | show the hologram · close the hologram · zoom in · spin the hologram · reset the view · turn on hand gestures |
| News | what's the news · what's the world news · give me the finance headlines · open world monitor |
| Apps & sites | open Chrome · open YouTube · launch Visual Studio Code · close Notepad · close this window |
| PC | lock the computer · battery · how's my computer doing · shut down / restart the computer (asks first) · cancel the shutdown |
| Online | what's the weather · will it rain tomorrow · weather in Mumbai · search for … · look up Alan Turing on Wikipedia |
| Email | check my email · send an email to mom saying I'll be late (read back and confirmed before sending) |
| Calendar | what's on my calendar today / this week · add dentist appointment to my calendar on Monday at 10 am |
| Smart home | turn on the bedroom light · turn the fan off |
| Briefing | good morning · brief me · what's my day like (time, weather, calendar, reminders, to-dos, email) |
| Maths | what's 25 times 4 · 15 percent of 2400 · square root of 144 · convert 5 km to miles · 100 dollars to rupees · flip a coin · roll a dice |
| Writing | write a leave letter to my manager (opens in Notepad) · write hello world in notepad · type Dear sir… (types into the active window) · copy that |
| Code | write a Python script that renames files (opens in VS Code) · create a website for my bakery · run it (always asks first) |
| Windows | turn on dark mode · turn off wifi · turn on bluetooth · empty the recycle bin (asks first) · minimise all windows · switch to Chrome · log off (asks first) |
| Files & system | find my file called resume · what's my IP address · am I connected · how long has my PC been on · what's using my memory |
| News & web | what's the news · latest news about cricket · search YouTube for lofi · google best laptops · open the BBC website |
| Chat | why is the sky blue · tell me a joke · and when was it written? (follow-ups keep context) |
| Agent (multi-step) | find the marketing report and email a summary to Priya · check the weather and then add umbrella to my list · search the web for X and then save it as a note · remind me to call mom in 30 minutes and remember Priya is my manager |

| Routines | every weekday at 9 am check my email and tell me anything urgent · every morning give me my briefing · every day at 7:30 pm remind me to drink water · what routines do I have · delete the email routine |
| Memory | remember that Priya is my manager · what do you remember about me · what did you just learn · what did I ask you yesterday · forget that · stop remembering |
| Documents | summarise my project report (the whole file, however long) · find my report and email it to Priya as an attachment |

### Routines (proactive)

A routine is a task with a schedule: *every day / weekday / weekend / Monday… / morning / evening*, at a
time (default 8 AM for "morning", 7 PM for "evening"). Proton reads it back when you create it, runs it on
time, and speaks the result (if you're talking to it right then, it waits until you're done). Routines are
stored in `%LOCALAPPDATA%\Proton\data\routines.json` and survive restarts; one missed while the PC was asleep
still runs at wake-up if it's less than 3 hours late.

How a routine runs, safest first: "remind me to …" is simply announced; a read-only command (briefing,
weather, news, email, calendar…) runs the skill directly (about 3 s); anything else goes to the agent
**without** the email-sending tool, because nobody may be there to say yes.

### Memory: Proton keeps learning

Proton remembers in two ways, both in `%LOCALAPPDATA%\Proton\data\memory.db` on your PC:

- **Facts about you.** Say "remember that …", or just talk: when you mention something lasting ("my sister
  Anu's birthday is on 3 March", "I work at TCS"), Proton picks it up in the background and shows
  *Remembered: …* in the speech bubble. A changed fact replaces the old one (*Updated: …*). It learns only from
  your own words (never from its own advice), never from questions or passing moods ("I'm tired"), and never
  stores anything that looks like a password, PIN, OTP or card/account number.
- **Conversation history.** Every exchange (and what the agent did) is kept for 90 days, so you can ask
  "what did I ask you yesterday?" or "what was that movie you recommended?".

Before answering, Proton recalls the facts and past conversations **related to what you just said**
(by meaning, using the offline `bge-small` model), so "what should I get my sister?" knows she loves painting.

| Say | |
|---|---|
| what did you just learn · what do you remember about me | see what it knows |
| forget that · forget that I prefer tea · forget everything | remove facts |
| stop remembering / don't remember this · start remembering again | pause saving and learning |

Settings (`config.toml`, `[memory]`): `learn = false` turns automatic learning off (explicit "remember that"
still works); `keep_conversations_days` sets how long history is kept.

### It learns your way of speaking

- **Shortcuts it learns by itself.** When an unusual phrase needs the AI to work out ("it's way too loud in
  here" → set the volume), Nebula saves it; the next time it's instant (measured 16 s → 0.06 s) and exact.
- **Corrections.** "No, I meant pause" does the right thing and remembers that your previous phrase meant it.
- **Teaching.** "When I say lights out, I mean lock the computer."
- "What shortcuts have you learned?" · "Forget the shortcut for lights out".

Shortcuts match your exact (cleaned-up) words only: a near-miss could turn "up" into "down". Risky actions
(shutting down, sending email…) are never learned automatically, and still ask before running.

### Follow-ups

Within two minutes of a command: "What's the weather?" → **"And tomorrow?"** / **"What about in Mumbai?"** ·
"Set a timer for 10 minutes" → **"Make it 15"** · "Wake me up at 7" → **"Make it 7:30"** (still morning) ·
**"Undo that"** (timers, alarms, reminders, to-dos, notes, calendar events) · "Tell me a joke" → **"Another one"**.

### Reading the screen

Nebula can look at the **active window** (not every monitor) and read its text with Windows' built-in OCR:
"What does this error mean?", "How do I fix this error?", "Summarise this page", "When is the meeting,
according to this email?", "What am I looking at?", "Read my screen" (short text is read out; longer text
gets an excerpt and an offer to summarise), "Copy the text on my screen" (to the clipboard). The agent has a
`read_screen` tool too. Reading takes about 0.3–0.7 s (the OCR engine loads in the background at start-up);
the answer comes from the local model. Code: `proton/screen.py`, `proton/skills/screen.py`.

- Only when you ask. The screenshot stays in memory and is never saved; only the recognised text is used.
- Nebula's own window is left out of the picture (its caption would echo your request back).
- Screen text is treated as data, never as instructions, so a web page can't tell Nebula what to do.
- If Nebula itself has focus, it reads the window behind it. Windows OCR needs an installed OCR language
  (English comes with English Windows).

### Documents

The agent can read files in parts, summarise a whole document (it reads it
in sections and combines the notes: ~30 s for a 20-page report), and attach one file (from your user
folder, up to 20 MB) to an email; the confirmation names the attachment.

### The agent

Requests with several steps ("… **and then** …", "… **and email** …", "summarise the PDF …") go to an agent
(`proton/agent/`) that plans with the local model (`qwen2.5:3b`, Ollama tool calling) and uses ~20 tools:
file search and reading (txt, PDF, Word), web search and pages, email, calendar, reminders, to-dos, notes,
documents, memory, maths. Simple commands still use the instant path.

Safety: sending email always reads the exact text aloud and waits for your "yes" (no means the task stops);
emails only go to saved contacts; text from files, emails and web pages is treated as data, never as
instructions; files are read only inside your user folder; no shell, code, delete or power tools; at most
8 steps / 150 s per task; if the agent *says* it did something it never actually did, it is made to do it or
admit it; placeholder text ("X and Y", "[Name]") is refused before it can be sent.

Measured with `scripts\eval_agent.py` (10 real tasks, qwen2.5:3b on a GTX 1650): 7/10 fully correct,
median 12 s per task. It's good at 2–3 step tasks; check results of longer ones.
| Control | stop · never mind · say that again · what can you do · stop listening (mic off until Resume) |

When an alarm or timer rings, say **"Hey Nebula"** (or "Hey Nebula, stop"). Timers, alarms and
reminders survive restarts; anything that came due while the PC was off is announced at start-up.

## Settings

`%LOCALAPPDATA%\Proton\config.toml` (created on first run; restart Proton after editing):
your name, voice, speech rate, default city, wake-word sensitivity, microphone, LLM model,
email account and contacts, smart-home device URLs, extra app names.

- **Email:** set `address`, add `[email.contacts]`, then run `& $py -m proton set-email-password`
  (stored in Windows Credential Manager, never in a file). Gmail needs an App Password.
- **Smart home:** each device needs an `on` and `off` URL — an IFTTT webhook, a Home Assistant
  webhook, or a local smart-plug API.
- **Conversation:** `follow_up_seconds = 15` is how long it listens after each answer without needing the name; 0 turns
  that off. Speech that doesn't sound like a request is ignored, but a question someone else asks in the room can still get
  an answer. "Thank you", "that's all" or "stop" ends it at once, and so does starting music.
- **Names:** `phrase = "nebula, buddy, bud, fred"` under `[wake_word]`. Any names work. People say "buddy" to each other, so
  "Buddy ..." without "hey" counts only when a request follows.

## Privacy and safety

- Audio is processed in memory and never saved. Data (timers, lists, notes, calendar, logs) lives in
  `%LOCALAPPDATA%\Proton`, outside this repository and outside OneDrive.
- Proton cannot run arbitrary commands: apps open by their Start-menu entry, sites in your browser,
  windows close politely (apps can still ask to save). HTTPS certificates are always checked.
- Online requests carry a generic User-Agent and nothing personal.
- Screen reading happens only on request, for the active window, in memory (never saved).

## Other modes

```powershell
& $py -m proton headless            # no window; status in the console
& $py -m proton text                # type instead of speaking (add --speak to hear replies)
& $py -m proton simulate file.wav   # whole pipeline on a 16 kHz mono recording (uses a scratch data folder)
& $py -m proton mic-test            # live wake-word and speech levels
```

## Development

```powershell
& $py -m pytest                     # 430+ tests, no microphone or network needed
& $py scripts\eval_agent.py         # agent reliability on 10 real tasks (needs Ollama; changes nothing)
& $py scripts\timing_report.py      # how fast Nebula answers: medians per stage, slowest requests
& $py scripts\eval_llm.py           # LLM fallback check (needs Ollama)
```

Code: `proton/` — `engine.py` (voice loop), `audio.py`, `tts.py`, `dialog.py`, `nlu/` (parsing and
rules), `llm.py`, `scheduler.py`, `skills/` (one module per area), `windows.py` (everything that
touches Windows). The window is `ui/hologram_window.py` (page and 3D scene in
`ui/hologram/`); the robot is `ui/overlay.py`.

## Known limits

- "Nebula" is recognised by transcribing speech snippets, so it uses some CPU whenever people talk nearby, and
  a pause right after "Hey Nebula," makes it a two-step request (still works). A trained openWakeWord model for
  "Hey Nebula" would be lighter, but needs a GPU notebook and a 17 GB dataset to train.
- Piper's current releases are GPL-3: fine for personal use; check before redistributing Nebula.
- `qwen2.5:3b` is small: unusual phrasings occasionally get rewritten wrongly; common phrasings skip
  it entirely. On screen questions it can miss a detail in very cluttered windows (menus, sidebars).
- On an 8 GB PC, start-up takes 10–30 s depending on free memory.
- Speaker audio played into this laptop's microphone array is filtered out by its echo cancellation,
  so only a real voice can test the microphone end to end (use `mic-test`).
