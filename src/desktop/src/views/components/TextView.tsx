import type { ReactNode } from "react";
import type { ComponentProps } from "./shared";
import { renderWithMermaid } from "../mermaid";
import { Collapsed, Frame, prop } from "./shared";

/**
 * Sanitised Markdown (Req 14.7): no raw HTML, no links, no images. Everything is rendered
 * as React text, so markup in the source is shown literally. Fenced code becomes <pre>.
 */
export function renderMarkdownBlocks(markdown: string): ReactNode[] {
  const out: ReactNode[] = [];
  const lines = markdown.split("\n");
  let para: string[] = [];
  let code: string[] | null = null;
  const flush = () => {
    if (para.length > 0) out.push(<p key={out.length}>{para.join("\n")}</p>);
    para = [];
  };
  for (const line of lines) {
    if (line.startsWith("```")) {
      if (code === null) {
        flush();
        code = [];
      } else {
        out.push(<pre key={out.length}>{code.join("\n")}</pre>);
        code = null;
      }
    } else if (code !== null) code.push(line);
    else if (line.trim() === "") flush();
    else para.push(line);
  }
  if (code !== null) out.push(<pre key={out.length}>{code.join("\n")}</pre>);
  flush();
  return out;
}

export function TextView({ spec }: ComponentProps) {
  if (prop<boolean>(spec, "collapsed")) return <Collapsed spec={spec} />;
  return (
    <Frame spec={spec}>
      <small data-author={prop<string>(spec, "author")}>{prop<string>(spec, "authorLabel")}</small>
      {prop<string>(spec, "author") === "AGENT"
        ? renderWithMermaid(prop<string>(spec, "markdown") ?? "", (t, i) => <div key={i}>{renderMarkdownBlocks(t)}</div>)
        : renderMarkdownBlocks(prop<string>(spec, "markdown") ?? "")}
    </Frame>
  );
}
