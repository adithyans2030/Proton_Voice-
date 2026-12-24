// Nebula's hologram window: the orb scene and hand tracker from ultron-by-sagar-builds (MIT) and its HUD controls.
import { createOrbScene } from "./orbScene";
import { HandTracker, type TrackerStatus } from "./handTracker";

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

// ——— easy on the PC: only as many frames as needed, and fewest while Nebula is working out what you said ———
const page = document.body;
let state = "idle";
let tracker: HandTracker | null = null;
let spinUntil = 0, spinSpeed = 0;
const own = () => page.classList.contains("own");          // in Nebula's own window (not a browser's)
const FPS: Record<string, number> = { sleeping: 8, idle: 18, thinking: 15 };
function gap() {                                           // milliseconds between frames
  if (!own()) return 0;
  const moving = tracker || performance.now() < spinUntil;
  return 1000 / (state !== "thinking" && moving ? 30 : FPS[state] ?? 30) - 4;
}
const nextFrame = window.requestAnimationFrame.bind(window), dropFrame = window.cancelAnimationFrame.bind(window);
const drawn = new WeakMap<FrameRequestCallback, number>();
const waiting = new Map<number, number>();
let requests = 0;
window.requestAnimationFrame = (draw) => {
  const id = ++requests;
  const tick = (t: number) => {
    if (t - (drawn.get(draw) ?? -1e9) < gap()) return void waiting.set(id, nextFrame(tick));
    waiting.delete(id);
    drawn.set(draw, t);
    draw(t);
  };
  waiting.set(id, nextFrame(tick));
  return id;
};
window.cancelAnimationFrame = (id) => {
  dropFrame(waiting.get(id) ?? 0);
  waiting.delete(id);
};

const orb = createOrbScene($("orb"));

// ——— the orb turns by itself while Nebula thinks or speaks, and when asked to spin ———
const TURN: Record<string, number> = { thinking: 1.6, speaking: 0.35, listening: 0.15 };   // radians a second
let last = performance.now();
function turn(now: number) {
  const seconds = Math.min(0.1, (now - last) / 1000);
  last = now;
  const speed = now < spinUntil ? spinSpeed : own() ? TURN[state] ?? 0 : 0;
  if (speed) orb.rotateBy(speed * seconds, 0);
  requestAnimationFrame(turn);
}
requestAnimationFrame(turn);
function spin(speed: number) {
  spinSpeed = speed;
  spinUntil = performance.now() + 5000;
}

// ——— hand gestures: the camera is on only while they are ———
const MODES = { idle: "STANDBY", spin: "SPIN", zoom: "ZOOM" };

function show(camera: "off" | "starting" | "on", error = "") {
  const on = camera === "on";
  const button = $<HTMLButtonElement>("gestures");
  button.textContent = camera === "starting" ? "INITIALIZING…" : on ? "GESTURES ON" : "GESTURES OFF";
  button.setAttribute("aria-pressed", String(on));
  button.disabled = camera === "starting";
  $("camera").classList.toggle("visible", on);
  $("hint-keys").hidden = on;
  $("hint-hands").hidden = !on;
  $("error").textContent = error;
}

function onStatus({ hands, mode }: TrackerStatus) {
  $("status").textContent = hands ? `${hands} HAND${hands > 1 ? "S" : ""} · ${MODES[mode]}` : "SHOW HANDS";
}

function stopGestures() {
  tracker?.stop();
  tracker = null;
  show("off");
}

async function toggleGestures() {
  if (tracker) return stopGestures();
  show("starting");
  const mine = (tracker = new HandTracker($("video"), $("hands"), {
    onRotate: orb.rotateBy, onZoom: orb.zoomBy, onStatus,
  }));
  try {
    await mine.start();
    if (tracker === mine) show("on");
    else mine.stop();                    // switched off again while it was starting
  } catch (err) {
    mine.stop();
    tracker = null;
    const name = err instanceof DOMException ? err.name : "";
    show("off", name === "NotAllowedError" ? "CAMERA ACCESS DENIED"
      : name === "NotReadableError" ? "CAMERA IN USE BY ANOTHER APP" : "TRACKING INIT FAILED");
    console.error(err);
  }
}

// ——— Nebula's own window: what it is doing, what was said, and its size ———
type News = { state?: string; text?: string; seconds?: number; view?: string; action?: string };
const LABELS: Record<string, string> = {
  listening: "LISTENING", thinking: "THINKING", speaking: "SPEAKING", sleeping: "PAUSED",
};
const LOG_LINES = 12;
let wakeWords = "Hey Nebula";
let captionTimer = 0;

function press(name: string) {
  (window as any).pywebview?.api.press(name);
}

function setState(next: string) {
  state = next;
  page.dataset.state = next;
  $("state").textContent = LABELS[next] ?? `SAY “${wakeWords.toUpperCase()}”`;
  const paused = next === "sleeping";
  $("pause").textContent = paused ? "RESUME" : "PAUSE";
  $("pause").setAttribute("aria-pressed", String(paused));
}

function say(text: string, seconds: number) {
  const caption = $("caption");
  caption.textContent = text;
  caption.scrollTop = caption.scrollHeight;               // a long answer: keep its newest words in view
  clearTimeout(captionTimer);
  captionTimer = window.setTimeout(() => (caption.textContent = ""), seconds * 1000);
  if (!text) return;
  const log = $("log"), newest = log.lastElementChild;
  const mine = text.startsWith("“");
  if (newest && !mine && text.startsWith(newest.textContent!)) {
    newest.textContent = text;                             // the same answer, one sentence longer
  } else {
    const line = document.createElement("div");
    line.className = mine ? "you" : "nebula";
    line.textContent = text;
    log.append(line);
    while (log.childElementCount > LOG_LINES) log.firstElementChild!.remove();
  }
}

function setView(view: string) {
  page.classList.toggle("small", view === "small");
  $("size").textContent = view === "small" ? "EXPAND" : "SMALL";
  window.dispatchEvent(new Event("resize"));               // the orb's drawing area changed
  orb.resetView();
  if (view === "small") orb.zoomBy(1.35);                  // leave room for the captions
}

(window as any).nebula = {
  start(words: string) {
    wakeWords = words;
    page.classList.add("own");
    $("esc").textContent = "small";
    setView("small");
    setState("idle");
  },
  push(news: News) {
    if (news.state) setState(news.state);
    if (news.text !== undefined) say(news.text, news.seconds ?? 8);
    if (news.view) setView(news.view);
    if (news.action) actions[news.action]?.();
  },
};

// ——— buttons, keys and spoken commands ———
const actions: Record<string, () => void> = {
  in: orb.zoomIn, out: orb.zoomOut, reset: () => { spinUntil = 0; setView(page.classList.contains("small") ? "small" : "large"); }, gestures: toggleGestures,
  gestures_on: () => { if (!tracker) toggleGestures(); }, gestures_off: () => { if (tracker) stopGestures(); },
  spin: () => spin(2.5), spin_left: () => spin(-2.5), spin_right: () => spin(2.5), spin_stop: () => { spinUntil = 0; },
  pause: () => press(state === "sleeping" ? "resume" : "pause"),
  size: () => press(page.classList.contains("small") ? "large" : "small"),
  exit: () => { stopGestures(); press("exit"); },
  close: () => (own() ? press("small") : window.close()),
};
document.querySelectorAll<HTMLButtonElement>("[data-action]").forEach((b) => {
  b.onclick = () => { actions[b.dataset.action!](); b.blur(); };
});
const keys: Record<string, string> = {
  "+": "in", "=": "in", "-": "out", _: "out", r: "reset", g: "gestures", s: "spin", escape: "close",
};
window.addEventListener("keydown", (e) => {
  if (!e.repeat || "+=-_".includes(e.key)) actions[keys[e.key.toLowerCase()]]?.();
});
