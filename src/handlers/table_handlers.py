from __future__ import annotations

import uuid

from src.core.event_bus import Event, EventBus
from src.core.state_store import StateStore
from src.entities.table import Table, TableState
from src.entities.task import Task


def register_table_handlers(bus: EventBus, store: StateStore) -> None:
    def on_seat_table(event: Event) -> None:
        table_id = event.payload["table_id"]
        party_size = event.payload["party_size"]
        table: Table = store.get("table", table_id)
        table.seat(party_size)

    def on_hand_raise(event: Event) -> None:
        table_id = event.payload["table_id"]
        table: Table = store.get("table", table_id)
        table.transition(TableState.NEEDS_ATTENTION)
        # Auto-create a task for staff attention
        task_id = f"task-{uuid.uuid4().hex[:8]}"
        task = Task(
            task_id=task_id,
            task_type="attend_table",
            description=f"Attend to table {table_id}",
            related_entity_type="table",
            related_entity_id=table_id,
        )
        store.add("task", task_id, task)
        bus.publish(Event(event_type="task_created", payload={"task_id": task_id}))

    def on_request_bill(event: Event) -> None:
        table_id = event.payload["table_id"]
        table: Table = store.get("table", table_id)
        table.transition(TableState.BILL_REQUESTED)

    def on_table_cleaned(event: Event) -> None:
        table_id = event.payload["table_id"]
        table: Table = store.get("table", table_id)
        table.clear()
        table.transition(TableState.AVAILABLE)

    def on_start_cleaning(event: Event) -> None:
        table_id = event.payload["table_id"]
        table: Table = store.get("table", table_id)
        table.transition(TableState.CLEANING)

    def on_resolve_attention(event: Event) -> None:
        table_id = event.payload["table_id"]
        table: Table = store.get("table", table_id)
        table.transition(TableState.SEATED)

    bus.subscribe("seat_table", on_seat_table)
    bus.subscribe("table_hand_raise", on_hand_raise)
    bus.subscribe("request_bill", on_request_bill)
    bus.subscribe("start_cleaning", on_start_cleaning)
    bus.subscribe("table_cleaned", on_table_cleaned)
    bus.subscribe("resolve_attention", on_resolve_attention)
