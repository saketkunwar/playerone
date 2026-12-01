"""``[agent] on_ungated`` reaches the prompt check (Req 10.4, 10.5).

The setting existed in ``capme.toml`` but the orchestrator read it from the Project, which has no such
field, so every session was held after an Ungated_Action whatever the setting said.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from capme.agent.orchestrator import AgentOrchestrator, project_view
from capme.agent.sessions import GatewayNotice

pytestmark = pytest.mark.asyncio


class OneOpen:
    async def record(self, *a: object) -> None: ...

    async def unresolved(self, agent_session_id: str) -> int:
        return 1


def _runtime() -> SimpleNamespace:
    project = SimpleNamespace(autonomy="YOLO", diff_ignore=[], critical_scopes=[])
    return SimpleNamespace(project=project, record=SimpleNamespace(agent_session_id="s", backend="KIRO_ACP"))


async def test_suspend_holds_the_session_and_alert_lets_it_go_on() -> None:
    held = AgentOrchestrator(ungated_port=OneOpen())
    with pytest.raises(GatewayNotice) as caught:
        await held.check_prompt(_runtime())
    assert caught.value.code == "UNGATED_HOLD"
    await AgentOrchestrator(ungated_port=OneOpen(), on_ungated="alert").check_prompt(_runtime())


def test_a_project_value_wins_over_the_setting() -> None:
    project = SimpleNamespace(autonomy="ASK", on_ungated="suspend")
    assert project_view(project, "alert")["on_ungated"] == "suspend"
    assert project_view(SimpleNamespace(autonomy="ASK"), "alert")["on_ungated"] == "alert"
    assert project_view(SimpleNamespace(autonomy="ASK"))["on_ungated"] == "suspend"


async def test_a_stored_project_keeps_its_on_ungated_value(tmp_path: object) -> None:
    from pathlib import Path

    from capme.agent.projects import ProjectCreate, ProjectPatch, ProjectStore

    root = Path(str(tmp_path)) / "root"
    root.mkdir()
    store = ProjectStore(Path(str(tmp_path)) / "l3.db")
    created = await store.create(ProjectCreate(name="p", root=str(root)))
    assert created.on_ungated is None
    edited = await store.edit(created.project_id, ProjectPatch(on_ungated="alert"))
    assert edited.on_ungated == "alert"
    assert (await store.get(created.project_id)).on_ungated == "alert"
    again = await store.edit(created.project_id, ProjectPatch(name="q"))
    assert again.on_ungated == "alert"
