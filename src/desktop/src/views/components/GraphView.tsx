import { GRAPH_NODE_SIZE, layoutGraph } from "../graph/layout";
import type { ComponentProps } from "./shared";
import { Collapsed, Frame, prop, STATUS_COLOURS } from "./shared";

interface GNode {
  id: string;
  label: string;
  status?: string;
}
interface GEdge {
  from: string;
  to: string;
  label?: string;
}

export function GraphView({ spec }: ComponentProps) {
  if (prop<boolean>(spec, "collapsed")) return <Collapsed spec={spec} />;
  const layout = layoutGraph(
    prop<GNode[]>(spec, "nodes") ?? [],
    prop<GEdge[]>(spec, "edges") ?? [],
    prop<string>(spec, "direction") === "TB" ? "TB" : "LR",
  );
  return (
    <Frame spec={spec}>
      <svg role="img" aria-label={prop<string>(spec, "title") ?? "graph"} width={layout.width} height={layout.height}>
        {layout.edges.map((e, i) => (
          <line key={i} x1={e.x1} y1={e.y1} x2={e.x2} y2={e.y2} stroke="#757575" />
        ))}
        {layout.nodes.map((n) => (
          <g key={n.id}>
            <rect
              x={n.x}
              y={n.y}
              width={GRAPH_NODE_SIZE.width}
              height={GRAPH_NODE_SIZE.height}
              fill="#fff"
              stroke={STATUS_COLOURS[n.status ?? "none"]}
            />
            <text x={n.x + 6} y={n.y + 20} fontSize={12}>
              {n.label}
            </text>
          </g>
        ))}
      </svg>
    </Frame>
  );
}
