import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";
import fc from "fast-check";
import { describe, expect, it } from "vitest";
import * as compilerModule from "../../../../../src/desktop/src/agent/compiler";

/*
 * Property IR, derived from Property A20 and Requirements 8.6, 8.7, 10.6,
 * 14.1-14.6 and 17.3:
 *
 * 1. Every shared agent_view fixture compiles to its expected_plan.
 * 2. Rehydrating equal Agent_View_Input twice is deterministic.
 * 3. Agent text is labelled exactly "Agent says (unverified)" in every cell.
 * 4. DEEP_AUDIT cells expose the audit blocks; GLANCEABLE cells expose the
 *    status/headline/counters summary; KINETIC cells expose only status.
 * 5. Mobile approval cards use unified diffs, while desktop cards use the
 *    side-by-side approval view.
 * 6. Raw events are rendered only by the collapsed DEEP_AUDIT raw panel.
 */

type JsonObject = Record<string, unknown>;
type Fixture = {
  input: JsonObject;
  expected_plan: unknown;
  file: string;
};

const fixtureDirectory = fileURLToPath(
  new URL(
    "../../../../../tests/unit/fixtures/agent_view/",
    import.meta.url,
  ),
);

function loadFixtures(): Fixture[] {
  const files = readdirSync(fixtureDirectory)
    .filter((file) => file.endsWith(".json"))
    .sort();

  if (files.length === 0) {
    throw new Error(
      `No Agent_View fixtures found in ${fixtureDirectory}; Property A20 has no oracle cases`,
    );
  }

  return files.map((file) => {
    const value = JSON.parse(
      readFileSync(resolve(fixtureDirectory, file), "utf8"),
    ) as JsonObject;
    if (!isObject(value.input) || !("expected_plan" in value)) {
      throw new Error(`${file} must contain input and expected_plan`);
    }
    return { input: value.input, expected_plan: value.expected_plan, file };
  });
}

function isObject(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

function compile(input: JsonObject): unknown {
  const exports = compilerModule as Record<string, unknown>;
  const candidateNames = [
    "compileAgentView",
    "compileAgentViewPlan",
    "compile",
  ];
  const candidate = candidateNames
    .map((name) => exports[name])
    .find((value): value is (...args: [JsonObject]) => unknown =>
      typeof value === "function",
    );

  if (candidate === undefined) {
    throw new Error(
      "Agent_View compiler must export compileAgentView (or compileAgentViewPlan)",
    );
  }
  return candidate(input);
}

function blockKind(value: JsonObject): string | undefined {
  for (const key of ["type", "kind", "block", "block_type"]) {
    const candidate = value[key];
    if (typeof candidate === "string") return candidate;
  }
  return undefined;
}

function blocksOf(plan: unknown, wanted?: string): JsonObject[] {
  const found: JsonObject[] = [];

  const visit = (value: unknown): void => {
    if (Array.isArray(value)) {
      value.forEach(visit);
      return;
    }
    if (!isObject(value)) return;

    const kind = blockKind(value);
    if (kind !== undefined && (wanted === undefined || kind === wanted)) {
      found.push(value);
    }
    Object.values(value).forEach(visit);
  };

  visit(plan);
  return found;
}

function allBlockKinds(plan: unknown): Set<string> {
  return new Set(blocksOf(plan).flatMap((block) => {
    const kind = blockKind(block);
    return kind === undefined ? [] : [kind];
  }));
}

function field(input: JsonObject, ...names: string[]): unknown {
  for (const name of names) {
    if (name in input) return input[name];
  }
  return undefined;
}

function renderCell(input: JsonObject): string {
  const value = field(input, "render_cell", "renderCell");
  if (typeof value !== "string") {
    throw new Error("Agent_View fixture input has no render_cell");
  }
  return value;
}

function pendingApprovalCount(input: JsonObject): number {
  const approvals = field(input, "pending_approvals", "pendingApprovals");
  return Array.isArray(approvals) ? approvals.length : 0;
}

function hasTapApproval(input: JsonObject): boolean {
  const approvals = field(input, "pending_approvals", "pendingApprovals");
  if (!Array.isArray(approvals)) return false;
  return approvals.some((approval) => {
    if (!isObject(approval)) return false;
    const surfaces = field(approval, "allowed_surfaces", "allowedSurfaces");
    return Array.isArray(surfaces) && surfaces.includes("TAP");
  });
}

function isDeep(cell: string): boolean {
  return cell === "DEEP_AUDIT_DESKTOP" || cell === "DEEP_AUDIT_MOBILE";
}

function isGlanceable(cell: string): boolean {
  return cell === "GLANCEABLE_DESKTOP" || cell === "GLANCEABLE_MOBILE";
}

function isKinetic(cell: string): boolean {
  return cell === "KINETIC_DESKTOP" || cell === "KINETIC_MOBILE";
}

const fixtures = loadFixtures();

describe("Agent_View_Compiler, Property A20", () => {
  for (const fixture of fixtures) {
    it(`matches the shared oracle: ${fixture.file}`, () => {
      expect(compile(fixture.input)).toEqual(fixture.expected_plan);
    });

    it(`rehydrates deterministically: ${fixture.file}`, () => {
      const first = compile(fixture.input);
      const second = compile(clone(fixture.input));
      expect(second).toEqual(first);
    });

    it(`keeps agent text unverified: ${fixture.file}`, () => {
      const plan = compile(fixture.input);
      for (const textBlock of blocksOf(plan, "AgentText")) {
        expect(textBlock.label).toBe("Agent says (unverified)");
      }
    });
  }

  it("preserves the render-cell block contract for generated fixture inputs", () => {
    const cells = [
      "DEEP_AUDIT_DESKTOP",
      "DEEP_AUDIT_MOBILE",
      "GLANCEABLE_DESKTOP",
      "GLANCEABLE_MOBILE",
      "KINETIC_DESKTOP",
      "KINETIC_MOBILE",
    ] as const;

    const inputArbitrary = fc
      .constantFrom(...fixtures)
      .chain((fixture) =>
        fc.constantFrom(...cells).map((cell) => {
          const input = clone(fixture.input);
          if ("render_cell" in input) input.render_cell = cell;
          else input.renderCell = cell;
          return { input, cell };
        }),
      );

    fc.assert(
      fc.property(inputArbitrary, ({ input, cell }) => {
        const plan = compile(input);
        const kinds = allBlockKinds(plan);

        expect(kinds.has("StatusLabel")).toBe(true);
        for (const textBlock of blocksOf(plan, "AgentText")) {
          expect(textBlock.label).toBe("Agent says (unverified)");
        }

        if (isKinetic(cell)) {
          expect([...kinds]).toEqual(["StatusLabel"]);
          return;
        }

        if (isGlanceable(cell)) {
          expect(kinds.has("Headline")).toBe(true);
          expect(kinds.has("Counters")).toBe(true);
          expect(kinds.has("UngatedBanner")).toBe(true);
          if (hasTapApproval(input)) {
            expect(kinds.has("ApprovalDock")).toBe(true);
            const docks = blocksOf(plan, "ApprovalDock");
            expect(docks).toHaveLength(1);
            const controls = field(docks[0], "controls");
            expect(JSON.stringify(controls)).toContain("Approve");
            expect(JSON.stringify(controls)).toContain("Decline");
            expect(JSON.stringify(controls)).toContain("Pin");
          }
          return;
        }

        expect(isDeep(cell)).toBe(true);
        for (const required of [
          "Timeline",
          "FactsPanel",
          "CspPanel",
          "ChecksPanel",
          "UsageBar",
          "RawPanel",
          "UngatedBanner",
        ]) {
          expect(kinds.has(required)).toBe(true);
        }

        if (pendingApprovalCount(input) > 0) {
          const cards = blocksOf(plan, "ApprovalCard");
          expect(cards.length).toBe(pendingApprovalCount(input));
          if (cell === "DEEP_AUDIT_MOBILE") {
            expect(cards.every((card) =>
              ["mode", "diff_mode", "diffMode"].some((key) =>
                card[key] === "UNIFIED",
              ),
            )).toBe(true);
          }
          if (cell === "DEEP_AUDIT_DESKTOP") {
            expect(cards.every((card) =>
              ["mode", "diff_mode", "diffMode"].some((key) =>
                card[key] === "SIDE_BY_SIDE",
              ),
            )).toBe(true);
          }
        }

        expect(blocksOf(plan, "RawPanel")).toHaveLength(1);
      }),
      { numRuns: Math.max(50, fixtures.length * 10) },
    );
  });
});
