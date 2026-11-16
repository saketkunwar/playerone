/**
 * Agent-drawn Mermaid diagrams (Req 27.10, 14.7). Fenced `mermaid` blocks in agent text render
 * through a lazily loaded, pinned `mermaid` with `securityLevel: 'strict'` and `htmlLabels: false`,
 * under the label "Diagram drawn by the agent". A parse or render error shows the block as code.
 */
import { useEffect, useId, useState, type ReactElement, type ReactNode } from "react";

export const MERMAID_LABEL = "Diagram drawn by the agent";

export type TextSegment = { kind: "text"; text: string } | { kind: "mermaid"; code: string };

/** Splits agent text at fenced `mermaid` blocks. Other fenced blocks stay inside text segments. */
export function splitMermaidBlocks(source: string): TextSegment[] {
  const out: TextSegment[] = [];
  const lines = source.split("\n");
  let text: string[] = [];
  let code: string[] | null = null;
  let otherFence = false;
  const flush = () => {
    if (text.length > 0) out.push({ kind: "text", text: text.join("\n") });
    text = [];
  };
  for (const line of lines) {
    if (code !== null) {
      if (line.trimEnd() === "```") {
        out.push({ kind: "mermaid", code: code.join("\n") });
        code = null;
      } else code.push(line);
    } else if (otherFence) {
      text.push(line);
      if (line.trimEnd() === "```") otherFence = false;
    } else if (/^```\s*mermaid\s*$/i.test(line)) {
      flush();
      code = [];
    } else {
      if (line.startsWith("```")) otherFence = true;
      text.push(line);
    }
  }
  // An unterminated mermaid fence is not a block: keep it as text.
  if (code !== null) text.push("```mermaid", ...code);
  flush();
  return out;
}

export function hasMermaidBlock(source: string): boolean {
  return splitMermaidBlocks(source).some((s) => s.kind === "mermaid");
}

type MermaidApi = typeof import("mermaid").default;
let loaded: Promise<MermaidApi> | null = null;

function loadMermaid(): Promise<MermaidApi> {
  loaded ??= import("mermaid").then((m) => {
    m.default.initialize({
      startOnLoad: false,
      securityLevel: "strict",
      htmlLabels: false,
      flowchart: { htmlLabels: false },
    });
    return m.default;
  });
  return loaded;
}

type State = { phase: "loading" } | { phase: "ok"; svg: string } | { phase: "error" };

export function MermaidDiagram({ code }: { code: string }): ReactElement {
  const id = "mmd" + useId().replace(/[^a-zA-Z0-9]/g, "");
  const [state, setState] = useState<State>({ phase: "loading" });
  useEffect(() => {
    let live = true;
    setState({ phase: "loading" });
    loadMermaid()
      .then((m) => m.render(id, code))
      .then((r) => {
        if (live) setState({ phase: "ok", svg: r.svg });
      })
      .catch(() => {
        // mermaid leaves an error element behind in the body on a failed render.
        document.getElementById("d" + id)?.remove();
        if (live) setState({ phase: "error" });
      });
    return () => {
      live = false;
    };
  }, [code, id]);
  return (
    <figure data-testid="mermaid-diagram" data-state={state.phase} style={{ margin: "8px 0" }}>
      <figcaption>
        <small>{MERMAID_LABEL}</small>
      </figcaption>
      {state.phase === "ok" ? (
        <div data-testid="mermaid-svg" dangerouslySetInnerHTML={{ __html: state.svg }} />
      ) : (
        <pre data-testid="mermaid-code">{code}</pre>
      )}
    </figure>
  );
}

/** Renders agent text: `renderText` for ordinary segments, a labelled diagram for mermaid fences. */
export function renderWithMermaid(source: string, renderText: (text: string, i: number) => ReactNode): ReactNode[] {
  return splitMermaidBlocks(source).map((seg, i) =>
    seg.kind === "mermaid" ? <MermaidDiagram key={i} code={seg.code} /> : renderText(seg.text, i),
  );
}
