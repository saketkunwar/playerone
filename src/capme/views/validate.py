"""View_Spec validation (design A26; Req 26.4; Property A34).

``validate_view_spec`` is a total function: it returns a result and never raises.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple

from capme.views.registry import REGISTRY
from capme.views.spec import MAX_DEPTH, MAX_NODES, ViewNode, ViewSpec

log = logging.getLogger("capme.views")

TEMPLATE_DIR = Path(__file__).parent / "templates"
DEFAULT_TEMPLATE_ID = "session_summary"


class ValidationResult(NamedTuple):
    accepted: bool
    reason: str | None = None


def _shape_of(scope: Mapping[str, Any], name: str) -> str | None:
    entry = scope.get(name)
    if isinstance(entry, Mapping):
        shape = entry.get("shape")
    else:
        shape = getattr(entry, "shape", None)
    if shape is None:
        return None
    return str(getattr(shape, "value", shape))


def _check_node(node: ViewNode, scope: Mapping[str, Any]) -> str | None:
    kind = REGISTRY.get(node.kind)
    if kind is None or kind.internal:
        return f"unknown or internal kind {node.kind!r} at {node.key!r}"
    for name, value in node.props.items():
        spec = kind.props.get(name)
        if spec is None:
            return f"prop {name!r} not allowed on kind {node.kind!r}"
        if not spec.check(value):
            return f"prop {name!r} has an invalid value on {node.key!r}"
    if kind.container:
        if node.bind is not None:
            return f"container {node.key!r} must not have a bind"
        if node.alternatives:
            return f"container {node.key!r} must not have alternatives"
        return None
    if node.children:
        return f"data kind {node.key!r} must not have children"
    if node.bind is None:
        return f"data kind {node.key!r} needs a bind"
    shape = _shape_of(scope, node.bind)
    if shape is None:
        return f"bind {node.bind!r} is not in the catalog"
    if shape not in kind.accepts:
        return f"kind {node.kind!r} does not accept shape {shape!r}"
    for alt in node.alternatives:
        other = REGISTRY.get(alt)
        if other is None or other.internal or other.container or shape not in other.accepts:
            return f"alternative {alt!r} on {node.key!r} does not accept shape {shape!r}"
    return None


def _check_tree(spec: ViewSpec, scope: Mapping[str, Any]) -> str | None:
    seen: set[str] = set()
    count = 0
    stack: list[tuple[ViewNode, int]] = [(spec.root, 1)]
    while stack:
        node, depth = stack.pop()
        count += 1
        if depth > MAX_DEPTH:
            return f"depth exceeds {MAX_DEPTH}"
        if count > MAX_NODES:
            return f"more than {MAX_NODES} nodes"
        if node.key in seen:
            return f"duplicate key {node.key!r}"
        seen.add(node.key)
        reason = _check_node(node, scope)
        if reason is not None:
            return reason
        stack.extend((child, depth + 1) for child in node.children)
    return None


def validate_view_spec(document: Any, scope: Mapping[str, Any]) -> ValidationResult:
    """Return accepted or a reason. Never raises."""
    try:
        try:
            spec = ViewSpec.model_validate(document)
        except Exception as exc:  # parse failure, including recursion limits
            return ValidationResult(False, f"schema: {str(exc)[:300] or type(exc).__name__}")
        reason = _check_tree(spec, scope)
        if reason is not None:
            return ValidationResult(False, reason)
        return ValidationResult(True, None)
    except BaseException as exc:  # noqa: BLE001 - totality is the contract
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return ValidationResult(False, f"internal: {type(exc).__name__}")


def load_template(template_id: str) -> dict[str, Any] | None:
    """Load a shipped View_Template by id, or None when there is none."""
    if not template_id.replace("_", "").isalnum():
        return None
    path = TEMPLATE_DIR / f"{template_id}.json"
    if not path.is_file():
        return None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return loaded if isinstance(loaded, dict) else None


def spec_or_default(document: Any, scope: Mapping[str, Any]) -> tuple[ViewSpec, str | None]:
    """Return the validated spec, or the default View_Template and the logged reason."""
    result = validate_view_spec(document, scope)
    if result.accepted:
        return ViewSpec.model_validate(document), None
    reason = result.reason or "rejected"
    log.warning("view spec rejected, serving %s: %s", DEFAULT_TEMPLATE_ID, reason)
    default = load_template(DEFAULT_TEMPLATE_ID)
    return ViewSpec.model_validate(default), reason
