import type { ComponentProps } from "./shared";
import { prop } from "./shared";

export function UnavailableView({ spec }: ComponentProps) {
  return (
    <section data-view-kind="unavailable" data-view-key={spec.key}>
      {prop<string>(spec, "title") ? <strong>{prop<string>(spec, "title")} </strong> : null}
      <span>Unavailable: {prop<string>(spec, "bind")}</span>
    </section>
  );
}
