import { describe, expect, it } from "vitest";
import { compile } from "../../../src/desktop/src/compiler";
import type { CspView } from "../../../src/desktop/src/compiler";

const VP = { widthPx: 1080, heightPx: 1920, density: 3 };

const bare: CspView = {
  epistemic_summary: { earcon_cue: "CHIME_VERIFIED", dominant_derivation: "DIRECT_EXTRACTION", has_unresolved_conflict: false },
  spoken_projection: { bluf_headline: "Headline", voice_options_prompt: "Say approve", grammar_triggers: [] },
  message_id: "m1",
  provenance_ledger: [{ span_id: "s1", source_title: "T", byte_start: 0, byte_end: 5, text: "text" }],
  audit_claims: [],
};

const matrix = {
  entities: [{ entity_id: "e1", label: "Alpha" }, { entity_id: "e2", label: "Beta" }],
  attributes: [{ attribute_id: "x", label: "Rev", priority_rank: 1 }],
  cells: [],
};

const kinds = (csp: CspView, allowed: ("VOICE" | "TAP" | "DESKTOP_DIFF")[]): string[] =>
  compile(csp, "DEEP_AUDIT_MOBILE", VP, { allowedSurfaces: allowed }).components.map((c) => c.kind);

describe("DEEP_AUDIT_MOBILE plan and absent optional fields (Req 6.13)", () => {
  it("omits the entity deck and the diff card when comparative_matrix and hitl_proposal are absent", () => {
    expect(kinds(bare, ["TAP"])).toEqual(["HeaderSummaryBar", "CalloutBox", "EpistemicChips"]);
  });

  it("keeps the entity deck when only comparative_matrix is present", () => {
    const csp = { ...bare, comparative_matrix: matrix } as CspView;
    expect(kinds(csp, ["TAP"])).toEqual(["HeaderSummaryBar", "CalloutBox", "EntityDeck", "EpistemicChips"]);
  });

  it("keeps the diff card, with TAP approval, when only hitl_proposal is present", () => {
    const csp = { ...bare, hitl_proposal: { human_rationale: "why" } } as unknown as CspView;
    const plan = compile(csp, "DEEP_AUDIT_MOBILE", VP, { allowedSurfaces: ["TAP"] });
    expect(plan.components.map((c) => c.kind)).toEqual(["HeaderSummaryBar", "CalloutBox", "EpistemicChips", "InlineDiffCard"]);
    expect(plan.components[3]?.props["approve"]).toBe("TAP");
  });
});
