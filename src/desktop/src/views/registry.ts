// Client Component_Registry (mirrors src/capme/views/registry.py, component_registry.json).
import type { ViewShape } from "./types";

export interface ClientKind {
  container: boolean;
  accepts: readonly ViewShape[];
  layoutProps: readonly string[];
}

const ALL: readonly ViewShape[] = [
  "scalar", "metrics", "series", "table", "list", "timeline", "file_changes", "graph", "text",
];

export const COMPONENT_REGISTRY: Readonly<Record<string, ClientKind>> = {
  stack: { container: true, accepts: [], layoutProps: ["gap"] },
  section: { container: true, accepts: [], layoutProps: ["gap"] },
  grid: { container: true, accepts: [], layoutProps: ["columns"] },
  metric: { container: false, accepts: ["scalar"], layoutProps: [] },
  metric_tiles: { container: false, accepts: ["metrics"], layoutProps: ["max_tiles"] },
  table: { container: false, accepts: ["table"], layoutProps: ["max_rows", "sort_key"] },
  file_list: { container: false, accepts: ["file_changes"], layoutProps: ["group_by_dir"] },
  timeline: { container: false, accepts: ["timeline"], layoutProps: ["max_items"] },
  bar_chart: { container: false, accepts: ["series"], layoutProps: ["horizontal"] },
  line_chart: { container: false, accepts: ["series"], layoutProps: [] },
  sparkline: { container: false, accepts: ["series"], layoutProps: [] },
  graph: { container: false, accepts: ["graph"], layoutProps: ["direction"] },
  text: { container: false, accepts: ["text"], layoutProps: [] },
  item_list: { container: false, accepts: ["list"], layoutProps: [] },
  fallback: { container: false, accepts: ALL, layoutProps: [] },
};
