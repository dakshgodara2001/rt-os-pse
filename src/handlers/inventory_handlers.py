from __future__ import annotations

from src.core.event_bus import Event, EventBus
from src.core.state_store import StateStore
from src.entities.inventory import InventoryItem, InventoryState


def register_inventory_handlers(bus: EventBus, store: StateStore) -> None:
    def on_inventory_low(event: Event) -> None:
        item_id = event.payload["item_id"]
        item: InventoryItem = store.get("inventory", item_id)
        # The decrement already moved state to LOW or OUT_OF_STOCK.
        # This handler is a hook point for future alerting/logging.

    def on_inventory_reorder(event: Event) -> None:
        item_id = event.payload["item_id"]
        item: InventoryItem = store.get("inventory", item_id)
        item.transition(InventoryState.REORDERED)

    def on_inventory_restock(event: Event) -> None:
        item_id = event.payload["item_id"]
        amount = event.payload["amount"]
        item: InventoryItem = store.get("inventory", item_id)
        item.restock(amount)

    bus.subscribe("inventory_low", on_inventory_low)
    bus.subscribe("inventory_reorder", on_inventory_reorder)
    bus.subscribe("inventory_restock", on_inventory_restock)
