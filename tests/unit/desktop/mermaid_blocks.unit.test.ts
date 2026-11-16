import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { createElement } from "react";
import { hasMermaidBlock, MERMAID_LABEL, splitMermaidBlocks } from "../../../src/desktop/src/views/mermaid";
import { TextView } from "../../../src/desktop/src/views/components/TextView";
import { MarkdownText } from "../../../src/desktop/src/agent/SessionView";

describe("splitMermaidBlocks", () => {
  it("splits text around a mermaid fence", () => {
    expect(splitMermaidBlocks("a\n```mermaid\ngraph TD\n A-->B\n```\nb")).toEqual([
      { kind: "text", text: "a" },
      { kind: "mermaid", code: "graph TD\n A-->B" },
      { kind: "text", text: "b" },
    ]);
  });
  it("leaves other fences and unterminated mermaid fences as text", () => {
    expect(hasMermaidBlock("```js\n```mermaid\nx\n```")).toBe(false);
    expect(splitMermaidBlocks("```mermaid\nx")).toEqual([{ kind: "text", text: "```mermaid\nx" }]);
    expect(hasMermaidBlock("plain")).toBe(false);
  });
});

const spec = (author: string) => ({
  kind: "text",
  key: "t",
  props: { author, authorLabel: author, markdown: "hi\n```mermaid\ngraph TD\n A-->B\n```" },
});

describe("where diagrams render", () => {
  it("renders a labelled diagram for text View_Data authored by AGENT", () => {
    const html = renderToStaticMarkup(createElement(TextView, { spec: spec("AGENT") as never }));
    expect(html).toContain(MERMAID_LABEL);
    expect(html).toContain('data-testid="mermaid-diagram"');
  });
  it("shows MODEL text with a mermaid fence as code, no diagram", () => {
    const html = renderToStaticMarkup(createElement(TextView, { spec: spec("MODEL") as never }));
    expect(html).not.toContain(MERMAID_LABEL);
    expect(html).toContain("<pre>");
  });
  it("renders agent text in the timeline with a diagram, and tool output without", () => {
    const withDiagram = renderToStaticMarkup(createElement(MarkdownText, { text: "```mermaid\ngraph TD\n A-->B\n```" }));
    expect(withDiagram).toContain(MERMAID_LABEL);
    const without = renderToStaticMarkup(createElement(MarkdownText, { text: "```mermaid\ngraph TD\n A-->B\n```", diagrams: false }));
    expect(without).not.toContain(MERMAID_LABEL);
  });
});
