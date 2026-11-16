import type { ReactElement } from "react";

export interface MetricSummary {
  count: number;
  p50: number | null;
  p95: number | null;
}

export interface BackendMetrics {
  backend: string;
  turns: number;
  metrics: Record<string, MetricSummary>;
}

export interface ProjectMetrics {
  window: number;
  backends: BackendMetrics[];
}

type Rec = Record<string, unknown>;
const isRec = (v: unknown): v is Rec => typeof v === "object" && v !== null && !Array.isArray(v);
const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** Rows in the order shown: label, key in the backend answer, unit. */
export const METRIC_ROWS: readonly { key: string; label: string; unit: string }[] = [
  { key: "first_event_ms", label: "Prompt to first event", unit: "ms" },
  { key: "first_text_ms", label: "Prompt to first message chunk", unit: "ms" },
  { key: "duration_ms", label: "Turn duration", unit: "ms" },
  { key: "permission_wait_ms", label: "Permission request wait", unit: "ms" },
  { key: "presenter_ms", label: "Presenter latency", unit: "ms" },
  { key: "credits", label: "Credits", unit: "" },
  { key: "input_tokens", label: "Input tokens", unit: "" },
  { key: "output_tokens", label: "Output tokens", unit: "" },
];

export function parseMetrics(raw: unknown): ProjectMetrics {
  const body = isRec(raw) ? raw : {};
  const backends: BackendMetrics[] = [];
  const by = isRec(body.backends) ? body.backends : {};
  for (const [backend, value] of Object.entries(by)) {
    if (!isRec(value)) continue;
    const metrics: Record<string, MetricSummary> = {};
    const m = isRec(value.metrics) ? value.metrics : {};
    for (const [key, s] of Object.entries(m)) {
      if (isRec(s)) metrics[key] = { count: num(s.count) ?? 0, p50: num(s.p50), p95: num(s.p95) };
    }
    backends.push({ backend, turns: num(value.turns) ?? 0, metrics });
  }
  return { window: num(body.window) ?? 100, backends };
}

export function formatMetric(value: number | null, unit: string): string {
  if (value === null) return "none";
  const text = Number.isInteger(value) ? String(value) : value.toFixed(2);
  return unit === "" ? text : `${text} ${unit}`;
}

export interface MetricsPageProps {
  projectName: string;
  metrics: ProjectMetrics;
}

/** p50 and p95 of each per-turn metric over the last turns, per backend (Req 22.2). */
export function MetricsPage({ projectName, metrics }: MetricsPageProps): ReactElement {
  return (
    <section aria-label={`Metrics of ${projectName}`} data-testid="metrics-page">
      <h2>Metrics</h2>
      <p>p50 and p95 over the last {metrics.window} turns, per backend.</p>
      {metrics.backends.length === 0 && <p data-testid="metrics-empty">No turns recorded yet.</p>}
      {metrics.backends.map((b) => (
        <section key={b.backend} data-backend={b.backend} aria-label={`Backend ${b.backend}`}>
          <h3>{b.backend} ({b.turns} turns)</h3>
          <table>
            <thead>
              <tr><th>Metric</th><th>Samples</th><th>p50</th><th>p95</th></tr>
            </thead>
            <tbody>
              {METRIC_ROWS.map((row) => {
                const s = b.metrics[row.key] ?? { count: 0, p50: null, p95: null };
                return (
                  <tr key={row.key} data-metric={row.key}>
                    <td>{row.label}</td>
                    <td>{s.count}</td>
                    <td data-col="p50">{formatMetric(s.p50, row.unit)}</td>
                    <td data-col="p95">{formatMetric(s.p95, row.unit)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </section>
      ))}
    </section>
  );
}
