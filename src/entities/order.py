from __future__ import annotations

from enum import Enum

from src.core.exceptions import InvalidTransition, InvariantViolation


class OrderState(Enum):
    DRAFT = "draft"
    CONFIRMED = "confirmed"
    IN_PROGRESS = "in_progress"
    READY = "ready"
    SERVED = "served"
    CLOSED = "closed"
    CANCELLED = "cancelled"


TRANSITIONS: dict[OrderState, set[OrderState]] = {
    OrderState.DRAFT: {OrderState.CONFIRMED, OrderState.CANCELLED},
    OrderState.CONFIRMED: {OrderState.IN_PROGRESS, OrderState.CANCELLED},
    OrderState.IN_PROGRESS: {OrderState.READY, OrderState.CANCELLED},
    OrderState.READY: {OrderState.SERVED},
    OrderState.SERVED: {OrderState.CLOSED},
    OrderState.CLOSED: set(),
    OrderState.CANCELLED: set(),
}


class Order:
    entity_type = "order"

    def __init__(self, order_id: str, table_id: str) -> None:
        self.id = order_id
        self.table_id = table_id
        self.state = OrderState.DRAFT
        self.items: list[dict] = []  # [{item_id, name, quantity, price}]
        self._check_invariants()

    def transition(self, new_state: OrderState) -> None:
        if new_state not in TRANSITIONS.get(self.state, set()):
            raise InvalidTransition(self.entity_type, self.id, self.state, new_state)
        self.state = new_state
        self._check_invariants()

    def add_item(self, item_id: str, name: str, quantity: int, price: float) -> None:
        if self.state != OrderState.DRAFT:
            raise InvariantViolation(
                f"Order({self.id}): can only add items in DRAFT state"
            )
        self.items.append(
            {"item_id": item_id, "name": name, "quantity": quantity, "price": price}
        )
        self._check_invariants()

    @property
    def total(self) -> float:
        return sum(item["quantity"] * item["price"] for item in self.items)

    def _check_invariants(self) -> None:
        if self.state == OrderState.CONFIRMED and not self.items:
            raise InvariantViolation(
                f"Order({self.id}): confirmed order must have at least one item"
            )
        for item in self.items:
            if item["quantity"] <= 0:
                raise InvariantViolation(
                    f"Order({self.id}): item quantity must be > 0"
                )
            if item["price"] < 0:
                raise InvariantViolation(
                    f"Order({self.id}): item price cannot be negative"
                )
