"""
Nebula desktop overlay: a chibi armoured-robot mascot (red and gold armour, glowing visor and chest core).

Two views of the same robot:
  compact  a small floating robot. The background is see-through, there's no title bar and it stays on top.
           Drag it anywhere. Right-click it for Pause / Resume / Console view / Exit.
  console  a full black-and-red control console. The robot hovers inside rotating HUD rings, and a side
           panel shows the clock, CPU/RAM use, status, an activity log and buttons.

Switch views: click the robot, then press Enter or Space (Esc goes back to compact). You can also
double-click it, use the right-click menu, or say "Hey Nebula, enter space" / "exit space".

States: idle (hovers on boot thrusters, blinks), listening (raises a glowing palm), thinking (amber visor
scan), speaking (eyes and chest core pulse, gestures), sleeping (lands, lights off).

Everything is drawn in "design units" and scaled to the screen's DPI, so it stays sharp at 125-200 % scaling.
"""
import ctypes
import math
import queue
import time
import tkinter as tk
import tkinter.font as tkfont
from collections import deque
from datetime import datetime

try:
    import psutil
except ImportError:          # CPU/RAM bars just stay empty
    psutil = None

from ui.hologram import Hologram

STATE_IDLE      = "idle"
STATE_LISTENING = "listening"
STATE_THINKING  = "thinking"
STATE_SPEAKING  = "speaking"
STATE_SLEEPING  = "sleeping"
STATE_LEAVING   = "leaving"   # Exit: crouch, ignite, fly off the top of the screen

VIEW_COMPACT, VIEW_CONSOLE = "compact", "console"

CROUCH_FRAMES = 8             # 40 ms each
MAX_LEAVE_FRAMES = 90         # safety cap (3.6 s) in case the window can't move

TRANSPARENT = "#ff00fe"   # this colour becomes see-through on screen

RED, RED_DARK, RED_LIGHT = "#c8102e", "#6e0a19", "#ff5a66"
GOLD, GOLD_DARK, GOLD_LIGHT = "#d9a441", "#8a5c18", "#f6d488"
METAL = "#2b2f36"
CYAN, WHITE, AMBER, OFF = "#7fe9ff", "#ffffff", "#ffb347", "#3a4048"
BUBBLE_BG = "#1a0b0e"

# Console palette: near-black with a red HUD.
BG        = "#050203"
GRID      = "#170407"
FRAME     = "#4a0a12"
FRAME_HI  = "#7d1220"
HUD       = "#e0182d"
HUD_HOT   = "#ff3344"
INK       = "#f2d9d9"
MUTED     = "#8a5a60"
FAINT     = "#3c1a1f"

CONSOLE_W, CONSOLE_H = 1000, 600          # design units
RING_X, RING_Y = 338, 314                 # centre of the HUD rings (design units)
ROBOT_MID = 216                           # robot y (robot units) placed at the ring centre
ROBOT_ZOOM = 1.7                          # robot size in the console, relative to the compact view
LOG_TOP, LOG_BOTTOM = 262, 506


def _mix(a: str, b: str, f: float) -> str:
    """Blend colour a towards b by f (0..1)."""
    f = max(0.0, min(1.0, f))
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * f):02x}" for x, y in zip(ca, cb))


def _dpi_aware() -> None:
    """Draw at real screen pixels instead of letting Windows stretch (and blur) the window."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class ProtonOverlay:
    WIN_W = 220          # compact window, design units
    WIN_H = 330
    MARGIN = 24
    BUBBLE_BOTTOM = 112  # speech bubble lives above this line, the robot below it

    def __init__(self):
        _dpi_aware()
        self.root = tk.Tk()
        self.root.title("Nebula")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=TRANSPARENT)
        self.root.attributes("-transparentcolor", TRANSPARENT)
        self.root.resizable(False, False)
        self.k = max(1.0, self.root.winfo_fpixels("1i") / 96.0)   # 1.0 at 100 %, 1.5 at 150 % ...
        self.width, self.height = round(self.WIN_W * self.k), round(self.WIN_H * self.k)

        self._state = STATE_IDLE
        self._view = VIEW_COMPACT
        self._tick = 0
        self._text = ""
        self._ui_queue = queue.Queue()
        self._hide_timer = None
        self.dy = 0.0
        self._lift = 0.0             # console exit: how far (px) the robot has flown up
        self._leave_start = 0        # tick when Exit was chosen
        self._leave_from = (0, 0)    # window position at that moment
        self._born = time.time()
        self._log: deque = deque(maxlen=60)     # (time "HH:MM", who "you"/"omi", text)
        self._buttons: list = []                # console: (x0, y0, x1, y1, action) in design units
        self._mouse = (-1, -1)
        self._static_drawn = False
        self._cpu = self._ram = 0.0
        self._fonts: dict = {}
        self._info_sig = None

        # Robot placement: screen = (ox, oy) + (robot units) * s
        self.s, self.ox, self.oy = self.k, self.width / 2, 0.0
        self.cs = self.k                        # console design unit -> pixels
        self._floor = self.WIN_H - 1            # flames are clipped at the compact window's bottom edge

        self.canvas = tk.Canvas(self.root, width=self.width, height=self.height, bg=TRANSPARENT, highlightthickness=0)
        self.canvas.pack()

        self.root.update_idletasks()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        m = round(self.MARGIN * self.k)
        self._compact_pos = (sw - self.width - m, sh - self.height - m - round(48 * self.k))
        self.root.geometry(f"{self.width}x{self.height}+{self._compact_pos[0]}+{self._compact_pos[1]}")

        self._menu = tk.Menu(self.root, tearoff=0, bg="#14090b", fg="#ffe6c0",
                             activebackground="#7a1020", activeforeground="white", font=("Segoe UI", 10))
        self._menu.add_command(label="⏸  Pause", command=self._on_pause)
        self._menu.add_command(label="▶  Resume", command=self._on_resume)
        self._menu.add_command(label="⛶  Switch view   (Enter / Space)", command=self.toggle_view)
        self._menu.add_command(label="◎  Hologram", command=self._toggle_hologram)
        self._menu.add_separator()
        self._menu.add_command(label="✕  Exit", command=self._on_exit)
        self.canvas.bind("<Button-3>", self._show_menu)
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag_move)
        self.canvas.bind("<Double-Button-1>", self._double_click)
        self.canvas.bind("<Motion>", self._motion)
        self.canvas.bind("<Leave>", lambda e: setattr(self, "_mouse", (-1, -1)))
        self.root.bind("<Return>", lambda e: self.toggle_view())
        self.root.bind("<space>", lambda e: self.toggle_view())
        self.root.bind("<Escape>", lambda e: self._set_view(VIEW_COMPACT))
        self._drag_x = self._drag_y = 0
        self._dragging = False

        self.hologram = Hologram()
        self.wake_words = "Hey Nebula"             # shown in the console; the app sets it from the config
        self.pause_callback = None
        self.resume_callback = None
        self.exit_callback = None

        self._animate()

    # ── Public API (called from any thread) ──────────────────────────────────

    def set_state(self, state: str):
        self._ui_queue.put(("state", state))

    def show_text(self, text: str, auto_hide_sec: float = 8.0):
        self._ui_queue.put(("text", text, auto_hide_sec))

    def set_view(self, view: str):
        """'console', 'compact', 'hologram' or 'hologram_off' (the orb has a window of its own)."""
        self._ui_queue.put(("view", view))

    def hide(self):
        self._ui_queue.put(("idle",))

    def show(self):
        pass

    def run(self):
        self.root.mainloop()
        self.hologram.hide()

    def stop(self):
        try:
            self.root.quit()
        except Exception:
            pass

    def _show_hologram(self):
        if not self.hologram.show():
            self.show_text("The hologram needs Microsoft Edge or Google Chrome.")

    def _toggle_hologram(self):
        self.hologram.hide() if self.hologram.showing else self._show_hologram()

    def toggle_view(self):
        self._set_view(VIEW_COMPACT if self._view == VIEW_CONSOLE else VIEW_CONSOLE)

    # ── Queue / animation loop ───────────────────────────────────────────────

    def _process_queue(self):
        try:
            while True:
                msg = self._ui_queue.get_nowait()
                if self._state == STATE_LEAVING:
                    continue                 # already taking off; ignore late updates
                if msg[0] == "state":
                    self._state = msg[1]
                elif msg[0] == "text":
                    self._text = msg[1]
                    self._add_log(msg[1])
                    if self._hide_timer:
                        self.root.after_cancel(self._hide_timer)
                    self._hide_timer = self.root.after(int(msg[2] * 1000), self._expire_text)
                elif msg[0] == "view" and msg[1] == "hologram":
                    self._show_hologram()
                elif msg[0] == "view" and msg[1] == "hologram_off":
                    self.hologram.hide()
                elif msg[0] == "view":
                    self._set_view(msg[1])
                elif msg[0] == "idle":
                    self._text, self._state = "", STATE_IDLE
        except queue.Empty:
            pass

    def _add_log(self, text: str):
        """Keep a history for the console. The engine shows what you said in curly quotes, and a streamed
        answer arrives as a growing text, so that updates its last line instead of adding new ones."""
        text = (text or "").strip()
        if not text:
            return
        who = "you" if text.startswith("“") else "omi"
        if who == "you":
            text = text.strip("“”")
        stamp = datetime.now().strftime("%H:%M")
        if self._log:
            _, last_who, last_text = self._log[-1]
            if last_who == who and (text == last_text or (who == "omi" and text.startswith(last_text))):
                self._log[-1] = (stamp, who, text)
                return
        self._log.append((stamp, who, text))

    def _expire_text(self):
        self._text = ""
        self._hide_timer = None

    def _animate(self):
        self._process_queue()
        self._tick += 1
        if self._state == STATE_LEAVING and self._fly():
            self.stop()
            return
        if self._view == VIEW_CONSOLE and self._tick % 25 == 0:
            self._sample_system()
        self._draw(self._tick)
        self.root.after(40, self._animate)

    def _fly(self) -> bool:
        """Take off after a short crouch. True once the robot is off screen.
        Compact: the whole window climbs. Console: the robot climbs out of the top of the console."""
        phase = self._tick - self._leave_start
        if phase <= CROUCH_FRAMES:
            return False
        lift = 0.9 * (phase - CROUCH_FRAMES) ** 2 * self.k      # accelerating climb, in pixels
        if self._view == VIEW_CONSOLE:
            self._lift = lift * 1.6
            return self.oy + 340 * self.s - self._lift < 0 or phase > MAX_LEAVE_FRAMES
        x, y = self._leave_from
        top = round(y - lift)
        self.root.geometry(f"+{x}+{top}")
        return top + self.height < 0 or phase > MAX_LEAVE_FRAMES

    # ── Switching views ──────────────────────────────────────────────────────

    def _set_view(self, view: str):
        if view == self._view or view not in (VIEW_COMPACT, VIEW_CONSOLE) or self._state == STATE_LEAVING:
            return
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        if view == VIEW_CONSOLE:
            self._compact_pos = (self.root.winfo_x(), self.root.winfo_y())
            self.cs = min(self.k, sw * 0.94 / CONSOLE_W, sh * 0.86 / CONSOLE_H)
            self._fonts.clear()
            self._sample_system()
            self.width, self.height = round(CONSOLE_W * self.cs), round(CONSOLE_H * self.cs)
            self.s = self.cs * ROBOT_ZOOM
            self.ox, self.oy = RING_X * self.cs, RING_Y * self.cs - ROBOT_MID * self.s
            self._floor = 10_000
            self.root.configure(bg=BG)
            self.canvas.configure(width=self.width, height=self.height, bg=BG)
            self.root.attributes("-topmost", False)
            self.root.geometry(f"{self.width}x{self.height}+{(sw - self.width) // 2}+{max(0, (sh - self.height) // 2 - round(20 * self.k))}")
            self.root.lift()
            self.root.focus_force()
        else:
            self.width, self.height = round(self.WIN_W * self.k), round(self.WIN_H * self.k)
            self.s, self.ox, self.oy = self.k, self.width / 2, 0.0
            self._floor = self.WIN_H - 1
            self.root.configure(bg=TRANSPARENT)
            self.canvas.configure(width=self.width, height=self.height, bg=TRANSPARENT)
            self.root.attributes("-topmost", True)
            x, y = self._compact_pos
            x = min(max(0, x), sw - self.width)
            y = min(max(0, y), sh - self.height)
            self.root.geometry(f"{self.width}x{self.height}+{x}+{y}")
        self._view = view
        self._static_drawn = False
        self._info_sig = None
        self.canvas.delete("all")

    # ── Drawing helpers (robot units in, screen pixels out) ──────────────────

    def P(self, x, y):
        return self.ox + x * self.s, self.oy + (y + self.dy) * self.s - self._lift

    def W(self, n):
        return max(1, round(n * self.s))

    def _poly(self, c, pts, fill, outline="", width=2, smooth=True):
        flat = [v for x, y in pts for v in self.P(x, y)]
        c.create_polygon(flat, fill=fill, outline=outline, width=self.W(width), smooth=smooth)

    def _oval(self, c, x, y, r, fill, outline="", width=1):
        X, Y = self.P(x, y)
        r *= self.s
        c.create_oval(X - r, Y - r, X + r, Y + r, fill=fill, outline=outline, width=self.W(width))

    def _line(self, c, a, b, colour, width, round_cap=False):
        c.create_line(*self.P(*a), *self.P(*b), fill=colour, width=self.W(width),
                      capstyle=tk.ROUND if round_cap else tk.BUTT)

    def _seg(self, c, a, b, colour, width):
        """An armour segment: a thick rounded line with a darker rim."""
        self._line(c, a, b, _mix(colour, "#000000", 0.45), width + 3, True)
        self._line(c, a, b, colour, width, True)

    # Console helpers (console design units in, pixels out)

    def C(self, *vals):
        return [v * self.cs for v in vals]

    def F(self, px, bold=False, mono=True):
        """A cached font (pixel size scaled to the console): creating fonts per item every frame is slow."""
        key = (px, bold, mono)
        if key not in self._fonts:
            self._fonts[key] = tkfont.Font(root=self.root, family="Consolas" if mono else "Segoe UI",
                                           size=-max(8, round(px * self.cs)), weight="bold" if bold else "normal")
        return self._fonts[key]

    def _sample_system(self):
        if psutil is None:
            return
        try:
            self._cpu = psutil.cpu_percent(None)
            self._ram = psutil.virtual_memory().percent
        except Exception:
            pass

    def _accent(self):
        return {STATE_THINKING: AMBER, STATE_SLEEPING: "#5a3a3f", STATE_LISTENING: HUD_HOT,
                STATE_SPEAKING: HUD_HOT, STATE_LEAVING: RED_LIGHT}.get(self._state, HUD)

    # ── Frame ────────────────────────────────────────────────────────────────

    def _draw(self, t):
        c = self.canvas
        if self._view == VIEW_CONSOLE:
            if not self._static_drawn:
                c.delete("all")
                self._console_static(c)
                c.addtag_all("static")
                self._static_drawn = True
            c.delete("dyn")                       # rings, meter and robot: every frame
            self._console_rings(c, t)
            self._robot(c, t)
            c.addtag_all("dyn")
            c.dtag("static", "dyn")
            c.dtag("info", "dyn")
            sig = self._info_signature()          # text panels: only when something on them changed
            if sig != self._info_sig:
                self._info_sig = sig
                c.delete("info")
                self._console_info(c)
                c.addtag_all("info")
                c.dtag("static", "info")
                c.dtag("dyn", "info")
            return
        c.delete("all")
        self._hud(c, self._state, t)
        self._robot(c, t)
        if self._text:
            self._bubble(c)

    # ── The robot ────────────────────────────────────────────────────────────

    def _robot(self, c, t):
        s = self._state
        amp, speed = {STATE_IDLE: (3, 0.06), STATE_LISTENING: (2, 0.10), STATE_THINKING: (2, 0.05),
                      STATE_SPEAKING: (3, 0.12), STATE_SLEEPING: (0, 0), STATE_LEAVING: (0, 0)}.get(s, (3, 0.06))
        self.dy = math.sin(t * speed) * amp + (6 if s == STATE_SLEEPING else 0)
        if s == STATE_LEAVING:
            phase = t - self._leave_start
            # crouch, then spring up inside the window so the flames have room below
            self.dy = 5 * math.sin(math.pi * phase / CROUCH_FRAMES) if phase <= CROUCH_FRAMES else \
                -min(28, (phase - CROUCH_FRAMES) * 5)

        if s == STATE_LEAVING:
            level = 1.0
        elif s == STATE_SPEAKING:
            level = 0.55 + 0.45 * abs(math.sin(t * 0.45) * math.sin(t * 0.17 + 1.0))
        elif s == STATE_LISTENING:
            level = 0.85 + 0.15 * math.sin(t * 0.2)
        elif s == STATE_SLEEPING:
            level = 0.0
        else:
            level = 0.6 + 0.15 * math.sin(t * 0.08)
        self._level = level
        eye = {STATE_THINKING: AMBER, STATE_SLEEPING: OFF, STATE_IDLE: CYAN}.get(s, WHITE)

        self._thrusters(c, s, t)
        self._legs(c)
        self._arm(c, "left", s, t)
        self._torso(c, s, t, level)
        if s == STATE_THINKING:            # hand at the chin goes in front of the head
            self._helmet(c, s, t, eye, level)
            self._arm(c, "right", s, t)
        else:
            self._arm(c, "right", s, t)
            self._helmet(c, s, t, eye, level)
        if s == STATE_SLEEPING:
            for i, (x, y, size) in enumerate(((38, 128, 8), (48, 116, 10), (60, 102, 12))):
                if (t // 12 + i) % 4:
                    c.create_text(*self.P(x, y), text="z", fill=CYAN,
                                  font=("Segoe UI", -max(9, round(size * 1.4 * self.s)), "bold"))

    def _hud(self, c, s, t):
        """Compact view: a restrained holographic display behind the mascot."""
        accent = {STATE_THINKING: AMBER, STATE_SLEEPING: OFF,
                  STATE_LEAVING: RED_LIGHT}.get(s, CYAN)
        dim = _mix("#10232c", accent, 0.32 if s != STATE_SLEEPING else 0.12)
        bright = _mix(dim, accent, 0.48)
        cx, cy = self.P(0, 222)

        def arc(radius, start, extent, colour, width=1):
            r = radius * self.s
            c.create_arc(cx-r, cy-r, cx+r, cy+r, start=start % 360,
                         extent=extent, style=tk.ARC, outline=colour, width=self.W(width))

        # Segmented rings rotate in opposite directions as the state changes.
        speed = 0 if s == STATE_SLEEPING else (2.0 if s == STATE_THINKING else 0.5)
        angle = t * speed
        for i in range(4):
            arc(86, angle + i * 90 + 5, 64, dim)
            arc(81, -angle * 0.7 + i * 90 + 12, 24, bright, 2)
        for i in range(36):
            a = math.radians(i * 10 + angle * 0.25)
            r1, r2 = (73, 77) if i % 3 == 0 else (75, 77)
            self._line(c, (r1 * math.cos(a), 222 + r1 * math.sin(a)),
                       (r2 * math.cos(a), 222 + r2 * math.sin(a)), dim, 1)
        # Small side indicators remain outside the central armour silhouette.
        for side in (-1, 1):
            x = side * 96
            self._line(c, (x, 198), (x, 246), dim, 1)
            for i in range(7):
                lit = s != STATE_SLEEPING and (i + t // 6) % 7 < 4
                self._line(c, (x - side * 5, 201 + i * 6), (x, 201 + i * 6),
                           bright if lit else dim, 2)

        if not self._text:
            # Keep the status display fixed while the robot hovers.
            x = self.width / 2
            y = 51 * self.k
            c.create_text(x, y, text="N E B U L A", fill=bright,
                          font=("Segoe UI", max(8, round(9 * self.k)), "bold"))
            label = {STATE_IDLE: "ONLINE", STATE_LISTENING: "LISTENING",
                     STATE_THINKING: "PROCESSING", STATE_SPEAKING: "SPEAKING",
                     STATE_SLEEPING: "PAUSED", STATE_LEAVING: "OFFLINE"}.get(s, "ONLINE")
            c.create_text(x, y + 15 * self.k, text=label, fill=accent,
                          font=("Segoe UI", max(7, round(8 * self.k))))
            c.create_line(x - 29*self.k, y + 25*self.k, x + 29*self.k,
                          y + 25*self.k, fill=dim, width=self.W(1))

    def _thrusters(self, c, s, t):
        if s == STATE_SLEEPING:
            return
        boost = 0.0
        if s == STATE_LEAVING:                    # flames grow during the crouch, then full blast
            boost = min(1.0, (t - self._leave_start) / CROUCH_FRAMES)
        for side in (-1, 1):
            x = side * 17
            flick = 6 + 5 * abs(math.sin(t * 0.9 + side))
            bottom = self._floor - self.dy        # the window's bottom edge, in robot coordinates
            outer = min(bottom, 322 + flick + boost * 40)
            inner = min(bottom, 315 + flick + boost * 30)
            w = 7 + 3 * boost
            if boost:
                self._poly(c, [(x - w - 3, 312), (x + w + 3, 312), (x, outer + 2)], _mix(AMBER, RED, 0.3))
            self._poly(c, [(x - w, 312), (x + w, 312), (x, outer)], _mix(CYAN, WHITE, 0.3))
            self._poly(c, [(x - 4, 312), (x + 4, 312), (x, inner)], WHITE)

    def _legs(self, c):
        for side in (-1, 1):
            x = side * 17
            self._seg(c, (side * 14, 264), (x, 286), GOLD, 13)
            self._seg(c, (x, 286), (x, 301), RED, 14)
            self._oval(c, x, 286, 6, RED_LIGHT, RED_DARK, 2)
            self._poly(c, [(x - 11, 300), (x + 11, 300), (x + 12, 309), (x + 8, 313), (x - 8, 313), (x - 12, 309)],
                       RED, RED_DARK)

    def _torso(self, c, s, t, level):
        self._poly(c, [(-34, 214), (34, 214), (39, 229), (31, 256), (17, 267), (-17, 267), (-31, 256), (-39, 229)],
                   RED, RED_DARK)
        self._poly(c, [(-26, 219), (-8, 216), (-14, 228), (-30, 236)], RED_LIGHT)            # chest shine
        self._poly(c, [(-14, 243), (14, 243), (12, 263), (-12, 263)], GOLD, GOLD_DARK)       # abdomen
        for y in (250, 256):
            self._line(c, (-12, y), (12, y), GOLD_DARK, 1)
        for side in (-1, 1):                                                                  # shoulders
            self._oval(c, side * 40, 224, 12, RED, RED_DARK, 2)
            self._oval(c, side * 40 - 3, 220, 4, RED_LIGHT)
        asleep = s == STATE_SLEEPING
        core = OFF if asleep else _mix(CYAN, WHITE, 0.4)
        if not asleep:
            for i in range(3, 0, -1):
                self._oval(c, 0, 230, 9 + i * 3 * level, "", _mix(core, RED, 1 - 0.25 * i * level), 1)
        self._oval(c, 0, 230, 10, METAL, GOLD_DARK, 2)
        self._oval(c, 0, 230, 7, _mix(OFF, core, 0.4 + 0.6 * level))
        self._oval(c, 0, 230, 3, OFF if asleep else WHITE)
        if s == STATE_THINKING:                                                               # spinning segments
            X, Y = self.P(0, 230)
            r = 9 * self.s
            for n in range(3):
                c.create_arc(X - r, Y - r, X + r, Y + r, start=(t * 12 + n * 120) % 360, extent=40,
                             style=tk.ARC, outline=AMBER, width=self.W(2))

    def _arm(self, c, side, s, t):
        sx = -1 if side == "left" else 1
        shoulder, elbow, hand, palm = (sx * 42, 226), (sx * 50, 248), (sx * 51, 269), False
        if side == "right" and s == STATE_LISTENING:            # palm raised, facing you
            elbow, hand, palm = (62, 210), (60, 182), True
        elif side == "right" and s == STATE_THINKING:           # hand to chin
            elbow, hand = (46, 250), (16, 213)
        elif s == STATE_SPEAKING:                               # gestures while talking
            swing = math.sin(t * 0.16 + (0 if side == "left" else 2)) * 8
            elbow, hand = (sx * 54, 245), (sx * (58 + swing), 258 - abs(swing))
        elif s == STATE_LEAVING:                                # flight pose: arms down, palm jets on
            elbow, hand = (sx * 50, 250), (sx * 54, 274)
        self._seg(c, shoulder, elbow, GOLD, 11)
        self._seg(c, elbow, hand, RED, 12)
        if s == STATE_LEAVING:
            hx, hy = hand
            jet = 8 + 4 * abs(math.sin(t * 1.1 + sx))
            self._poly(c, [(hx - 5, hy + 4), (hx + 5, hy + 4), (hx + sx * 2, hy + 6 + jet)], _mix(CYAN, WHITE, 0.4))
        if not palm:
            self._oval(c, *hand, 7, GOLD, GOLD_DARK, 2)
            return
        hx, hy = hand
        for dx, length in ((-7, 18), (-2.5, 21), (2.5, 21), (7, 18)):   # fingers, palm facing you
            self._line(c, (hx + dx, hy - 4), (hx + dx * 1.25, hy - length), RED_DARK, 6, True)
            self._line(c, (hx + dx, hy - 4), (hx + dx * 1.25, hy - length), RED, 4, True)
        self._line(c, (hx - 9, hy + 1), (hx - 15, hy - 8), RED_DARK, 6, True)       # thumb
        self._line(c, (hx - 9, hy + 1), (hx - 15, hy - 8), RED, 4, True)
        self._oval(c, hx, hy, 10, RED, RED_DARK, 2)
        ring = (t % 18) / 18
        self._oval(c, hx, hy, 8 + ring * 14, "", _mix(WHITE, CYAN, ring), 2)
        self._oval(c, hx, hy, 5, _mix(CYAN, WHITE, 0.5))
        self._oval(c, hx, hy, 2, WHITE)

    def _helmet(self, c, s, t, eye, level):
        tl = 3 if s == STATE_THINKING else 0   # head tilt while thinking
        dome = [(0, 118), (30, 124), (42, 145), (43, 170), (38, 195), (24, 210), (0, 214), (-24, 210),
                (-38, 195), (-43, 170), (-42, 145), (-30, 124)]
        self._poly(c, [(x + tl * (y - 165) / 50, y) for x, y in dome], RED, RED_DARK, 2)
        self._poly(c, [(-31, 131), (-14, 122), (-8, 126), (-26, 141), (-37, 160)], RED_LIGHT)   # shine
        for side in (-1, 1):                                                                     # side sensors
            self._oval(c, side * 43 + tl, 172, 7, GOLD, GOLD_DARK, 2)
            self._oval(c, side * 43 + tl, 172, 3, GOLD_LIGHT)
        face = [(0, 138), (22, 141), (32, 156), (31, 181), (24, 198), (12, 206), (0, 208), (-12, 206), (-24, 198),
                (-31, 181), (-32, 156), (-22, 141)]
        self._poly(c, [(x + tl, y) for x, y in face], GOLD, GOLD_DARK, 2)
        self._line(c, (tl, 139), (tl, 147), GOLD_DARK, 2)
        for side in (-1, 1):                                                                     # cheek lines
            self._line(c, (side * 24 + tl, 197), (side * 14 + tl, 186), GOLD_DARK, 2)
        grille = _mix(GOLD_DARK, WHITE, 0.8 * level) if s == STATE_SPEAKING else GOLD_DARK      # mouth grille
        for y in (191, 196):
            self._line(c, (-9 + tl, y), (9 + tl, y), grille, 2)
        blink = s == STATE_IDLE and (t % 110) < 3
        for side in (-1, 1):                                                                     # eyes
            pts = [(side * 25 + tl, 160), (side * 8 + tl, 163), (side * 9 + tl, 170), (side * 23 + tl, 168)]
            if blink:
                self._line(c, (side * 24 + tl, 165), (side * 9 + tl, 166), METAL, 3)
                continue
            if s != STATE_SLEEPING:
                halo = [(side * 28 + tl, 157), (side * 6 + tl, 160), (side * 7 + tl, 173), (side * 26 + tl, 171)]
                self._poly(c, halo, _mix(GOLD, eye, 0.35 * level), smooth=False)
            self._poly(c, pts, _mix(OFF, eye, 0.35 + 0.65 * level), smooth=False)
        if s == STATE_THINKING:                                                                  # visor scan
            self._oval(c, 24 * math.sin(t * 0.18) + tl, 166, 3, WHITE)

    def _bubble(self, c):
        text = self._text if len(self._text) <= 120 else self._text[:118] + "…"
        bw = min(self.WIN_W - 8, max(70, len(text) * 7 + 22))
        per_line = max(1, (bw - 16) // 7)
        lines = min(5, -(-len(text) // per_line))
        bh = lines * 16 + 14
        bx, by = -bw / 2, self.BUBBLE_BOTTOM - bh
        x0, y0 = self.ox + bx * self.k, by * self.k
        x1, y1 = self.ox + (bx + bw) * self.k, (by + bh) * self.k
        r = 8 * self.k
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1,
               x0, y1 - r, x0, y0 + r, x0, y0]
        sh = 3 * self.k
        c.create_polygon([p + sh for p in pts], smooth=True, fill="#0b0506", outline="")
        c.create_polygon(pts, smooth=True, fill=BUBBLE_BG, outline=GOLD, width=self.W(1))
        mx = self.width / 2
        c.create_polygon(mx - 6 * self.k, y1, mx + 6 * self.k, y1, mx, y1 + 8 * self.k, fill=BUBBLE_BG, outline=GOLD,
                         width=self.W(1))
        c.create_line(mx - 5 * self.k, y1, mx + 5 * self.k, y1, fill=BUBBLE_BG, width=self.W(2))
        c.create_text(mx, (y0 + y1) / 2, text=text, fill="#ffe9c7", font=("Segoe UI", 9),
                      width=(bw - 14) * self.k, justify="center")

    # ── Console view ─────────────────────────────────────────────────────────

    def _box(self, c, x0, y0, x1, y1, title=None):
        """A panel: thin dark-red outline, bright corner brackets, optional tab title."""
        c.create_rectangle(*self.C(x0, y0, x1, y1), outline=FRAME)
        b = 9
        for (x, y, dx, dy) in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
            c.create_line(*self.C(x, y + dy * b, x, y, x + dx * b, y), fill=HUD, width=max(1, round(1.5 * self.cs)))
        if title:
            c.create_rectangle(*self.C(x0 + 14, y0 - 6, x0 + 22 + len(title) * 6.2, y0 + 6), fill=BG, outline="")
            c.create_text(*self.C(x0 + 18, y0), text=title, anchor="w", fill=MUTED, font=self.F(10))

    def _console_static(self, c):
        """Everything that never moves: drawn once per view switch."""
        c.create_rectangle(0, 0, self.width, self.height, fill=BG, outline="")
        # grid behind the HUD
        for x in range(14 + 26, 662, 26):
            c.create_line(*self.C(x, 43, x, 585), fill=GRID)
        for y in range(43 + 25, 586, 26):
            c.create_line(*self.C(15, y, 661, y), fill=GRID)
        # outer frame and title bar
        c.create_rectangle(*self.C(4, 4, 996, 596), outline=FRAME_HI, width=max(1, round(self.cs)))
        c.create_line(*self.C(4, 34, 996, 34), fill=FRAME)
        c.create_polygon(*self.C(14, 13, 24, 19, 14, 25), fill=HUD, outline="")
        c.create_text(*self.C(32, 19), text="NEBULA", anchor="w", fill=HUD_HOT, font=self.F(15, True))
        c.create_text(*self.C(100, 19), text="//  LOCAL VOICE INTERFACE  ·  CONSOLE VIEW", anchor="w", fill=MUTED,
                      font=self.F(11))
        # the HUD area
        self._box(c, 14, 42, 662, 586)
        X, Y = RING_X, RING_Y
        # soft red glow behind the robot
        for r, col in ((236, "#0b0304"), (205, "#100405"), (172, "#150507"), (136, "#1a0608")):
            c.create_oval(*self.C(X - r, Y - r, X + r, Y + r), fill=col, outline="")
        # crosshair with ticks, broken around the rings
        for a, b in ((24, X - 262), (X + 262, 652)):
            c.create_line(*self.C(a, Y, b, Y), fill=FAINT)
        for a, b in ((52, Y - 262), (Y + 262, 576)):
            c.create_line(*self.C(X, a, X, b), fill=FAINT)
        for i in range(-12, 13):
            if abs(i) * 20 > 262:
                L = 5 if i % 5 == 0 else 2.5
                c.create_line(*self.C(X + i * 20, Y - L, X + i * 20, Y + L), fill=FRAME)
        # fixed tick ring
        for i in range(120):
            a = math.radians(i * 3)
            r1 = 200 if i % 10 == 0 else (204 if i % 2 == 0 else 206)
            col = FRAME_HI if i % 10 == 0 else FRAME
            c.create_line(*self.C(X + r1 * math.cos(a), Y + r1 * math.sin(a),
                                  X + 209 * math.cos(a), Y + 209 * math.sin(a)), fill=col)
        c.create_oval(*self.C(X - 248, Y - 248, X + 248, Y + 248), outline=FAINT)
        c.create_text(*self.C(28, 536), text="AUDIO", anchor="w", fill=MUTED, font=self.F(10))
        c.create_text(*self.C(648, 572), text="ENTER / SPACE  ·  COMPACT VIEW", anchor="e", fill=MUTED,
                      font=self.F(10))
        # side panel boxes
        self._box(c, 676, 42, 986, 110, "SYSTEM")
        self._box(c, 676, 122, 986, 226, "IDENTITY")
        self._box(c, 676, 238, 986, 516, "ACTIVITY LOG")
        self._box(c, 676, 528, 986, 586)
        # identity (static part)
        hx, hy, hr = 708, 164, 20
        hexagon = [v for i in range(6) for v in self.C(hx + hr * math.cos(math.radians(60 * i + 30)),
                                                        hy + hr * math.sin(math.radians(60 * i + 30)))]
        c.create_polygon(hexagon, fill="#1c0609", outline=HUD, width=max(1, round(1.3 * self.cs)))
        c.create_text(*self.C(742, 152), text="N E B U L A", anchor="w", fill=INK, font=self.F(22, True))
        c.create_text(*self.C(742, 176), text="Personal assistant  ·  runs on this PC", anchor="w", fill=MUTED,
                      font=self.F(11, mono=False))
        c.create_line(*self.C(690, 192, 972, 192), fill=FAINT)
        c.create_text(*self.C(690, 208), text="STATUS", anchor="w", fill=MUTED, font=self.F(10))
        c.create_text(*self.C(842, 208), text="WAKE", anchor="w", fill=MUTED, font=self.F(10))
        c.create_text(*self.C(878, 208), text=f"“{self.wake_words.upper()}”", anchor="w", fill=INK, font=self.F(10))

    def _console_rings(self, c, t):
        s = self._state
        X, Y = RING_X, RING_Y
        acc = self._accent()
        dim = _mix(BG, acc, 0.35)
        level = getattr(self, "_level", 0.6)
        speed = {STATE_SLEEPING: 0, STATE_THINKING: 2.4, STATE_LISTENING: 1.2}.get(s, 0.5)
        ang = t * speed

        def arc(r, start, extent, colour, width=1.0):
            c.create_arc(*self.C(X - r, Y - r, X + r, Y + r), start=start % 360, extent=extent, style=tk.ARC,
                         outline=colour, width=max(1, round(width * self.cs)))

        # inner pulse ring (follows the voice level)
        r = 150 + 10 * level
        arc(r, 0, 359.9, _mix(BG, acc, 0.25 + 0.35 * level), 1.2)
        # main segmented ring, clockwise
        for i in range(6):
            arc(218, -ang + i * 60 + 6, 44, acc, 3.2)
            arc(218, -ang + i * 60 + 54, 4, _mix(acc, WHITE, 0.4), 3.2)
        # counter-rotating thin ring
        for i in range(3):
            arc(230, ang * 0.6 + i * 120, 80, dim, 1.2)
        # radar sweep on the outer ring
        if s != STATE_SLEEPING:
            for j in range(6):
                arc(242, -ang * 1.6 - j * 6, 6, _mix(BG, acc, 0.9 - j * 0.14), 2.5)
        # four bright markers on the outer circle
        for i in range(4):
            a = math.radians(i * 90 + 45)
            px, py = X + 248 * math.cos(a), Y + 248 * math.sin(a)
            c.create_rectangle(*self.C(px - 3, py - 3, px + 3, py + 3), fill=acc if s != STATE_SLEEPING else dim,
                               outline="")
        # side indicators (light up in turn)
        for side in (-1, 1):
            x = X + side * 280
            for i in range(9):
                lit = s != STATE_SLEEPING and (i + t // 5) % 9 < 4
                y = Y - 40 + i * 10
                c.create_line(*self.C(x - side * 10, y, x, y), fill=acc if lit else FAINT,
                              width=max(1, round(2 * self.cs)))

        # the identity hexagon's core pulses with the voice
        pulse = 0.4 + 0.6 * level
        c.create_oval(*self.C(708 - 6, 164 - 6, 708 + 6, 164 + 6), fill=_mix(BG, acc, pulse), outline="")
        # audio meter, bottom left
        for i in range(22):
            if s == STATE_SPEAKING:
                h = 4 + 26 * abs(math.sin(t * 0.5 + i * 0.7) * math.sin(t * 0.13 + i * 0.31))
            elif s == STATE_LISTENING:
                h = 3 + 12 * abs(math.sin(t * 0.35 + i * 1.3))
            elif s in (STATE_IDLE, STATE_THINKING):
                h = 2 + 2 * abs(math.sin(t * 0.1 + i))
            else:
                h = 1
            x = 28 + i * 6
            c.create_rectangle(*self.C(x, 574 - h, x + 4, 574), fill=acc if h > 6 else dim, outline="")

    def _hovered(self):
        mx, my = self._mouse[0] / self.cs, self._mouse[1] / self.cs
        for x0, y0, x1, y1, action in self._buttons:
            if x0 <= mx <= x1 and y0 <= my <= y1:
                return (x0, y0)
        return None

    def _info_signature(self):
        last = self._log[-1] if self._log else None
        return (int(time.time()), self._state, self._hovered(), len(self._log), last,
                round(self._cpu), round(self._ram))

    def _console_info(self, c):
        """Text read-outs: HUD corners and the side panel (redrawn only when they change)."""
        s = self._state
        acc = self._accent()
        now = datetime.now()
        # corner read-outs of the HUD area
        label = {STATE_IDLE: "ONLINE", STATE_LISTENING: "LISTENING", STATE_THINKING: "PROCESSING",
                 STATE_SPEAKING: "SPEAKING", STATE_SLEEPING: "PAUSED", STATE_LEAVING: "SHUTTING DOWN"}.get(s, "ONLINE")
        c.create_text(*self.C(28, 60), text="MODE", anchor="w", fill=MUTED, font=self.F(10))
        c.create_text(*self.C(28, 80), text=label, anchor="w", fill=acc, font=self.F(20, True))
        up = int(time.time() - self._born)
        c.create_text(*self.C(28, 104), text=f"UPTIME  {up // 3600:02d}:{up % 3600 // 60:02d}:{up % 60:02d}",
                      anchor="w", fill=MUTED, font=self.F(10))
        live = s != STATE_SLEEPING
        c.create_text(*self.C(648, 60), text="VOICE LINK", anchor="e", fill=MUTED, font=self.F(10))
        c.create_text(*self.C(648, 80), text="● LIVE" if live else "○ MIC OFF", anchor="e",
                      fill=acc if live else MUTED, font=self.F(14, True))
        # system box
        c.create_text(*self.C(690, 70), text=now.strftime("%H:%M:%S"), anchor="w", fill=INK, font=self.F(26, True))
        c.create_text(*self.C(690, 96), text=now.strftime("%A  %d %b %Y").upper(), anchor="w", fill=MUTED,
                      font=self.F(10))
        for i, (name, val) in enumerate((("CPU", self._cpu), ("RAM", self._ram))):
            y = 66 + i * 24
            c.create_text(*self.C(856, y), text=name, anchor="w", fill=MUTED, font=self.F(10))
            c.create_rectangle(*self.C(884, y - 3, 972, y + 3), fill="#1a0609", outline="")
            c.create_rectangle(*self.C(884, y - 3, 884 + 88 * min(100, val) / 100, y + 3),
                               fill=AMBER if val > 85 else acc, outline="")
            c.create_text(*self.C(972, y + 11), text=f"{val:.0f}%", anchor="e", fill=INK, font=self.F(9))
        # identity box: status
        label = {STATE_IDLE: "ONLINE", STATE_LISTENING: "LISTENING", STATE_THINKING: "THINKING",
                 STATE_SPEAKING: "SPEAKING", STATE_SLEEPING: "PAUSED", STATE_LEAVING: "OFFLINE"}.get(self._state, "ONLINE")
        c.create_oval(*self.C(744, 204, 752, 212), fill=acc, outline="")
        c.create_text(*self.C(758, 208), text=label, anchor="w", fill=acc, font=self.F(11, True))
        self._console_log(c)
        # buttons
        self._buttons = []
        paused = self._state == STATE_SLEEPING
        self._button(c, 690, 540, 790, 574, "RESUME" if paused else "PAUSE", "resume" if paused else "pause")
        self._button(c, 800, 540, 900, 574, "COMPACT", "compact")
        self._button(c, 910, 540, 972, 574, "EXIT", "exit", danger=True)
        self._button(c, 944, 10, 966, 28, "–", "compact", small=True)
        self._button(c, 970, 10, 992, 28, "✕", "exit", small=True, danger=True)

    def _button(self, c, x0, y0, x1, y1, text, action, small=False, danger=False):
        mx, my = self._mouse[0] / self.cs, self._mouse[1] / self.cs
        hover = x0 <= mx <= x1 and y0 <= my <= y1
        edge = HUD_HOT if hover else (FRAME_HI if not small else BG)
        fill = ("#5a0a14" if danger else "#2a070c") if hover else BG
        c.create_rectangle(*self.C(x0, y0, x1, y1), fill=fill, outline=edge, width=max(1, round(self.cs)))
        c.create_text(*self.C((x0 + x1) / 2, (y0 + y1) / 2), text=text, fill=INK if hover else _mix(INK, MUTED, 0.3),
                      font=self.F(12 if small else 11, True))
        self._buttons.append((x0, y0, x1, y1, action))

    def _console_log(self, c):
        """Newest at the bottom; older lines scroll off the top and fade."""
        y = LOG_BOTTOM - 8
        for n, (stamp, who, text) in enumerate(reversed(self._log)):
            if len(text) > 400:
                text = text[:398] + "…"
            colour = INK if n == 0 else _mix(INK, MUTED, min(1.0, 0.35 + n * 0.12))
            item = c.create_text(*self.C(742, y), text=text, anchor="sw", fill=colour,
                                 width=self.C(232)[0], font=self.F(12, mono=False))
            top = c.bbox(item)[1] / self.cs
            if top < LOG_TOP:
                c.delete(item)
                break
            tag = "YOU" if who == "you" else "NEB"
            c.create_text(*self.C(690, top + 1), text=stamp, anchor="nw", fill=MUTED, font=self.F(9))
            c.create_text(*self.C(690, top + 13), text=tag, anchor="nw",
                          fill=AMBER if who == "you" else HUD, font=self.F(9, True))
            y = top - 9
        if not self._log:
            c.create_text(*self.C(831, (LOG_TOP + LOG_BOTTOM) / 2), text=f"Say “{self.wake_words}” to begin.", fill=MUTED,
                          font=self.F(12, mono=False))

    # ── Mouse / keys / menu ──────────────────────────────────────────────────

    def _motion(self, e):
        self._mouse = (e.x, e.y)

    def _press(self, e):
        self.root.focus_force()                  # so Enter / Space / Esc reach this window
        if self._view == VIEW_CONSOLE:
            mx, my = e.x / self.cs, e.y / self.cs
            for x0, y0, x1, y1, action in self._buttons:
                if x0 <= mx <= x1 and y0 <= my <= y1:
                    self._dragging = False
                    {"pause": self._on_pause, "resume": self._on_resume, "exit": self._on_exit,
                     "compact": lambda: self._set_view(VIEW_COMPACT)}[action]()
                    return
        self._dragging = True
        self._drag_x = e.x_root - self.root.winfo_x()
        self._drag_y = e.y_root - self.root.winfo_y()

    def _drag_move(self, e):
        if self._dragging and self._state != STATE_LEAVING:
            self.root.geometry(f"+{e.x_root - self._drag_x}+{e.y_root - self._drag_y}")

    def _double_click(self, e):
        if self._view == VIEW_COMPACT:
            self._set_view(VIEW_CONSOLE)

    def _show_menu(self, e):
        self._menu.tk_popup(e.x_root, e.y_root)

    def _on_pause(self):
        if self.pause_callback:
            self.pause_callback()
        self._text = "Paused. Right-click → Resume."
        self._state = STATE_SLEEPING

    def _on_resume(self):
        if self.resume_callback:
            self.resume_callback()
        self._text = ""
        self._state = STATE_IDLE

    def _on_exit(self):
        """Shut the assistant down at once (mic released), then play the take-off and close."""
        if self._state == STATE_LEAVING:
            return
        if self.exit_callback:
            self.exit_callback()
        if self._hide_timer:
            self.root.after_cancel(self._hide_timer)
            self._hide_timer = None
        self._text = "Goodbye!"
        self._add_log("Goodbye!")
        self._state = STATE_LEAVING
        self._leave_start = self._tick
        self._leave_from = (self.root.winfo_x(), self.root.winfo_y())
