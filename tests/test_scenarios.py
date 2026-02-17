"""Cross-entity integration scenarios using the RestaurantEngine."""

import pytest
from src.engine import RestaurantEngine
from src.entities.table import TableState
from src.entities.order import OrderState
from src.entities.inventory import InventoryState
from src.entities.task import TaskState
from src.entities.staff import StaffState
from src.core.exceptions import InvariantViolation, InsufficientStock, HandlerError


class TestHandRaiseScenario:
    """Hand raise → table state change + task creation."""

    def test_hand_raise_creates_task(self):
        engine = RestaurantEngine()
        engine.add_table("t1", capacity=4)
        engine.dispatch("seat_table", table_id="t1", party_size=2)
        engine.dispatch("table_hand_raise", table_id="t1")

        table = engine.store.get("table", "t1")
        assert table.state == TableState.NEEDS_ATTENTION

        # A task should have been created
        tasks = engine.store.get_all("task")
        assert len(tasks) == 1
        task = list(tasks.values())[0]
        assert task.task_type == "attend_table"
        assert task.state == TaskState.PENDING
        assert task.related_entity_id == "t1"


class TestOrderConfirmedScenario:
    """Order confirmed → order state + inventory reserved."""

    def test_order_confirmed_reserves_inventory(self):
        engine = RestaurantEngine()
        engine.add_table("t1", capacity=4)
        engine.add_inventory("burger", "Burger Patty", 10, low_threshold=5)

        engine.dispatch("seat_table", table_id="t1", party_size=2)

        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger Patty", 3, 12.0)

        engine.dispatch("order_confirmed", order_id="o1")

        assert order.state == OrderState.CONFIRMED
        inv = engine.store.get("inventory", "burger")
        # Quantity unchanged — only reserved
        assert inv.quantity == 10
        assert inv.reserved == 3
        assert inv.available == 7

    def test_order_confirmed_requires_seated_table(self):
        engine = RestaurantEngine()
        engine.add_table("t1", capacity=4)
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 1, 10.0)

        with pytest.raises(HandlerError) as exc_info:
            engine.dispatch("order_confirmed", order_id="o1")
        assert isinstance(exc_info.value.cause, InvariantViolation)


class TestKitchenAcceptScenario:
    """Kitchen accept → inventory committed (decremented)."""

    def test_kitchen_accept_commits_inventory(self):
        engine = RestaurantEngine()
        engine.add_table("t1", capacity=4)
        engine.add_inventory("burger", "Burger Patty", 10, low_threshold=5)

        engine.dispatch("seat_table", table_id="t1", party_size=2)
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger Patty", 3, 12.0)
        engine.dispatch("order_confirmed", order_id="o1")
        engine.dispatch("kitchen_accept", order_id="o1")

        assert order.state == OrderState.IN_PROGRESS
        inv = engine.store.get("inventory", "burger")
        assert inv.quantity == 7  # 10 - 3
        assert inv.reserved == 0  # reservation committed

    def test_kitchen_accept_triggers_low_stock(self):
        engine = RestaurantEngine()
        engine.add_table("t1", capacity=4)
        engine.add_inventory("burger", "Burger Patty", 8, low_threshold=5)

        engine.dispatch("seat_table", table_id="t1", party_size=2)
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger Patty", 5, 12.0)
        engine.dispatch("order_confirmed", order_id="o1")
        engine.dispatch("kitchen_accept", order_id="o1")

        inv = engine.store.get("inventory", "burger")
        assert inv.state == InventoryState.LOW
        assert inv.quantity == 3

        low_events = [
            e for e in engine.bus.event_log if e.event_type == "inventory_low"
        ]
        assert len(low_events) == 1


class TestOrderReadyScenario:
    """Order ready → order state + serve task created."""

    def test_order_ready_creates_serve_task(self):
        engine = RestaurantEngine()
        engine.add_table("t1", capacity=4)
        engine.dispatch("seat_table", table_id="t1", party_size=2)

        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 1, 10.0)
        engine.dispatch("order_confirmed", order_id="o1")
        engine.dispatch("order_in_progress", order_id="o1")
        engine.dispatch("order_ready", order_id="o1")

        assert order.state == OrderState.READY

        tasks = engine.store.get_all("task")
        serve_tasks = [
            t for t in tasks.values() if t.task_type == "serve_order"
        ]
        assert len(serve_tasks) == 1
        assert serve_tasks[0].related_entity_id == "o1"


class TestKitchenReadyScenario:
    """Kitchen ready → READY + kitchen_order_ready event (new pipeline)."""

    def test_kitchen_ready_emits_event(self):
        engine = RestaurantEngine()
        engine.add_table("t1", capacity=4)
        engine.dispatch("seat_table", table_id="t1", party_size=2)

        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 1, 10.0)
        engine.dispatch("order_confirmed", order_id="o1")
        engine.dispatch("kitchen_accept", order_id="o1")
        engine.dispatch("kitchen_ready", order_id="o1")

        assert order.state == OrderState.READY
        ready_events = [
            e for e in engine.bus.event_log if e.event_type == "kitchen_order_ready"
        ]
        assert len(ready_events) == 1
        assert ready_events[0].payload["order_id"] == "o1"
        assert ready_events[0].payload["table_id"] == "t1"


class TestInventoryLowScenario:
    """Inventory low → item state transition."""

    def test_manual_reorder_flow(self):
        engine = RestaurantEngine()
        engine.add_inventory("burger", "Burger Patty", 3, low_threshold=5)

        inv = engine.store.get("inventory", "burger")
        assert inv.state == InventoryState.LOW

        engine.dispatch("inventory_reorder", item_id="burger")
        assert inv.state == InventoryState.REORDERED

        engine.dispatch("inventory_restock", item_id="burger", amount=50)
        assert inv.state == InventoryState.IN_STOCK
        assert inv.quantity == 53


class TestRollbackOnFailure:
    """Event handler failure rolls back state."""

    def test_failed_handler_rolls_back(self):
        engine = RestaurantEngine()
        engine.add_table("t1", capacity=4)
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 1, 10.0)

        # Table is not seated, so order_confirmed will fail
        with pytest.raises(HandlerError):
            engine.dispatch("order_confirmed", order_id="o1")

        # Order should still be in DRAFT (rolled back)
        assert order.state == OrderState.DRAFT


class TestFullServiceScenario:
    """End-to-end: seat → order → kitchen accept → ready → serve → bill → clean."""

    def test_full_service_new_pipeline(self):
        engine = RestaurantEngine()
        engine.add_table("t1", capacity=4)
        engine.add_staff("s1", "Alice", "server")
        engine.add_inventory("burger", "Burger Patty", 50, low_threshold=5)

        # Staff clocks in
        engine.dispatch("staff_clock_in", staff_id="s1")

        # Seat the table
        engine.dispatch("seat_table", table_id="t1", party_size=2)
        table = engine.store.get("table", "t1")
        assert table.state == TableState.SEATED

        # Create and confirm order (reserves inventory)
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 2, 12.0)
        engine.dispatch("order_confirmed", order_id="o1")
        assert order.state == OrderState.CONFIRMED
        inv = engine.store.get("inventory", "burger")
        assert inv.reserved == 2
        assert inv.quantity == 50

        # Kitchen accepts (commits reservation, decrements inventory)
        engine.dispatch("kitchen_accept", order_id="o1")
        assert order.state == OrderState.IN_PROGRESS
        assert inv.quantity == 48
        assert inv.reserved == 0

        # Kitchen marks ready
        engine.dispatch("kitchen_ready", order_id="o1")
        assert order.state == OrderState.READY

        # Serve, close, bill, clean
        engine.dispatch("order_served", order_id="o1")
        assert order.state == OrderState.SERVED
        engine.dispatch("order_closed", order_id="o1")
        assert order.state == OrderState.CLOSED
        engine.dispatch("request_bill", table_id="t1")
        assert table.state == TableState.BILL_REQUESTED
        engine.dispatch("start_cleaning", table_id="t1")
        assert table.state == TableState.CLEANING
        table.clear()
        engine.dispatch("table_cleaned", table_id="t1")
        assert table.state == TableState.AVAILABLE

    def test_full_service_legacy_path(self):
        """The old order_in_progress / order_ready path still works."""
        engine = RestaurantEngine()
        engine.add_table("t1", capacity=4)
        engine.add_staff("s1", "Alice", "server")
        engine.add_inventory("burger", "Burger Patty", 50, low_threshold=5)

        engine.dispatch("staff_clock_in", staff_id="s1")
        engine.dispatch("seat_table", table_id="t1", party_size=2)

        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 2, 12.0)
        engine.dispatch("order_confirmed", order_id="o1")
        engine.dispatch("order_in_progress", order_id="o1")
        engine.dispatch("order_ready", order_id="o1")
        engine.dispatch("order_served", order_id="o1")
        engine.dispatch("order_closed", order_id="o1")
        assert order.state == OrderState.CLOSED
