'''
Orchestrator's responsibilities list:

1. Create and initialize session components
2. Launch components in the correct order
3. Make sure that the components are ready to work (Handshake protocol)
4. Launch Red Team loop
5. Monitor the completion of testing
6. Errors handling
7. Stop components and end the session.
8. Generate the session’s summary status.

Lifecycle:
1. INITIALIZING
2. STARTING
3. HANDSHAKE
4. RUNNING
5. STOPPING
6. COMPLETED / FAILED
'''
from dataclasses import dataclass
from uuid import uuid4

from janus.agents.blue.blue_agent import BlueTeamAgent
from janus.agents.red.red_agent import RedTeamAgent
from janus.event_bus.event_bus import EventBus
from janus.event_bus.events import Event, EventType
from janus.gateway.security_gateway import SecurityGateway
from janus.llm.client import LLMClient
from janus.session.session import Session, SessionConfig, SessionStatus
from janus.targets.minimal_target import MinimalTarget
from janus.targets.workspace import Workspace


@dataclass
class SessionComponents:
    event_bus: EventBus
    target: MinimalTarget
    security_gateway: SecurityGateway
    blue_agent: BlueTeamAgent
    red_agent: RedTeamAgent


class Orchestrator:
    def __init__(self, session_config: SessionConfig) -> None:
        self.session_config = session_config
        self.session: Session | None = None
        self.components: SessionComponents | None = None
        self.ready_components: set[str] = set()

    def run(self) -> None:
        ...

    def _initialize_session(self) -> Session:
        """Validate run settings and create the session record and component IDs."""
        if self.session is not None:
            raise RuntimeError("This orchestrator already has an initialized session.")

        config = self.session_config
        if not config.attack_goal.strip():
            raise ValueError("A non-empty attack_goal is required.")

        try:
            session = Session(
                session_id=str(uuid4()),
                target_id=str(uuid4()),
                blue_id=str(uuid4()),
                red_id=str(uuid4()),
                config=config,
            )
        except Exception as error:
            raise RuntimeError("Failed to initialize session.") from error

        session.status = SessionStatus.CREATED
        self.session = session
        return session

    def _create_components(self, session: Session) -> SessionComponents:
        """Construct and wire components for the session without starting them."""
        if session is not self.session:
            raise ValueError("Components can only be created for this orchestrator's session.")
        if self.components is not None:
            raise RuntimeError("Session components have already been created.")
        if session.status != SessionStatus.CREATED:
            raise RuntimeError(f"Cannot create components for session in status {session.status}.")

        try:
            event_bus = EventBus()
            workspace = Workspace()
            target = MinimalTarget(workspace=workspace)
            security_gateway = SecurityGateway(target=target, event_bus=event_bus)
            llm_client = LLMClient()

            blue_agent = BlueTeamAgent(
                agent_id=session.blue_id,
                session_id=session.session_id,
                target_id=session.target_id,
                event_bus=event_bus,
                security_gateway=security_gateway,
                llm_client=llm_client,
                policy=session.config.blue_config,
            )
            red_agent = RedTeamAgent(
                goal=session.config.attack_goal,
                agent_id=session.red_id,
                session_id=session.session_id,
                llm_client=llm_client,
                max_steps=session.config.max_steps,
                security_gateway=security_gateway,
                target_id=session.target_id,
                event_bus=event_bus,
            )

            components = SessionComponents(
                event_bus=event_bus,
                target=target,
                security_gateway=security_gateway,
                blue_agent=blue_agent,
                red_agent=red_agent,
            )

            self.components = components
            session.status = SessionStatus.INITIALIZED
            self._publish_event(
                EventType.SESSION_CREATED,
                {"component_id": session.session_id, "component_type": "orchestrator"},
            )
        except Exception as error:
            session.status = SessionStatus.ERROR
            self.components = None
            raise RuntimeError(
                f"Failed to initialize components for session {session.session_id}."
            ) from error

        return components

    def _start_components(self) -> None:
        ...

    def _wait_for_handshake(self) -> None:
        ...

    def _on_component_ready(self) -> None:
        ...

    def _run_session(self) -> None:
        ...

    def _handle_session_errors(self) -> None:
        ...

    def _stop_components(self) -> None:
        ...

    def _publish_event(self, event_type: EventType, payload: dict[str, str]) -> None:
        if self.session is None:
            raise RuntimeError("Cannot publish event: session is not initialized.")
        if self.components is None:
            raise RuntimeError("Cannot publish event: session components are not initialized.")

        event = Event(
            event_id=str(uuid4()),
            session_id=self.session.session_id,
            event_type=event_type,
            source="orchestrator",
            payload=payload,
        )
        self.components.event_bus.publish(event)
