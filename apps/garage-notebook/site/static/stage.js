// The stage: steps the phone and the desktop audit together. The only script on the stage page.
//
// It makes no network request of its own. The frame on the right loads pages of this same site, and the
// phone on the left is already in the page (one hidden block per sentence).

export const SPEEDS = [0.5, 1, 2, 4];
export const BASE_DWELL_MS = 7000;

/** How long a step stays on screen at a speed. */
export function dwellMs(speed) {
  const s = SPEEDS.includes(speed) ? speed : 1;
  return Math.round(BASE_DWELL_MS / s);
}

/** The step a location hash names (#3), kept inside 1..total. */
export function stepFromHash(hash, total) {
  const n = Number(String(hash).replace(/^#/, ""));
  return Number.isInteger(n) && n >= 1 && n <= total ? n : 1;
}

/** The key presses the stage answers. Anything else is left alone. */
export function keyAction(key) {
  if (key === "ArrowRight") return "next";
  if (key === "ArrowLeft") return "prev";
  if (key === " " || key === "k") return "toggle";
  return null;
}

function start(doc, win) {
  const root = doc.getElementById("stage");
  if (!root) return;
  const total = Number(root.dataset.total);
  const frame = doc.getElementById("desk");
  const steps = [...doc.querySelectorAll(".step")];
  const tabs = [...doc.querySelectorAll(".tab")];
  const play = doc.getElementById("play");
  const select = doc.getElementById("speed");
  const status = doc.getElementById("status");
  let current = stepFromHash(win.location.hash, total);
  let tab = "turn";
  let playing = false;
  let timer = null;

  const source = (button) => {
    if (tab === "events") return root.dataset.events;
    if (tab === "cause") return root.dataset.cause;
    if (tab === "compare") return button.dataset.compare;
    if (tab === "answer" && button.dataset.answer) return button.dataset.answer;
    return button.dataset.src;
  };

  const render = () => {
    doc.querySelectorAll(".ph-step").forEach((el) => { el.hidden = el.id !== `ph-${current}`; });
    doc.querySelectorAll(".notes li").forEach((el) => { el.hidden = el.id !== `note-${current}`; });
    const button = steps[current - 1];
    steps.forEach((b, i) => b.setAttribute("aria-pressed", String(i + 1 === current)));
    tabs.forEach((t) => {
      t.setAttribute("aria-pressed", String(t.dataset.tab === tab));
      t.hidden = t.dataset.tab === "answer" && !button.dataset.answer;
    });
    const wanted = source(button);
    if (frame.getAttribute("src") !== wanted) frame.setAttribute("src", wanted);
    play.textContent = playing ? "⏸ Pause" : "▶ Play";
    play.setAttribute("aria-pressed", String(playing));
    status.textContent = `Step ${current} of ${total}. ${playing ? `Playing at ${select.value}×` : "Paused"}.`;
    if (win.history && win.history.replaceState) win.history.replaceState(null, "", `#${current}`);
  };

  const stop = () => { playing = false; if (timer) win.clearTimeout(timer); timer = null; };
  const schedule = () => {
    if (timer) win.clearTimeout(timer);
    if (!playing) return;
    timer = win.setTimeout(() => {
      if (current < total) { current += 1; tab = "turn"; render(); schedule(); } else { stop(); render(); }
    }, dwellMs(Number(select.value)));
  };
  const go = (n) => { current = Math.min(total, Math.max(1, n)); tab = "turn"; render(); schedule(); };

  steps.forEach((b, i) => b.addEventListener("click", () => go(i + 1)));
  tabs.forEach((t) => t.addEventListener("click", () => { tab = t.dataset.tab; render(); }));
  play.addEventListener("click", () => { playing = !playing; if (playing && current === total) current = 1; render(); schedule(); });
  select.addEventListener("change", () => { render(); schedule(); });
  doc.addEventListener("keydown", (event) => {
    const action = keyAction(event.key);
    if (!action || /^(INPUT|SELECT|TEXTAREA)$/.test(event.target.tagName)) return;
    event.preventDefault();
    if (action === "next") go(current + 1);
    else if (action === "prev") go(current - 1);
    else { playing = !playing; render(); schedule(); }
  });
  render();
}

if (typeof document !== "undefined") start(document, window);
