from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


@dataclass(frozen=True)
class Reasoning:
    """Human-readable explanation of why a candidate was scored the way they were."""

    factors: dict[str, float]   # factor_name → signed contribution to score
    summary: str                # one-line natural language explanation

    def __str__(self) -> str:
        parts = [f"{k}: {v:+.1f}" for k, v in sorted(self.factors.items())]
        return f"{self.summary} ({', '.join(parts)})"


@dataclass(frozen=True)
class ScoredCandidate:
    """A staff member evaluated against a specific task."""

    staff_id: str
    score: float
    reasoning: Reasoning


@dataclass(frozen=True)
class Suggestion:
    """The decision engine's output for a single task.

    This is a *suggestion*, not a command. The top candidate is the
    engine's recommendation. The full ranked list provides transparency
    so a human or future AI layer can override.
    """

    task_id: str
    candidates: list[ScoredCandidate]   # descending by score
    auto_assign: bool = False           # True only for critical urgency

    @property
    def top(self) -> ScoredCandidate | None:
        return self.candidates[0] if self.candidates else None

    @property
    def has_candidates(self) -> bool:
        return len(self.candidates) > 0
