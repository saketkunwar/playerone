"""View_Spec, View_Data and View_Document models (design A26; Req 26.1, 26.2).

A View_Spec carries no data value other than titles and labels. Data lives in View_Data,
which the Data_Catalog computes from stored records.
"""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from capme.csp.models import Id, UtcInstant

SCHEMA_VERSION = "1"
MAX_DEPTH = 8
MAX_NODES = 200
MAX_POINTS = 500
MAX_ROWS = 200
MAX_GRAPH_NODES = 100
MAX_GRAPH_EDGES = 300


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ViewDataShape(StrEnum):
    SCALAR = "scalar"
    METRICS = "metrics"
    SERIES = "series"
    TABLE = "table"
    LIST = "list"
    TIMELINE = "timeline"
    FILE_CHANGES = "file_changes"
    GRAPH = "graph"
    TEXT = "text"


class Density(StrEnum):
    COMPACT = "compact"
    FULL = "full"


Status = Literal["ok", "warn", "fail", "stale", "none"]


class ViewNode(_Model):
    kind: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
    key: Id
    title: Annotated[str, StringConstraints(max_length=80)] | None = None
    bind: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+){1,3}$")] | None = None
    density: Density = Density.FULL
    props: dict[str, str | int | bool] = {}
    alternatives: list[str] = []
    children: list[ViewNode] = []


class ViewSpec(_Model):
    schema_version: Literal["1"]
    template_id: Id
    root: ViewNode


class ViewRef(_Model):
    kind: Literal["TURN", "SPAN", "WORK_DIFF", "CHECK_RUN", "LEDGER", "CSP"]
    id: str


class ScalarValue(_Model):
    value: float | int | str
    unit: str | None = None
    status: Status | None = None


class MetricTile(_Model):
    label: str
    value: float | int | str
    unit: str | None = None
    status: Status | None = None
    ref: ViewRef | None = None


class MetricsValue(_Model):
    tiles: list[MetricTile]


class SeriesPoint(_Model):
    x: str | float | int
    y: float | int
    ref: ViewRef | None = None


class SeriesValue(_Model):
    x_kind: Literal["time", "category"]
    unit: str | None = None
    points: list[SeriesPoint]


class TableColumn(_Model):
    key: str
    label: str
    type: Literal["text", "number", "time", "status"]


class TableRow(_Model):
    cells: dict[str, str | float | int | bool | None]
    ref: ViewRef | None = None


class TableValue(_Model):
    columns: list[TableColumn]
    rows: list[TableRow]


class ListItem(_Model):
    text: str
    status: Status | None = None
    ref: ViewRef | None = None


class ListValue(_Model):
    items: list[ListItem]


class TimelineItem(_Model):
    at: str
    kind: str
    text: str
    ref: ViewRef | None = None


class TimelineValue(_Model):
    items: list[TimelineItem]


class FileChange(_Model):
    path: str
    change: Literal["ADDED", "MODIFIED", "DELETED", "RENAMED"]
    before_sha256: str | None = None
    after_sha256: str | None = None
    ref: ViewRef | None = None


class FileChangesValue(_Model):
    files: list[FileChange]


class GraphNode(_Model):
    id: str
    label: str
    status: Status | None = None
    ref: ViewRef | None = None


class GraphEdge(_Model):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    from_: str = Field(alias="from")
    to: str
    label: str | None = None


class GraphValue(_Model):
    nodes: list[GraphNode]
    edges: list[GraphEdge]


class TextValue(_Model):
    markdown: str
    author: Literal["AGENT", "MODEL", "CAPME"]


ViewValue = (
    ScalarValue
    | MetricsValue
    | SeriesValue
    | TableValue
    | ListValue
    | TimelineValue
    | FileChangesValue
    | GraphValue
    | TextValue
)

_VALUE_TYPES: dict[ViewDataShape, type[BaseModel]] = {
    ViewDataShape.SCALAR: ScalarValue,
    ViewDataShape.METRICS: MetricsValue,
    ViewDataShape.SERIES: SeriesValue,
    ViewDataShape.TABLE: TableValue,
    ViewDataShape.LIST: ListValue,
    ViewDataShape.TIMELINE: TimelineValue,
    ViewDataShape.FILE_CHANGES: FileChangesValue,
    ViewDataShape.GRAPH: GraphValue,
    ViewDataShape.TEXT: TextValue,
}


class ViewData(_Model):
    # The union is resolved by ``shape``, not by trying members in order.
    shape: ViewDataShape
    truncated: bool = False
    value: ViewValue

    @model_validator(mode="before")
    @classmethod
    def _parse_value_by_shape(cls, raw: Any) -> Any:
        if isinstance(raw, dict) and isinstance(raw.get("value"), dict):
            try:
                model = _VALUE_TYPES[ViewDataShape(str(raw.get("shape")))]
            except ValueError:
                return raw
            return {**raw, "value": model.model_validate(raw["value"])}
        return raw

    @model_validator(mode="after")
    def _value_matches_shape(self) -> ViewData:
        if not isinstance(self.value, _VALUE_TYPES[self.shape]):
            raise ValueError(f"value does not have shape {self.shape.value}")
        return self


class ViewDocument(_Model):
    spec: ViewSpec
    data: dict[str, ViewData | None]
    data_sha256: str
    computed_at: UtcInstant


def canonical_data_sha256(data: dict[str, ViewData | None]) -> str:
    """SHA-256 of the canonical JSON of ``data``."""
    plain = {k: (None if v is None else v.model_dump(mode="json")) for k, v in data.items()}
    text = json.dumps(plain, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def export_schemas(directory: Path) -> list[Path]:
    """Write the JSON Schema of the view models so the TypeScript types are generated."""
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    models: dict[str, type[BaseModel]] = {"view_spec": ViewSpec, "view_document": ViewDocument}
    for name, model in models.items():
        path = directory / f"{name}.schema.json"
        schema: Any = model.model_json_schema()
        path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        written.append(path)
    return written
