import type { TableColumn, ViewAction } from "../types";
import type { ComponentProps } from "./shared";
import { ActionButton, Collapsed, Frame, prop } from "./shared";

interface Row {
  cells: Record<string, string>;
  action?: ViewAction;
}

export function TableView({ spec, onAction }: ComponentProps) {
  if (prop<boolean>(spec, "collapsed")) return <Collapsed spec={spec} />;
  const columns = prop<TableColumn[]>(spec, "columns") ?? [];
  const rows = prop<Row[]>(spec, "rows") ?? [];
  return (
    <Frame spec={spec}>
      <table>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c.key}>{c.label}</th>
            ))}
            <th />
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {columns.map((c) => (
                <td key={c.key}>{r.cells[c.key]}</td>
              ))}
              <td>
                <ActionButton action={r.action} onAction={onAction} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Frame>
  );
}
