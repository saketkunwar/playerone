// The notebook's event-log check (apps/garage-notebook/notebook/eventlog.py, verify_connection), ported to the
// browser. It runs on the recording's own events and runs, and again on every edit the visitor makes.

const GENESIS = "0".repeat(64);
const RUN_STORED = "run_stored";
const enc = new TextEncoder();

async function sha256(text) {
  const digest = await crypto.subtle.digest("SHA-256", enc.encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** Same steps and messages as verify_connection. */
async function verify(events, runs) {
  const problems = [];
  let previous = GENESIS;
  let expected = 1;
  const runEvents = new Map();
  for (const e of events) {
    if (e.seq !== expected) {
      problems.push({ seq: e.seq, text: `event ${e.seq} follows event ${expected - 1}: events are missing or reordered` });
      expected = e.seq;
    }
    if (e.prev_hash !== previous) problems.push({ seq: e.seq, text: `event ${e.seq} does not continue the chain: an earlier event was changed or removed` });
    const material = [String(e.seq), e.at, e.kind, e.subject, e.prev_hash, e.payload].join("\n");
    if ((await sha256(material)) !== e.hash) problems.push({ seq: e.seq, text: `event ${e.seq} was altered: its contents do not match its hash` });
    previous = e.hash;
    expected += 1;
    if (e.kind === RUN_STORED) {
      try { runEvents.set(e.subject, { seq: e.seq, payload: JSON.parse(e.payload) }); }
      catch { problems.push({ seq: e.seq, text: `event ${e.seq} has an unreadable payload` }); }
    }
  }
  const seen = new Set();
  for (const r of runs) {
    const key = `${r.scope}:${r.run_number}`;
    seen.add(key);
    const found = runEvents.get(key);
    if (!found) { problems.push({ run: r.run_number, text: `run ${r.run_number} is stored but has no event: it was added outside the notebook` }); continue; }
    if (found.payload.csp_sha256 !== (await sha256(r.csp_json)))
      problems.push({ run: r.run_number, text: `run ${r.run_number} was changed after it was logged (event ${found.seq}): its CSP no longer matches` });
    if (found.payload.narration_sha256 !== (await sha256(r.narration_text)))
      problems.push({ run: r.run_number, text: `run ${r.run_number} was changed after it was logged (event ${found.seq}): its narration no longer matches` });
  }
  for (const [key, v] of runEvents) if (!seen.has(key)) problems.push({ seq: v.seq, text: `run ${key.split(":").pop()} was logged in event ${v.seq} but is no longer stored` });
  return { ok: problems.length === 0, problems, events: events.length, runs: runs.length, head: previous };
}

const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

async function main() {
  const data = await (await fetch("cheat-data.json")).json();
  const original = data.runs.map((r) => r.narration_text);
  const box = document.getElementById("runs");
  const verdict = document.getElementById("verdict");
  box.innerHTML = data.runs
    .map((r, i) => `<div class="run" id="run-${r.run_number}"><label for="t-${i}">RUN ${r.run_number} · AS STORED</label>
      <textarea id="t-${i}" data-i="${i}" rows="2">${esc(r.narration_text)}</textarea></div>`)
    .join("");

  let pending = 0;
  async function check() {
    const mine = ++pending;
    const runs = data.runs.map((r, i) => ({ ...r, narration_text: document.getElementById(`t-${i}`).value }));
    const result = await verify(data.events, runs);
    if (mine !== pending) return;
    runs.forEach((r, i) => {
      const el = document.getElementById(`run-${r.run_number}`);
      el.classList.toggle("changed", r.narration_text !== original[i]);
      el.classList.toggle("bad", result.problems.some((p) => p.run === r.run_number));
    });
    verdict.className = `verdict ${result.ok ? "ok" : "bad"}`;
    verdict.innerHTML = result.ok
      ? `<h2>✓ The log verifies</h2>
         <p class="muted">${result.events} events in an unbroken hash chain, and all ${result.runs} stored runs match what was logged.</p>
         <p class="muted">Head of the chain</p><p class="chain">${result.head}</p>
         <p class="muted">Now change a word in any run on the left.</p>`
      : `<h2>✗ Caught</h2>
         <ul>${result.problems.map((p) => `<li>${esc(p.text)}</li>`).join("")}</ul>
         <p class="muted">The edit changed the stored words, but the hash logged when the run was kept still holds the original. To hide the edit you
           would have to rewrite that event, and then its hash, and every event after it, and the head that was already shown.</p>
         <p><button type="button" id="undo" class="btn ghost">Put the original words back</button></p>`;
    document.getElementById("undo")?.addEventListener("click", () => {
      data.runs.forEach((_, i) => { document.getElementById(`t-${i}`).value = original[i]; });
      void check();
    });
  }
  box.addEventListener("input", () => void check());
  await check();
  const target = data.runs.findIndex((r) => r.narration_text.includes("100 inch"));
  if (target >= 0) document.getElementById(`t-${target}`).focus();
}

main().catch((e) => {
  document.getElementById("verdict").innerHTML = `<h2>Could not load the recording</h2><p class="muted">${esc(e.message)}</p>`;
});
