// Replay control for the recorded demos. The only script on the site.
//
// The pages work without it: every run page has previous and next links. This adds a Play button that
// steps through the runs, plays a run's audio clip when one exists, and lets the visitor pause or change
// the speed. It makes no network request of its own: the next page and the audio file are on the same site,
// and a run's audio file is only named on the page if it existed when the site was built.

export const SPEEDS = [0.5, 1, 2, 4, 8, 16];
export const BASE_DWELL_MS = 6000;
export const MIN_DWELL_MS = 150;

/** How long a run stays on screen at a speed. */
export function dwellMs(speed, base = BASE_DWELL_MS) {
  const s = SPEEDS.includes(speed) ? speed : 1;
  return Math.max(MIN_DWELL_MS, Math.round(base / s));
}

/** A stored speed value as a valid speed, else 1. */
export function parseSpeed(value) {
  const n = Number(value);
  return SPEEDS.includes(n) ? n : 1;
}

/** What to do when the dwell time is over: wait for the audio, go on, or stop at the last run. */
export function afterDwell({ playing, hasNext, audioPlaying }) {
  if (!playing) return "idle";
  if (audioPlaying) return "wait";
  return hasNext ? "advance" : "stop";
}

/** The key presses the player answers. Anything else is left alone. */
export function keyAction(key) {
  if (key === "ArrowRight") return "next";
  if (key === "ArrowLeft") return "prev";
  if (key === " " || key === "k") return "toggle";
  return null;
}

/** The status line. */
export function statusText({ index, total, playing, speed, atEnd }) {
  if (atEnd) return `Run ${index} of ${total}. End of the recording.`;
  return `Run ${index} of ${total}. ${playing ? `Playing at ${speed}×` : "Paused"}.`;
}

function start(doc, win, storage) {
  const root = doc.getElementById("replay");
  if (!root) return;
  const { prev, next, audio } = root.dataset;
  const index = Number(root.dataset.index);
  const total = Number(root.dataset.total);
  const button = doc.getElementById("replay-play");
  const select = doc.getElementById("replay-speed");
  const status = doc.getElementById("replay-status");
  let playing = storage.getItem("replay.playing") === "1";
  let speed = parseSpeed(storage.getItem("replay.speed"));
  let timer = null;
  let clip = null;
  let clipPlaying = false;

  const render = () => {
    button.textContent = playing ? "⏸ Pause" : "▶ Play";
    button.setAttribute("aria-pressed", String(playing));
    select.value = String(speed);
    status.textContent = statusText({ index, total, playing, speed, atEnd: !next && !playing && index === total });
  };
  const stopAudio = () => {
    if (clip) clip.pause();
    clip = null;
    clipPlaying = false;
  };
  const go = (target) => {
    if (target) win.location.assign(target);
  };
  const decide = () => {
    const action = afterDwell({ playing, hasNext: Boolean(next), audioPlaying: clipPlaying });
    if (action === "advance") go(next);
    if (action === "stop") {
      playing = false;
      storage.setItem("replay.playing", "0");
      render();
    }
  };
  const schedule = () => {
    win.clearTimeout(timer);
    stopAudio();
    if (!playing) return;
    if (audio) {
      clip = new win.Audio(audio);
      clipPlaying = true;
      clip.addEventListener("ended", () => { clipPlaying = false; timer = win.setTimeout(decide, MIN_DWELL_MS); });
      clip.addEventListener("error", () => { clipPlaying = false; });
      clip.play().catch(() => { clipPlaying = false; });
    }
    timer = win.setTimeout(decide, dwellMs(speed));
  };
  const toggle = () => {
    playing = !playing;
    storage.setItem("replay.playing", playing ? "1" : "0");
    render();
    schedule();
  };

  button.addEventListener("click", toggle);
  select.addEventListener("change", () => {
    speed = parseSpeed(select.value);
    storage.setItem("replay.speed", String(speed));
    render();
    schedule();
  });
  doc.addEventListener("keydown", (event) => {
    if (event.target && ["INPUT", "SELECT", "TEXTAREA"].includes(event.target.tagName)) return;
    const action = keyAction(event.key);
    if (action === "next") go(next);
    if (action === "prev") go(prev);
    if (action === "toggle") { event.preventDefault(); toggle(); }
  });
  render();
  schedule();
}

if (typeof document !== "undefined" && typeof window !== "undefined") {
  start(document, window, window.sessionStorage);
}
