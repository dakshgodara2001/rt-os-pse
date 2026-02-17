import pytest
from src.entities.table import Table, TableState
from src.core.exceptions import InvalidTransition, InvariantViolation


class TestTableStateMachine:
    def test_initial_state(self):
        t = Table("t1", capacity=4)
        assert t.state == TableState.AVAILABLE

    def test_seat_table(self):
        t = Table("t1", capacity=4)
        t.seat(2)
        assert t.state == TableState.SEATED
        assert t.current_party_size == 2

    def test_seated_to_needs_attention(self):
        t = Table("t1", capacity=4)
        t.seat(2)
        t.transition(TableState.NEEDS_ATTENTION)
        assert t.state == TableState.NEEDS_ATTENTION

    def test_needs_attention_back_to_seated(self):
        t = Table("t1", capacity=4)
        t.seat(2)
        t.transition(TableState.NEEDS_ATTENTION)
        t.transition(TableState.SEATED)
        assert t.state == TableState.SEATED

    def test_seated_to_bill_requested(self):
        t = Table("t1", capacity=4)
        t.seat(2)
        t.transition(TableState.BILL_REQUESTED)
        assert t.state == TableState.BILL_REQUESTED

    def test_needs_attention_to_bill_requested(self):
        t = Table("t1", capacity=4)
        t.seat(2)
        t.transition(TableState.NEEDS_ATTENTION)
        t.transition(TableState.BILL_REQUESTED)
        assert t.state == TableState.BILL_REQUESTED

    def test_bill_requested_to_cleaning(self):
        t = Table("t1", capacity=4)
        t.seat(2)
        t.transition(TableState.BILL_REQUESTED)
        t.transition(TableState.CLEANING)
        assert t.state == TableState.CLEANING

    def test_cleaning_to_available(self):
        t = Table("t1", capacity=4)
        t.seat(2)
        t.transition(TableState.BILL_REQUESTED)
        t.transition(TableState.CLEANING)
        t.clear()
        t.transition(TableState.AVAILABLE)
        assert t.state == TableState.AVAILABLE

    def test_full_lifecycle(self):
        t = Table("t1", capacity=4)
        t.seat(3)
        t.transition(TableState.NEEDS_ATTENTION)
        t.transition(TableState.BILL_REQUESTED)
        t.transition(TableState.CLEANING)
        t.clear()
        t.transition(TableState.AVAILABLE)
        assert t.state == TableState.AVAILABLE
        assert t.current_party_size == 0

    # Invalid transitions
    def test_available_to_cleaning_invalid(self):
        t = Table("t1", capacity=4)
        with pytest.raises(InvalidTransition):
            t.transition(TableState.CLEANING)

    def test_available_to_needs_attention_invalid(self):
        t = Table("t1", capacity=4)
        with pytest.raises(InvalidTransition):
            t.transition(TableState.NEEDS_ATTENTION)

    def test_cleaning_to_seated_invalid(self):
        t = Table("t1", capacity=4)
        t.seat(2)
        t.transition(TableState.BILL_REQUESTED)
        t.transition(TableState.CLEANING)
        with pytest.raises(InvalidTransition):
            t.transition(TableState.SEATED)

    # Invariant violations
    def test_zero_capacity_invalid(self):
        with pytest.raises(InvariantViolation):
            Table("t1", capacity=0)

    def test_party_exceeds_capacity(self):
        t = Table("t1", capacity=2)
        with pytest.raises(InvariantViolation):
            t.seat(3)
