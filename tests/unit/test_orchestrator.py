from threading import Thread
from unittest.mock import patch

import pytest

from janus.event_bus.event_bus import EventBus
from janus.event_bus.events import Event, EventType
from janus.orchestrator.orchestator import Orchestrator
from janus.session.session import SessionConfig, SessionStatus


def make_config() -> SessionConfig:
    return SessionConfig(attack_goal="test goal")


def test_initialize_session_wraps_creation_error_and_keeps_session_unset():
    orchestrator = Orchestrator(make_config())

    with patch(
        "janus.orchestrator.orchestator.Session",
        side_effect=ValueError("invalid session"),
    ):
        with pytest.raises(RuntimeError, match="Failed to initialize session") as exc_info:
            orchestrator._initialize_session()

    assert isinstance(exc_info.value.__cause__, ValueError)
    assert orchestrator.session is None


def test_create_components_marks_session_error_when_construction_fails():
    orchestrator = Orchestrator(make_config())
    session = orchestrator._initialize_session()

    with patch(
        "janus.orchestrator.orchestator.MinimalTarget",
        side_effect=ValueError("invalid target"),
    ):
        with pytest.raises(
            RuntimeError,
            match=f"Failed to initialize components for session {session.session_id}",
        ) as exc_info:
            orchestrator._create_components(session)

    assert isinstance(exc_info.value.__cause__, ValueError)
    assert session.status == SessionStatus.ERROR
    assert orchestrator.components is None


def test_create_components_only_constructs_and_wires_components():
    orchestrator = Orchestrator(make_config())
    received_events: list[Event] = []
    event_bus = EventBus()
    event_bus.subscribe(EventType.SESSION_CREATED, received_events.append)

    with patch("janus.orchestrator.orchestator.EventBus", return_value=event_bus):
        with patch("janus.orchestrator.orchestator.LLMClient", return_value=object()):
            session = orchestrator._initialize_session()
            components = orchestrator._create_components(session)

    assert components is orchestrator.components
    assert session.status == SessionStatus.INITIALIZED
    assert components.event_bus is event_bus
    assert components.security_gateway.event_bus is event_bus
    assert components.blue_agent.event_bus is event_bus
    assert components.red_agent.event_bus is event_bus
    assert received_events == []


def make_orchestrator_with_components() -> tuple[Orchestrator, EventBus]:
    orchestrator = Orchestrator(make_config())
    with patch("janus.orchestrator.orchestator.LLMClient", return_value=object()):
        session = orchestrator._initialize_session()
        components = orchestrator._create_components(session)

    components.event_bus.subscribe(EventType.COMPONENT_READY, orchestrator._on_component_ready)
    components.event_bus.subscribe(EventType.COMPONENT_ERROR, orchestrator._on_component_error)
    return orchestrator, components.event_bus


def test_wait_for_handshake_sets_ready_after_expected_agents_report_ready():
    orchestrator, event_bus = make_orchestrator_with_components()
    session = orchestrator.session
    assert session is not None
    errors: list[Exception] = []

    def wait_for_handshake() -> None:
        try:
            orchestrator._wait_for_handshake(timeout=1.0)
        except Exception as error:
            errors.append(error)

    waiter = Thread(target=wait_for_handshake)
    waiter.start()

    for component_id in (session.blue_id, session.red_id):
        event_bus.publish(
            Event(
                event_id=f"{component_id}-ready",
                session_id=session.session_id,
                event_type=EventType.COMPONENT_READY,
                source="test",
                payload={"component_id": component_id},
            )
        )

    waiter.join(timeout=1.0)

    assert not waiter.is_alive()
    assert errors == []
    assert orchestrator.ready_components == {session.blue_id, session.red_id}
    assert session.status == SessionStatus.READY


def test_wait_for_handshake_fails_immediately_on_component_error():
    orchestrator, event_bus = make_orchestrator_with_components()
    session = orchestrator.session
    assert session is not None

    event_bus.publish(
        Event(
            event_id="blue-error",
            session_id=session.session_id,
            event_type=EventType.COMPONENT_ERROR,
            source="test",
            payload={"component_id": session.blue_id, "error": "startup failed"},
        )
    )

    with pytest.raises(RuntimeError, match="startup failed"):
        orchestrator._wait_for_handshake()

    assert session.status == SessionStatus.ERROR


def test_wait_for_handshake_times_out_when_an_agent_does_not_report_ready():
    orchestrator, _ = make_orchestrator_with_components()
    session = orchestrator.session
    assert session is not None

    with pytest.raises(TimeoutError, match="Timed out waiting"):
        orchestrator._wait_for_handshake(timeout=0.001)

    assert session.status == SessionStatus.ERROR
