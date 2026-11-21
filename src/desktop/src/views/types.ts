// View_Spec, View_Data and View_Document types (design A26), mirroring the backend pydantic models.
export type ViewStatus = "ok" | "warn" | "fail" | "stale" | "none";
export type ViewDensity = "compact" | "full";
export type ViewRefKind = "TURN" | "SPAN" | "WORK_DIFF" | "CHECK_RUN" | "LEDGER" | "CSP";

export interface ViewRef {
  kind: ViewRefKind;
  id: string;
}

export interface ViewNode {
  kind: string;
  key: string;
  title?: string | null;
  bind?: string | null;
  density?: ViewDensity;
  props?: Record<string, string | number | boolean>;
  alternatives?: string[];
  children?: ViewNode[];
}

export interface ViewSpec {
  schema_version: "1";
  template_id: string;
  root: ViewNode;
}

export interface TableColumn {
  key: string;
  label: string;
  type: "text" | "number" | "time" | "status";
}

export type ViewData =
  | { shape: "scalar"; truncated?: boolean; value: { value: number | string; unit?: string; status?: ViewStatus } }
  | {
      shape: "metrics";
      truncated?: boolean;
      value: { tiles: { label: string; value: number | string; unit?: string; status?: ViewStatus; ref?: ViewRef }[] };
    }
  | {
      shape: "series";
      truncated?: boolean;
      value: { x_kind: "time" | "category"; unit?: string; points: { x: number | string; y: number; ref?: ViewRef }[] };
    }
  | {
      shape: "table";
      truncated?: boolean;
      value: { columns: TableColumn[]; rows: { cells: Record<string, number | string | null>; ref?: ViewRef }[] };
    }
  | { shape: "list"; truncated?: boolean; value: { items: { text: string; status?: ViewStatus; ref?: ViewRef }[] } }
  | {
      shape: "timeline";
      truncated?: boolean;
      value: { items: { at: string; kind: string; text: string; ref?: ViewRef }[] };
    }
  | {
      shape: "file_changes";
      truncated?: boolean;
      value: {
        files: {
          path: string;
          change: "ADDED" | "MODIFIED" | "DELETED" | "RENAMED";
          before_sha256?: string;
          after_sha256?: string;
          ref?: ViewRef;
        }[];
      };
    }
  | {
      shape: "graph";
      truncated?: boolean;
      value: {
        nodes: { id: string; label: string; status?: ViewStatus; ref?: ViewRef }[];
        edges: { from: string; to: string; label?: string }[];
      };
    }
  | { shape: "text"; truncated?: boolean; value: { markdown: string; author: "AGENT" | "MODEL" | "CAPME" } };

export type ViewShape = ViewData["shape"];

export interface ViewDocument {
  spec: ViewSpec;
  data: Record<string, ViewData | null>;
  data_sha256: string;
  computed_at: string;
}

export type ViewCell = "GLANCEABLE_DESKTOP" | "DEEP_AUDIT_DESKTOP";

export interface ViewSettings {
  tz: string;
}

export type ViewActionKind = "OPEN_TURN" | "OPEN_SPAN" | "OPEN_DIFF" | "RUN_CHECK" | "OPEN_LEDGER" | "OPEN_CLAIM";

export interface ViewAction {
  kind: ViewActionKind;
  ref: string;
}

/** Same shape as the engine D-4 ComponentSpec, with optional children for containers. */
export interface ViewComponentSpec {
  kind: string;
  key: string;
  props: Record<string, unknown>;
  children?: ViewComponentSpec[];
}

export interface ViewPlan {
  cell: ViewCell;
  template_id: string;
  components: ViewComponentSpec[];
}
