"""REST handlers (design component 3, "REST endpoints"; Req 23.1).

Every route here sits behind ``BearerAuthMiddleware`` (wrapped in ``capme.app``). This task
provides ``GET /api/status`` only. The other endpoints in the design table (ledger, calibration,
policy, interactions, sources, SmallWebRTC signalling) belong to the tasks that own those
features; they add routers to the app the same way.

The classifier-readiness and audio-session fields of ``/api/status`` (Req 21.12, 21.14) are
not reported yet: the Jev_Classifier and the audio adapter do not exist at this point.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from capme.bridge.envelope import PROTOCOL_VERSION
from capme.bridge.server import CapmeBridge
from capme.csp.validator import SUPPORTED_CSP_VERSION


class StatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    protocol_version: int
    csp_version: str
    active_sessions: int
    connected_clients: int


def build_rest_router(bridge: CapmeBridge) -> APIRouter:
    router = APIRouter(prefix="/api")

    @router.get("/status", response_model=StatusResponse)
    async def status() -> StatusResponse:
        return StatusResponse(
            protocol_version=PROTOCOL_VERSION,
            csp_version=SUPPORTED_CSP_VERSION,
            active_sessions=len(bridge.sessions.session_ids()) if bridge.sessions else 0,
            connected_clients=len(bridge.connections()),
        )

    return router
