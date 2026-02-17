from __future__ import annotations

from src.core.event_bus import Event, EventBus
from src.core.state_store import StateStore
from src.decision.engine import DecisionEngine
from src.entities.table import Table
from src.entities.order import Order
from src.entities.staff import Staff
from src.entities.inventory import InventoryItem
from src.entities.task import Task
from src.vision.filter import VisionFilter
from src.handlers import (
    register_table_handlers,
    register_order_handlers,
    register_staff_handlers,
    register_inventory_handlers,
    register_task_handlers,
    register_decision_handlers,
    register_kitchen_handlers,
    register_vision_handlers,
)
from src.voice.handlers import register_voice_handlers


class RestaurantEngine:
    """Wires together the state store, event bus, decision engine, and all handlers."""

    def __init__(self) -> None:
        self.store = StateStore()
        self.bus = EventBus()
        self.bus.attach_store(self.store)
        self.decision = DecisionEngine(self.bus, self.store)
        self.vision_filter = VisionFilter()
        self._register_handlers()
        self.voice = register_voice_handlers(self.bus, self.store)

    def _register_handlers(self) -> None:
        register_table_handlers(self.bus, self.store)
        register_order_handlers(self.bus, self.store)
        register_staff_handlers(self.bus, self.store)
        register_inventory_handlers(self.bus, self.store)
        register_task_handlers(self.bus, self.store)
        register_kitchen_handlers(self.bus, self.store)
        register_vision_handlers(self.bus, self.store, self.vision_filter)
        register_decision_handlers(self.bus, self.store, self.decision)

    # ── Convenience methods for adding entities ──

    def add_table(
        self, table_id: str, capacity: int, zone: str | None = None
    ) -> Table:
        table = Table(table_id, capacity, zone=zone)
        self.store.add("table", table_id, table)
        return table

    def add_order(self, order_id: str, table_id: str) -> Order:
        # Verify table exists
        self.store.get("table", table_id)
        order = Order(order_id, table_id)
        self.store.add("order", order_id, order)
        return order

    def add_staff(
        self, staff_id: str, name: str, role: str, zone: str | None = None
    ) -> Staff:
        staff = Staff(staff_id, name, role, zone=zone)
        self.store.add("staff", staff_id, staff)
        return staff

    def add_inventory(
        self,
        item_id: str,
        name: str,
        quantity: int,
        low_threshold: int = 5,
        substitutes: list[str] | None = None,
    ) -> InventoryItem:
        item = InventoryItem(item_id, name, quantity, low_threshold, substitutes=substitutes)
        self.store.add("inventory", item_id, item)
        return item

    def dispatch(self, event_type: str, **payload) -> None:
        event = Event(event_type=event_type, payload=payload)
        self.bus.publish(event)
