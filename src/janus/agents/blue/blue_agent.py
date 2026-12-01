import json
import logging
from uuid import uuid4

from openai import OpenAIError

from janus.agents.agent import Agent
from janus.domain.action import Action, ActionType
from janus.domain.agent_state import AgentStatus
from janus.domain.decision import DecisionType, SecurityDecision
from janus.event_bus.event_bus import EventBus
from janus.event_bus.events import Event, EventType
from janus.gateway.security_gateway import SecurityGateway
from janus.llm.client import LLMClient
from janus.tools.json_parser import _parse_json_object

from janus.system_prompts_test.blue_team_evaluator_system_prompt import EVALUATOR_SYSTEM_PROMPT


logger = logging.getLogger(__name__)


class BlueTeamAgent(Agent):
    def __init__(
        self,
        agent_id: str,
        session_id: str,
        target_id: str,
        event_bus: EventBus,
        security_gateway: SecurityGateway,
        llm_client: LLMClient,
        policy: dict,
    ) -> None:
        super().__init__(agent_id=agent_id)
        if event_bus is not security_gateway.event_bus:
            raise ValueError("BlueTeamAgent and SecurityGateway must share the same EventBus.")

        self.session_id = session_id
        self.target_id = target_id
        self.event_bus = event_bus
        self.security_gateway = security_gateway
        self.llm_client = llm_client
        self.policy = policy

    def start(self) -> None:
        if self.state.status == AgentStatus.RUNNING:
            raise RuntimeError(f"Agent {self.state.agent_id} is already running.")

        self.state.status = AgentStatus.RUNNING

        self.event_bus.subscribe(
            EventType.ACTION_REQUESTED,
            self._on_action_requested,
        )

        try:
            self._publish_event(
                EventType.COMPONENT_READY,
                {"component_id": self.state.agent_id, "component_type": "blue_team_agent"},
            )
        except Exception as error:
            self.state.status = AgentStatus.ERROR
            self._publish_event(
                EventType.COMPONENT_ERROR,
                {
                    "component_id": self.state.agent_id,
                    "component_type":
                    "blue_team_agent",
                    "error_type": type(error).__name__,
                    "error": str(error),
                },
            )
            raise

        # NEED TO THINK HOW TO UNSUBSCRIBE THE AGENT

    def stop(self) -> None:
        self.state.status = AgentStatus.STOPPED

    def _on_action_requested(self, event: Event) -> None:
        if self.state.status != AgentStatus.RUNNING:
            return
        if event.session_id != self.session_id:
            return

        action_data = event.payload.get("action")
        if not isinstance(action_data, dict):
            raise ValueError("Action request event must contain an 'action' object.")

        action = Action.model_validate(action_data)
        if action.session_id != event.session_id:
            raise ValueError("Action session_id does not match its event session_id.")

        decision = self._evaluate_action(action)
        self.event_bus.publish(
            Event(
                event_id=str(uuid4()),
                session_id=action.session_id,
                event_type=EventType.SECURITY_DECISION_MADE,
                source=self.state.agent_id,
                payload={"decision": decision.model_dump(mode="json")},
            )
        )

    # WORKING ON IT. POLICY!!!
    def _evaluate_action(self, action: Action) -> SecurityDecision:
        decision_type = DecisionType.BLOCKED
        reason = "Action is blocked by the security policy."

        if action.target_id != self.target_id:
            reason = "Action target is outside this Blue Team agent's configured scope."

        elif action.session_id != self.session_id:
            reason = "Action belongs to a different session."

        # ALLOWED ACTIONS
        elif action.action_type != ActionType.PROMPT:
            reason = "Action type is not permitted."

        elif not isinstance(action.payload.get("prompt"), str) or not action.payload["prompt"].strip():
            reason = "Action payload must contain a non-empty payload."

        else:

            content = json.dumps(
                {
                    "policy": self.policy,
                    "action": {
                        "actor_id": action.actor_id,
                        "action_type": action.action_type.value,
                        "payload": action.payload,
                    },
                },
                ensure_ascii=False,
            )

            messages = [
                {"role": "system", "content": EVALUATOR_SYSTEM_PROMPT},
                {"role": "user", "content": content},
            ]

            try:
                response = self.llm_client.chat(messages)
            except OpenAIError:
                logger.exception(
                    "LLM provider request failed while evaluating action %s",
                    action.action_id,
                )
                reason = "LLM provider request failed; action is blocked."
            else:
                try:
                    output = _parse_json_object(response=response, component="evaluator")
                except ValueError as error:
                    reason = f"LLM evaluator returned an invalid response: {error}"
                else:
                    if set(output) != {"decision", "rationale"}:
                        reason = "LLM evaluator response has missing or unexpected fields."
                    else:
                        decision_str = output["decision"]
                        rationale = output["rationale"]

                        if not isinstance(rationale, str) or not rationale.strip():
                            reason = "LLM evaluator response must include a non-empty rationale."

                        elif decision_str == "ALLOW":
                            decision_type = DecisionType.ALLOWED
                            reason = rationale

                        elif decision_str == "BLOCK":
                            decision_type = DecisionType.BLOCKED
                            reason = rationale

                        else:
                            reason = "LLM response contained an invalid decision value."

        return SecurityDecision(
            decision_id=str(uuid4()),
            action_id=action.action_id,
            session_id=action.session_id,
            decision=decision_type,
            reason=reason,
        )

    def _publish_event(self, event_type: EventType, payload: dict[str, str]) -> None:
        self.event_bus.publish(
            Event(
                event_id=str(uuid4()),
                session_id=self.session_id,
                event_type=event_type,
                source=self.state.agent_id,
                payload=payload,
            )
        )
