"""The agent services the narrative engine uses: the project's source store and ``csp_history``."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID

from capme.agent.presenter_run import store_released_csp
from capme.csp.models import CSP

log = logging.getLogger("capme.views")

#: ``csp_history.session_id`` of a report CSP is ``report:<project id>``. There is no agent session.
REPORT_SESSION_PREFIX = "report:"


class StackNarrativeEnv:
    """Reads the agent stack at request time: it exists only once the lifespan has started it."""

    def __init__(self, get_stack: Callable[[], Any]) -> None:
        self._get_stack = get_stack

    async def store_for(self, project_id: str) -> Any | None:
        stack = self._get_stack()
        if stack is None:
            return None
        try:
            project = await stack.projects.get(UUID(project_id))
            return stack.sources_for(project)
        except Exception:
            log.exception("could not open the source store of project %s", project_id)
            return None

    async def save(self, csp: CSP, project_id: str) -> None:
        stack = self._get_stack()
        if stack is None:
            raise RuntimeError("the agent stack is not running")
        await store_released_csp(stack.l3)(csp, f"{REPORT_SESSION_PREFIX}{project_id}", "DEEP_AUDIT_DESKTOP")
