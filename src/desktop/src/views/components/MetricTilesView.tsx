import type { ViewAction } from "../types";
import type { ComponentProps } from "./shared";
import { ActionButton, Collapsed, Frame, prop, STATUS_COLOURS } from "./shared";

interface Tile {
  label: string;
  value: string;
  unit?: string;
  status?: string;
  action?: ViewAction;
}

export function MetricTilesView({ spec, onAction }: ComponentProps) {
  if (prop<boolean>(spec, "collapsed")) return <Collapsed spec={spec} />;
  const tiles = prop<Tile[]>(spec, "tiles") ?? [];
  return (
    <Frame spec={spec}>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
        {tiles.map((t, i) => (
          <div key={`${i}:${t.label}`} style={{ border: `1px solid ${STATUS_COLOURS[t.status ?? "none"]}`, padding: 8 }}>
            <div>{t.label}</div>
            <strong>{t.value}</strong>
            {t.unit ? <span> {t.unit}</span> : null}
            <ActionButton action={t.action} onAction={onAction} />
          </div>
        ))}
      </div>
    </Frame>
  );
}
