from __future__ import annotations

from src.core.event_bus import Event, EventBus
from src.core.state_store import StateStore
from src.decision.engine import DecisionEngine


def register_decision_handlers(
    bus: EventBus, store: StateStore, decision_engine: DecisionEngine
) -> None:
    def on_task_created(event: Event) -> None:
        task_id = event.payload["task_id"]
        decision_engine.process_and_emit(task_id)

    bus.subscribe("task_created", on_task_created)
