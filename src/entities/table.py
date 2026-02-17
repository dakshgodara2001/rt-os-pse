from __future__ import annotations

from enum import Enum

from src.core.exceptions import InvalidTransition, InvariantViolation


class TableState(Enum):
    AVAILABLE = "available"
    SEATED = "seated"
    NEEDS_ATTENTION = "needs_attention"
    BILL_REQUESTED = "bill_requested"
    CLEANING = "cleaning"


TRANSITIONS: dict[TableState, set[TableState]] = {
    TableState.AVAILABLE: {TableState.SEATED},
    TableState.SEATED: {TableState.NEEDS_ATTENTION, TableState.BILL_REQUESTED},
    TableState.NEEDS_ATTENTION: {TableState.SEATED, TableState.BILL_REQUESTED},
    TableState.BILL_REQUESTED: {TableState.CLEANING},
    TableState.CLEANING: {TableState.AVAILABLE},
}


class Table:
    entity_type = "table"

    def __init__(self, table_id: str, capacity: int, zone: str | None = None) -> None:
        self.id = table_id
        self.capacity = capacity
        self.zone: str | None = zone
        self.state = TableState.AVAILABLE
        self.current_party_size: int = 0
        self._check_invariants()

    def transition(self, new_state: TableState) -> None:
        if new_state not in TRANSITIONS.get(self.state, set()):
            raise InvalidTransition(self.entity_type, self.id, self.state, new_state)
        self.state = new_state
        self._check_invariants()

    def seat(self, party_size: int) -> None:
        self.current_party_size = party_size
        self.transition(TableState.SEATED)

    def clear(self) -> None:
        self.current_party_size = 0

    def _check_invariants(self) -> None:
        if self.capacity <= 0:
            raise InvariantViolation(f"Table({self.id}): capacity must be > 0")
        if self.current_party_size < 0:
            raise InvariantViolation(
                f"Table({self.id}): party size cannot be negative"
            )
        if self.state == TableState.SEATED and self.current_party_size == 0:
            raise InvariantViolation(
                f"Table({self.id}): seated table must have party_size > 0"
            )
        if self.current_party_size > self.capacity:
            raise InvariantViolation(
                f"Table({self.id}): party size ({self.current_party_size}) "
                f"exceeds capacity ({self.capacity})"
            )
