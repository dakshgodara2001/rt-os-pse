"""Kitchen pipeline: stock checking, reservation, acceptance, and readiness.

Order lifecycle through the kitchen:

  DRAFT ──order_confirmed──► CONFIRMED  (stock checked, inventory reserved)
           │                     │
           │ (insufficient)      │ kitchen_accept
           ▼                     ▼
    order_rejected         IN_PROGRESS  (reservation committed, qty decremented)
    (alternatives                │
     suggested)                  │ kitchen_ready
                                 ▼
                              READY      (serve task created)

Failure scenarios:
  1. Insufficient stock at confirmation → order_rejected event with alternatives
  2. Order cancelled after confirmation → reservations released
  3. Kitchen rejects after acceptance  → (not modeled: kitchen_accept is the commitment point)

Inventory flow:
  - confirm:  check availability → reserve()   (hold, not yet consumed)
  - accept:   commit()                          (consumed, quantity decremented)
  - cancel:   release()                         (hold returned)
"""

from __future__ import annotations

from dataclasses import dataclass

from src.core.event_bus import Event, EventBus
from src.core.state_store import StateStore
from src.core.exceptions import InsufficientStock
from src.entities.inventory import InventoryItem, InventoryState
from src.entities.order import Order, OrderState


@dataclass(frozen=True)
class StockResult:
    """Result of a stock availability check for one order item."""

    item_id: str
    item_name: str
    requested: int
    available: int
    sufficient: bool
    alternatives: list[dict]  # [{item_id, name, available, price}]


class StockChecker:
    """Verifies inventory availability and suggests alternatives."""

    def __init__(self, store: StateStore) -> None:
        self._store = store

    def check_order(self, order: Order) -> list[StockResult]:
        """Check stock for every item in an order.

        Returns a list of StockResult — one per item. Items not tracked
        in inventory are assumed available (infinite stock).
        """
        results = []
        for item in order.items:
            item_id = item["item_id"]
            if not self._store.exists("inventory", item_id):
                # Untracked items are always available
                results.append(StockResult(
                    item_id=item_id,
                    item_name=item["name"],
                    requested=item["quantity"],
                    available=item["quantity"],
                    sufficient=True,
                    alternatives=[],
                ))
                continue

            inv: InventoryItem = self._store.get("inventory", item_id)
            avail = inv.available
            sufficient = avail >= item["quantity"]
            alts = []
            if not sufficient:
                alts = self._find_alternatives(inv, item["quantity"])

            results.append(StockResult(
                item_id=item_id,
                item_name=inv.name,
                requested=item["quantity"],
                available=avail,
                sufficient=sufficient,
                alternatives=alts,
            ))

        return results

    def all_sufficient(self, results: list[StockResult]) -> bool:
        return all(r.sufficient for r in results)

    def insufficient_items(self, results: list[StockResult]) -> list[StockResult]:
        return [r for r in results if not r.sufficient]

    def _find_alternatives(
        self, item: InventoryItem, needed: int
    ) -> list[dict]:
        """Find substitute items that have enough stock."""
        alts = []
        for sub_id in item.substitutes:
            if not self._store.exists("inventory", sub_id):
                continue
            sub: InventoryItem = self._store.get("inventory", sub_id)
            if sub.available >= needed:
                alts.append({
                    "item_id": sub.id,
                    "name": sub.name,
                    "available": sub.available,
                })
        return alts


def register_kitchen_handlers(bus: EventBus, store: StateStore) -> None:
    checker = StockChecker(store)

    def on_kitchen_accept(event: Event) -> None:
        """Kitchen accepts a confirmed order — commit reservations.

        Transitions: CONFIRMED → IN_PROGRESS.
        Inventory: reserved → committed (quantity decremented).
        """
        order_id = event.payload["order_id"]
        order: Order = store.get("order", order_id)
        order.transition(OrderState.IN_PROGRESS)

        # Commit each reservation
        for item in order.items:
            item_id = item["item_id"]
            if store.exists("inventory", item_id):
                inv: InventoryItem = store.get("inventory", item_id)
                new_state = inv.commit(item["quantity"])
                if new_state is not None:
                    bus.publish(Event(
                        event_type="inventory_low",
                        payload={
                            "item_id": item_id,
                            "item_name": inv.name,
                            "quantity": inv.quantity,
                            "state": new_state.value,
                        },
                    ))

    def on_kitchen_ready(event: Event) -> None:
        """Kitchen marks order as ready for serving.

        Transitions: IN_PROGRESS → READY.
        Side effect: emits kitchen_order_ready with order details.
        """
        order_id = event.payload["order_id"]
        order: Order = store.get("order", order_id)
        order.transition(OrderState.READY)

        bus.publish(Event(
            event_type="kitchen_order_ready",
            payload={
                "order_id": order_id,
                "table_id": order.table_id,
                "item_count": len(order.items),
            },
        ))

    bus.subscribe("kitchen_accept", on_kitchen_accept)
    bus.subscribe("kitchen_ready", on_kitchen_ready)
