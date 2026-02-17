"""Tests for the order-to-kitchen and inventory pipeline.

Covers:
  - Happy path: confirm → kitchen_accept → kitchen_ready
  - Insufficient stock blocks order and suggests alternatives
  - Partial stock (some items OK, one short)
  - Cancellation releases reservations
  - Multi-order reservation accounting
  - Rollback on failure preserves inventory
  - Stock checker unit tests
"""

import pytest
from src.engine import RestaurantEngine
from src.entities.order import OrderState
from src.entities.inventory import InventoryState, InventoryItem
from src.core.exceptions import HandlerError, InsufficientStock
from src.pipeline.kitchen import StockChecker


# ── Helpers ──

def _engine_with_menu():
    """Engine with tables seated and a full inventory menu."""
    engine = RestaurantEngine()
    engine.add_table("t1", capacity=4)
    engine.dispatch("seat_table", table_id="t1", party_size=2)

    # Burger has a substitute: Veggie Burger
    engine.add_inventory("burger", "Burger Patty", 10, low_threshold=3,
                         substitutes=["veggie_burger"])
    engine.add_inventory("veggie_burger", "Veggie Burger", 15, low_threshold=3)
    engine.add_inventory("fries", "Fries", 20, low_threshold=5)
    engine.add_inventory("soda", "Soda", 50, low_threshold=10)
    return engine


# ── Happy Path ──

class TestHappyPath:
    def test_confirm_reserve_accept_commit_ready(self):
        engine = _engine_with_menu()
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 2, 12.0)
        order.add_item("fries", "Fries", 2, 5.0)

        # Confirm: reserves
        engine.dispatch("order_confirmed", order_id="o1")
        assert order.state == OrderState.CONFIRMED
        assert engine.store.get("inventory", "burger").reserved == 2
        assert engine.store.get("inventory", "fries").reserved == 2
        assert engine.store.get("inventory", "burger").quantity == 10
        assert engine.store.get("inventory", "fries").quantity == 20

        # Kitchen accept: commits
        engine.dispatch("kitchen_accept", order_id="o1")
        assert order.state == OrderState.IN_PROGRESS
        assert engine.store.get("inventory", "burger").quantity == 8
        assert engine.store.get("inventory", "burger").reserved == 0
        assert engine.store.get("inventory", "fries").quantity == 18
        assert engine.store.get("inventory", "fries").reserved == 0

        # Kitchen ready: emits event
        engine.dispatch("kitchen_ready", order_id="o1")
        assert order.state == OrderState.READY
        ready_events = [
            e for e in engine.bus.event_log if e.event_type == "kitchen_order_ready"
        ]
        assert len(ready_events) == 1

    def test_untracked_items_pass_through(self):
        """Items not in inventory (e.g. specials) don't block confirmation."""
        engine = _engine_with_menu()
        order = engine.add_order("o1", "t1")
        order.add_item("daily_special", "Chef's Special", 1, 25.0)

        engine.dispatch("order_confirmed", order_id="o1")
        assert order.state == OrderState.CONFIRMED


# ── Insufficient Stock ──

class TestInsufficientStock:
    def test_insufficient_stock_blocks_order(self):
        engine = _engine_with_menu()
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 15, 12.0)  # only 10 available

        with pytest.raises(HandlerError) as exc_info:
            engine.dispatch("order_confirmed", order_id="o1")

        assert isinstance(exc_info.value.cause, InsufficientStock)
        assert exc_info.value.cause.item_id == "burger"
        assert exc_info.value.cause.requested == 15
        assert exc_info.value.cause.available == 10

        # Order stays DRAFT
        assert order.state == OrderState.DRAFT
        # Inventory untouched
        assert engine.store.get("inventory", "burger").reserved == 0

    def test_insufficient_stock_suggests_alternatives(self):
        engine = _engine_with_menu()
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 15, 12.0)

        with pytest.raises(HandlerError) as exc_info:
            engine.dispatch("order_confirmed", order_id="o1")

        cause = exc_info.value.cause
        assert len(cause.alternatives) == 1
        assert cause.alternatives[0]["item_id"] == "veggie_burger"
        assert cause.alternatives[0]["name"] == "Veggie Burger"
        assert cause.alternatives[0]["available"] == 15

    def test_rejection_event_emitted(self):
        engine = _engine_with_menu()
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 15, 12.0)

        with pytest.raises(HandlerError):
            engine.dispatch("order_confirmed", order_id="o1")

        # order_rejected is emitted BEFORE the exception is raised,
        # but since the handler fails, the outer event (order_confirmed)
        # is rolled back. The order_rejected event itself was published
        # within the handler before the raise — let's check the log.
        # Note: because the snapshot/restore happens on the _store_ only
        # (not the event_log), the order_rejected event IS in the log.
        rejected_events = [
            e for e in engine.bus.event_log if e.event_type == "order_rejected"
        ]
        assert len(rejected_events) == 1
        payload = rejected_events[0].payload
        assert payload["order_id"] == "o1"
        assert payload["reason"] == "insufficient_stock"
        assert len(payload["shortages"]) == 1
        assert payload["shortages"][0]["item_id"] == "burger"

    def test_no_alternatives_when_substitute_also_low(self):
        """If the substitute is also out, alternatives list is empty."""
        engine = RestaurantEngine()
        engine.add_table("t1", capacity=4)
        engine.dispatch("seat_table", table_id="t1", party_size=2)
        engine.add_inventory("burger", "Burger", 2, low_threshold=3,
                             substitutes=["veggie_burger"])
        engine.add_inventory("veggie_burger", "Veggie Burger", 3, low_threshold=3)

        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 5, 12.0)

        with pytest.raises(HandlerError) as exc_info:
            engine.dispatch("order_confirmed", order_id="o1")

        cause = exc_info.value.cause
        # Veggie burger only has 3, need 5 — not enough
        assert cause.alternatives == []


class TestPartialStock:
    def test_multi_item_one_short(self):
        """If any single item is short, the entire order is rejected."""
        engine = _engine_with_menu()
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 2, 12.0)    # plenty
        order.add_item("fries", "Fries", 25, 5.0)      # only 20 available

        with pytest.raises(HandlerError) as exc_info:
            engine.dispatch("order_confirmed", order_id="o1")

        cause = exc_info.value.cause
        assert cause.item_id == "fries"

        # Neither item should be reserved (rollback)
        assert engine.store.get("inventory", "burger").reserved == 0
        assert engine.store.get("inventory", "fries").reserved == 0


# ── Cancellation ──

class TestCancellation:
    def test_cancel_confirmed_releases_reservations(self):
        engine = _engine_with_menu()
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 3, 12.0)
        order.add_item("fries", "Fries", 2, 5.0)

        engine.dispatch("order_confirmed", order_id="o1")
        assert engine.store.get("inventory", "burger").reserved == 3
        assert engine.store.get("inventory", "fries").reserved == 2

        engine.dispatch("order_cancelled", order_id="o1")
        assert order.state == OrderState.CANCELLED
        assert engine.store.get("inventory", "burger").reserved == 0
        assert engine.store.get("inventory", "fries").reserved == 0
        # Quantities unchanged — nothing was committed
        assert engine.store.get("inventory", "burger").quantity == 10
        assert engine.store.get("inventory", "fries").quantity == 20

    def test_cancel_draft_no_release_needed(self):
        engine = _engine_with_menu()
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 3, 12.0)

        # Cancel from DRAFT — no reservation was made
        engine.dispatch("order_cancelled", order_id="o1")
        assert order.state == OrderState.CANCELLED
        assert engine.store.get("inventory", "burger").reserved == 0


# ── Multi-Order Reservation Accounting ──

class TestMultiOrderReservation:
    def test_two_orders_share_stock(self):
        engine = _engine_with_menu()

        o1 = engine.add_order("o1", "t1")
        o1.add_item("burger", "Burger", 4, 12.0)
        engine.dispatch("order_confirmed", order_id="o1")

        inv = engine.store.get("inventory", "burger")
        assert inv.reserved == 4
        assert inv.available == 6

        o2 = engine.add_order("o2", "t1")
        o2.add_item("burger", "Burger", 5, 12.0)
        engine.dispatch("order_confirmed", order_id="o2")

        assert inv.reserved == 9
        assert inv.available == 1

    def test_second_order_blocked_by_first_reservation(self):
        engine = _engine_with_menu()

        o1 = engine.add_order("o1", "t1")
        o1.add_item("burger", "Burger", 8, 12.0)
        engine.dispatch("order_confirmed", order_id="o1")

        # Only 2 available now (10 - 8 reserved)
        o2 = engine.add_order("o2", "t1")
        o2.add_item("burger", "Burger", 5, 12.0)

        with pytest.raises(HandlerError) as exc_info:
            engine.dispatch("order_confirmed", order_id="o2")

        cause = exc_info.value.cause
        assert isinstance(cause, InsufficientStock)
        assert cause.available == 2

    def test_cancel_first_frees_for_second(self):
        engine = _engine_with_menu()

        o1 = engine.add_order("o1", "t1")
        o1.add_item("burger", "Burger", 8, 12.0)
        engine.dispatch("order_confirmed", order_id="o1")

        # Cancel first order → frees 8
        engine.dispatch("order_cancelled", order_id="o1")

        o2 = engine.add_order("o2", "t1")
        o2.add_item("burger", "Burger", 5, 12.0)
        engine.dispatch("order_confirmed", order_id="o2")
        assert o2.state == OrderState.CONFIRMED

    def test_accept_first_then_confirm_second(self):
        """After kitchen accepts o1, quantity decremented but reservation freed."""
        engine = _engine_with_menu()

        o1 = engine.add_order("o1", "t1")
        o1.add_item("burger", "Burger", 7, 12.0)
        engine.dispatch("order_confirmed", order_id="o1")
        engine.dispatch("kitchen_accept", order_id="o1")

        inv = engine.store.get("inventory", "burger")
        assert inv.quantity == 3
        assert inv.reserved == 0
        assert inv.available == 3

        o2 = engine.add_order("o2", "t1")
        o2.add_item("burger", "Burger", 3, 12.0)
        engine.dispatch("order_confirmed", order_id="o2")
        assert o2.state == OrderState.CONFIRMED


# ── Rollback Preserves Inventory ──

class TestRollbackPreservesInventory:
    def test_failed_confirm_no_partial_reservation(self):
        """If stock check fails, no items are partially reserved."""
        engine = _engine_with_menu()
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 2, 12.0)    # OK
        order.add_item("fries", "Fries", 25, 5.0)      # fail

        with pytest.raises(HandlerError):
            engine.dispatch("order_confirmed", order_id="o1")

        # Neither item should have any reservation
        assert engine.store.get("inventory", "burger").reserved == 0
        assert engine.store.get("inventory", "fries").reserved == 0


# ── Stock Checker Unit Tests ──

class TestStockChecker:
    def test_check_order_all_sufficient(self):
        engine = _engine_with_menu()
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 2, 12.0)
        order.add_item("fries", "Fries", 3, 5.0)

        checker = StockChecker(engine.store)
        results = checker.check_order(order)

        assert len(results) == 2
        assert checker.all_sufficient(results)
        assert len(checker.insufficient_items(results)) == 0

    def test_check_order_one_insufficient(self):
        engine = _engine_with_menu()
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 15, 12.0)

        checker = StockChecker(engine.store)
        results = checker.check_order(order)

        assert not checker.all_sufficient(results)
        insufficient = checker.insufficient_items(results)
        assert len(insufficient) == 1
        assert insufficient[0].item_id == "burger"
        assert insufficient[0].requested == 15
        assert insufficient[0].available == 10

    def test_alternatives_populated(self):
        engine = _engine_with_menu()
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 15, 12.0)

        checker = StockChecker(engine.store)
        results = checker.check_order(order)
        insufficient = checker.insufficient_items(results)

        assert len(insufficient[0].alternatives) == 1
        alt = insufficient[0].alternatives[0]
        assert alt["item_id"] == "veggie_burger"
        assert alt["available"] == 15

    def test_untracked_item_always_sufficient(self):
        engine = _engine_with_menu()
        order = engine.add_order("o1", "t1")
        order.add_item("mystery_dish", "Mystery Dish", 100, 50.0)

        checker = StockChecker(engine.store)
        results = checker.check_order(order)

        assert checker.all_sufficient(results)

    def test_available_accounts_for_reservations(self):
        engine = _engine_with_menu()
        inv = engine.store.get("inventory", "burger")
        inv.reserve(6)  # 10 total, 6 reserved, 4 available

        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 5, 12.0)

        checker = StockChecker(engine.store)
        results = checker.check_order(order)

        assert not checker.all_sufficient(results)
        assert results[0].available == 4
