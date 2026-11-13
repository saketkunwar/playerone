import type { ComponentProps } from "./shared";
import { prop } from "./shared";

export function GridView({ spec, renderChild }: ComponentProps) {
  const columns = prop<number>(spec, "columns") ?? 2;
  return (
    <div
      data-view-kind="grid"
      data-view-key={spec.key}
      style={{ display: "grid", gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`, gap: 8 }}
    >
      {(spec.children ?? []).map((c) => renderChild?.(c))}
    </div>
  );
}
