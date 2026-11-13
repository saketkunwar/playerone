import type { ViewAction } from "../types";
import type { ComponentProps } from "./shared";
import { ActionButton, Collapsed, Frame, prop } from "./shared";

interface Item {
  at: string;
  kind: string;
  text: string;
  action?: ViewAction;
}

export function TimelineView({ spec, onAction }: ComponentProps) {
  if (prop<boolean>(spec, "collapsed")) return <Collapsed spec={spec} />;
  const items = prop<Item[]>(spec, "items") ?? [];
  return (
    <Frame spec={spec}>
      <ol>
        {items.map((it, i) => (
          <li key={i}>
            <time>{it.at}</time> <em>{it.kind}</em> {it.text}
            <ActionButton action={it.action} onAction={onAction} />
          </li>
        ))}
      </ol>
    </Frame>
  );
}
