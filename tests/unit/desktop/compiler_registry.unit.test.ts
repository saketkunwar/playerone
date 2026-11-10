import { describe, expect, it } from "vitest";
import {
  RENDER_CELL_REGISTRY,
  STATUS_COLOURS,
  approvalSurfaces,
  derivationColour,
  lookupRenderCell,
} from "../../../src/desktop/src/compiler";
import type { CognitiveMode, DeviceClassName } from "../../../src/desktop/src/compiler";

const modes: CognitiveMode[] = ["MODE_1_KINETIC", "MODE_2_GLANCEABLE", "MODE_3_DEEP_AUDIT"];
const devices: DeviceClassName[] = ["MOBILE_PORTRAIT_TOUCH", "DESKTOP_LANDSCAPE"];

describe("render cell registry", () => {
  it("maps the six pairs to six distinct cells", () => {
    const cells = modes.flatMap((m) => devices.map((d) => lookupRenderCell(m, d)));
    expect(new Set(cells).size).toBe(6);
    expect(lookupRenderCell("MODE_2_GLANCEABLE", "DESKTOP_LANDSCAPE")).toBe("GLANCEABLE_DESKTOP");
    expect(lookupRenderCell("MODE_3_DEEP_AUDIT", "DESKTOP_LANDSCAPE")).toBe("DEEP_AUDIT_DESKTOP");
    expect(lookupRenderCell("MODE_1_KINETIC", "MOBILE_PORTRAIT_TOUCH")).toBe("KINETIC_MOBILE");
    expect(Object.isFrozen(RENDER_CELL_REGISTRY)).toBe(true);
  });

  it("derives approval surfaces from active and allowed surfaces", () => {
    expect(approvalSurfaces("GLANCEABLE_DESKTOP", ["VOICE", "TAP"])).toEqual(["VOICE", "TAP"]);
    expect(approvalSurfaces("GLANCEABLE_DESKTOP", ["TAP"])).toEqual(["TAP"]);
    expect(approvalSurfaces("DEEP_AUDIT_DESKTOP", ["VOICE", "TAP"])).toEqual([]);
    expect(approvalSurfaces("DEEP_AUDIT_DESKTOP", ["DESKTOP_DIFF"])).toEqual(["DESKTOP_DIFF"]);
    expect(approvalSurfaces("DEEP_AUDIT_MOBILE", ["TAP", "VOICE"])).toEqual(["TAP"]);
    expect(approvalSurfaces("KINETIC_DESKTOP", ["VOICE"])).toEqual(["VOICE"]);
    expect(approvalSurfaces("KINETIC_DESKTOP", undefined)).toEqual([]);
  });

  it("colours derivations", () => {
    expect(derivationColour("DIRECT_EXTRACTION")).toBe(STATUS_COLOURS.green);
    expect(derivationColour("MULTI_HOP_INFERENCE")).toBe(STATUS_COLOURS.amber);
    expect(derivationColour("SPECULATIVE_EXTRAPOLATION")).toBe(STATUS_COLOURS.amber);
    expect(derivationColour("CONFLICT_DETECTED")).toBe(STATUS_COLOURS.red);
    expect(derivationColour(null)).toBe(STATUS_COLOURS.grey);
  });
});
