import type { ReactElement } from "react";

export interface InspectSection {
  name: string;
  on_hold: boolean;
  done: number;
  open: number;
  optional_open: number;
}

export interface InspectSpec {
  name: string;
  done: number;
  open: number;
  optional: number;
  sections: InspectSection[];
  malformed: { file: string; line: number; reason: string }[];
}

export interface InspectReport {
  verdict: string;
  reasons: string[];
  specs: InspectSpec[];
  gate: Record<string, number>;
  registry: "stale" | "current" | "absent";
}

type Rec = Record<string, unknown>;
const isRec = (v: unknown): v is Rec => typeof v === "object" && v !== null && !Array.isArray(v);
const num = (v: unknown): number => (typeof v === "number" ? v : 0);

/** Parse the `GET /api/projects/{id}/inspect` body (the same JSON as `python -m capme.inspect --json`). */
export function parseInspect(raw: unknown): InspectReport {
  const r = isRec(raw) ? raw : {};
  const specs: InspectSpec[] = [];
  if (isRec(r.specs)) {
    for (const [name, s] of Object.entries(r.specs)) {
      if (!isRec(s)) continue;
      const sections: InspectSection[] = [];
      for (const c of Array.isArray(s.sections) ? s.sections : []) {
        if (!isRec(c)) continue;
        sections.push({
          name: typeof c.name === "string" ? c.name : "",
          on_hold: c.on_hold === true,
          done: num(c.done),
          open: num(c.open),
          optional_open: num(c.optional_open),
        });
      }
      const malformed: InspectSpec["malformed"] = [];
      for (const m of Array.isArray(s.malformed) ? s.malformed : []) {
        if (isRec(m)) {
          malformed.push({
            file: typeof m.file === "string" ? m.file : "",
            line: num(m.line),
            reason: typeof m.reason === "string" ? m.reason : "",
          });
        }
      }
      specs.push({ name, done: num(s.done), open: num(s.open), optional: num(s.optional), sections, malformed });
    }
  }
  const gate: Record<string, number> = {};
  if (isRec(r.gate) && isRec(r.gate.by_status)) {
    for (const [k, v] of Object.entries(r.gate.by_status)) gate[k] = num(v);
  }
  const tr = isRec(r.tier_registry) ? r.tier_registry : {};
  const registry = tr.present !== true ? "absent" : tr.stale === true ? "stale" : "current";
  return {
    verdict: typeof r.verdict === "string" ? r.verdict : "UNKNOWN",
    reasons: Array.isArray(r.reasons) ? r.reasons.filter((x): x is string => typeof x === "string") : [],
    specs,
    gate,
    registry,
  };
}

/** Spec_Inspector panel: verdict with reasons, progress per spec and section, gate counts (Req 21.6). */
export function InspectorPage({ projectName, report }: { projectName: string; report: InspectReport }): ReactElement {
  return (
    <section aria-label="Spec inspector" data-testid="inspector-page">
      <h2>Spec inspector: {projectName}</h2>
      <p data-testid="inspector-verdict">{report.verdict}</p>
      <ul data-testid="inspector-reasons">
        {report.reasons.map((r) => (
          <li key={r}>{r}</li>
        ))}
      </ul>
      {report.specs.length === 0 && <p>No specs found under this project.</p>}
      {report.specs.map((s) => (
        <div key={s.name} data-spec={s.name}>
          <h3>{s.name}</h3>
          <p>
            {s.done} done, {s.open} open, {s.optional} optional
          </p>
          <ul>
            {s.sections.map((c) => (
              <li key={c.name} data-section={c.name}>
                {c.name === "" ? "(no section)" : c.name}
                {c.on_hold && <strong> [ON HOLD]</strong>}: {c.done} done, {c.open} open, {c.optional_open} optional open
              </li>
            ))}
          </ul>
          {s.malformed.map((m) => (
            <p key={`${m.file}:${String(m.line)}`} data-testid="inspector-malformed">
              {m.file}:{m.line}: {m.reason}
            </p>
          ))}
        </div>
      ))}
      <p data-testid="inspector-gates">
        Gate entries:{" "}
        {Object.entries(report.gate)
          .map(([k, v]) => `${k} ${String(v)}`)
          .join(", ") || "none"}
      </p>
      <p data-testid="inspector-registry">Tier_Registry: {report.registry}</p>
    </section>
  );
}
