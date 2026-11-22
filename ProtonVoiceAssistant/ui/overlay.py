"""
Proton desktop overlay: a chibi armoured-robot mascot (red and gold armour, glowing visor and chest core).
Transparent background, no title bar, always on top. Drag it anywhere; right-click for Pause / Resume / Exit.

States: idle (hovers on boot thrusters, blinks), listening (raises a glowing palm), thinking (amber visor
scan), speaking (eyes and chest core pulse, gestures), sleeping (lands, lights off).

Drawn in "design units" (220 x 330) and scaled to the screen's DPI, so it stays sharp at 125-200 % scaling.
"""
import ctypes
import math
import queue
import tkinter as tk

STATE_IDLE      = "idle"
STATE_LISTENING = "listening"
STATE_THINKING  = "thinking"
STATE_SPEAKING  = "speaking"
STATE_SLEEPING  = "sleeping"
STATE_LEAVING   = "leaving"   # Exit: crouch, ignite, fly off the top of the screen

CROUCH_FRAMES = 8             # 40 ms each
MAX_LEAVE_FRAMES = 90         # safety cap (3.6 s) in case the window can't move

TRANSPARENT = "#ff00fe"   # this colour becomes see-through on screen

RED, RED_DARK, RED_LIGHT = "#c8102e", "#6e0a19", "#ff5a66"
GOLD, GOLD_DARK, GOLD_LIGHT = "#d9a441", "#8a5c18", "#f6d488"
METAL = "#2b2f36"
CYAN, WHITE, AMBER, OFF = "#7fe9ff", "#ffffff", "#ffb347", "#3a4048"
BUBBLE_BG = "#1a0b0e"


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
    WIN_W = 220          # design units
    WIN_H = 330
    MARGIN = 24
    BUBBLE_BOTTOM = 112  # speech bubble lives above this line, the robot below it

    def __init__(self):
        _dpi_aware()
        self.root = tk.Tk()
        self.root.title("Proton")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=TRANSPARENT)
        self.root.attributes("-transparentcolor", TRANSPARENT)
        self.root.resizable(False, False)
        self.k = max(1.0, self.root.winfo_fpixels("1i") / 96.0)   # 1.0 at 100 %, 1.5 at 150 % ...
        self.width, self.height = round(self.WIN_W * self.k), round(self.WIN_H * self.k)

        self._state = STATE_IDLE
        self._tick = 0
        self._text = ""
        self._ui_queue = queue.Queue()
        self._hide_timer = None
        self.dy = 0.0
        self._leave_start = 0        # tick when Exit was chosen
        self._leave_from = (0, 0)    # window position at that moment

        self.canvas = tk.Canvas(self.root, width=self.width, height=self.height, bg=TRANSPARENT, highlightthickness=0)
        self.canvas.pack()

        self.root.update_idletasks()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        m = round(self.MARGIN * self.k)
        self.root.geometry(f"{self.width}x{self.height}+{sw - self.width - m}+{sh - self.height - m - round(48 * self.k)}")

        self._menu = tk.Menu(self.root, tearoff=0, bg="#14090b", fg="#ffe6c0",
                             activebackground="#7a1020", activeforeground="white", font=("Segoe UI", 10))
        self._menu.add_command(label="⏸  Pause", command=self._on_pause)
        self._menu.add_command(label="▶  Resume", command=self._on_resume)
        self._menu.add_separator()
        self._menu.add_command(label="✕  Exit", command=self._on_exit)
        self.canvas.bind("<Button-3>", self._show_menu)
        self.canvas.bind("<ButtonPress-1>", self._drag_start)
        self.canvas.bind("<B1-Motion>", self._drag_move)
        self._drag_x = self._drag_y = 0

        self.pause_callback = None
        self.resume_callback = None
        self.exit_callback = None

        self._animate()

    # ── Public API (called from any thread) ──────────────────────────────────

    def set_state(self, state: str):
        self._ui_queue.put(("state", state))

    def show_text(self, text: str, auto_hide_sec: float = 8.0):
        self._ui_queue.put(("text", text, auto_hide_sec))

    def hide(self):
        self._ui_queue.put(("idle",))

    def show(self):
        pass

    def run(self):
        self.root.mainloop()

    def stop(self):
        try:
            self.root.quit()
        except Exception:
            pass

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
                    if self._hide_timer:
                        self.root.after_cancel(self._hide_timer)
                    self._hide_timer = self.root.after(int(msg[2] * 1000), self._expire_text)
                elif msg[0] == "idle":
                    self._text, self._state = "", STATE_IDLE
        except queue.Empty:
            pass

    def _expire_text(self):
        self._text = ""
        self._hide_timer = None

    def _animate(self):
        self._process_queue()
        self._tick += 1
        if self._state == STATE_LEAVING and self._fly():
            self.stop()
            return
        self._draw(self._tick)
        self.root.after(40, self._animate)

    def _fly(self) -> bool:
        """Move the window up with growing speed after a short crouch. True once it is off screen."""
        phase = self._tick - self._leave_start
        if phase <= CROUCH_FRAMES:
            return False
        lift = 0.9 * (phase - CROUCH_FRAMES) ** 2 * self.k      # accelerating climb, in pixels
        x, y = self._leave_from
        top = round(y - lift)
        self.root.geometry(f"+{x}+{top}")
        return top + self.height < 0 or phase > MAX_LEAVE_FRAMES

    # ── Drawing helpers (design units in, screen pixels out) ─────────────────

    def P(self, x, y):
        return self.width / 2 + x * self.k, (y + self.dy) * self.k

    def W(self, n):
        return max(1, round(n * self.k))

    def _poly(self, c, pts, fill, outline="", width=2, smooth=True):
        flat = [v for x, y in pts for v in self.P(x, y)]
        c.create_polygon(flat, fill=fill, outline=outline, width=self.W(width), smooth=smooth)

    def _oval(self, c, x, y, r, fill, outline="", width=1):
        X, Y = self.P(x, y)
        r *= self.k
        c.create_oval(X - r, Y - r, X + r, Y + r, fill=fill, outline=outline, width=self.W(width))

    def _line(self, c, a, b, colour, width, round_cap=False):
        c.create_line(*self.P(*a), *self.P(*b), fill=colour, width=self.W(width),
                      capstyle=tk.ROUND if round_cap else tk.BUTT)

    def _seg(self, c, a, b, colour, width):
        """An armour segment: a thick rounded line with a darker rim."""
        self._line(c, a, b, _mix(colour, "#000000", 0.45), width + 3, True)
        self._line(c, a, b, colour, width, True)

    # ── The robot ────────────────────────────────────────────────────────────

    def _draw(self, t):
        c = self.canvas
        c.delete("all")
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
                    c.create_text(*self.P(x, y), text="z", fill=CYAN, font=("Segoe UI", size, "bold"))
        if self._text:
            self._bubble(c)

    def _thrusters(self, c, s, t):
        if s == STATE_SLEEPING:
            return
        boost = 0.0
        if s == STATE_LEAVING:                    # flames grow during the crouch, then full blast
            boost = min(1.0, (t - self._leave_start) / CROUCH_FRAMES)
        for side in (-1, 1):
            x = side * 17
            flick = 6 + 5 * abs(math.sin(t * 0.9 + side))
            bottom = self.WIN_H - 1 - self.dy      # the window's bottom edge, in robot coordinates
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
            r = 9 * self.k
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
        x0, y0 = self.P(bx, by)
        x1, y1 = self.P(bx + bw, by + bh)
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

    # ── Drag / menu ──────────────────────────────────────────────────────────

    def _drag_start(self, e):
        self._drag_x = e.x_root - self.root.winfo_x()
        self._drag_y = e.y_root - self.root.winfo_y()

    def _drag_move(self, e):
        self.root.geometry(f"+{e.x_root - self._drag_x}+{e.y_root - self._drag_y}")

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
        self._state = STATE_LEAVING
        self._leave_start = self._tick
        self._leave_from = (self.root.winfo_x(), self.root.winfo_y())
