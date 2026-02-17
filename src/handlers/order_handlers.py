"""Order event handlers.

Pipeline (new):
  order_confirmed  → validate table → check stock → reserve inventory → CONFIRMED
                     (if insufficient → order_rejected with alternatives, stays DRAFT)
  kitchen_accept   → commit reservations → IN_PROGRESS  (handled in kitchen.py)
  kitchen_ready    → READY + emit kitchen_order_ready    (handled in kitchen.py)
  order_ready      → READY + create serve task           (legacy path, still supported)
  order_served     → SERVED
  order_closed     → CLOSED
  order_cancelled  → release reservations → CANCELLED
"""

from __future__ import annotations

import uuid

from src.core.event_bus import Event, EventBus
from src.core.state_store import StateStore
from src.core.exceptions import InvariantViolation, InsufficientStock
from src.entities.order import Order, OrderState
from src.entities.table import TableState
from src.entities.inventory import InventoryItem
from src.entities.task import Task
from src.pipeline.kitchen import StockChecker


def register_order_handlers(bus: EventBus, store: StateStore) -> None:
    checker = StockChecker(store)

    def on_order_confirmed(event: Event) -> None:
        order_id = event.payload["order_id"]
        order: Order = store.get("order", order_id)

        # Cross-entity invariant: table must be seated
        table = store.get("table", order.table_id)
        if table.state not in (
            TableState.SEATED,
            TableState.NEEDS_ATTENTION,
        ):
            raise InvariantViolation(
                f"Order({order_id}): table {order.table_id} must be seated "
                f"to confirm order (current: {table.state.value})"
            )

        # Stock check
        results = checker.check_order(order)
        if not checker.all_sufficient(results):
            # Build rejection payload with alternatives
            shortages = []
            for r in checker.insufficient_items(results):
                shortages.append({
                    "item_id": r.item_id,
                    "item_name": r.item_name,
                    "requested": r.requested,
                    "available": r.available,
                    "alternatives": r.alternatives,
                })

            bus.publish(Event(
                event_type="order_rejected",
                payload={
                    "order_id": order_id,
                    "reason": "insufficient_stock",
                    "shortages": shortages,
                },
            ))

            raise InsufficientStock(
                item_id=shortages[0]["item_id"],
                item_name=shortages[0]["item_name"],
                requested=shortages[0]["requested"],
                available=shortages[0]["available"],
                alternatives=shortages[0]["alternatives"],
            )

        # Reserve inventory for each item
        for item in order.items:
            if store.exists("inventory", item["item_id"]):
                inv: InventoryItem = store.get("inventory", item["item_id"])
                inv.reserve(item["quantity"])

        order.transition(OrderState.CONFIRMED)

    def on_order_in_progress(event: Event) -> None:
        """Legacy handler — use kitchen_accept for new pipeline."""
        order_id = event.payload["order_id"]
        order: Order = store.get("order", order_id)
        order.transition(OrderState.IN_PROGRESS)

    def on_order_ready(event: Event) -> None:
        order_id = event.payload["order_id"]
        order: Order = store.get("order", order_id)
        order.transition(OrderState.READY)

        # Create a serve task
        task_id = f"task-{uuid.uuid4().hex[:8]}"
        task = Task(
            task_id=task_id,
            task_type="serve_order",
            description=f"Serve order {order_id} to table {order.table_id}",
            related_entity_type="order",
            related_entity_id=order_id,
        )
        store.add("task", task_id, task)
        bus.publish(Event(event_type="task_created", payload={"task_id": task_id}))

    def on_order_served(event: Event) -> None:
        order_id = event.payload["order_id"]
        order: Order = store.get("order", order_id)
        order.transition(OrderState.SERVED)

    def on_order_closed(event: Event) -> None:
        order_id = event.payload["order_id"]
        order: Order = store.get("order", order_id)
        order.transition(OrderState.CLOSED)

    def on_order_cancelled(event: Event) -> None:
        order_id = event.payload["order_id"]
        order: Order = store.get("order", order_id)

        # Release inventory reservations if order was confirmed
        if order.state in (OrderState.CONFIRMED,):
            for item in order.items:
                if store.exists("inventory", item["item_id"]):
                    inv: InventoryItem = store.get("inventory", item["item_id"])
                    inv.release(item["quantity"])

        order.transition(OrderState.CANCELLED)

    bus.subscribe("order_confirmed", on_order_confirmed)
    bus.subscribe("order_in_progress", on_order_in_progress)
    bus.subscribe("order_ready", on_order_ready)
    bus.subscribe("order_served", on_order_served)
    bus.subscribe("order_closed", on_order_closed)
    bus.subscribe("order_cancelled", on_order_cancelled)
