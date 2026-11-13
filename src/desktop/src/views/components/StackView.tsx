import type { ComponentProps } from "./shared";
import { prop } from "./shared";

export function StackView({ spec, renderChild }: ComponentProps) {
  const gap = prop<number>(spec, "gap") ?? 8;
  return (
    <div data-view-kind={spec.kind} data-view-key={spec.key} style={{ display: "flex", flexDirection: "column", gap }}>
      {prop<string>(spec, "title") ? <h2>{prop<string>(spec, "title")}</h2> : null}
      {(spec.children ?? []).map((c) => renderChild?.(c))}
    </div>
  );
}

export function SectionView(props: ComponentProps) {
  return <StackView {...props} />;
}
