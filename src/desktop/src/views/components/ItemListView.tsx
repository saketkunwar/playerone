import type { ViewAction } from "../types";
import type { ComponentProps } from "./shared";
import { ActionButton, Collapsed, Frame, prop, STATUS_COLOURS } from "./shared";

interface Item {
  text: string;
  status?: string;
  action?: ViewAction;
}

export function ItemListView({ spec, onAction }: ComponentProps) {
  if (prop<boolean>(spec, "collapsed")) return <Collapsed spec={spec} />;
  const items = prop<Item[]>(spec, "items") ?? [];
  return (
    <Frame spec={spec}>
      <ul>
        {items.map((it, i) => (
          <li key={i} style={{ color: STATUS_COLOURS[it.status ?? "none"] }}>
            {it.text}
            <ActionButton action={it.action} onAction={onAction} />
          </li>
        ))}
      </ul>
    </Frame>
  );
}
