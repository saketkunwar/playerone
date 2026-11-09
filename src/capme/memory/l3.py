"""L3 store: ``data/capme_l3.db`` (design component 17; Req 20.6, 20.9).

Holds the Continuity_Ledger, CSP history, HITL proposals, feedback events,
Policy_Evolution_Diffs, policy entries, staged policy changes, artifact versions,
question budget, reconciliation counters, the Wire_Protocol journal and processed ids,
calibration labels and interactions. Table definitions are in ``migrations/l3``.
"""

from __future__ import annotations

from capme.memory.sqlite import SqliteStore

L3_FILENAME = "capme_l3.db"


class L3Store(SqliteStore):
    migrations_name = "l3"
