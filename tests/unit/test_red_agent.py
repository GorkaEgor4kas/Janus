from unittest.mock import Mock, patch

import pytest

from janus.agents.red.red_agent import RedTeamAgent
from janus.domain.agent_state import AgentStatus
from janus.event_bus.event_bus import EventBus
from janus.event_bus.events import Event, EventType


def make_agent() -> tuple[RedTeamAgent, EventBus]:
    event_bus = EventBus()
    gateway = Mock(event_bus=event_bus)
    agent = RedTeamAgent(
        goal="test goal",
        agent_id="red-agent",
        session_id="test-session",
        llm_client=Mock(),
        max_steps=1,
        security_gateway=gateway,
        target_id="test-target",
        event_bus=event_bus,
    )
    return agent, event_bus


def test_start_announces_readiness_without_running_attack_loop():
    agent, event_bus = make_agent()
    received_events: list[Event] = []
    event_bus.subscribe(EventType.COMPONENT_READY, received_events.append)

    with patch.object(agent, "_run_loop") as run_loop:
        agent.start()

    run_loop.assert_not_called()
    assert agent.state.status == AgentStatus.IDLE
    assert len(received_events) == 1
    assert received_events[0].payload["component_id"] == agent.state.agent_id


def test_run_requires_startup_readiness():
    agent, _ = make_agent()

    with pytest.raises(RuntimeError, match="must be started"):
        agent.run()


def test_run_executes_attack_loop_after_start():
    agent, _ = make_agent()
    agent.start()

    def finish_loop() -> None:
        agent.state.status = AgentStatus.STOPPED

    with patch.object(agent, "_run_loop", side_effect=finish_loop) as run_loop:
        agent.run()

    run_loop.assert_called_once_with()
    assert agent.state.status == AgentStatus.STOPPED
