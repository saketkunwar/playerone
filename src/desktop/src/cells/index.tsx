import type { ReactElement } from "react";
import type { RenderPlan } from "../compiler/compile";
import { DeepAuditDesktop } from "./DeepAuditDesktop";
import { GlanceableDesktop } from "./GlanceableDesktop";

export { DeepAuditDesktop, GlanceableDesktop };

/** Render the plan's cell, or nothing for cells without desktop visual components. */
export function RenderCellView({ plan, speaking = false }: { plan: RenderPlan; speaking?: boolean }): ReactElement | null {
  if (plan.cell === "GLANCEABLE_DESKTOP") return <GlanceableDesktop plan={plan} speaking={speaking} />;
  if (plan.cell === "DEEP_AUDIT_DESKTOP") return <DeepAuditDesktop plan={plan} />;
  return null;
}
