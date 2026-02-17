from __future__ import annotations

import time
from enum import Enum

from src.core.exceptions import InvalidTransition, InvariantViolation


class TaskState(Enum):
    PENDING = "pending"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


TRANSITIONS: dict[TaskState, set[TaskState]] = {
    TaskState.PENDING: {TaskState.ASSIGNED, TaskState.CANCELLED},
    TaskState.ASSIGNED: {TaskState.IN_PROGRESS, TaskState.CANCELLED},
    TaskState.IN_PROGRESS: {TaskState.COMPLETED, TaskState.CANCELLED},
    TaskState.COMPLETED: set(),
    TaskState.CANCELLED: set(),
}


class Task:
    entity_type = "task"

    def __init__(
        self,
        task_id: str,
        task_type: str,
        description: str,
        related_entity_type: str | None = None,
        related_entity_id: str | None = None,
        created_at: float | None = None,
    ) -> None:
        self.id = task_id
        self.task_type = task_type
        self.description = description
        self.related_entity_type = related_entity_type
        self.related_entity_id = related_entity_id
        self.state = TaskState.PENDING
        self.assigned_to: str | None = None
        self.created_at: float = created_at if created_at is not None else time.time()
        self._check_invariants()

    def transition(self, new_state: TaskState) -> None:
        if new_state not in TRANSITIONS.get(self.state, set()):
            raise InvalidTransition(self.entity_type, self.id, self.state, new_state)
        self.state = new_state
        self._check_invariants()

    def assign(self, staff_id: str) -> None:
        self.assigned_to = staff_id
        self.transition(TaskState.ASSIGNED)

    def _check_invariants(self) -> None:
        if not self.task_type:
            raise InvariantViolation(f"Task({self.id}): task_type cannot be empty")
        if not self.description:
            raise InvariantViolation(f"Task({self.id}): description cannot be empty")
        if self.state == TaskState.ASSIGNED and self.assigned_to is None:
            raise InvariantViolation(
                f"Task({self.id}): assigned task must have assigned_to set"
            )
