"""``glance_select``: Graph_Pruner steps 1 to 3, without bridging (design component 7, Req 7.1 to 7.5).

The KineticRenderer uses it to choose which nodes to describe aloud. The TypeScript Graph_Pruner
is the reference for the full algorithm; this is the retention, cap and ordering part only.
"""

from __future__ import annotations

from capme.csp.models import NodeStatus, TopologyNode, VisualTopology
from capme.csp.models import EpistemicDerivation as Derivation

CRITICALITY_RETAIN = 0.75  # Req 7.1
_RETAINED_STATUSES = frozenset({NodeStatus.CRITICAL, NodeStatus.CONFLICT, NodeStatus.WARNING})


def is_conflict(node: TopologyNode) -> bool:
    return node.status is NodeStatus.CONFLICT or node.epistemic_type is Derivation.CONFLICT_DETECTED


def _by_weight_then_id(node: TopologyNode) -> tuple[float, str]:
    return (-node.criticality_weight, node.id)


def node_order(node: TopologyNode) -> tuple[int, float, str]:
    """CONFLICT nodes first, then descending ``criticality_weight``, then ascending ``id``."""
    return (0 if is_conflict(node) else 1, -node.criticality_weight, node.id)


def glance_select(topology: VisualTopology, k: int = 3) -> list[TopologyNode]:
    """The kept nodes of ``topology`` for a cap of ``k``, in ``node_order``."""
    nodes = topology.nodes
    retained = [
        n
        for n in nodes
        if n.status in _RETAINED_STATUSES
        or n.epistemic_type is Derivation.CONFLICT_DETECTED
        or n.criticality_weight >= CRITICALITY_RETAIN
    ]
    if not retained:  # Req 7.5
        return sorted(nodes, key=_by_weight_then_id)[:1]
    conflicts = [n for n in retained if is_conflict(n)]
    if len(conflicts) >= k:  # Req 7.4: every CONFLICT node and no other
        kept = conflicts
    elif len(retained) <= k:
        kept = retained
    else:  # Req 7.3
        others = sorted((n for n in retained if not is_conflict(n)), key=_by_weight_then_id)
        kept = [*conflicts, *others[: k - len(conflicts)]]
    return sorted(kept, key=node_order)
