"""VisionFilter — confidence gating and false-positive mitigation.

The external vision system is noisy. A single camera frame claiming
"hand raised at table 7" is not enough to page a server. The filter
sits between raw vision events and the state engine, applying three
layers of protection:

Layer 1 — Confidence gate
    Every vision event carries a `confidence` float [0.0, 1.0].
    If below the threshold for that event type, drop immediately.

Layer 2 — Corroboration (N-of-M)
    A detection must be seen N times within M seconds before it is
    accepted. This filters transient misclassifications (a wave that
    looks like a hand raise for one frame).

Layer 3 — Cooldown
    After a detection is accepted, suppress duplicates for a cooldown
    window. Prevents re-firing the same event while staff is already
    responding.

Layer 4 — State-aware suppression
    If the state engine already reflects the detection (e.g., table is
    already in NEEDS_ATTENTION), suppress the duplicate signal.

All layers are deterministic given the same inputs and timestamps.
The filter is stateful (tracks recent detections and cooldowns) but
has no side effects on the state store.
"""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class FilterVerdict(Enum):
    ACCEPT = "accept"
    REJECT_LOW_CONFIDENCE = "reject_low_confidence"
    REJECT_NEEDS_CORROBORATION = "reject_needs_corroboration"
    REJECT_COOLDOWN = "reject_cooldown"
    REJECT_STATE_REDUNDANT = "reject_state_redundant"


@dataclass(frozen=True)
class FilterResult:
    verdict: FilterVerdict
    event_type: str
    entity_id: str
    confidence: float
    reason: str

    @property
    def accepted(self) -> bool:
        return self.verdict == FilterVerdict.ACCEPT


@dataclass
class _DetectionWindow:
    """Tracks recent detections for corroboration."""
    timestamps: list  # list[float] — kept sorted
    last_accepted: float = 0.0


# ── Per-event-type configuration ──

@dataclass(frozen=True)
class EventTypeConfig:
    confidence_threshold: float     # Layer 1: minimum confidence
    corroboration_count: int        # Layer 2: N detections required
    corroboration_window: float     # Layer 2: within M seconds
    cooldown_seconds: float         # Layer 3: suppress after acceptance


# Sensible defaults — tuned for restaurant environment.
#
# hand_raise:
#   High confidence required (0.70) — a false hand-raise wastes
#   server time. Need 2 detections in 5 seconds (the gesture
#   persists across frames if real). 30s cooldown.
#
# idle_too_long:
#   Lower confidence OK (0.50) — this is a soft signal, not urgent.
#   Need 3 detections in 60 seconds (sustained idleness, not a
#   momentary pause). 120s cooldown (don't nag).
#
# kitchen_congestion:
#   Moderate confidence (0.60) — affects operational decisions.
#   Need 3 detections in 30 seconds (cameras sample congestion
#   periodically). 60s cooldown.

DEFAULT_CONFIGS: dict[str, EventTypeConfig] = {
    "vision_hand_raise": EventTypeConfig(
        confidence_threshold=0.70,
        corroboration_count=2,
        corroboration_window=5.0,
        cooldown_seconds=30.0,
    ),
    "vision_idle_too_long": EventTypeConfig(
        confidence_threshold=0.50,
        corroboration_count=3,
        corroboration_window=60.0,
        cooldown_seconds=120.0,
    ),
    "vision_kitchen_congestion": EventTypeConfig(
        confidence_threshold=0.60,
        corroboration_count=3,
        corroboration_window=30.0,
        cooldown_seconds=60.0,
    ),
}


class VisionFilter:
    """Stateful filter for raw vision events.

    Usage:
        filter = VisionFilter()
        result = filter.evaluate(
            event_type="vision_hand_raise",
            entity_id="t12",
            confidence=0.85,
            now=time.time(),
            current_state="seated",    # for state-aware suppression
        )
        if result.accepted:
            # dispatch to state engine
    """

    def __init__(
        self,
        configs: Optional[dict] = None,
    ) -> None:
        self._configs = configs or dict(DEFAULT_CONFIGS)
        # {(event_type, entity_id): _DetectionWindow}
        self._windows: dict[tuple, _DetectionWindow] = defaultdict(
            lambda: _DetectionWindow(timestamps=[])
        )

    def evaluate(
        self,
        event_type: str,
        entity_id: str,
        confidence: float,
        now: Optional[float] = None,
        current_state: Optional[str] = None,
    ) -> FilterResult:
        """Run all filter layers and return a verdict.

        Args:
            event_type: The raw vision event type.
            entity_id: The entity this detection refers to (table_id, "kitchen", etc).
            confidence: Model confidence [0.0, 1.0].
            now: Current timestamp. Defaults to time.time().
            current_state: The entity's current state string, for Layer 4.

        Returns:
            FilterResult with verdict and explanation.
        """
        if now is None:
            now = time.time()

        config = self._configs.get(event_type)
        if config is None:
            # Unknown event type — accept with no filtering
            return FilterResult(
                verdict=FilterVerdict.ACCEPT,
                event_type=event_type,
                entity_id=entity_id,
                confidence=confidence,
                reason="no filter config, pass-through",
            )

        key = (event_type, entity_id)
        window = self._windows[key]

        # Layer 1: Confidence gate
        if confidence < config.confidence_threshold:
            return FilterResult(
                verdict=FilterVerdict.REJECT_LOW_CONFIDENCE,
                event_type=event_type,
                entity_id=entity_id,
                confidence=confidence,
                reason=(
                    f"confidence {confidence:.2f} below "
                    f"threshold {config.confidence_threshold:.2f}"
                ),
            )

        # Layer 3: Cooldown (check before corroboration to avoid counting
        # events during cooldown toward the next corroboration window)
        if window.last_accepted > 0:
            elapsed = now - window.last_accepted
            if elapsed < config.cooldown_seconds:
                return FilterResult(
                    verdict=FilterVerdict.REJECT_COOLDOWN,
                    event_type=event_type,
                    entity_id=entity_id,
                    confidence=confidence,
                    reason=(
                        f"cooldown active, {config.cooldown_seconds - elapsed:.0f}s "
                        f"remaining"
                    ),
                )

        # Layer 4: State-aware suppression
        redundant_states = _REDUNDANT_STATES.get(event_type, set())
        if current_state and current_state in redundant_states:
            return FilterResult(
                verdict=FilterVerdict.REJECT_STATE_REDUNDANT,
                event_type=event_type,
                entity_id=entity_id,
                confidence=confidence,
                reason=f"entity already in state '{current_state}'",
            )

        # Layer 2: Corroboration
        # Prune old timestamps outside the window
        cutoff = now - config.corroboration_window
        window.timestamps = [t for t in window.timestamps if t >= cutoff]
        window.timestamps.append(now)

        if len(window.timestamps) < config.corroboration_count:
            return FilterResult(
                verdict=FilterVerdict.REJECT_NEEDS_CORROBORATION,
                event_type=event_type,
                entity_id=entity_id,
                confidence=confidence,
                reason=(
                    f"need {config.corroboration_count} detections in "
                    f"{config.corroboration_window:.0f}s, "
                    f"have {len(window.timestamps)}"
                ),
            )

        # All layers passed — accept and start cooldown
        window.last_accepted = now
        window.timestamps.clear()

        return FilterResult(
            verdict=FilterVerdict.ACCEPT,
            event_type=event_type,
            entity_id=entity_id,
            confidence=confidence,
            reason="all checks passed",
        )

    def reset(self, event_type: str, entity_id: str) -> None:
        """Clear detection history for an entity (e.g., after state resolves)."""
        key = (event_type, entity_id)
        if key in self._windows:
            del self._windows[key]


# ── State-aware suppression mapping ──
# If the entity is already in one of these states, the vision event
# is redundant and gets suppressed.

_REDUNDANT_STATES: dict[str, set] = {
    "vision_hand_raise": {"needs_attention", "bill_requested"},
    "vision_idle_too_long": {"needs_attention"},
    # kitchen_congestion has no per-entity state to check — it's global
}
