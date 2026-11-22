# Proton — a local, Alexa-style voice assistant for Windows

Say **"Hey Jarvis"**, then ask. Proton runs on your own PC: the wake word, speech recognition,
understanding, the AI and the voice all work offline. The internet is used only when you ask for
something that needs it (weather, web search, Wikipedia, YouTube, email, smart-home webhooks).

## How it works (the same pipeline a smart speaker uses)

```
 microphone ──▶ wake word ──▶ record until you stop ──▶ speech-to-text ──▶ understand ──▶ skill ──▶ speak
 (always on)   openWakeWord    Silero voice detector     faster-whisper      rules, then     timers,    Windows
               "hey jarvis"    (0.8 s of silence ends)   base.en, offline    local LLM       PC, web…   voices
```

| Stage | What Proton uses | Notes |
|---|---|---|
| Wake word | openWakeWord `hey_jarvis` (on-device) | Nothing leaves the PC until the wake word is heard, and even then only locally. |
| End of speech | Silero VAD | Listens up to 5 s for you to start; stops 0.8 s after you finish (15 s max). |
| Speech-to-text | faster-whisper `base.en`, CPU, int8 | About 1.1 s for a short command on this PC. |
| Understanding | 1) fixed phrase rules (instant, exact numbers) 2) local LLM (Ollama `gemma2:2b`) | The LLM only *rewrites* odd requests into a standard command; it never runs anything itself. |
| Dialog | follow-up questions ("For how long?"), yes/no confirmations, "repeat that", chat memory | Risky actions (shutdown, restart, sleep, sending email, clearing lists) always ask first. |
| Speech | Windows voices (SAPI: David, Zira, Hazel) | Say "Hey Jarvis" while it talks to interrupt (barge-in). |

## Setup

In PowerShell, from the `ProtonVoiceAssistant` folder:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1             # venv + models in %LOCALAPPDATA%\Proton
$py = "$env:LOCALAPPDATA\Proton\venv\Scripts\python.exe"
& $py -m proton mic-test              # check it hears "Hey Jarvis"
..\start_proton.bat                   # start with the desktop robot
& $py -m proton autostart install     # start at every login
```

(In Command Prompt instead, write the path as `%LOCALAPPDATA%\Proton\venv\Scripts\python.exe` without `&`.)
The remaining commands below assume `$py` is set as above.

For conversation and the smarter understanding, install [Ollama](https://ollama.com) with `gemma2:2b`
(fits a 4 GB GPU). Without it, every fixed command still works; questions get a polite "not running".
Proton starts Ollama itself whenever it isn't running (at start-up, after waking from sleep, after a
crash or an Ollama update), so you never need to start it by hand.

Right-click the robot for **Pause / Resume / Exit**. Drag it anywhere.

## Things to say (after "Hey Jarvis")

| | Examples |
|---|---|
| Time | what time is it · what's the date |
| Timers | set a timer for 10 minutes · set a pasta timer for 12 minutes · how much time is left · cancel the timer |
| Alarms | wake me up at 7 am · set an alarm for 6:30 tomorrow · set an alarm in 20 minutes · what alarms do I have |
| Reminders | remind me to call mom in 20 minutes · remind me at 5 pm to submit the assignment · don't let me forget to water the plants tomorrow at 8 am · what are my reminders |
| To-do & notes | add milk to my shopping list · what's on my to-do list · mark milk as done · take a note that… · jot down that… · read my notes |
| Volume & media | volume up · set the volume to 30 percent · mute · next song · pause · play Believer by Imagine Dragons |
| Screen | set brightness to 70 · dim the screen · take a screenshot · what am I looking at · read my clipboard |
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
| Control | stop · never mind · say that again · what can you do · stop listening (mic off until Resume) |

When an alarm or timer rings, say **"Hey Jarvis"** (or "Hey Jarvis, stop"). Timers, alarms and
reminders survive restarts; anything that came due while the PC was off is announced at start-up.

## Settings

`%LOCALAPPDATA%\Proton\config.toml` (created on first run; restart Proton after editing):
your name, voice, speech rate, default city, wake-word sensitivity, microphone, LLM model,
email account and contacts, smart-home device URLs, extra app names.

- **Email:** set `address`, add `[email.contacts]`, then run `& $py -m proton set-email-password`
  (stored in Windows Credential Manager, never in a file). Gmail needs an App Password.
- **Smart home:** each device needs an `on` and `off` URL — an IFTTT webhook, a Home Assistant
  webhook, or a local smart-plug API.
- **Follow-up mode:** `follow_up_seconds = 6` keeps listening after each answer without the wake
  word (off by default, so conversation in the room isn't acted on).

## Privacy and safety

- Audio is processed in memory and never saved. Data (timers, lists, notes, calendar, logs) lives in
  `%LOCALAPPDATA%\Proton`, outside this repository and outside OneDrive.
- Proton cannot run arbitrary commands: apps open by their Start-menu entry, sites in your browser,
  windows close politely (apps can still ask to save). HTTPS certificates are always checked.
- Online requests carry a generic User-Agent and nothing personal.

## Other modes

```powershell
& $py -m proton headless            # no robot; status in the console
& $py -m proton text                # type instead of speaking (add --speak to hear replies)
& $py -m proton simulate file.wav   # whole pipeline on a 16 kHz mono recording (uses a scratch data folder)
& $py -m proton mic-test            # live wake-word and speech levels
```

## Development

```powershell
& $py -m pytest                     # 259 tests, no microphone or network needed
& $py scripts\eval_llm.py           # LLM fallback check (needs Ollama)
```

Code: `proton/` — `engine.py` (voice loop), `audio.py`, `tts.py`, `dialog.py`, `nlu/` (parsing and
rules), `llm.py`, `scheduler.py`, `skills/` (one module per area), `windows.py` (everything that
touches Windows). The robot is `ui/overlay.py`.

## Known limits

- The wake word is "Hey Jarvis" (a ready-made model). Another name needs a custom openWakeWord model.
- The Windows voices sound robotic next to Alexa; a neural offline voice (e.g. Kokoro) is a possible upgrade.
- `gemma2:2b` is small: on unusual phrasing it is right about 4 times in 5 and takes about 3 s;
  common phrasings skip it entirely. A 3B model would be better but needs Ollama downloads to work.
- On an 8 GB PC, start-up takes 10–30 s depending on free memory.
- Speaker audio played into this laptop's microphone array is filtered out by its echo cancellation,
  so only a real voice can test the microphone end to end (use `mic-test`).
