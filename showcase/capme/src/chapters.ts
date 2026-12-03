// The tour: what each chapter shows. Every CSP id, session and number here comes from the recording of the
// GarageNote project (real sessions, 21 to 27 Nov 2026). Edit the words freely; keep the ids.

export type Cell = "KINETIC" | "GLANCEABLE" | "DEEP_AUDIT";

/** One action inside the real desk (the frame on the right). */
export type DeskStep =
  | { click: string; text?: string; nth?: number; last?: boolean }
  | { wait: number };

export interface Chapter {
  id: string;
  title: string;
  /** One short line under the title. */
  lead: string;
  /** What happened, in two or three plain sentences. */
  story: string;
  /** What the visitor can try now. */
  tryIt: string;
  /** What you typed or said, word for word from the turn record, and the device it came from. */
  said?: { text: string; from: "phone" | "desk" };
  /** The CSP this chapter is about (shown on the phone and in the CSP views). */
  csp?: string;
  /** The view the phone starts in. */
  cell?: Cell;
  /** The view the desk side starts in (default: deep audit). */
  deskCell?: Cell;
  /** A real screenshot from the Android app, shown instead of the compiled phone view. */
  phoneShot?: { src: string; caption: string };
  /** A real screenshot of this moment on the Android app, offered next to the compiled phone view. */
  realShot?: { src: string; caption: string };
  /** Right side: the CSP views of `csp`, or the real desk driven by `desk`. */
  right: "views" | "desk";
  desk?: DeskStep[];
  /** Play the CSP's earcon when the chapter opens (after the visitor's first click). */
  earcon?: boolean;
}

export const OPEN_SESSION = '[data-action="open-session"]';

export const CHAPTERS: Chapter[] = [
  {
    id: "phone",
    title: "Asked from the phone",
    lead: "One answer, shaped for the screen in your hand.",
    story:
      "While building the garage notebook, you asked the coding agent from the phone. It looked around the project, and CAPME's Presenter answered with one Canonical Semantic Payload (CSP): a short spoken headline, claims, and the evidence behind each claim. The phone shows a glance. The desk shows the full audit of the same payload.",
    said: { text: "look at the current directory and find out", from: "phone" },
    tryIt: "Switch the phone between Speak, Glance and Deep audit, and the desk too. Each switch recompiles the same recorded CSP.",
    csp: "42237109-ef05-48d7-a851-77243ca696ef",
    cell: "GLANCEABLE",
    right: "views",
  },
  {
    id: "every-screen",
    title: "One payload, every screen",
    lead: "The model writes facts once. Code decides how they look.",
    story:
      "You asked from the phone what the app does. The answer carries a four-step pipeline diagram. A phone glance keeps only the most important steps, two here; the phone's deep audit folds the nominal steps into one pill; the desk shows every step with the claims and their sources. No model is asked twice: the layout comes from deterministic code.",
    tryIt: "Change the view, then open \"Raw CSP\" to see which fields each screen used.",
    said: { text: "explain what this app does briefly", from: "phone" },
    csp: "7a47cea3-5747-4b5b-9369-8faa82909c91",
    cell: "GLANCEABLE",
    right: "views",
  },
  {
    id: "you-decide",
    title: "You decide what runs",
    lead: "The agent asks. You approve or decline. Every answer is kept.",
    story:
      "While writing the spec, the agent read the engine's code: the project's policy allowed those reads on its own. Then it asked to install a system package and to make the read-only engine copy writable (chmod -R u+w engine_ref). You declined both. Each request, each answer and every changed file is in the turn record, hashed and kept.",
    tryIt: "Scroll the real desk on the right: the ledger shows the declined requests, the turn shows every action and the work diff.",
    csp: "210f6f97-dc65-4113-bbb5-7b2b6ab2b2d0",
    cell: "GLANCEABLE",
    right: "desk",
    desk: [
      { click: OPEN_SESSION, text: "PROJECT ROOT (read and write here only)", nth: 1 },
      { wait: 2500 },
      { click: "button", text: "Audit" },
      { wait: 1500 },
      { click: '[data-action="open-turn"]' },
    ],
  },
  {
    id: "conflict",
    title: "Unfinished work is flagged",
    lead: "The agent's words are checked against what actually happened.",
    story:
      "From the phone you told the agent to carry on with phases 1 to 4. The turn was cancelled with two planned checks still open. The headline says so plainly, two claims cite no evidence and are marked speculative, and CAPME flags the answer as a conflict: the badge reads CONFLICT and the conflict tone plays. A tidy summary cannot hide it.",
    tryIt: "Press the speaker to hear the conflict tone and what CAPME says aloud. Then tap \"Real phone\" under the phone, and open Raw CSP: has_unresolved_conflict is true.",
    said: { text: "okay all the decisions have been recorded so now you should be able to execute the task so didn't do the Phase 1 to 4", from: "phone" },
    csp: "1a05a04d-b89e-40a0-b769-a0108d476ef7",
    cell: "GLANCEABLE",
    realShot: {
      src: "phone/session-glance.png",
      caption: "The real Android app on this turn: the same spoken prompt, \"Say rerun phases or list pending approvals to proceed.\"",
    },
    right: "views",
    earcon: true,
  },
  {
    id: "unseen",
    title: "Nothing runs unseen",
    lead: "Actions that skipped the approval step are caught afterwards.",
    story:
      "In the longest session the agent ran seven commands without asking first. CAPME compared what ran with what was approved, pinned each one to the ledger, and put a review in front of you on both screens. The phone on the left is a real screenshot of that session, taken at turn 11, when the count was five.",
    tryIt: "In the desk on the right, open a pinned item, or the session's audit.",
    phoneShot: { src: "phone/session-glance.png", caption: "Real screenshot of the Android app on this session." },
    right: "desk",
    desk: [{ click: '[data-action="open-review"]' }],
  },
  {
    id: "report",
    title: "The catch-up report",
    lead: "A summary to come back to, with every line linked to its evidence.",
    story:
      "Back at the desk, the catch-up report gathers a week of sessions: what was asked, how each turn ended, every approval and decline, and what failed. Its written summary comes from a model and was checked against the stored records; what the agent merely claimed stays labelled “not checked”. Each line opens the turn or ledger entry it came from, so the summary is a starting point for depth, not a replacement for it.",
    tryIt: "Click \"Open turn\" or \"Open ledger entry\" on any line of the report. The phone shows the same report's checked summary as a glance.",
    csp: "e668143c-e439-4b91-b25d-a4cc0d94dbbc",
    cell: "GLANCEABLE",
    right: "desk",
    desk: [
      { click: '[data-action="report"]' },
      { wait: 1500 },
      { click: '[data-testid="stored-reports"] button' },
    ],
  },
  {
    id: "where-it-stands",
    title: "Where this stands",
    lead: "Real work, early days. Said plainly.",
    story:
      "GarageNote was CAPME's second real project, after a very simple sudoku app. The approval step was misunderstood more than once: 8 requests were cancelled and 7 expired, all still in the record. We changed CAPME's own code between sessions to fix what these runs exposed. A robust tool needs many more projects like this; in hackathon time, this is how far it got.",
    tryIt: "Explore the real desk freely: every session, turn, approval and report of this project is in the recording.",
    phoneShot: { src: "phone/projects.png", caption: "Real screenshot: sudoku_term was the first project, GarageNote the second." },
    right: "desk",
    desk: [],
  },
];
