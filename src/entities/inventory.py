from __future__ import annotations

from enum import Enum

from src.core.exceptions import InvalidTransition, InvariantViolation


class InventoryState(Enum):
    IN_STOCK = "in_stock"
    LOW = "low"
    OUT_OF_STOCK = "out_of_stock"
    REORDERED = "reordered"


TRANSITIONS: dict[InventoryState, set[InventoryState]] = {
    InventoryState.IN_STOCK: {InventoryState.LOW, InventoryState.OUT_OF_STOCK},
    InventoryState.LOW: {InventoryState.OUT_OF_STOCK, InventoryState.REORDERED},
    InventoryState.OUT_OF_STOCK: {InventoryState.REORDERED},
    InventoryState.REORDERED: {InventoryState.IN_STOCK},
}


class InventoryItem:
    entity_type = "inventory"

    def __init__(
        self,
        item_id: str,
        name: str,
        quantity: int,
        low_threshold: int = 5,
        substitutes: list[str] | None = None,
    ) -> None:
        self.id = item_id
        self.name = name
        self.quantity = quantity
        self.low_threshold = low_threshold
        self.substitutes: list[str] = substitutes or []
        self.reserved: int = 0  # quantity reserved by confirmed orders
        self.state = self._state_for_quantity(quantity)
        self._check_invariants()

    @property
    def available(self) -> int:
        """Quantity available for new reservations (total minus reserved)."""
        return self.quantity - self.reserved

    def _state_for_quantity(self, qty: int) -> InventoryState:
        if qty <= 0:
            return InventoryState.OUT_OF_STOCK
        if qty <= self.low_threshold:
            return InventoryState.LOW
        return InventoryState.IN_STOCK

    def transition(self, new_state: InventoryState) -> None:
        if new_state not in TRANSITIONS.get(self.state, set()):
            raise InvalidTransition(self.entity_type, self.id, self.state, new_state)
        self.state = new_state
        self._check_invariants()

    def can_reserve(self, amount: int) -> bool:
        """Check if the requested amount can be reserved."""
        return self.available >= amount

    def reserve(self, amount: int) -> None:
        """Reserve inventory for a confirmed order.

        Raises InvariantViolation if insufficient available stock.
        """
        if not self.can_reserve(amount):
            raise InvariantViolation(
                f"InventoryItem({self.id}): cannot reserve {amount}, "
                f"only {self.available} available"
            )
        self.reserved += amount
        self._check_invariants()

    def release(self, amount: int) -> None:
        """Release a previous reservation (e.g. on order cancellation)."""
        self.reserved = max(0, self.reserved - amount)
        self._check_invariants()

    def commit(self, amount: int) -> InventoryState | None:
        """Commit a reservation: reduce both reserved and quantity.

        Called when kitchen accepts the order. Returns the new state
        if a transition occurred, None otherwise.
        """
        self.reserved = max(0, self.reserved - amount)
        self.quantity -= amount
        if self.quantity < 0:
            self.quantity = 0
        target = self._state_for_quantity(self.quantity)
        if target != self.state and target in TRANSITIONS.get(self.state, set()):
            self.state = target
            self._check_invariants()
            return self.state
        self._check_invariants()
        return None

    def decrement(self, amount: int) -> InventoryState | None:
        """Decrease quantity and auto-transition if needed.

        Returns the new state if a transition occurred, None otherwise.
        """
        self.quantity -= amount
        if self.quantity < 0:
            self.quantity = 0
        target = self._state_for_quantity(self.quantity)
        if target != self.state and target in TRANSITIONS.get(self.state, set()):
            self.state = target
            self._check_invariants()
            return self.state
        self._check_invariants()
        return None

    def restock(self, amount: int) -> None:
        self.quantity += amount
        if self.state == InventoryState.REORDERED:
            self.state = InventoryState.IN_STOCK
        self._check_invariants()

    def _check_invariants(self) -> None:
        if self.quantity < 0:
            raise InvariantViolation(
                f"InventoryItem({self.id}): quantity cannot be negative"
            )
        if self.reserved < 0:
            raise InvariantViolation(
                f"InventoryItem({self.id}): reserved cannot be negative"
            )
        if self.reserved > self.quantity:
            raise InvariantViolation(
                f"InventoryItem({self.id}): reserved ({self.reserved}) "
                f"cannot exceed quantity ({self.quantity})"
            )
        if self.low_threshold < 0:
            raise InvariantViolation(
                f"InventoryItem({self.id}): low_threshold cannot be negative"
            )
        if not self.name:
            raise InvariantViolation(
                f"InventoryItem({self.id}): name cannot be empty"
            )
