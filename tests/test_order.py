import pytest
from src.entities.order import Order, OrderState
from src.core.exceptions import InvalidTransition, InvariantViolation


class TestOrderStateMachine:
    def test_initial_state(self):
        o = Order("o1", "t1")
        assert o.state == OrderState.DRAFT

    def test_add_item(self):
        o = Order("o1", "t1")
        o.add_item("i1", "Burger", 2, 9.99)
        assert len(o.items) == 1

    def test_total(self):
        o = Order("o1", "t1")
        o.add_item("i1", "Burger", 2, 10.0)
        o.add_item("i2", "Fries", 1, 5.0)
        assert o.total == 25.0

    def test_draft_to_confirmed(self):
        o = Order("o1", "t1")
        o.add_item("i1", "Burger", 1, 10.0)
        o.transition(OrderState.CONFIRMED)
        assert o.state == OrderState.CONFIRMED

    def test_confirm_empty_order_fails(self):
        o = Order("o1", "t1")
        with pytest.raises(InvariantViolation):
            o.transition(OrderState.CONFIRMED)

    def test_full_happy_path(self):
        o = Order("o1", "t1")
        o.add_item("i1", "Burger", 1, 10.0)
        o.transition(OrderState.CONFIRMED)
        o.transition(OrderState.IN_PROGRESS)
        o.transition(OrderState.READY)
        o.transition(OrderState.SERVED)
        o.transition(OrderState.CLOSED)
        assert o.state == OrderState.CLOSED

    def test_cancellation_from_draft(self):
        o = Order("o1", "t1")
        o.transition(OrderState.CANCELLED)
        assert o.state == OrderState.CANCELLED

    def test_cancellation_from_confirmed(self):
        o = Order("o1", "t1")
        o.add_item("i1", "Burger", 1, 10.0)
        o.transition(OrderState.CONFIRMED)
        o.transition(OrderState.CANCELLED)
        assert o.state == OrderState.CANCELLED

    def test_cancellation_from_in_progress(self):
        o = Order("o1", "t1")
        o.add_item("i1", "Burger", 1, 10.0)
        o.transition(OrderState.CONFIRMED)
        o.transition(OrderState.IN_PROGRESS)
        o.transition(OrderState.CANCELLED)
        assert o.state == OrderState.CANCELLED

    # Invalid transitions
    def test_ready_to_cancelled_invalid(self):
        o = Order("o1", "t1")
        o.add_item("i1", "Burger", 1, 10.0)
        o.transition(OrderState.CONFIRMED)
        o.transition(OrderState.IN_PROGRESS)
        o.transition(OrderState.READY)
        with pytest.raises(InvalidTransition):
            o.transition(OrderState.CANCELLED)

    def test_closed_to_anything_invalid(self):
        o = Order("o1", "t1")
        o.add_item("i1", "Burger", 1, 10.0)
        o.transition(OrderState.CONFIRMED)
        o.transition(OrderState.IN_PROGRESS)
        o.transition(OrderState.READY)
        o.transition(OrderState.SERVED)
        o.transition(OrderState.CLOSED)
        with pytest.raises(InvalidTransition):
            o.transition(OrderState.DRAFT)

    def test_add_item_after_confirmed_fails(self):
        o = Order("o1", "t1")
        o.add_item("i1", "Burger", 1, 10.0)
        o.transition(OrderState.CONFIRMED)
        with pytest.raises(InvariantViolation):
            o.add_item("i2", "Fries", 1, 5.0)
