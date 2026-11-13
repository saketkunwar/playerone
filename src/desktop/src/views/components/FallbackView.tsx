import type { ComponentProps } from "./shared";
import { Collapsed, prop } from "./shared";
import { TableView } from "./TableView";

/** Generic table for an unknown kind or a shape the kind does not accept. */
export function FallbackView(props: ComponentProps) {
  if (prop<boolean>(props.spec, "collapsed")) return <Collapsed spec={props.spec} />;
  return <TableView {...props} />;
}
