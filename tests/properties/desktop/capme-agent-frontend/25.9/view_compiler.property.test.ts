import { describe, expect, it } from "vitest";
import * as fc from "fast-check";
import { compileView } from "../../../../../src/desktop/src/views/compile";

type JsonRecord = Record<string, any>;
type Scenario = {
  document: JsonRecord;
  entries: Array<{
    key: string;
    bind: string;
    title: string;
    density: "compact" | "full";
    marker: string;
    count: number;
  }>;
};

const CELLS = {
  glanceable: "GLANCEABLE_DESKTOP",
  deepAudit: "DEEP_AUDIT_DESKTOP",
} as const;

const dataKinds = [
  { kind: "metric", shape: "scalar" },
  { kind: "metric_tiles", shape: "metrics" },
  { kind: "bar_chart", shape: "series" },
  { kind: "table", shape: "table" },
  { kind: "timeline", shape: "timeline" },
  { kind: "file_list", shape: "file_changes" },
  { kind: "graph", shape: "graph" },
  { kind: "text", shape: "text" },
] as const;

function dataFor(shape: string, marker: string): { value: JsonRecord; count: number } {
  switch (shape) {
    case "scalar":
      return { value: { value: marker, unit: "items" }, count: 1 };
    case "metrics":
      return {
        value: { tiles: [{ label: `label_${marker}`, value: marker, ref: { kind: "TURN", id: marker } }] },
        count: 1,
      };
    case "series":
      return {
        value: {
          x_kind: "category",
          points: [{ x: `x_${marker}`, y: 7, ref: { kind: "SPAN", id: marker } }],
        },
        count: 1,
      };
    case "table":
      return {
        value: {
          columns: [{ key: "value", label: "Value", type: "text" }],
          rows: [{ cells: { value: marker }, ref: { kind: "WORK_DIFF", id: marker } }],
        },
        count: 1,
      };
    case "list":
      return {
        value: { items: [{ text: marker, status: "ok", ref: { kind: "CHECK_RUN", id: marker } }] },
        count: 1,
      };
    case "timeline":
      return {
        value: {
          items: [{ at: "2026-01-01T00:00:00Z", kind: "NOTICE", text: marker, ref: { kind: "LEDGER", id: marker } }],
        },
        count: 1,
      };
    case "file_changes":
      return {
        value: { files: [{ path: `src/${marker}.ts`, change: "MODIFIED", ref: { kind: "WORK_DIFF", id: marker } }] },
        count: 1,
      };
    case "graph":
      return {
        value: {
          nodes: [{ id: marker, label: `node_${marker}`, status: "ok" }],
          edges: [],
        },
        count: 1,
      };
    case "text":
      return { value: { markdown: `text_${marker}`, author: "AGENT" }, count: 1 };
    default:
      throw new Error(`unsupported generated shape: ${shape}`);
  }
}

function scenarioFor(seed: number): Scenario {
  const entries: Scenario["entries"] = [];
  const data: JsonRecord = {};
  const children: JsonRecord[] = [];

  dataKinds.forEach(({ kind, shape }, index) => {
    const key = `node_${index}`;
    const bind = `binding_${index}`;
    const title = `Title_${seed}_${index}`;
    const marker = `value_${seed}_${index}`;
    const density = index % 2 === 0 ? "full" : "compact";
    const generated = dataFor(shape, marker);
    entries.push({ key, bind, title, density, marker, count: generated.count });
    data[bind] = { shape, value: generated.value };
    children.push({ kind, key, title, bind, density, props: {}, alternatives: [], children: [] });
  });

  return {
    document: {
      spec: {
        schema_version: "1",
        template_id: `template_${seed}`,
        root: { kind: "stack", key: "root", title: "Root", props: {}, children },
      },
      data,
      data_sha256: "0".repeat(64),
      computed_at: "2026-01-01T00:00:00Z",
    },
    entries,
  };
}

const scenarioArbitrary = fc.integer({ min: 1, max: 1_000_000 }).map(scenarioFor);

function allObjects(value: unknown): JsonRecord[] {
  if (Array.isArray(value)) return value.flatMap(allObjects);
  if (value === null || typeof value !== "object") return [];
  const record = value as JsonRecord;
  return [record, ...Object.values(record).flatMap(allObjects)];
}

function componentFor(plan: unknown, key: string): JsonRecord {
  const component = allObjects(plan).find((candidate) => candidate.key === key);
  expect(component, `compiled plan has component ${key}`).toBeDefined();
  return component as JsonRecord;
}

function jsonOf(value: unknown): string {
  return JSON.stringify(value);
}

function compile(document: JsonRecord, cell: string): unknown {
  return compileView(document as any, cell as any, { tz: "UTC" } as any);
}

describe("Property A35: View_Compiler binding provenance", () => {
  it("shows only bound values, applies density rules, and is deterministic", () => {
    fc.assert(
      fc.property(scenarioArbitrary, (scenario) => {
        const glanceable = compile(scenario.document, CELLS.glanceable);
        const deepAudit = compile(scenario.document, CELLS.deepAudit);

        expect(glanceable).toEqual(compile(scenario.document, CELLS.glanceable));
        expect(deepAudit).toEqual(compile(scenario.document, CELLS.deepAudit));

        for (const entry of scenario.entries) {
          const glanceableComponent = componentFor(glanceable, entry.key);
          const deepAuditComponent = componentFor(deepAudit, entry.key);
          const glanceableJson = jsonOf(glanceableComponent);
          const deepAuditJson = jsonOf(deepAuditComponent);

          if (entry.density === "full") {
            expect(glanceableJson).toContain(entry.title);
            expect(glanceableJson).toContain(String(entry.count));
            expect(glanceableJson).not.toContain(entry.marker);
          } else {
            expect(glanceableJson).toContain(entry.marker);
          }
          expect(deepAuditJson).toContain(entry.marker);
        }

        const planJson = jsonOf(deepAudit).toLowerCase();
        expect(planJson).not.toContain("approve");
        expect(planJson).not.toContain("decline");
        expect(planJson).not.toContain("pin");
      }),
      { numRuns: 100 },
    );
  });

  it("marks an unresolved binding unavailable without substituting data", () => {
    fc.assert(
      fc.property(fc.integer({ min: 1, max: 1_000_000 }), (seed) => {
        const marker = `unresolved_value_${seed}`;
        const bind = "missing_binding";
        const document: JsonRecord = {
          spec: {
            schema_version: "1",
            template_id: `unresolved_${seed}`,
            root: {
              kind: "stack",
              key: "root",
              children: [{ kind: "metric", key: "missing", title: "Missing", bind, density: "compact" }],
            },
          },
          data: { [bind]: null },
          data_sha256: "0".repeat(64),
          computed_at: "2026-01-01T00:00:00Z",
        };

        const component = componentFor(compile(document, CELLS.deepAudit), "missing");
        const output = jsonOf(component);
        expect(output).toContain("unavailable");
        expect(output).toContain(bind);
        expect(output).not.toContain(marker);
      }),
      { numRuns: 100 },
    );
  });

  it("uses the generic fallback table for an unknown kind and keeps its bound data", () => {
    fc.assert(
      fc.property(fc.integer({ min: 1, max: 1_000_000 }), (seed) => {
        const marker = `fallback_value_${seed}`;
        const bind = "unknown_binding";
        const document: JsonRecord = {
          spec: {
            schema_version: "1",
            template_id: `unknown_${seed}`,
            root: {
              kind: "stack",
              key: "root",
              children: [{ kind: "future_component", key: "unknown", title: "Unknown", bind, density: "compact" }],
            },
          },
          data: {
            [bind]: {
              shape: "table",
              value: {
                columns: [{ key: "value", label: "Value", type: "text" }],
                rows: [{ cells: { value: marker } }],
              },
            },
          },
          data_sha256: "0".repeat(64),
          computed_at: "2026-01-01T00:00:00Z",
        };

        const component = componentFor(compile(document, CELLS.deepAudit), "unknown");
        const output = jsonOf(component).toLowerCase();
        expect(output).toContain("fallback");
        expect(output).toContain(marker.toLowerCase());
      }),
      { numRuns: 100 },
    );
  });
});
