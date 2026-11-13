import type { ComponentProps } from "./shared";
import { Collapsed, Frame, prop, STATUS_COLOURS } from "./shared";

export function MetricView({ spec }: ComponentProps) {
  if (prop<boolean>(spec, "collapsed")) return <Collapsed spec={spec} />;
  const status = prop<string>(spec, "status") ?? "none";
  return (
    <Frame spec={spec}>
      <span style={{ fontSize: 28, color: STATUS_COLOURS[status] }}>{prop<string>(spec, "value")}</span>
      {prop<string>(spec, "unit") ? <span> {prop<string>(spec, "unit")}</span> : null}
    </Frame>
  );
}
