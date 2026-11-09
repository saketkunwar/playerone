"""L4 store: ``data/capme_l4.db`` (design component 17; Req 20.7, 20.9).

Holds bi-temporal ProvenanceSpans, open conflicts, sources and FTS5 segments, salience
priors and evidence, Jev decision telemetry and the risk cache. Table definitions are
in ``migrations/l4``.
"""

from __future__ import annotations

from capme.memory.sqlite import SqliteStore

L4_FILENAME = "capme_l4.db"


class L4Store(SqliteStore):
    migrations_name = "l4"
