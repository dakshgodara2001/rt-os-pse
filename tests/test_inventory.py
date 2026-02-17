import pytest
from src.entities.inventory import InventoryItem, InventoryState
from src.core.exceptions import InvalidTransition, InvariantViolation


class TestInventoryStateMachine:
    def test_initial_in_stock(self):
        item = InventoryItem("i1", "Burger Patty", 50, low_threshold=5)
        assert item.state == InventoryState.IN_STOCK

    def test_initial_low(self):
        item = InventoryItem("i1", "Burger Patty", 3, low_threshold=5)
        assert item.state == InventoryState.LOW

    def test_initial_out_of_stock(self):
        item = InventoryItem("i1", "Burger Patty", 0, low_threshold=5)
        assert item.state == InventoryState.OUT_OF_STOCK

    def test_decrement_triggers_low(self):
        item = InventoryItem("i1", "Burger Patty", 10, low_threshold=5)
        new_state = item.decrement(6)
        assert new_state == InventoryState.LOW
        assert item.quantity == 4

    def test_decrement_triggers_out_of_stock(self):
        item = InventoryItem("i1", "Burger Patty", 3, low_threshold=5)
        new_state = item.decrement(3)
        assert new_state == InventoryState.OUT_OF_STOCK
        assert item.quantity == 0

    def test_decrement_no_transition(self):
        item = InventoryItem("i1", "Burger Patty", 50, low_threshold=5)
        new_state = item.decrement(2)
        assert new_state is None
        assert item.quantity == 48

    def test_decrement_clamps_to_zero(self):
        item = InventoryItem("i1", "Burger Patty", 3, low_threshold=5)
        item.decrement(10)
        assert item.quantity == 0

    def test_reorder(self):
        item = InventoryItem("i1", "Burger Patty", 3, low_threshold=5)
        item.transition(InventoryState.REORDERED)
        assert item.state == InventoryState.REORDERED

    def test_restock(self):
        item = InventoryItem("i1", "Burger Patty", 3, low_threshold=5)
        item.transition(InventoryState.REORDERED)
        item.restock(50)
        assert item.state == InventoryState.IN_STOCK
        assert item.quantity == 53

    def test_full_lifecycle(self):
        item = InventoryItem("i1", "Burger Patty", 10, low_threshold=5)
        item.decrement(6)
        assert item.state == InventoryState.LOW
        item.transition(InventoryState.REORDERED)
        item.restock(20)
        assert item.state == InventoryState.IN_STOCK
        assert item.quantity == 24

    # Invalid transitions
    def test_in_stock_to_reordered_invalid(self):
        item = InventoryItem("i1", "Burger Patty", 50)
        with pytest.raises(InvalidTransition):
            item.transition(InventoryState.REORDERED)

    def test_reordered_to_low_invalid(self):
        item = InventoryItem("i1", "Burger Patty", 3, low_threshold=5)
        item.transition(InventoryState.REORDERED)
        with pytest.raises(InvalidTransition):
            item.transition(InventoryState.LOW)

    # Invariant violations
    def test_empty_name_invalid(self):
        with pytest.raises(InvariantViolation):
            InventoryItem("i1", "", 10)
