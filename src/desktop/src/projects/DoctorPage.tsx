import type { ReactElement } from "react";

export interface DoctorCheck {
  name: string;
  status: "PASS" | "FAIL";
  detail: string;
  fix: string;
}

export interface DoctorReport {
  ok: boolean;
  checks: DoctorCheck[];
}

type Rec = Record<string, unknown>;
const isRec = (v: unknown): v is Rec => typeof v === "object" && v !== null && !Array.isArray(v);

export function parseDoctor(raw: unknown): DoctorReport {
  const list = isRec(raw) && Array.isArray(raw.checks) ? raw.checks : [];
  const checks: DoctorCheck[] = [];
  for (const c of list) {
    if (!isRec(c) || typeof c.name !== "string") continue;
    checks.push({
      name: c.name,
      status: c.status === "PASS" ? "PASS" : "FAIL",
      detail: typeof c.detail === "string" ? c.detail : "",
      fix: typeof c.fix === "string" ? c.fix : "",
    });
  }
  return { ok: checks.length > 0 && checks.every((c) => c.status === "PASS"), checks };
}

/** The Doctor's PASS or FAIL per check, with a fix hint for each failure (Req 22.4). */
export function DoctorPage({ report }: { report: DoctorReport }): ReactElement {
  return (
    <section aria-label="Doctor" data-testid="doctor-page">
      <h2>Doctor</h2>
      <p data-testid="doctor-summary">{report.ok ? "Every check passed." : "Some checks failed."}</p>
      <ul>
        {report.checks.map((c) => (
          <li key={c.name} data-check={c.name} data-status={c.status}>
            <strong>{c.status}</strong> {c.name}: {c.detail}
            {c.status === "FAIL" && c.fix !== "" && <span data-testid="doctor-fix"> (fix: {c.fix})</span>}
          </li>
        ))}
      </ul>
    </section>
  );
}
