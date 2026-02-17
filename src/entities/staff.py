from __future__ import annotations

from enum import Enum

from src.core.exceptions import InvalidTransition, InvariantViolation


class StaffState(Enum):
    OFF_DUTY = "off_duty"
    AVAILABLE = "available"
    BUSY = "busy"
    ON_BREAK = "on_break"


TRANSITIONS: dict[StaffState, set[StaffState]] = {
    StaffState.OFF_DUTY: {StaffState.AVAILABLE},
    StaffState.AVAILABLE: {StaffState.BUSY, StaffState.ON_BREAK, StaffState.OFF_DUTY},
    StaffState.BUSY: {StaffState.AVAILABLE, StaffState.ON_BREAK},
    StaffState.ON_BREAK: {StaffState.AVAILABLE},
}


class Staff:
    entity_type = "staff"

    def __init__(
        self, staff_id: str, name: str, role: str, zone: str | None = None
    ) -> None:
        self.id = staff_id
        self.name = name
        self.role = role
        self.zone: str | None = zone
        self.state = StaffState.OFF_DUTY
        self.assigned_tasks: list[str] = []
        self._check_invariants()

    def transition(self, new_state: StaffState) -> None:
        if new_state not in TRANSITIONS.get(self.state, set()):
            raise InvalidTransition(self.entity_type, self.id, self.state, new_state)
        self.state = new_state
        self._check_invariants()

    def _check_invariants(self) -> None:
        if not self.name:
            raise InvariantViolation(f"Staff({self.id}): name cannot be empty")
        if not self.role:
            raise InvariantViolation(f"Staff({self.id}): role cannot be empty")
        if self.state == StaffState.OFF_DUTY and self.assigned_tasks:
            raise InvariantViolation(
                f"Staff({self.id}): off-duty staff cannot have assigned tasks"
            )
