"""Task urgency computation.

Urgency is a dimensionless score from 0.0 to 1.0 derived from:
  - Task type (some tasks are inherently more urgent)
  - Task age (how long the customer has been waiting)
  - Table state (needs_attention, bill_requested add urgency)

The score is deterministic: same inputs → same output.
"""

from __future__ import annotations

import time
from enum import Enum

from src.entities.task import Task
from src.entities.table import Table, TableState


class UrgencyLevel(Enum):
    LOW = "low"             # 0.0 – 0.3
    MEDIUM = "medium"       # 0.3 – 0.6
    HIGH = "high"           # 0.6 – 0.8
    CRITICAL = "critical"   # 0.8 – 1.0


# ── Base urgency by task type ──

TASK_TYPE_BASE_URGENCY: dict[str, float] = {
    "attend_table": 0.5,        # hand-raise: customer is waiting
    "serve_order": 0.6,         # food is ready and cooling
    "clean_table": 0.2,         # no customer waiting
    "take_order": 0.4,          # customer seated but not yet ordered
    "process_payment": 0.5,     # customer wants to leave
    "check_table": 0.25,        # idle detection: soft check-in
    "manage_congestion": 0.55,  # kitchen congestion: needs manager
}

DEFAULT_BASE_URGENCY = 0.3


# ── Table state urgency boost ──

TABLE_STATE_BOOST: dict[TableState, float] = {
    TableState.NEEDS_ATTENTION: 0.15,
    TableState.BILL_REQUESTED: 0.20,
}


# ── Age-based urgency curve ──
# Urgency increases with age, but with diminishing returns.
# At 2 minutes: +0.10, at 5 minutes: +0.20, at 10 minutes: +0.30 (capped).

AGE_CAP_SECONDS = 600.0   # 10 minutes
AGE_MAX_BOOST = 0.30


def _age_boost(task: Task, now: float) -> float:
    age = max(0.0, now - task.created_at)
    fraction = min(age / AGE_CAP_SECONDS, 1.0)
    return AGE_MAX_BOOST * fraction


def compute_urgency(
    task: Task,
    table: Table | None = None,
    now: float | None = None,
) -> float:
    """Compute urgency score in [0.0, 1.0].

    Args:
        task: The task to evaluate.
        table: The related table, if any. Used for state-based boost.
        now: Current time. Defaults to time.time(). Pass explicitly for
             deterministic testing.

    Returns:
        Float in [0.0, 1.0].
    """
    if now is None:
        now = time.time()

    base = TASK_TYPE_BASE_URGENCY.get(task.task_type, DEFAULT_BASE_URGENCY)
    age = _age_boost(task, now)
    table_boost = 0.0
    if table is not None:
        table_boost = TABLE_STATE_BOOST.get(table.state, 0.0)

    return min(1.0, base + age + table_boost)


def urgency_level(score: float) -> UrgencyLevel:
    if score >= 0.8:
        return UrgencyLevel.CRITICAL
    if score >= 0.6:
        return UrgencyLevel.HIGH
    if score >= 0.3:
        return UrgencyLevel.MEDIUM
    return UrgencyLevel.LOW
