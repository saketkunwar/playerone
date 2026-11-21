// View_Compiler (design A26): pure (ViewDocument, Render_Cell, settings) -> ViewPlan.
// Every value in a data-bound component comes from its binding through format.ts.
import { formatNumber, formatTime } from "./format";
import { COMPONENT_REGISTRY } from "./registry";
import type {
  TableColumn,
  ViewAction,
  ViewCell,
  ViewComponentSpec,
  ViewData,
  ViewDocument,
  ViewNode,
  ViewPlan,
  ViewRef,
  ViewSettings,
} from "./types";

const AUTHOR_LABELS = {
  AGENT: "Agent says (unverified)",
  MODEL: "Model says (unverified)",
  CAPME: "CAPME",
} as const;

const REF_ACTIONS: Partial<Record<ViewRef["kind"], ViewAction["kind"]>> = {
  TURN: "OPEN_TURN",
  SPAN: "OPEN_SPAN",
  WORK_DIFF: "OPEN_DIFF",
  CHECK_RUN: "RUN_CHECK",
  LEDGER: "OPEN_LEDGER",
  CSP: "OPEN_CLAIM",
};

/** Only these actions exist (design A26 and A28). None approves, declines or pins. */
export function actionFor(ref: ViewRef | undefined): ViewAction | undefined {
  if (!ref) return undefined;
  const kind = REF_ACTIONS[ref.kind];
  return kind ? { kind, ref: ref.id } : undefined;
}

function compact<T extends Record<string, unknown>>(o: T): T {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(o)) if (v !== undefined && v !== null) out[k] = v;
  return out as T;
}

const text = (v: number | string): string => (typeof v === "number" ? formatNumber(v) : v);

function cellText(v: number | string | null | undefined, type: TableColumn["type"], tz: string): string {
  if (v === null || v === undefined) return "";
  if (type === "number" && typeof v === "number") return formatNumber(v);
  if (type === "time" && typeof v === "string") return formatTime(v, tz);
  return String(v);
}

function itemCount(data: ViewData): number {
  switch (data.shape) {
    case "scalar":
    case "text":
      return 1;
    case "metrics":
      return data.value.tiles.length;
    case "series":
      return data.value.points.length;
    case "table":
      return data.value.rows.length;
    case "list":
    case "timeline":
      return data.value.items.length;
    case "file_changes":
      return data.value.files.length;
    case "graph":
      return data.value.nodes.length;
  }
}

function limit<T>(items: readonly T[], max: unknown): T[] {
  return typeof max === "number" && max >= 0 ? items.slice(0, max) : [...items];
}

function layoutProps(node: ViewNode, allowed: readonly string[]): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const k of allowed) {
    const v = node.props?.[k];
    if (v !== undefined) out[k] = v;
  }
  return out;
}

/** Props of a registered data kind, built only from the bound data. */
function dataProps(node: ViewNode, data: ViewData, tz: string): Record<string, unknown> {
  const layout = layoutProps(node, COMPONENT_REGISTRY[node.kind]?.layoutProps ?? []);
  const truncated = data.truncated ? true : undefined;
  switch (data.shape) {
    case "scalar":
      return compact({
        ...layout,
        value: text(data.value.value),
        unit: data.value.unit,
        status: data.value.status,
        truncated,
      });
    case "metrics":
      return compact({
        ...layout,
        tiles: limit(data.value.tiles, layout.max_tiles).map((t) =>
          compact({ label: t.label, value: text(t.value), unit: t.unit, status: t.status, action: actionFor(t.ref) }),
        ),
        truncated,
      });
    case "series":
      return compact({
        ...layout,
        xKind: data.value.x_kind,
        unit: data.value.unit,
        points: data.value.points.map((p) =>
          compact({
            x: data.value.x_kind === "time" ? formatTime(String(p.x), tz) : String(p.x),
            y: p.y,
            yLabel: formatNumber(p.y),
            action: actionFor(p.ref),
          }),
        ),
        truncated,
      });
    case "table": {
      const cols = data.value.columns;
      return compact({
        ...layout,
        columns: cols.map((c) => ({ key: c.key, label: c.label, type: c.type })),
        rows: limit(data.value.rows, layout.max_rows).map((r) =>
          compact({
            cells: Object.fromEntries(cols.map((c) => [c.key, cellText(r.cells[c.key], c.type, tz)])),
            action: actionFor(r.ref),
          }),
        ),
        truncated,
      });
    }
    case "list":
      return compact({
        ...layout,
        items: data.value.items.map((i) => compact({ text: i.text, status: i.status, action: actionFor(i.ref) })),
        truncated,
      });
    case "timeline":
      return compact({
        ...layout,
        items: limit(data.value.items, layout.max_items).map((i) =>
          compact({ at: formatTime(i.at, tz), kind: i.kind, text: i.text, action: actionFor(i.ref) }),
        ),
        truncated,
      });
    case "file_changes":
      return compact({
        ...layout,
        files: data.value.files.map((f) =>
          compact({
            path: f.path,
            change: f.change,
            before: f.before_sha256,
            after: f.after_sha256,
            action: actionFor(f.ref),
          }),
        ),
        truncated,
      });
    case "graph":
      return compact({
        ...layout,
        nodes: data.value.nodes.map((n) =>
          compact({ id: n.id, label: n.label, status: n.status, action: actionFor(n.ref) }),
        ),
        edges: data.value.edges.map((e) => compact({ from: e.from, to: e.to, label: e.label })),
        truncated,
      });
    case "text":
      return compact({
        markdown: data.value.markdown,
        author: data.value.author,
        authorLabel: AUTHOR_LABELS[data.value.author],
        truncated,
      });
  }
}

/** Generic table for the fallback component: every shape reduces to columns and rows of text. */
function fallbackProps(data: ViewData, tz: string): Record<string, unknown> {
  const kv = (rows: [string, string][]) => ({
    columns: [
      { key: "name", label: "Name", type: "text" },
      { key: "value", label: "Value", type: "text" },
    ],
    rows: rows.map(([name, value]) => ({ cells: { name, value } })),
  });
  switch (data.shape) {
    case "table":
      return {
        columns: data.value.columns.map((c) => ({ key: c.key, label: c.label, type: c.type })),
        rows: data.value.rows.map((r) => ({
          cells: Object.fromEntries(data.value.columns.map((c) => [c.key, cellText(r.cells[c.key], c.type, tz)])),
        })),
      };
    case "scalar":
      return kv([[data.value.unit ?? "value", text(data.value.value)]]);
    case "metrics":
      return kv(data.value.tiles.map((t) => [t.label, text(t.value)]));
    case "series":
      return kv(data.value.points.map((p) => [String(p.x), formatNumber(p.y)]));
    case "list":
      return kv(data.value.items.map((i) => [i.status ?? "", i.text]));
    case "timeline":
      return kv(data.value.items.map((i) => [formatTime(i.at, tz), i.text]));
    case "file_changes":
      return kv(data.value.files.map((f) => [f.change, f.path]));
    case "graph":
      return kv([
        ...data.value.nodes.map((n): [string, string] => ["node", n.label]),
        ...data.value.edges.map((e): [string, string] => ["edge", `${e.from} -> ${e.to}`]),
      ]);
    case "text":
      return kv([[data.value.author, data.value.markdown]]);
  }
}

function compileNode(node: ViewNode, doc: ViewDocument, cell: ViewCell, tz: string): ViewComponentSpec {
  const entry = COMPONENT_REGISTRY[node.kind];
  const title = node.title ?? undefined;
  const children = node.children ?? [];

  if (entry?.container || (!node.bind && children.length > 0)) {
    return {
      kind: entry?.container ? node.kind : "stack",
      key: node.key,
      props: compact({ title, ...layoutProps(node, entry?.layoutProps ?? []) }),
      children: children.map((c) => compileNode(c, doc, cell, tz)),
    };
  }

  const bind = node.bind ?? "";
  const data = bind ? doc.data[bind] : undefined;
  if (!data) {
    return { kind: "unavailable", key: node.key, props: compact({ title, bind }) };
  }

  const known = entry !== undefined && node.kind !== "fallback" && entry.accepts.includes(data.shape);
  const kind = known ? node.kind : "fallback";

  if (cell === "GLANCEABLE_DESKTOP" && (node.density ?? "full") === "full") {
    return {
      kind,
      key: node.key,
      props: { collapsed: true, title: title ?? node.kind, count: itemCount(data) },
    };
  }
  return {
    kind,
    key: node.key,
    props: known
      ? compact({ title, ...dataProps(node, data, tz) })
      : compact({ title, bind, shape: data.shape, ...fallbackProps(data, tz) }),
  };
}

export function compileView(doc: ViewDocument, cell: ViewCell, settings: ViewSettings): ViewPlan {
  return {
    cell,
    template_id: doc.spec.template_id,
    components: [compileNode(doc.spec.root, doc, cell, settings.tz)],
  };
}
