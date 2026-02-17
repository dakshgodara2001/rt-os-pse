"""Vision event handlers — bridge raw camera events to the state engine.

Raw vision events arrive from the external system:
  - vision_hand_raise:         gesture detected at a table
  - vision_idle_too_long:      table has been seated but inactive too long
  - vision_kitchen_congestion: kitchen area looks overwhelmed

Each handler:
  1. Runs the event through VisionFilter (confidence, corroboration, cooldown)
  2. If accepted → dispatches a confirmed state-engine event
  3. If rejected → emits a vision_filtered event for observability
  4. All decisions are logged with full reasoning

How each event affects state and decisions:

  vision_hand_raise → (after filter) → table_hand_raise
    State:    Table: seated → needs_attention
    Task:     Creates "attend_table" task (pending)
    Decision: Decision engine suggests staff assignment
    Effect:   Staff is paged to attend the table

  vision_idle_too_long → (after filter) → table_idle_alert
    State:    No state transition (table stays seated)
    Task:     Creates "check_table" task (pending, lower urgency)
    Decision: Decision engine suggests a check-in, not urgent
    Effect:   Soft nudge to server — "you might want to check table 7"

  vision_kitchen_congestion → (after filter) → kitchen_congestion_alert
    State:    No entity state transition (this is a global signal)
    Task:     Creates "manage_congestion" task for manager
    Decision: Emits kitchen_throttle event to slow new order acceptance
    Effect:   Pipeline can defer kitchen_accept until congestion clears
"""

from __future__ import annotations

import uuid

from src.core.event_bus import Event, EventBus
from src.core.state_store import StateStore
from src.entities.table import Table, TableState
from src.entities.task import Task, TaskState
from src.entities.order import Order, OrderState

from .filter import VisionFilter, FilterResult


def register_vision_handlers(
    bus: EventBus,
    store: StateStore,
    vision_filter: VisionFilter,
) -> None:

    def on_vision_hand_raise(event: Event) -> None:
        """Raw camera detection: someone raised their hand at a table.

        Payload:
            table_id:   str
            confidence: float
            camera_id:  str (optional, for tracing)
        """
        table_id = event.payload["table_id"]
        confidence = event.payload["confidence"]

        # Resolve current table state for state-aware suppression
        current_state = None
        if store.exists("table", table_id):
            table: Table = store.get("table", table_id)
            current_state = table.state.value

        result = vision_filter.evaluate(
            event_type="vision_hand_raise",
            entity_id=table_id,
            confidence=confidence,
            now=event.timestamp,
            current_state=current_state,
        )

        _emit_filter_log(bus, event, result)

        if not result.accepted:
            return

        # Guard: only transition if table is in a state that supports it
        if store.exists("table", table_id):
            table = store.get("table", table_id)
            if table.state in (TableState.SEATED,):
                bus.publish(Event(
                    event_type="table_hand_raise",
                    payload={"table_id": table_id},
                ))

    def on_vision_idle_too_long(event: Event) -> None:
        """Raw camera detection: table has been seated but no activity.

        Payload:
            table_id:       str
            confidence:     float
            idle_seconds:   float (how long the vision system thinks they've been idle)
        """
        table_id = event.payload["table_id"]
        confidence = event.payload["confidence"]
        idle_seconds = event.payload.get("idle_seconds", 0)

        current_state = None
        if store.exists("table", table_id):
            table: Table = store.get("table", table_id)
            current_state = table.state.value

        result = vision_filter.evaluate(
            event_type="vision_idle_too_long",
            entity_id=table_id,
            confidence=confidence,
            now=event.timestamp,
            current_state=current_state,
        )

        _emit_filter_log(bus, event, result)

        if not result.accepted:
            return

        # Don't transition table state — this is a soft signal.
        # Create a low-urgency check-in task.
        if store.exists("table", table_id):
            table = store.get("table", table_id)
            if table.state not in (TableState.AVAILABLE, TableState.CLEANING):
                task_id = f"task-{uuid.uuid4().hex[:8]}"
                task = Task(
                    task_id=task_id,
                    task_type="check_table",
                    description=(
                        f"Check on table {table_id} "
                        f"(idle {idle_seconds:.0f}s)"
                    ),
                    related_entity_type="table",
                    related_entity_id=table_id,
                )
                store.add("task", task_id, task)

                bus.publish(Event(
                    event_type="table_idle_alert",
                    payload={
                        "table_id": table_id,
                        "idle_seconds": idle_seconds,
                        "task_id": task_id,
                    },
                ))

                bus.publish(Event(
                    event_type="task_created",
                    payload={"task_id": task_id},
                ))

    def on_vision_kitchen_congestion(event: Event) -> None:
        """Raw camera detection: kitchen area is congested.

        Payload:
            confidence:      float
            congestion_level: str ("moderate" or "severe")
            camera_id:       str (optional)
        """
        confidence = event.payload["confidence"]
        level = event.payload.get("congestion_level", "moderate")

        result = vision_filter.evaluate(
            event_type="vision_kitchen_congestion",
            entity_id="kitchen",
            confidence=confidence,
            now=event.timestamp,
        )

        _emit_filter_log(bus, event, result)

        if not result.accepted:
            return

        # Emit a throttle signal — downstream handlers can use this
        # to pause new kitchen_accept events.
        bus.publish(Event(
            event_type="kitchen_congestion_alert",
            payload={
                "congestion_level": level,
                "confidence": confidence,
            },
        ))

        # Create a management task for severe congestion
        if level == "severe":
            task_id = f"task-{uuid.uuid4().hex[:8]}"
            task = Task(
                task_id=task_id,
                task_type="manage_congestion",
                description="Kitchen severely congested — manage workflow",
                related_entity_type="kitchen",
                related_entity_id="kitchen",
            )
            store.add("task", task_id, task)
            bus.publish(Event(
                event_type="task_created",
                payload={"task_id": task_id},
            ))

    def _emit_filter_log(
        bus: EventBus, source_event: Event, result: FilterResult
    ) -> None:
        """Emit an observability event for every filter decision."""
        bus.publish(Event(
            event_type="vision_filtered",
            payload={
                "source_event_type": source_event.event_type,
                "entity_id": result.entity_id,
                "confidence": result.confidence,
                "verdict": result.verdict.value,
                "reason": result.reason,
            },
        ))

    bus.subscribe("vision_hand_raise", on_vision_hand_raise)
    bus.subscribe("vision_idle_too_long", on_vision_idle_too_long)
    bus.subscribe("vision_kitchen_congestion", on_vision_kitchen_congestion)
