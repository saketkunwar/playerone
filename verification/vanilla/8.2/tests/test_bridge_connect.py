"""CAPME_Bridge connect defaults and ClientConnection (design component 3)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from capme.bridge.events import ActivityState, CognitiveMode, DeviceClass
from capme.bridge.journal import Journal
from capme.bridge.server import CapmeBridge, ClientConnection, WebSocketLike

from helpers import FakeWS, Clock

# --- defaults by client type -----------------------------------------------------------------


async def test_desktop_connect_defaults(connect: Callable[..., Any]) -> None:
    conn, _ = await connect("desktop")
    assert conn.client_type == "desktop"
    assert conn.cognitive_mode is CognitiveMode.MODE_3_DEEP_AUDIT
    assert conn.device_class is DeviceClass.DESKTOP_LANDSCAPE
    assert conn.manual_override is False
    assert conn.activity_state is ActivityState.UNKNOWN


async def test_android_connect_defaults(connect: Callable[..., Any]) -> None:
    conn, _ = await connect("android")
    assert conn.client_type == "android"
    assert conn.cognitive_mode is CognitiveMode.MODE_2_GLANCEABLE
    assert conn.device_class is DeviceClass.MOBILE_PORTRAIT_TOUCH
    assert conn.manual_override is False
    assert conn.activity_state is ActivityState.UNKNOWN


@pytest.mark.parametrize("client_type", ["desktop", "android"])
async def test_connect_keeps_client_id_and_socket(
    connect: Callable[..., Any], client_type: str
) -> None:
    client_id = uuid4()
    ws = FakeWS()
    conn, _ = await connect(client_type, client_id, ws)
    assert conn.client_id == client_id
    assert conn.ws is ws


@pytest.mark.parametrize("client_type", ["desktop", "android"])
async def test_connect_assigns_a_session_id(connect: Callable[..., Any], client_type: str) -> None:
    conn, _ = await connect(client_type)
    assert isinstance(conn.session_id, UUID)
    assert conn.session_id.version == 4


async def test_each_connect_gets_its_own_session(connect: Callable[..., Any]) -> None:
    a, _ = await connect("desktop")
    b, _ = await connect("android")
    assert a.session_id != b.session_id


async def test_reconnect_gets_a_new_session_for_same_client(connect: Callable[..., Any]) -> None:
    client_id = uuid4()
    first, _ = await connect("desktop", client_id)
    second, _ = await connect("desktop", client_id)
    assert first.session_id != second.session_id


async def test_reconnect_replaces_the_registered_connection(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    client_id = uuid4()
    await connect("desktop", client_id)
    new_ws = FakeWS()
    await connect("desktop", client_id, new_ws)
    assert bridge._connections[client_id].ws is new_ws
    assert len(bridge._connections) == 1


async def test_two_clients_are_registered_separately(
    bridge: CapmeBridge, connect: Callable[..., Any]
) -> None:
    a, _ = await connect("desktop")
    b, _ = await connect("android")
    assert set(bridge._connections) == {a.client_id, b.client_id}


async def test_fresh_client_receives_no_frames(connect: Callable[..., Any]) -> None:
    _, ws = await connect("desktop")
    assert ws.sent == []


@pytest.mark.parametrize("client_type", ["ios", "", "Desktop", "ANDROID", "web", "phone"])
async def test_unknown_client_type_is_rejected(bridge: CapmeBridge, client_type: str) -> None:
    with pytest.raises(ValidationError):
        await bridge.on_connect(FakeWS(), uuid4(), client_type)
    assert bridge._connections == {}


async def test_rejected_client_type_leaves_no_registration(bridge: CapmeBridge) -> None:
    client_id = uuid4()
    with pytest.raises(ValidationError):
        await bridge.on_connect(FakeWS(), client_id, "toaster")
    assert client_id not in bridge._connections


# --- bridge construction --------------------------------------------------------------------------


async def test_bridge_exposes_its_journal(journal: Journal) -> None:
    assert CapmeBridge(journal=journal).journal is journal


async def test_new_bridge_has_no_connections(journal: Journal) -> None:
    assert CapmeBridge(journal=journal)._connections == {}


def test_bridge_requires_journal_keyword() -> None:
    with pytest.raises(TypeError):
        CapmeBridge()  # type: ignore[call-arg]


# --- ClientConnection model -------------------------------------------------------------------------


def _conn_kwargs(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = dict(
        client_id=uuid4(),
        client_type="desktop",
        session_id=uuid4(),
        cognitive_mode=CognitiveMode.MODE_1_KINETIC,
        device_class=DeviceClass.MOBILE_PORTRAIT_TOUCH,
        manual_override=True,
        activity_state=ActivityState.RUNNING,
        ws=FakeWS(),
    )
    base.update(over)
    return base


def test_client_connection_accepts_valid_values() -> None:
    conn = ClientConnection(**_conn_kwargs())
    assert conn.cognitive_mode is CognitiveMode.MODE_1_KINETIC
    assert conn.manual_override is True
    assert conn.activity_state is ActivityState.RUNNING


@pytest.mark.parametrize("field", ["client_id", "client_type", "session_id", "cognitive_mode",
                                   "device_class", "manual_override", "activity_state", "ws"])
def test_client_connection_requires_every_field(field: str) -> None:
    kwargs = _conn_kwargs()
    del kwargs[field]
    with pytest.raises(ValidationError):
        ClientConnection(**kwargs)


def test_client_connection_rejects_extra_fields() -> None:
    with pytest.raises(ValidationError):
        ClientConnection(**_conn_kwargs(colour="blue"))


def test_client_connection_rejects_object_that_is_not_a_socket() -> None:
    with pytest.raises(ValidationError):
        ClientConnection(**_conn_kwargs(ws=object()))


def test_client_connection_validates_on_assignment() -> None:
    conn = ClientConnection(**_conn_kwargs())
    with pytest.raises(ValidationError):
        conn.cognitive_mode = "MODE_9"  # type: ignore[assignment]


def test_client_connection_fields_are_updatable() -> None:
    conn = ClientConnection(**_conn_kwargs())
    conn.cognitive_mode = CognitiveMode.MODE_3_DEEP_AUDIT
    conn.manual_override = False
    conn.activity_state = ActivityState.STILL
    assert conn.cognitive_mode is CognitiveMode.MODE_3_DEEP_AUDIT
    assert conn.manual_override is False
    assert conn.activity_state is ActivityState.STILL


@pytest.mark.parametrize("client_type", ["desktop", "android"])
def test_client_connection_accepts_both_client_types(client_type: str) -> None:
    assert ClientConnection(**_conn_kwargs(client_type=client_type)).client_type == client_type


def test_fake_socket_satisfies_websocket_protocol() -> None:
    assert isinstance(FakeWS(), WebSocketLike)


def test_object_without_send_text_does_not_satisfy_protocol() -> None:
    assert not isinstance(object(), WebSocketLike)


# --- connect purges expired processed ids --------------------------------------------------------------


async def test_connect_purges_processed_ids_older_than_seven_days(
    bridge: CapmeBridge, connect: Callable[..., Any], clock: Clock
) -> None:
    old = uuid4()
    await bridge.journal.mark_processed(old, uuid4())
    clock.now += 8 * 24 * 60 * 60 * 1000
    await connect("desktop")
    assert await bridge.journal.seen(old) is False


async def test_connect_keeps_recent_processed_ids(
    bridge: CapmeBridge, connect: Callable[..., Any], clock: Clock
) -> None:
    recent = uuid4()
    await bridge.journal.mark_processed(recent, uuid4())
    clock.now += 60 * 1000
    await connect("desktop")
    assert await bridge.journal.seen(recent) is True
