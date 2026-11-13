import { describe, expect, it } from "vitest";
import { compile } from "../../../src/desktop/src/compiler";
import type { CspView } from "../../../src/desktop/src/compiler";

const VP = { widthPx: 1080, heightPx: 1920, density: 3 };

const base: CspView = {
  epistemic_summary: { earcon_cue: "CHIME_VERIFIED", dominant_derivation: "DIRECT_EXTRACTION", has_unresolved_conflict: false },
  spoken_projection: { bluf_headline: "Headline", voice_options_prompt: "", grammar_triggers: [] },
  message_id: "m1",
  provenance_ledger: [{ span_id: "s1", source_title: "T", byte_start: 0, byte_end: 5, text: "text" }],
};

describe("CSP 1.1.0 fact_assertion (Req 8.4)", () => {
  it("accepts audit claims with and without fact_assertion", () => {
    const csp: CspView = {
      ...base,
      audit_claims: [
        { cited_span_ids: ["s1"], fact_assertion: { kind: "FILE_CHANGED", subject: "src/a.py" } },
        { cited_span_ids: ["s1"] },
        { cited_span_ids: ["s1"], fact_assertion: null },
      ],
    };
    expect(() => compile(csp, "DEEP_AUDIT_MOBILE", VP, { allowedSurfaces: ["TAP"] })).not.toThrow();
  });
});
