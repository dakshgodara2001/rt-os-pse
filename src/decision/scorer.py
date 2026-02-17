"""Staff candidate scoring.

Each staff member gets a score for a given task. The score is a weighted
sum of factors. Higher score = better candidate.

Factors:
  - load:      fewer assigned tasks → higher score (avoid overloading)
  - role:      matching role → bonus (right person for the job)
  - zone:      same zone as table → bonus (minimize walking)
  - available: available state → bonus over busy (don't interrupt)

All factor weights are tunable constants. The scoring is pure: no side effects,
no state mutation, fully deterministic for the same inputs.
"""

from __future__ import annotations

from src.entities.staff import Staff, StaffState
from src.entities.task import Task
from src.entities.table import Table

from .models import Reasoning, ScoredCandidate


# ── Weight configuration ──

WEIGHT_LOAD = -15.0         # per assigned task (penalty)
WEIGHT_ROLE_MATCH = 20.0    # bonus for matching role
WEIGHT_ZONE_MATCH = 15.0    # bonus for same zone
WEIGHT_AVAILABLE = 10.0     # bonus for being available (vs busy)
BASE_SCORE = 50.0           # everyone starts here

# ── Load cap: staff with >= this many tasks get a steep penalty ──
SOFT_LOAD_CAP = 3           # above this, additional penalty kicks in
OVERLOAD_PENALTY = -25.0    # per task above soft cap


# ── Role compatibility ──

TASK_TYPE_PREFERRED_ROLES: dict[str, set[str]] = {
    "attend_table": {"server", "manager"},
    "serve_order": {"server", "runner"},
    "take_order": {"server"},
    "clean_table": {"busser", "server"},
    "process_payment": {"server", "manager", "cashier"},
    "check_table": {"server"},
    "manage_congestion": {"manager"},
}


def _load_score(staff: Staff) -> tuple[float, str]:
    n = len(staff.assigned_tasks)
    penalty = WEIGHT_LOAD * n
    if n > SOFT_LOAD_CAP:
        penalty += OVERLOAD_PENALTY * (n - SOFT_LOAD_CAP)
    desc = f"{n} current task(s)"
    return penalty, desc


def _role_score(staff: Staff, task: Task) -> tuple[float, str]:
    preferred = TASK_TYPE_PREFERRED_ROLES.get(task.task_type, set())
    if not preferred:
        return 0.0, "no role preference"
    if staff.role in preferred:
        return WEIGHT_ROLE_MATCH, f"role '{staff.role}' matches"
    return 0.0, f"role '{staff.role}' not preferred"


def _zone_score(staff: Staff, table: Table | None) -> tuple[float, str]:
    if table is None or staff.zone is None or table.zone is None:
        return 0.0, "no zone info"
    if staff.zone == table.zone:
        return WEIGHT_ZONE_MATCH, f"same zone '{staff.zone}'"
    return 0.0, f"different zone (staff={staff.zone}, table={table.zone})"


def _availability_score(staff: Staff) -> tuple[float, str]:
    if staff.state == StaffState.AVAILABLE:
        return WEIGHT_AVAILABLE, "available"
    if staff.state == StaffState.BUSY:
        return 0.0, "busy"
    return 0.0, f"state={staff.state.value}"


def score_candidate(
    staff: Staff,
    task: Task,
    table: Table | None = None,
) -> ScoredCandidate:
    """Score a single staff member for a single task.

    Returns a ScoredCandidate with the composite score and reasoning.
    """
    factors: dict[str, float] = {}

    load_val, load_desc = _load_score(staff)
    factors["load"] = load_val

    role_val, role_desc = _role_score(staff, task)
    factors["role_match"] = role_val

    zone_val, zone_desc = _zone_score(staff, table)
    factors["zone_match"] = zone_val

    avail_val, avail_desc = _availability_score(staff)
    factors["availability"] = avail_val

    total = BASE_SCORE + sum(factors.values())

    # Build summary
    parts = []
    if role_val > 0:
        parts.append(role_desc)
    if zone_val > 0:
        parts.append(zone_desc)
    if load_val < 0:
        parts.append(load_desc)
    parts.append(avail_desc)

    summary = f"{staff.name}: {', '.join(parts)}"

    return ScoredCandidate(
        staff_id=staff.id,
        score=total,
        reasoning=Reasoning(factors=factors, summary=summary),
    )
