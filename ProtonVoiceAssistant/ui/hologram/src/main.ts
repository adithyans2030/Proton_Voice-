// Nebula's hologram window: the orb scene and hand tracker from ultron-by-sagar-builds (MIT) and its HUD controls.
import { createOrbScene } from "./orbScene";
import { HandTracker, type TrackerStatus } from "./handTracker";

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const orb = createOrbScene($("orb"));

// ——— hand gestures: the camera is on only while they are ———
const MODES = { idle: "STANDBY", spin: "SPIN", zoom: "ZOOM" };
let tracker: HandTracker | null = null;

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

// ——— buttons and keys ———
const actions: Record<string, () => void> = {
  in: orb.zoomIn, out: orb.zoomOut, reset: orb.resetView, gestures: toggleGestures, close: () => window.close(),
};
document.querySelectorAll<HTMLButtonElement>("[data-action]").forEach((b) => {
  b.onclick = () => { actions[b.dataset.action!](); b.blur(); };
});
const keys: Record<string, string> = {
  "+": "in", "=": "in", "-": "out", _: "out", r: "reset", g: "gestures", escape: "close",
};
window.addEventListener("keydown", (e) => {
  if (!e.repeat || "+=-_".includes(e.key)) actions[keys[e.key.toLowerCase()]]?.();
});
