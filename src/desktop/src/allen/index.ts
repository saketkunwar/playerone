// Allen interval algebra (Req 7.8, 8.1). Shared by the Graph_Pruner and the Viewport_Verifier.

export type AllenRelation =
  | "<" | ">" | "m" | "mi" | "o" | "oi" | "s" | "si" | "d" | "di" | "f" | "fi" | "=";

export interface Interval {
  start: number;
  end: number;
}

export const ALL_ALLEN_RELATIONS: readonly AllenRelation[] = [
  "<", ">", "m", "mi", "o", "oi", "s", "si", "d", "di", "f", "fi", "=",
];

export function allenRelation(a: Interval, b: Interval): AllenRelation {
  if (a.end < b.start) return "<";
  if (a.end === b.start) return "m";
  if (a.start > b.end) return ">";
  if (a.start === b.end) return "mi";
  if (a.start === b.start && a.end === b.end) return "=";
  if (a.start === b.start) return a.end < b.end ? "s" : "si";
  if (a.end === b.end) return a.start > b.start ? "f" : "fi";
  if (a.start > b.start && a.end < b.end) return "d";
  if (a.start < b.start && a.end > b.end) return "di";
  return a.start < b.start ? "o" : "oi";
}

let table: Map<string, Set<AllenRelation>> | undefined;

// The composition table is derived by enumerating every triple of proper intervals on six
// points, which realises every qualitative configuration of three intervals.
function buildTable(): Map<string, Set<AllenRelation>> {
  const intervals: Interval[] = [];
  for (let s = 0; s < 6; s += 1) {
    for (let e = s + 1; e < 6; e += 1) intervals.push({ start: s, end: e });
  }
  const result = new Map<string, Set<AllenRelation>>();
  for (const a of intervals) {
    for (const b of intervals) {
      const r1 = allenRelation(a, b);
      for (const c of intervals) {
        const key = `${r1}|${allenRelation(b, c)}`;
        let set = result.get(key);
        if (set === undefined) {
          set = new Set();
          result.set(key, set);
        }
        set.add(allenRelation(a, c));
      }
    }
  }
  return result;
}

export function composeRelation(r1: AllenRelation, r2: AllenRelation): AllenRelation[] {
  table ??= buildTable();
  const set = table.get(`${r1}|${r2}`);
  return ALL_ALLEN_RELATIONS.filter((r) => set?.has(r) === true);
}

export function compose(
  s: readonly AllenRelation[],
  t: readonly AllenRelation[],
): AllenRelation[] {
  const out = new Set<AllenRelation>();
  for (const a of s) {
    for (const b of t) {
      for (const r of composeRelation(a, b)) out.add(r);
    }
  }
  return ALL_ALLEN_RELATIONS.filter((r) => out.has(r));
}
