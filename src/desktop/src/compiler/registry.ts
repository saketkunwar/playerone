// 3 x 2 Render_Cell registry (Req 6.1), active surfaces (Req 6.11) and status colours (Req 6.10).
import type { Derivation, Surface } from "./csp";

export type CognitiveMode = "MODE_1_KINETIC" | "MODE_2_GLANCEABLE" | "MODE_3_DEEP_AUDIT";
export type DeviceClassName = "MOBILE_PORTRAIT_TOUCH" | "DESKTOP_LANDSCAPE";
export type RenderCell =
  | "KINETIC_MOBILE"
  | "KINETIC_DESKTOP"
  | "GLANCEABLE_MOBILE"
  | "GLANCEABLE_DESKTOP"
  | "DEEP_AUDIT_MOBILE"
  | "DEEP_AUDIT_DESKTOP";

export const RENDER_CELL_REGISTRY: Readonly<Record<CognitiveMode, Readonly<Record<DeviceClassName, RenderCell>>>> =
  Object.freeze({
    MODE_1_KINETIC: Object.freeze({ MOBILE_PORTRAIT_TOUCH: "KINETIC_MOBILE", DESKTOP_LANDSCAPE: "KINETIC_DESKTOP" }),
    MODE_2_GLANCEABLE: Object.freeze({
      MOBILE_PORTRAIT_TOUCH: "GLANCEABLE_MOBILE",
      DESKTOP_LANDSCAPE: "GLANCEABLE_DESKTOP",
    }),
    MODE_3_DEEP_AUDIT: Object.freeze({
      MOBILE_PORTRAIT_TOUCH: "DEEP_AUDIT_MOBILE",
      DESKTOP_LANDSCAPE: "DEEP_AUDIT_DESKTOP",
    }),
  });

export function lookupRenderCell(mode: CognitiveMode, device: DeviceClassName): RenderCell {
  return RENDER_CELL_REGISTRY[mode][device];
}

const ACTIVE_SURFACES: Readonly<Record<RenderCell, readonly Surface[]>> = Object.freeze({
  KINETIC_MOBILE: ["VOICE"],
  KINETIC_DESKTOP: ["VOICE"],
  GLANCEABLE_MOBILE: ["VOICE", "TAP"],
  GLANCEABLE_DESKTOP: ["VOICE", "TAP"],
  DEEP_AUDIT_MOBILE: ["TAP"],
  DEEP_AUDIT_DESKTOP: ["DESKTOP_DIFF"],
});

export function activeSurfaces(cell: RenderCell): readonly Surface[] {
  return ACTIVE_SURFACES[cell];
}

/** Active surfaces of the cell that are also in `allowed`; empty means no approve control (Req 6.11, 6.12). */
export function approvalSurfaces(cell: RenderCell, allowed: readonly Surface[] | undefined): Surface[] {
  const permitted = allowed ?? [];
  return activeSurfaces(cell).filter((s) => permitted.includes(s));
}

export const STATUS_COLOURS = Object.freeze({
  green: "#2e7d32",
  amber: "#f9a825",
  red: "#c62828",
  grey: "#757575",
});

/** Colour for a derivation; null (SYSTEM_ERROR CSP) is grey (Req 6.10). */
export function derivationColour(derivation: Derivation | string | null | undefined): string {
  switch (derivation) {
    case "DIRECT_EXTRACTION":
      return STATUS_COLOURS.green;
    case "MULTI_HOP_INFERENCE":
    case "SPECULATIVE_EXTRAPOLATION":
      return STATUS_COLOURS.amber;
    case "CONFLICT_DETECTED":
      return STATUS_COLOURS.red;
    default:
      return STATUS_COLOURS.grey;
  }
}

/** Colour name used by the D-4 RenderPlan (Req 6.10): green, amber, red or grey. */
export function statusColour(derivation: Derivation | string | null | undefined): "green" | "amber" | "red" | "grey" {
  switch (derivation) {
    case "DIRECT_EXTRACTION":
      return "green";
    case "MULTI_HOP_INFERENCE":
    case "SPECULATIVE_EXTRAPOLATION":
      return "amber";
    case "CONFLICT_DETECTED":
      return "red";
    default:
      return "grey";
  }
}
