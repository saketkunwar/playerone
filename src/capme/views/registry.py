"""Component_Registry (design A26; Req 26.3).

One registry for both sides: exported as ``component_registry.json`` into the desktop build.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

PropType = Literal["int", "bool", "str"]


@dataclass(frozen=True)
class PropSpec:
    type: PropType
    min: int | None = None
    max: int | None = None
    choices: tuple[str, ...] | None = None

    def check(self, value: object) -> bool:
        if self.type == "bool":
            return isinstance(value, bool)
        if self.type == "int":
            if isinstance(value, bool) or not isinstance(value, int):
                return False
            return (self.min is None or value >= self.min) and (self.max is None or value <= self.max)
        if not isinstance(value, str):
            return False
        return self.choices is None or value in self.choices


@dataclass(frozen=True)
class ComponentKind:
    kind: str
    accepts: tuple[str, ...] = ()  # View_Data shapes; empty for containers
    container: bool = False
    props: dict[str, PropSpec] = field(default_factory=dict)
    internal: bool = False  # not allowed in a View_Spec


_GAP = {"gap": PropSpec("int", 0, 64)}

REGISTRY: dict[str, ComponentKind] = {
    k.kind: k
    for k in (
        ComponentKind("stack", container=True, props=_GAP),
        ComponentKind("section", container=True, props=_GAP),
        ComponentKind("grid", container=True, props={"columns": PropSpec("int", 1, 4)}),
        ComponentKind("metric", ("scalar",)),
        ComponentKind("metric_tiles", ("metrics",), props={"max_tiles": PropSpec("int", 1, 12)}),
        ComponentKind(
            "table",
            ("table",),
            props={"max_rows": PropSpec("int", 1, 200), "sort_key": PropSpec("str")},
        ),
        ComponentKind("file_list", ("file_changes",), props={"group_by_dir": PropSpec("bool")}),
        ComponentKind("timeline", ("timeline",), props={"max_items": PropSpec("int", 1, 200)}),
        ComponentKind("bar_chart", ("series",), props={"horizontal": PropSpec("bool")}),
        ComponentKind("line_chart", ("series",)),
        ComponentKind("sparkline", ("series",)),
        ComponentKind("graph", ("graph",), props={"direction": PropSpec("str", choices=("LR", "TB"))}),
        ComponentKind("text", ("text",)),
        ComponentKind("item_list", ("list",)),
        ComponentKind(
            "fallback",
            (
                "scalar", "metrics", "series", "table", "list",
                "timeline", "file_changes", "graph", "text",
            ),
            internal=True,
        ),
    )
}


def registry_document() -> dict[str, Any]:
    kinds: dict[str, Any] = {}
    for name, k in REGISTRY.items():
        kinds[name] = {
            "accepts": list(k.accepts),
            "container": k.container,
            "internal": k.internal,
            "props": {
                p: {
                    key: value
                    for key, value in (
                        ("type", s.type),
                        ("min", s.min),
                        ("max", s.max),
                        ("choices", list(s.choices) if s.choices else None),
                    )
                    if value is not None
                }
                for p, s in k.props.items()
            },
        }
    return {"version": "1", "kinds": kinds}


def export_registry(path: Path) -> Path:
    """Write ``component_registry.json`` for the desktop build."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(registry_document(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path
