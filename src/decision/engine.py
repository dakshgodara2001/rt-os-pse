"""DecisionEngine — deterministic task-to-staff assignment.

Reacts to pending tasks. For each unassigned task:
  1. Compute task urgency
  2. Score every eligible staff member
  3. Rank candidates, produce a Suggestion
  4. If urgency is CRITICAL and a candidate exists → auto-assign
  5. Otherwise → emit suggestion event for human/AI to confirm

Design principles:
  - Suggestions, not commands (except critical urgency)
  - Avoid overloading: load factor is the heaviest penalty
  - Optimize for customer wait time: urgency grows with age
  - Deterministic: same state → same output, always
"""

from __future__ import annotations

import time

from src.core.event_bus import Event, EventBus
from src.core.state_store import StateStore
from src.entities.staff import Staff, StaffState
from src.entities.task import Task, TaskState
from src.entities.table import Table

from .models import Suggestion, ScoredCandidate
from .urgency import compute_urgency, urgency_level, UrgencyLevel
from .scorer import score_candidate


class DecisionEngine:
    """Produces assignment suggestions for pending tasks."""

    def __init__(self, bus: EventBus, store: StateStore) -> None:
        self._bus = bus
        self._store = store

    def evaluate_task(
        self, task_id: str, now: float | None = None
    ) -> Suggestion | None:
        """Evaluate a single task and return a Suggestion.

        Returns None if the task is not in PENDING state.
        """
        task: Task = self._store.get("task", task_id)
        if task.state != TaskState.PENDING:
            return None

        if now is None:
            now = time.time()

        # Resolve related table for urgency + zone scoring
        table = self._resolve_table(task)

        urgency = compute_urgency(task, table=table, now=now)
        level = urgency_level(urgency)

        # Gather eligible staff (available or busy — not off_duty, not on_break)
        candidates = self._score_candidates(task, table)

        auto = level == UrgencyLevel.CRITICAL and len(candidates) > 0

        return Suggestion(
            task_id=task_id,
            candidates=candidates,
            auto_assign=auto,
        )

    def evaluate_all_pending(
        self, now: float | None = None
    ) -> list[Suggestion]:
        """Evaluate all pending unassigned tasks. Returns suggestions
        sorted by urgency (most urgent first)."""
        if now is None:
            now = time.time()

        tasks = self._store.get_all("task")
        pending = [
            t for t in tasks.values()
            if t.state == TaskState.PENDING
        ]

        # Sort by urgency descending so most urgent tasks get first pick
        pending.sort(
            key=lambda t: compute_urgency(
                t, table=self._resolve_table(t), now=now
            ),
            reverse=True,
        )

        suggestions = []
        for task in pending:
            suggestion = self.evaluate_task(task.id, now=now)
            if suggestion is not None:
                suggestions.append(suggestion)

        return suggestions

    def process_and_emit(
        self, task_id: str, now: float | None = None
    ) -> Suggestion | None:
        """Evaluate a task, emit events, and auto-assign if critical.

        Emits:
          - task_suggestion: always (if candidates exist)
          - task_assign: only if auto_assign is True
        """
        suggestion = self.evaluate_task(task_id, now=now)
        if suggestion is None or not suggestion.has_candidates:
            return suggestion

        # Always emit the suggestion for transparency
        top = suggestion.top
        self._bus.publish(Event(
            event_type="task_suggestion",
            payload={
                "task_id": task_id,
                "suggested_staff_id": top.staff_id,
                "score": top.score,
                "reasoning": str(top.reasoning),
                "auto_assign": suggestion.auto_assign,
                "candidate_count": len(suggestion.candidates),
            },
        ))

        # Auto-assign only for critical urgency
        if suggestion.auto_assign:
            self._bus.publish(Event(
                event_type="task_assign",
                payload={
                    "task_id": task_id,
                    "staff_id": top.staff_id,
                },
            ))

        return suggestion

    # ── Internal helpers ──

    def _resolve_table(self, task: Task) -> Table | None:
        """Try to find the table related to this task."""
        if task.related_entity_type == "table" and task.related_entity_id:
            if self._store.exists("table", task.related_entity_id):
                return self._store.get("table", task.related_entity_id)

        # For order-related tasks, look up the order's table
        if task.related_entity_type == "order" and task.related_entity_id:
            if self._store.exists("order", task.related_entity_id):
                order = self._store.get("order", task.related_entity_id)
                if self._store.exists("table", order.table_id):
                    return self._store.get("table", order.table_id)

        return None

    def _score_candidates(
        self, task: Task, table: Table | None
    ) -> list[ScoredCandidate]:
        """Score all eligible staff and return sorted descending by score."""
        all_staff = self._store.get_all("staff")

        eligible = [
            s for s in all_staff.values()
            if s.state in (StaffState.AVAILABLE, StaffState.BUSY)
        ]

        scored = [
            score_candidate(staff, task, table=table)
            for staff in eligible
        ]

        # Sort descending by score, then by staff_id for determinism
        scored.sort(key=lambda c: (-c.score, c.staff_id))
        return scored
