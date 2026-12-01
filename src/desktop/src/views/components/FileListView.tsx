import type { ViewAction } from "../types";
import type { ComponentProps } from "./shared";
import { ActionButton, Collapsed, Frame, prop } from "./shared";

interface FileRow {
  path: string;
  change: string;
  action?: ViewAction;
}

/** A list longer than this starts closed. */
export const FILES_SHOWN_OPEN = 10;

export function FileListView({ spec, onAction }: ComponentProps) {
  if (prop<boolean>(spec, "collapsed")) return <Collapsed spec={spec} />;
  const files = [...(prop<FileRow[]>(spec, "files") ?? [])];
  if (prop<boolean>(spec, "group_by_dir")) files.sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
  return (
    <Frame spec={spec} startOpen={files.length <= FILES_SHOWN_OPEN} count={files.length}>
      <ul>
        {files.map((f, i) => (
          <li key={`${i}:${f.path}`}>
            <code>{f.change}</code> {f.path}
            <ActionButton action={f.action} onAction={onAction} />
          </li>
        ))}
      </ul>
    </Frame>
  );
}
